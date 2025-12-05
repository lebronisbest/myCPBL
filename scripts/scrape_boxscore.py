"""
CPBL 박스스코어 스크래퍼
https://en.cpbl.com.tw/box 페이지에서 박스스코어 데이터를 가져옵니다.
"""

import json
import argparse
import time
import re
from pathlib import Path
from datetime import datetime

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("playwright가 필요합니다: pip install playwright && playwright install chromium")
    exit(1)


def scrape_boxscore(year: int, kind_code: str, game_sno: int) -> dict:
    """
    CPBL 박스스코어 페이지에서 데이터 스크래핑
    
    Args:
        year: 연도 (예: 2025)
        kind_code: 시즌 코드 (A=정규시즌)
        game_sno: 경기 번호
        
    Returns:
        박스스코어 데이터 딕셔너리
    """
    url = f"https://en.cpbl.com.tw/box?year={year}&KindCode={kind_code}&gameSno={game_sno}"
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        
        print(f"Loading: {url}")
        page.goto(url, wait_until="networkidle")
        
        # 페이지 로딩 대기 (JavaScript 렌더링)
        time.sleep(3)
        
        result = {
            "url": url,
            "year": year,
            "kind_code": kind_code,
            "game_sno": game_sno,
            "scraped_at": datetime.now().isoformat(),
        }
        
        # JavaScript로 데이터 추출
        data = page.evaluate("""() => {
            const result = {
                game_info: {},
                scoreboard: { innings: [], away: {}, home: {} },
                batting: { away: [], home: [] },
                pitching: { away: [], home: [] }
            };
            
            // 팀 이름 및 스코어
            const scoreSection = document.querySelector('.score-area, .scoreboard');
            if (scoreSection) {
                const teamLinks = scoreSection.querySelectorAll('a');
                const teams = [];
                teamLinks.forEach(link => {
                    const name = link.textContent.trim();
                    if (name && !teams.includes(name)) teams.push(name);
                });
                if (teams.length >= 2) {
                    result.game_info.away_team = teams[0];
                    result.game_info.home_team = teams[1];
                }
            }
            
            // 이닝별 스코어 테이블
            const scoreTable = document.querySelector('.score-table table, .scoreboard table');
            if (scoreTable) {
                const rows = scoreTable.querySelectorAll('tr');
                rows.forEach((row, idx) => {
                    const cells = row.querySelectorAll('td, th');
                    const rowData = [];
                    cells.forEach(cell => rowData.push(cell.textContent.trim()));
                    if (idx === 0) {
                        // 헤더 (이닝 번호)
                        result.scoreboard.innings = rowData.slice(1);
                    } else if (idx === 1) {
                        // 원정팀
                        result.scoreboard.away.name = rowData[0];
                        result.scoreboard.away.scores = rowData.slice(1);
                    } else if (idx === 2) {
                        // 홈팀
                        result.scoreboard.home.name = rowData[0];
                        result.scoreboard.home.scores = rowData.slice(1);
                    }
                });
            }
            
            // 타격 테이블들 찾기
            const allTables = document.querySelectorAll('table');
            let battingTables = [];
            let pitchingTables = [];
            
            allTables.forEach(table => {
                const headerRow = table.querySelector('tr');
                if (!headerRow) return;
                
                const headerText = headerRow.textContent;
                if (headerText.includes('AB') && headerText.includes('RBI')) {
                    battingTables.push(table);
                } else if (headerText.includes('IP') && headerText.includes('ERA')) {
                    pitchingTables.push(table);
                }
            });
            
            // 타격 데이터 파싱
            const parseBattingTable = (table) => {
                const rows = table.querySelectorAll('tr');
                const players = [];
                const headers = [];
                
                rows.forEach((row, idx) => {
                    const cells = row.querySelectorAll('td, th');
                    const rowData = [];
                    cells.forEach(cell => rowData.push(cell.textContent.trim()));
                    
                    if (idx === 0) {
                        // 헤더
                        rowData.forEach(h => headers.push(h));
                    } else if (rowData.length > 1 && !rowData[0].toLowerCase().includes('total')) {
                        // 선수 데이터
                        const player = {};
                        rowData.forEach((val, i) => {
                            if (i < headers.length) {
                                player[headers[i]] = val;
                            }
                        });
                        players.push(player);
                    } else if (rowData[0].toLowerCase().includes('total')) {
                        // 합계
                        players.push({ _total: true, data: rowData });
                    }
                });
                
                return { headers, players };
            };
            
            // 투수 데이터 파싱
            const parsePitchingTable = (table) => {
                const rows = table.querySelectorAll('tr');
                const pitchers = [];
                const headers = [];
                
                rows.forEach((row, idx) => {
                    const cells = row.querySelectorAll('td, th');
                    const rowData = [];
                    cells.forEach(cell => rowData.push(cell.textContent.trim()));
                    
                    if (idx === 0) {
                        rowData.forEach(h => headers.push(h));
                    } else if (rowData.length > 1 && !rowData[0].toLowerCase().includes('total')) {
                        const pitcher = {};
                        rowData.forEach((val, i) => {
                            if (i < headers.length) {
                                pitcher[headers[i]] = val;
                            }
                        });
                        pitchers.push(pitcher);
                    }
                });
                
                return { headers, pitchers };
            };
            
            if (battingTables.length >= 2) {
                result.batting.away = parseBattingTable(battingTables[0]);
                result.batting.home = parseBattingTable(battingTables[1]);
            } else if (battingTables.length === 1) {
                result.batting.away = parseBattingTable(battingTables[0]);
            }
            
            if (pitchingTables.length >= 2) {
                result.pitching.away = parsePitchingTable(pitchingTables[0]);
                result.pitching.home = parsePitchingTable(pitchingTables[1]);
            } else if (pitchingTables.length === 1) {
                result.pitching.away = parsePitchingTable(pitchingTables[0]);
            }
            
            // 심판, 시간, 관중 정보
            const umpireSection = document.querySelector('.umpire-area, .umpires');
            if (umpireSection) {
                result.game_info.umpires = umpireSection.textContent.trim();
            }
            
            const timeSection = document.querySelector('.time-area, .time-audience');
            if (timeSection) {
                result.game_info.time_audience = timeSection.textContent.trim();
            }
            
            return result;
        }""")
        
        result.update(data)
        
        browser.close()
        
    return result


def format_summary(data: dict) -> str:
    """박스스코어 요약 출력"""
    lines = []
    
    game_info = data.get("game_info", {})
    away_team = game_info.get("away_team", "Away")
    home_team = game_info.get("home_team", "Home")
    
    lines.append(f"=== {away_team} vs {home_team} ===")
    
    scoreboard = data.get("scoreboard", {})
    if scoreboard.get("away", {}).get("scores"):
        away_scores = scoreboard["away"]["scores"]
        home_scores = scoreboard["home"]["scores"]
        lines.append(f"Score: {away_team} {away_scores[-3] if len(away_scores) >= 3 else '?'} - {home_scores[-3] if len(home_scores) >= 3 else '?'} {home_team}")
    
    batting = data.get("batting", {})
    if batting.get("away", {}).get("players"):
        lines.append(f"\n--- {away_team} Batting ({len(batting['away']['players'])} players) ---")
        for p in batting["away"]["players"][:5]:
            if not p.get("_total"):
                name = list(p.values())[0] if p else "?"
                ab = p.get("AB", "?")
                r = p.get("R", "?")
                h = p.get("H", "?")
                rbi = p.get("RBI", "?")
                lines.append(f"  {name}: {ab}AB {r}R {h}H {rbi}RBI")
        if len(batting["away"]["players"]) > 5:
            lines.append(f"  ... and {len(batting['away']['players']) - 5} more")
    
    if batting.get("home", {}).get("players"):
        lines.append(f"\n--- {home_team} Batting ({len(batting['home']['players'])} players) ---")
        for p in batting["home"]["players"][:5]:
            if not p.get("_total"):
                name = list(p.values())[0] if p else "?"
                ab = p.get("AB", "?")
                r = p.get("R", "?")
                h = p.get("H", "?")
                rbi = p.get("RBI", "?")
                lines.append(f"  {name}: {ab}AB {r}R {h}H {rbi}RBI")
        if len(batting["home"]["players"]) > 5:
            lines.append(f"  ... and {len(batting['home']['players']) - 5} more")
    
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="CPBL 박스스코어 스크래퍼")
    parser.add_argument("--year", type=int, default=2025, help="연도")
    parser.add_argument("--kind", type=str, default="A", help="시즌 코드 (A=정규)")
    parser.add_argument("--game", type=int, required=True, help="경기 번호")
    parser.add_argument("--output", type=str, default="data/boxscores", help="출력 디렉토리")
    
    args = parser.parse_args()
    
    # 출력 디렉토리 생성
    output_dir = Path(args.output) / str(args.year)
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # 스크래핑
    data = scrape_boxscore(args.year, args.kind, args.game)
    
    # 저장
    output_file = output_dir / f"game_{args.game:04d}.json"
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    
    print(f"Saved: {output_file}")
    
    # 요약 출력
    print("\n" + format_summary(data))


if __name__ == "__main__":
    main()
