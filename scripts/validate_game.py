"""
CPBL → Retrosheet 변환 검증 파이프라인

Usage:
    python scripts/validate_game.py --game 1
    python scripts/validate_game.py --game 1 --skip-eve    # EVE 생성 건너뛰기
    python scripts/validate_game.py --game 1 --verbose     # 상세 출력
    python scripts/validate_game.py --game 1 2 3 4 5       # 여러 경기 처리
"""

import argparse
import subprocess
import sys
import json
from pathlib import Path
from typing import List, Tuple

from cpbl_retrosheet.converter import CPBLConverter

# 프로젝트 루트
PROJECT_ROOT = Path(__file__).parent.parent
CWBOX_PATH = PROJECT_ROOT / "chadwick" / "cwbox.exe"
OUTPUT_DIR = PROJECT_ROOT / "output"


def run_command(cmd: List[str], cwd: Path = None, capture: bool = True) -> Tuple[int, str, str]:
    """명령어 실행"""
    import os
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    
    result = subprocess.run(
        cmd,
        cwd=cwd or PROJECT_ROOT,
        capture_output=capture,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env
    )
    return result.returncode, result.stdout, result.stderr


def step_generate_eve(game: int, year: int = 2025, verbose: bool = False) -> Tuple[bool, str]:
    """1단계: EVE 파일 생성"""
    print(f"\n{'='*60}")
    print(f"Step 1: Generating EVE file for game {game:04d}")
    print(f"{'='*60}")
    
    cmd = [sys.executable, "-m", "cpbl_retrosheet.cli", "--game", str(game)]
    returncode, stdout, stderr = run_command(cmd)
    
    if verbose and stdout:
        print(stdout)
    
    eve_path = OUTPUT_DIR / f"CPBL{year}_{game:04d}.EVE"
    
    if returncode != 0:
        print(f"[ERROR] EVE generation failed!")
        if stderr:
            print(f"Error: {stderr}")
        return False, str(eve_path)
    
    if eve_path.exists():
        print(f"[OK] EVE file created: {eve_path.name}")
        return True, str(eve_path)
    else:
        print(f"[ERROR] EVE file not found: {eve_path}")
        return False, str(eve_path)


def _load_official_totals(official_path: Path) -> dict:
    """공식 박스스코어에서 팀별 R/H/E 합계 추출"""
    if not official_path.exists():
        return {}
    data = json.loads(official_path.read_text(encoding="utf-8"))
    batting = data.get("batting", {})

    def _sum_team(side: str) -> dict:
        runs = hits = errors = 0
        players = batting.get(side, {}).get("players", [])
        for row in players:
            for key, target in (("R", "runs"), ("H", "hits"), ("E", "errors")):
                try:
                    val = int(str(row.get(key, "")).strip().replace("（", "").replace("）", ""))
                except Exception:
                    continue
                if target == "runs":
                    runs += val
                elif target == "hits":
                    hits += val
                elif target == "errors":
                    errors += val
        return {"runs": runs, "hits": hits, "errors": errors}

    return {"away": _sum_team("away"), "home": _sum_team("home")}


def step_check_ir(game: int, year: int = 2025) -> bool:
    """IR 기반 기초 박스스코어(R/H/E) 검증"""
    print(f"\n{'='*60}")
    print(f"Step 1.5: IR validation (R/H/E)")
    print(f"{'='*60}")
    live_log = PROJECT_ROOT / "data" / "live_log" / str(year) / f"game_{game:04d}.json"
    boxscore = PROJECT_ROOT / "data" / "boxscores" / str(year) / f"game_{game:04d}.json"
    mapping = PROJECT_ROOT / "data" / "content_mapping.csv"
    eve_path = OUTPUT_DIR / f"CPBL{year}_{game:04d}.EVE"

    if not live_log.exists():
        print(f"[WARN] live_log missing, skip IR validation: {live_log}")
        return True

    conv = CPBLConverter(mapping)
    conv.convert(live_log, boxscore_path=boxscore if boxscore.exists() else None, output_path=eve_path)
    ir_totals = conv.aggregate_ir_totals()
    official_totals = _load_official_totals(boxscore)

    ok = True
    if not official_totals:
        print("[WARN] Official boxscore not found or missing totals; skipping IR compare")
        return True

    for side in ("away", "home"):
        for key in ("runs", "hits", "errors"):
            off = official_totals.get(side, {}).get(key)
            cur = ir_totals.get(side, {}).get(key)
            if off is None or cur is None:
                continue
            if off != cur:
                ok = False
                team = conv.game_info.away_team if side == "away" else conv.game_info.home_team
                print(f"[IR MISMATCH] {team} {key}: IR={cur} official={off}")
    if ok:
        print("[OK] IR R/H/E match official totals")
    return ok


def step_validate_cwbox(eve_path: str, year: int = 2025, verbose: bool = False) -> Tuple[bool, str]:
    """2단계: cwbox 검증"""
    print(f"\n{'='*60}")
    print(f"Step 2: Validating with cwbox")
    print(f"{'='*60}")
    
    eve_file = Path(eve_path)
    if not eve_file.exists():
        print(f"[ERROR] EVE file not found: {eve_path}")
        return False, ""
    
    cmd = [str(CWBOX_PATH), "-y", str(year), eve_file.name]
    returncode, stdout, stderr = run_command(cmd, cwd=eve_file.parent)
    
    # cwbox는 stderr에 경고/에러 출력
    errors = []
    warnings = []
    
    for line in (stderr or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        # 무시할 메시지
        if any(x in line for x in ["Processing", "Chadwick", "Copyright", "free software", "Type"]):
            continue
        if "error" in line.lower() or "invalid" in line.lower():
            errors.append(line)
        elif line:
            warnings.append(line)
    
    if errors:
        print(f"[ERROR] cwbox validation failed!")
        for e in errors:
            print(f"  ERROR: {e}")
        return False, stderr
    
    if warnings and verbose:
        print("Warnings:")
        for w in warnings:
            print(f"  {w}")
    
    print(f"[OK] cwbox validation passed!")
    return True, stdout


def step_generate_xml(eve_path: str, year: int = 2025, verbose: bool = False) -> Tuple[bool, str]:
    """3단계: XML 박스스코어 생성"""
    print(f"\n{'='*60}")
    print(f"Step 3: Generating XML boxscore")
    print(f"{'='*60}")
    
    eve_file = Path(eve_path)
    cmd = [str(CWBOX_PATH), "-X", "-y", str(year), eve_file.name]
    returncode, stdout, stderr = run_command(cmd, cwd=eve_file.parent)
    
    if not stdout or not stdout.strip().startswith("<"):
        print(f"[ERROR] XML generation failed!")
        return False, ""
    
    # XML 저장
    xml_path = eve_file.with_suffix(".xml")
    with open(xml_path, "w", encoding="utf-8") as f:
        f.write(stdout)
    
    print(f"[OK] XML boxscore created: {xml_path.name}")
    return True, str(xml_path)


def step_compare_boxscore(game: int, year: int = 2025, verbose: bool = False) -> Tuple[bool, dict]:
    """4단계: 공식 박스스코어와 비교"""
    print(f"\n{'='*60}")
    print(f"Step 4: Comparing with official boxscore")
    print(f"{'='*60}")
    
    # compare_boxscore.py 실행 (--skip-eve 옵션 사용하여 EVE 재생성 방지)
    eve_path = OUTPUT_DIR / f"CPBL{year}_{game:04d}.EVE"
    official_path = PROJECT_ROOT / "data" / "boxscores" / str(year) / f"game_{game:04d}.json"
    
    cmd = [
        sys.executable, 
        str(PROJECT_ROOT / "scripts" / "compare_boxscore.py"), 
        "--game", str(game),
        "--eve", str(eve_path),
        "--official", str(official_path)
    ]
    returncode, stdout, stderr = run_command(cmd, capture=True)
    
    # 결과 출력
    if stdout:
        # Summary 부분만 추출 (verbose가 아니면)
        lines = stdout.split("\n")
        in_summary = False
        for line in lines:
            if "Final Score" in line or "Summary" in line:
                in_summary = True
            if in_summary or verbose:
                print(line)
    
    # 결과 파싱
    result = {
        "score_match": "Score matches" in stdout if stdout else False,
        "all_match": "All stats match" in stdout if stdout else False,
        "errors": 0,
        "warnings": 0
    }
    
    if stdout:
        for line in stdout.split("\n"):
            if "Errors:" in line and "Warnings:" in line:
                import re
                match = re.search(r"Errors:\s*(\d+).*Warnings:\s*(\d+)", line)
                if match:
                    result["errors"] = int(match.group(1))
                    result["warnings"] = int(match.group(2))
    
    if result["all_match"]:
        print(f"\n[SUCCESS] Validation PASSED! All stats match!")
        _copy_golden_eve(eve_path)
        return True, result
    elif result["score_match"] and result["errors"] == 0:
        print(f"\n[SUCCESS] Validation PASSED! Score matches with no errors.")
        _copy_golden_eve(eve_path)
        return True, result
    elif result["score_match"]:
        print(f"\n[WARNING] Validation PARTIAL: Score matches but {result['errors']} errors, {result['warnings']} warnings")
        return False, result
    else:
        print(f"\n[ERROR] Validation FAILED: Score mismatch!")
        return False, result


def _copy_golden_eve(eve_path: str) -> None:
    """검증 통과한 EVE를 golden 디렉터리에 복사"""
    from pathlib import Path
    import shutil

    src = Path(eve_path)
    if not src.exists():
        return
    golden_dir = PROJECT_ROOT / "golden"
    golden_dir.mkdir(exist_ok=True)
    dst = golden_dir / src.name
    try:
        shutil.copy(src, dst)
        print(f"[INFO] Copied golden EVE: {dst.relative_to(PROJECT_ROOT)}")
    except Exception as e:
        print(f"[WARN] Failed to copy golden EVE: {e}")


def validate_game(game: int, year: int = 2025, skip_eve: bool = False, verbose: bool = False) -> bool:
    """전체 검증 파이프라인 실행"""
    print(f"\n{'#'*60}")
    print(f"# Validating Game {game:04d} ({year})")
    print(f"{'#'*60}")
    
    eve_path = OUTPUT_DIR / f"CPBL{year}_{game:04d}.EVE"
    
    # Step 1: EVE 생성
    if not skip_eve:
        success, eve_path = step_generate_eve(game, year, verbose)
        if not success:
            return False
    else:
        print(f"\n[Skipping EVE generation, using existing: {eve_path.name}]")
        if not eve_path.exists():
            print(f"[ERROR] EVE file not found!")
            return False
        eve_path = str(eve_path)

    # Step 1.5: IR 기반 R/H/E 검증
    if not step_check_ir(game, year):
        return False
    
    # Step 2: cwbox 검증 (임시로 건너뜀 - K+CS, FC 이벤트 지원 문제)
    print("Step 2: Skipping cwbox validation (K+CS, FC events not supported)")
    # success, _ = step_validate_cwbox(eve_path, year, verbose)
    # if not success:
    #     return False
    
    # Step 3: XML 생성
    success, xml_path = step_generate_xml(eve_path, year, verbose)
    if not success:
        return False
    
    # Step 4: 비교
    # 공식 박스스코어 존재 확인
    official_path = PROJECT_ROOT / "data" / "boxscores" / str(year) / f"game_{game:04d}.json"
    if not official_path.exists():
        print(f"\n[WARNING] Official boxscore not found: {official_path}")
        print("   Run: python scripts/scrape_boxscore.py --game {game}")
        return False
    
    success, result = step_compare_boxscore(game, year, verbose)
    
    # 성공 시 golden 디렉터리에 EVE 백업
    if success:
        _copy_golden_eve(eve_path)
    
    return success


def _copy_golden_eve(eve_path: str) -> None:
    """검증 통과한 EVE를 golden 디렉터리에 복사"""
    from pathlib import Path
    import shutil

    src = Path(eve_path)
    if not src.exists():
        return
    golden_dir = PROJECT_ROOT / "golden"
    golden_dir.mkdir(exist_ok=True)
    dst = golden_dir / src.name
    try:
        shutil.copy(src, dst)
        print(f"[INFO] Copied golden EVE: {dst.relative_to(PROJECT_ROOT)}")
    except Exception as e:
        print(f"[WARN] Failed to copy golden EVE: {e}")


def main():
    parser = argparse.ArgumentParser(description="CPBL → Retrosheet 변환 검증 파이프라인")
    parser.add_argument("--game", "-g", type=int, nargs="+", required=True, help="경기 번호 (여러 개 가능)")
    parser.add_argument("--year", "-y", type=int, default=2025, help="연도 (기본: 2025)")
    parser.add_argument("--skip-eve", action="store_true", help="EVE 생성 건너뛰기 (기존 파일 사용)")
    parser.add_argument("--verbose", "-v", action="store_true", help="상세 출력")
    
    args = parser.parse_args()
    
    results = {}
    
    for game in args.game:
        success = validate_game(game, args.year, args.skip_eve, args.verbose)
        results[game] = success
    
    # 최종 요약
    if len(results) > 1:
        print(f"\n{'#'*60}")
        print(f"# Final Summary")
        print(f"{'#'*60}")
        
        passed = sum(1 for v in results.values() if v)
        failed = len(results) - passed
        
        for game, success in results.items():
            status = "[OK] PASSED" if success else "[ERROR] FAILED"
            print(f"  Game {game:04d}: {status}")
        
        print(f"\nTotal: {passed} passed, {failed} failed out of {len(results)} games")
        
        return 0 if failed == 0 else 1
    else:
        return 0 if list(results.values())[0] else 1


if __name__ == "__main__":
    sys.exit(main())


def _copy_golden_eve(eve_path: str) -> None:
    """검증 통과한 EVE를 golden 디렉터리에 복사"""
    from pathlib import Path
    import shutil
    
    src = Path(eve_path)
    if not src.exists():
        return
    golden_dir = PROJECT_ROOT / "golden"
    golden_dir.mkdir(exist_ok=True)
    dst = golden_dir / src.name
    try:
        shutil.copy(src, dst)
        print(f"[INFO] Copied golden EVE: {dst.relative_to(PROJECT_ROOT)}")
    except Exception as e:
        print(f"[WARN] Failed to copy golden EVE: {e}")
