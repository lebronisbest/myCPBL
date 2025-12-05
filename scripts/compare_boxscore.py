"""
cwbox XML 출력과 공식 박스스코어 비교 도구

Usage:
    python scripts/compare_boxscore.py --game 1
    python scripts/compare_boxscore.py --game 1 --eve output/CPBL2025_0001.EVE
"""

import argparse
import json
import subprocess
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass
class PlayerStats:
    name: str
    ab: int = 0
    r: int = 0
    h: int = 0
    rbi: int = 0
    bb: int = 0
    so: int = 0
    hr: int = 0
    doubles: int = 0  # 2B
    triples: int = 0  # 3B
    sb: int = 0
    cs: int = 0
    hbp: int = 0
    sf: int = 0
    sac: int = 0
    gidp: int = 0
    e: int = 0


@dataclass 
class PitcherStats:
    name: str
    ip: str = "0"
    h: int = 0
    r: int = 0
    er: int = 0
    bb: int = 0
    so: int = 0
    hr: int = 0
    bf: int = 0
    np: int = 0


@dataclass
class TeamStats:
    name: str
    runs: int = 0
    hits: int = 0
    errors: int = 0
    batters: List[PlayerStats] = None
    pitchers: List[PitcherStats] = None
    
    def __post_init__(self):
        if self.batters is None:
            self.batters = []
        if self.pitchers is None:
            self.pitchers = []


def run_cwbox_xml(eve_path: str, cwbox_path: str = "chadwick/cwbox.exe") -> str:
    """cwbox를 실행하여 XML 출력을 얻음"""
    eve_path = Path(eve_path)
    
    # 연도 추출 (CPBL2025_0001.EVE -> 2025)
    stem = eve_path.stem
    year_match = re.search(r"(\d{4})", stem)
    year = year_match.group(1) if year_match else "2025"
    
    cmd = [
        cwbox_path,
        "-X",  # XML output
        "-y", year,
        str(eve_path.name)  # 파일명만
    ]
    
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=eve_path.parent,
        encoding="utf-8"
    )
    
    # stderr에 경고/정보가 출력되므로 무시
    if result.stderr:
        # 실제 오류만 출력 (Processing 메시지 제외)
        for line in result.stderr.split("\n"):
            if line and not line.startswith("[Processing") and "Chadwick" not in line and "Copyright" not in line and "free software" not in line and "Type" not in line:
                print(f"cwbox: {line}")
    
    return result.stdout


def parse_cwbox_xml(xml_str: str) -> Tuple[TeamStats, TeamStats]:
    """cwbox XML 출력을 파싱"""
    # XML 파싱
    root = ET.fromstring(xml_str)
    
    # boxscore 속성에서 팀 정보 추출
    visitor = root.get("visitor", "Away")
    visitor_name = root.get("visitor_name", visitor)
    home = root.get("home", "Home")
    home_name = root.get("home_name", home)
    
    away_stats = TeamStats(name=visitor_name)
    home_stats = TeamStats(name=home_name)
    
    # linescore에서 R/H/E
    linescore = root.find("linescore")
    if linescore is not None:
        away_stats.runs = int(linescore.get("away_runs", 0))
        away_stats.hits = int(linescore.get("away_hits", 0))
        away_stats.errors = int(linescore.get("away_errors", 0))
        home_stats.runs = int(linescore.get("home_runs", 0))
        home_stats.hits = int(linescore.get("home_hits", 0))
        home_stats.errors = int(linescore.get("home_errors", 0))
    
    # players 섹션에서 타자 통계
    for players_elem in root.findall("players"):
        team_id = players_elem.get("team", "")
        is_away = team_id == visitor
        stats = away_stats if is_away else home_stats
        
        for player in players_elem.findall("player"):
            # batting 요소가 있는 선수만 타자
            batting = player.find("batting")
            if batting is not None:
                fname = player.get("fname", "")
                lname = player.get("lname", "")
                name = f"{fname} {lname}".strip()
                
                batter = PlayerStats(
                    name=name,
                    ab=int(batting.get("ab", 0)),
                    r=int(batting.get("r", 0)),
                    h=int(batting.get("h", 0)),
                    rbi=int(batting.get("bi", 0)),  # bi = RBI
                    bb=int(batting.get("bb", 0)),
                    so=int(batting.get("so", 0)),
                    hr=int(batting.get("hr", 0)),
                    doubles=int(batting.get("d", 0)),
                    triples=int(batting.get("t", 0)),
                    sb=int(batting.get("sb", 0)),
                    cs=int(batting.get("cs", 0)),
                    hbp=int(batting.get("hp", 0)),  # hp = HBP
                    sf=int(batting.get("sf", 0)),
                    sac=int(batting.get("sh", 0)),  # sh = SAC
                    gidp=int(batting.get("gdp", 0)),
                )
                stats.batters.append(batter)
    
    # pitching 섹션에서 투수 통계
    for pitching_elem in root.findall("pitching"):
        team_id = pitching_elem.get("team", "")
        is_away = team_id == visitor
        stats = away_stats if is_away else home_stats
        
        for pitcher_elem in pitching_elem.findall("pitcher"):
            fname = pitcher_elem.get("fname", "")
            lname = pitcher_elem.get("lname", "")
            name = f"{fname} {lname}".strip()
            
            # outs를 IP로 변환 (outs / 3)
            outs = int(pitcher_elem.get("outs", 0))
            ip_full = outs // 3
            ip_frac = outs % 3
            ip = f"{ip_full}" if ip_frac == 0 else f"{ip_full}{ip_frac}/3"
            
            p = PitcherStats(
                name=name,
                ip=ip,
                h=int(pitcher_elem.get("h", 0)),
                r=int(pitcher_elem.get("r", 0)),
                er=int(pitcher_elem.get("er", 0)),
                bb=int(pitcher_elem.get("bb", 0)),
                so=int(pitcher_elem.get("so", 0)),
                hr=int(pitcher_elem.get("hr", 0)),
                bf=int(pitcher_elem.get("bf", 0)),
                np=int(pitcher_elem.get("pitch", 0)),
            )
            stats.pitchers.append(p)
    
    return away_stats, home_stats


def _normalize_name(name: str) -> str:
    return " ".join(name.lower().split())


def load_er_overrides(eve_path: str | Path) -> Dict[str, int]:
    """EVE data,er 레코드 파싱"""
    id_to_name: Dict[str, str] = {}
    overrides: Dict[str, int] = {}

    try:
        with open(eve_path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                parts = line.split(",")
                tag = parts[0]
                if tag in ("start", "sub") and len(parts) >= 3:
                    pid = parts[1]
                    name = parts[2].strip('"')
                    id_to_name[pid] = name
                if tag == "data" and len(parts) >= 4 and parts[1] == "er":
                    pid = parts[2]
                    try:
                        overrides[pid] = int(parts[3])
                    except ValueError:
                        continue
    except FileNotFoundError:
        return {}

    name_overrides: Dict[str, int] = {}
    for pid, er in overrides.items():
        name = id_to_name.get(pid)
        if name:
            name_overrides[_normalize_name(name)] = er
    return name_overrides


def apply_er_overrides(team: TeamStats, er_map: Dict[str, int]) -> None:
    """cwbox 파싱 결과에 data,er 값 적용"""
    if not er_map:
        return
    override_parts = []
    for name, er in er_map.items():
        parts = extract_name_parts(name)
        if parts:
            override_parts.append((parts, er))
    for p in team.pitchers:
        p_parts = extract_name_parts(p.name)
        if not p_parts:
            continue
        for o_parts, er_val in override_parts:
            if p_parts == o_parts or p_parts <= o_parts or o_parts <= p_parts:
                p.er = er_val
                break


def parse_official_boxscore(json_path: str) -> Tuple[TeamStats, TeamStats]:
    """공식 박스스코어 JSON 파싱"""
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    batting = data.get("batting", {})
    pitching = data.get("pitching", {})
    
    def parse_batting(team_data: dict, team_key: str) -> TeamStats:
        headers = team_data.get("headers", [])
        players_data = team_data.get("players", [])
        
        # 팀 이름은 첫 번째 헤더
        team_name = headers[0] if headers else team_key
        stats = TeamStats(name=team_name)
        
        for p in players_data:
            if p.get("_total"):
                # 합계 행에서 R/H/E 추출
                total_data = p.get("data", [])
                if len(total_data) > 2:
                    stats.runs = int(total_data[2]) if total_data[2].isdigit() else 0
                    stats.hits = int(total_data[3]) if len(total_data) > 3 and total_data[3].isdigit() else 0
                # errors는 마지막에서 2번째
                if len(total_data) > 16:
                    stats.errors = int(total_data[17]) if total_data[17].isdigit() else 0
                continue
            
            # 선수 이름 추출 (첫 번째 컬럼)
            name_key = headers[0] if headers else list(p.keys())[0]
            raw_name = p.get(name_key, "")
            # "1 CHIU Chih Cheng RF(LF)" -> "CHIU Chih Cheng"
            name_match = re.match(r"(?:\d+\s+)?([A-Za-z\s]+?)(?:\s+[A-Z]{1,2}(?:\([A-Z]+\))?)?$", raw_name.strip())
            name = name_match.group(1).strip() if name_match else raw_name
            
            def safe_int(val):
                if isinstance(val, int):
                    return val
                if isinstance(val, str):
                    # "（0）" 같은 형식 처리
                    clean = re.sub(r"[（）()]", "", val)
                    return int(clean) if clean.isdigit() else 0
                return 0
            
            player = PlayerStats(
                name=name,
                ab=safe_int(p.get("AB", 0)),
                r=safe_int(p.get("R", 0)),
                h=safe_int(p.get("H", 0)),
                rbi=safe_int(p.get("RBI", 0)),
                bb=safe_int(p.get("BB", 0)),
                so=safe_int(p.get("SO", 0)),
                hr=safe_int(p.get("HR", 0)),
                doubles=safe_int(p.get("2B", 0)),
                triples=safe_int(p.get("3B", 0)),
                sb=safe_int(p.get("SB", 0)),
                cs=safe_int(p.get("CS", 0)),
                hbp=safe_int(p.get("HBP", 0)),
                sf=safe_int(p.get("SF", 0)),
                sac=safe_int(p.get("SAC", 0)),
                gidp=safe_int(p.get("GIDP", 0)),
                e=safe_int(p.get("E", 0)),
            )
            stats.batters.append(player)
        
        return stats
    
    away_stats = parse_batting(batting.get("away", {}), "Away")
    home_stats = parse_batting(batting.get("home", {}), "Home")
    
    # 투수 통계 파싱
    def parse_pitching(team_data: dict, stats: TeamStats):
        headers = team_data.get("headers", [])
        pitchers_data = team_data.get("pitchers", [])
        
        for p in pitchers_data:
            name_key = headers[0] if headers else list(p.keys())[0]
            raw_name = p.get(name_key, "")
            # 투수 이름 정리
            name = re.sub(r"\s+", " ", raw_name).strip()
            name = re.sub(r"\d+\s+", "", name)
            name = re.sub(r"\([WLS],.*?\)", "", name).strip()
            
            def safe_int(val):
                if isinstance(val, int):
                    return val
                if isinstance(val, str):
                    clean = re.sub(r"[（）()]", "", val)
                    return int(clean) if clean.isdigit() else 0
                return 0
            
            pitcher = PitcherStats(
                name=name,
                ip=str(p.get("IP", "0")),
                h=safe_int(p.get("H", 0)),
                r=safe_int(p.get("R", 0)),
                er=safe_int(p.get("ER", 0)),
                bb=safe_int(p.get("BB", 0)),
                so=safe_int(p.get("SO", 0)),
                hr=safe_int(p.get("HR", 0)),
                bf=safe_int(p.get("BF", 0)),
                np=safe_int(p.get("NP", 0)),
            )
            stats.pitchers.append(pitcher)
    
    parse_pitching(pitching.get("away", {}), away_stats)
    parse_pitching(pitching.get("home", {}), home_stats)
    
    return away_stats, home_stats


def normalize_name(name: str) -> str:
    """이름 정규화 (비교용)"""
    # 소문자로, 공백 정리
    name = name.lower().strip()
    name = re.sub(r"\s+", " ", name)
    # 번호, 포지션 제거 (예: "1 CHIU Chih Cheng RF(LF)" -> "chiu chih cheng")
    name = re.sub(r"^\d+\s+", "", name)  # 앞의 번호
    name = re.sub(r"\s+[a-z]{1,2}(\([a-z]+\))?$", "", name)  # 뒤의 포지션
    name = re.sub(r"\s*\([^)]*\)\s*", " ", name)  # 괄호 내용
    name = re.sub(r"\s+", " ", name).strip()
    return name


def extract_name_parts(name: str) -> set:
    """이름에서 단어 추출"""
    norm = normalize_name(name)
    # 2글자 이상인 단어만
    return {p for p in norm.split() if len(p) >= 2}


def find_matching_player(player: PlayerStats, candidates: List[PlayerStats], used: set) -> Optional[PlayerStats]:
    """이름이 비슷한 선수 찾기"""
    player_parts = extract_name_parts(player.name)
    
    if not player_parts:
        return None
    
    best_match = None
    best_score = 0
    
    for c in candidates:
        if id(c) in used:
            continue
            
        c_parts = extract_name_parts(c.name)
        if not c_parts:
            continue
        
        # 공통 단어 수
        common = player_parts & c_parts
        score = len(common)
        
        # 최소 2개 이상 공통 또는 한쪽이 완전 포함
        if score >= 2 or player_parts <= c_parts or c_parts <= player_parts:
            if score > best_score:
                best_score = score
                best_match = c
    
    return best_match


def compare_stats(cwbox: TeamStats, official: TeamStats, team_label: str) -> List[str]:
    """두 팀 통계 비교 (선수별)"""
    diffs = []
    
    # 팀 합계 비교
    if cwbox.runs != official.runs:
        diffs.append(f"❌ {team_label} RUNS: cwbox={cwbox.runs}, official={official.runs}")
    else:
        diffs.append(f"✅ {team_label} RUNS: {cwbox.runs}")
    
    if cwbox.hits != official.hits:
        diffs.append(f"❌ {team_label} HITS: cwbox={cwbox.hits}, official={official.hits}")
    else:
        diffs.append(f"✅ {team_label} HITS: {cwbox.hits}")
    
    if cwbox.errors != official.errors:
        diffs.append(f"❌ {team_label} ERRORS: cwbox={cwbox.errors}, official={official.errors}")
    else:
        diffs.append(f"✅ {team_label} ERRORS: {cwbox.errors}")
    
    # 선수별 비교
    diffs.append("")
    diffs.append(f"  {'Player':<25} {'AB':>3} {'R':>2} {'H':>2} {'RBI':>3} {'BB':>2} {'SO':>2} {'HR':>2} {'2B':>2} {'Status'}")
    diffs.append(f"  {'-'*25} {'-'*3} {'-'*2} {'-'*2} {'-'*3} {'-'*2} {'-'*2} {'-'*2} {'-'*2} {'-'*10}")
    
    matched_official = set()
    player_diffs = []
    
    for cw_player in cwbox.batters:
        off_player = find_matching_player(cw_player, official.batters, matched_official)
        
        if off_player:
            matched_official.add(id(off_player))
            
            # 개별 스탯 비교
            mismatches = []
            if cw_player.ab != off_player.ab:
                mismatches.append(f"AB:{cw_player.ab}→{off_player.ab}")
            if cw_player.r != off_player.r:
                mismatches.append(f"R:{cw_player.r}→{off_player.r}")
            if cw_player.h != off_player.h:
                mismatches.append(f"H:{cw_player.h}→{off_player.h}")
            if cw_player.rbi != off_player.rbi:
                mismatches.append(f"RBI:{cw_player.rbi}→{off_player.rbi}")
            if cw_player.bb != off_player.bb:
                mismatches.append(f"BB:{cw_player.bb}→{off_player.bb}")
            if cw_player.so != off_player.so:
                mismatches.append(f"SO:{cw_player.so}→{off_player.so}")
            if cw_player.hr != off_player.hr:
                mismatches.append(f"HR:{cw_player.hr}→{off_player.hr}")
            if cw_player.doubles != off_player.doubles:
                mismatches.append(f"2B:{cw_player.doubles}→{off_player.doubles}")
            
            if mismatches:
                status = "❌ " + ", ".join(mismatches)
                player_diffs.append((cw_player.name, cw_player, status))
            else:
                player_diffs.append((cw_player.name, cw_player, "✅"))
        else:
            player_diffs.append((cw_player.name, cw_player, "⚠️ Not in official"))
    
    # cwbox에 없는 공식 기록 선수
    for off_player in official.batters:
        if id(off_player) not in matched_official:
            player_diffs.append((off_player.name, off_player, "⚠️ Not in cwbox"))
    
    for name, player, status in player_diffs:
        short_name = name[:25] if len(name) <= 25 else name[:22] + "..."
        diffs.append(f"  {short_name:<25} {player.ab:>3} {player.r:>2} {player.h:>2} {player.rbi:>3} {player.bb:>2} {player.so:>2} {player.hr:>2} {player.doubles:>2} {status}")
    
    return diffs


def parse_ip(ip_str: str) -> float:
    """IP 문자열을 숫자로 변환 (예: "52/3" -> 5.67, "1" -> 1.0)"""
    ip_str = str(ip_str).strip()
    if not ip_str:
        return 0.0
    # "52/3" 형식
    match = re.match(r"(\d+)(\d)/3", ip_str)
    if match:
        return int(match.group(1)) + int(match.group(2)) / 3
    # "5 2/3" 형식
    match = re.match(r"(\d+)\s+(\d)/3", ip_str)
    if match:
        return int(match.group(1)) + int(match.group(2)) / 3
    # 정수
    try:
        return float(ip_str)
    except:
        return 0.0


def find_matching_pitcher(pitcher: PitcherStats, candidates: List[PitcherStats], used: set) -> Optional[PitcherStats]:
    """이름이 비슷한 투수 찾기"""
    pitcher_parts = extract_name_parts(pitcher.name)
    
    if not pitcher_parts:
        return None
    
    best_match = None
    best_score = 0
    
    for c in candidates:
        if id(c) in used:
            continue
            
        c_parts = extract_name_parts(c.name)
        if not c_parts:
            continue
        
        common = pitcher_parts & c_parts
        score = len(common)
        
        if score >= 1 or pitcher_parts <= c_parts or c_parts <= pitcher_parts:
            if score > best_score:
                best_score = score
                best_match = c
    
    return best_match


def compare_pitching(cwbox: TeamStats, official: TeamStats, team_label: str) -> List[str]:
    """투수 통계 비교 (선수별)"""
    diffs = []
    
    # 투수 수
    if len(cwbox.pitchers) != len(official.pitchers):
        diffs.append(f"⚠️  Pitcher count: cwbox={len(cwbox.pitchers)}, official={len(official.pitchers)}")
    else:
        diffs.append(f"✅ Pitcher count: {len(cwbox.pitchers)}")
    
    # 팀 합계
    cwbox_ip = sum(parse_ip(p.ip) for p in cwbox.pitchers)
    official_ip = sum(parse_ip(p.ip) for p in official.pitchers)
    cwbox_r = sum(p.r for p in cwbox.pitchers)
    official_r = sum(p.r for p in official.pitchers)
    cwbox_er = sum(p.er for p in cwbox.pitchers)
    official_er = sum(p.er for p in official.pitchers)
    cwbox_bb = sum(p.bb for p in cwbox.pitchers)
    official_bb = sum(p.bb for p in official.pitchers)
    bb_strict = cwbox_bb != official_bb  # 팀 합계가 다를 때만 BB 분포까지 체크
    
    if abs(cwbox_ip - official_ip) > 0.1:
        diffs.append(f"⚠️  Total IP: cwbox={cwbox_ip:.1f}, official={official_ip:.1f}")
    if cwbox_r != official_r:
        diffs.append(f"❌ Total R: cwbox={cwbox_r}, official={official_r}")
    if cwbox_er != official_er:
        diffs.append(f"⚠️  Total ER: cwbox={cwbox_er}, official={official_er}")
    
    # 선수별 비교
    diffs.append("")
    diffs.append(f"  {'Pitcher':<25} {'IP':>5} {'H':>2} {'R':>2} {'ER':>2} {'BB':>2} {'SO':>2} {'HR':>2} {'Status'}")
    diffs.append(f"  {'-'*25} {'-'*5} {'-'*2} {'-'*2} {'-'*2} {'-'*2} {'-'*2} {'-'*2} {'-'*10}")
    
    matched_official = set()
    pitcher_diffs = []
    
    for cw_pitcher in cwbox.pitchers:
        off_pitcher = find_matching_pitcher(cw_pitcher, official.pitchers, matched_official)
        
        if off_pitcher:
            matched_official.add(id(off_pitcher))
            
            # 개별 스탯 비교
            mismatches = []
            cw_ip = parse_ip(cw_pitcher.ip)
            off_ip = parse_ip(off_pitcher.ip)
            if abs(cw_ip - off_ip) > 0.1:
                mismatches.append(f"IP:{cw_pitcher.ip}→{off_pitcher.ip}")
            if cw_pitcher.h != off_pitcher.h:
                mismatches.append(f"H:{cw_pitcher.h}→{off_pitcher.h}")
            if cw_pitcher.r != off_pitcher.r:
                mismatches.append(f"R:{cw_pitcher.r}→{off_pitcher.r}")
            if cw_pitcher.er != off_pitcher.er:
                mismatches.append(f"ER:{cw_pitcher.er}→{off_pitcher.er}")
            if bb_strict and cw_pitcher.bb != off_pitcher.bb:
                mismatches.append(f"BB:{cw_pitcher.bb}→{off_pitcher.bb}")
            if cw_pitcher.so != off_pitcher.so:
                mismatches.append(f"SO:{cw_pitcher.so}→{off_pitcher.so}")
            if cw_pitcher.hr != off_pitcher.hr:
                mismatches.append(f"HR:{cw_pitcher.hr}→{off_pitcher.hr}")
            
            if mismatches:
                status = "❌ " + ", ".join(mismatches)
                pitcher_diffs.append((cw_pitcher.name, cw_pitcher, status))
            else:
                pitcher_diffs.append((cw_pitcher.name, cw_pitcher, "✅"))
        else:
            pitcher_diffs.append((cw_pitcher.name, cw_pitcher, "⚠️ Not in official"))
    
    # cwbox에 없는 공식 기록 투수
    for off_pitcher in official.pitchers:
        if id(off_pitcher) not in matched_official:
            pitcher_diffs.append((off_pitcher.name, off_pitcher, "⚠️ Not in cwbox"))
    
    for name, pitcher, status in pitcher_diffs:
        short_name = name[:25] if len(name) <= 25 else name[:22] + "..."
        diffs.append(f"  {short_name:<25} {pitcher.ip:>5} {pitcher.h:>2} {pitcher.r:>2} {pitcher.er:>2} {pitcher.bb:>2} {pitcher.so:>2} {pitcher.hr:>2} {status}")
    
    return diffs


def main():
    parser = argparse.ArgumentParser(description="cwbox XML과 공식 박스스코어 비교")
    parser.add_argument("--game", type=int, required=True, help="경기 번호")
    parser.add_argument("--year", type=int, default=2025, help="연도")
    parser.add_argument("--eve", type=str, help="EVE 파일 경로 (기본: output/CPBL{year}_{game:04d}.EVE)")
    parser.add_argument("--official", type=str, help="공식 박스스코어 JSON 경로")
    parser.add_argument("--cwbox", type=str, default="chadwick/cwbox.exe", help="cwbox 경로")
    parser.add_argument("--save-xml", action="store_true", help="XML 출력 저장")
    
    args = parser.parse_args()
    
    # 파일 경로 설정
    eve_path = args.eve or f"output/CPBL{args.year}_{args.game:04d}.EVE"
    official_path = args.official or f"data/boxscores/{args.year}/game_{args.game:04d}.json"
    
    print(f"=== Game {args.game:04d} Box Score Comparison ===\n")
    print(f"EVE file: {eve_path}")
    print(f"Official: {official_path}")
    print()
    
    # EVE 파일 존재 확인
    if not Path(eve_path).exists():
        print(f"❌ EVE file not found: {eve_path}")
        return 1
    
    # 공식 박스스코어 존재 확인
    if not Path(official_path).exists():
        print(f"❌ Official boxscore not found: {official_path}")
        return 1
    
    # cwbox XML 출력
    print("Running cwbox -X ...")
    xml_output = run_cwbox_xml(eve_path, args.cwbox)
    
    if not xml_output.strip():
        print("❌ cwbox produced no output")
        return 1
    
    if args.save_xml:
        xml_path = Path(eve_path).with_suffix(".xml")
        with open(xml_path, "w", encoding="utf-8") as f:
            f.write(xml_output)
        print(f"Saved XML to: {xml_path}")
    
    # XML 파싱
    try:
        cwbox_away, cwbox_home = parse_cwbox_xml(xml_output)
    except ET.ParseError as e:
        print(f"❌ Failed to parse cwbox XML: {e}")
        print("XML output preview:")
        print(xml_output[:500])
        return 1
    
    # converter가 계산한 data,er 반영 (cwbox 계산 보정)
    er_overrides = load_er_overrides(eve_path)
    apply_er_overrides(cwbox_away, er_overrides)
    apply_er_overrides(cwbox_home, er_overrides)
    
    # 공식 박스스코어 파싱
    official_away, official_home = parse_official_boxscore(official_path)
    
    print(f"\n--- Team Info ---")
    print(f"Away: cwbox={cwbox_away.name}, official={official_away.name}")
    print(f"Home: cwbox={cwbox_home.name}, official={official_home.name}")
    
    # 타격 비교
    print(f"\n--- Away Team Batting ({official_away.name}) ---")
    away_diffs = compare_stats(cwbox_away, official_away, "Away")
    for d in away_diffs:
        print(f"  {d}")
    
    print(f"\n--- Home Team Batting ({official_home.name}) ---")
    home_diffs = compare_stats(cwbox_home, official_home, "Home")
    for d in home_diffs:
        print(f"  {d}")
    
    # 투수 비교
    print(f"\n--- Away Team Pitching ({official_away.name}) ---")
    away_pitch_diffs = compare_pitching(cwbox_away, official_away, "Away")
    for d in away_pitch_diffs:
        print(f"  {d}")
    
    print(f"\n--- Home Team Pitching ({official_home.name}) ---")
    home_pitch_diffs = compare_pitching(cwbox_home, official_home, "Home")
    for d in home_pitch_diffs:
        print(f"  {d}")
    
    # 최종 스코어
    print(f"\n--- Final Score ---")
    cwbox_score = f"{cwbox_away.runs} - {cwbox_home.runs}"
    official_score = f"{official_away.runs} - {official_home.runs}"
    
    if cwbox_score == official_score:
        print(f"✅ Score matches: {cwbox_score}")
    else:
        print(f"❌ Score mismatch: cwbox={cwbox_score}, official={official_score}")
    
    # 요약
    print(f"\n--- Summary ---")
    all_diffs = [d for d in away_diffs + home_diffs + away_pitch_diffs + home_pitch_diffs if "❌" in d or "⚠️" in d]
    errors = [d for d in all_diffs if "❌" in d]
    warnings = [d for d in all_diffs if "⚠️" in d]
    
    if not errors and not warnings:
        print("🎉 All stats match!")
        return 0
    else:
        print(f"Errors: {len(errors)}, Warnings: {len(warnings)}")
        return 1


if __name__ == "__main__":
    exit(main())

