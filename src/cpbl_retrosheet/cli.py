"""
명령줄 인터페이스
"""

import argparse
import os
from pathlib import Path

from .converter import CPBLConverter


def main():
    """cpbl-eve 명령어 진입점"""
    parser = argparse.ArgumentParser(
        description="Convert CPBL live_log to Retrosheet EVE format"
    )
    parser.add_argument(
        "--year", type=int, default=2025,
        help="Year (default: 2025)"
    )
    parser.add_argument(
        "--game", type=int, default=1,
        help="Game number (default: 1)"
    )
    parser.add_argument(
        "--live-log", type=str,
        help="Direct path to live_log JSON file"
    )
    parser.add_argument(
        "--boxscore", type=str,
        help="Path to boxscore JSON file"
    )
    parser.add_argument(
        "--mapping", type=str, default="data/content_mapping.csv",
        help="Path to content_mapping.csv (default: data/content_mapping.csv)"
    )
    parser.add_argument(
        "--output", "-o", type=str,
        help="Output EVE file path"
    )
    parser.add_argument(
        "--output-dir", type=str, default="output",
        help="Output directory (default: output)"
    )
    parser.add_argument(
        "--no-roster", action="store_true",
        help="Skip roster file generation"
    )
    parser.add_argument(
        "--preview", type=int, default=0,
        help="Print first N lines of output (0 = no preview)"
    )
    
    args = parser.parse_args()
    
    # 경로 결정
    base_dir = Path.cwd()
    
    if args.live_log:
        live_log_path = Path(args.live_log)
    else:
        live_log_path = base_dir / "data" / "live_log" / str(args.year) / f"game_{args.game:04d}.json"
    
    if args.boxscore:
        boxscore_path = Path(args.boxscore)
    else:
        boxscore_path = base_dir / "data" / "boxscores" / str(args.year) / f"game_{args.game:04d}.json"
        if not boxscore_path.exists():
            boxscore_path = None
    
    mapping_path = Path(args.mapping)
    
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = output_dir / f"CPBL{args.year}_{args.game:04d}.EVE"
    
    # 파일 존재 확인
    if not live_log_path.exists():
        print(f"Error: live_log file not found: {live_log_path}")
        return 1
    
    if not mapping_path.exists():
        print(f"Warning: content_mapping.csv not found: {mapping_path}")
        print("Proceeding with fallback text analysis...")
    
    # 변환 실행
    print(f"Converting: {live_log_path}")
    
    converter = CPBLConverter(mapping_path)
    eve_content = converter.convert(
        live_log_path=live_log_path,
        boxscore_path=boxscore_path,
        output_path=output_path,
    )
    
    print(f"Output: {output_path}")
    print(f"Events: {len(converter.events)}")
    print(f"Players: {len(converter.players)}")
    
    # 로스터 생성 (cwbox가 필요로 함)
    if not args.no_roster:
        # 팀 코드는 EVE 파일의 visteam/hometeam에서 가져옴
        away_team = converter.game_info.away_team if converter.game_info else "VIS"
        home_team = converter.game_info.home_team if converter.game_info else "HOM"
        
        # 원정팀 로스터
        roster_content = converter.generate_roster(away_team, args.year)
        roster_path = output_dir / f"{away_team}{args.year}.ROS"
        roster_path.write_text(roster_content, encoding='utf-8')
        print(f"Roster: {roster_path}")
        
        # 홈팀 로스터
        roster_content = converter.generate_roster(home_team, args.year)
        roster_path = output_dir / f"{home_team}{args.year}.ROS"
        roster_path.write_text(roster_content, encoding='utf-8')
        print(f"Roster: {roster_path}")
    
    # 미리보기
    if args.preview > 0:
        print("\n" + "=" * 60)
        lines = eve_content.split("\n")
        for line in lines[:args.preview]:
            print(line)
        if len(lines) > args.preview:
            print(f"... ({len(lines) - args.preview} more lines)")
    
    return 0


if __name__ == "__main__":
    exit(main())

