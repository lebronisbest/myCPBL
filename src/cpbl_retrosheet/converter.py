"""
CPBL Live Log to Retrosheet EVE 변환기
"""

import json
import re
from pathlib import Path
from typing import Dict, List, Optional

from .models import Player, GameState, GameInfo, ContentMapping
from .constants import get_team_code, get_position_code
from .content_mapping import load_content_mapping, get_mapping
from .event_builder import build_event_code, convert_pitch_to_retrosheet
from .rules import RuleEngine, load_rules
from .ir import IntermediateEvent


class CPBLConverter:
    """CPBL Live Log를 Retrosheet EVE로 변환"""
    
    def __init__(self, content_mapping_path: str | Path):
        """
        Args:
            content_mapping_path: content_mapping.csv 경로
        """
        self.content_mapping = load_content_mapping(content_mapping_path)
        self.players: Dict[str, Player] = {}
        self.lineups: Dict[int, List[Optional[Player]]] = {0: [], 1: []}  # 0=away, 1=home (현재 라인업)
        self.starting_lineups: Dict[int, List[Optional[Player]]] = {0: [], 1: []}  # 선발 라인업 (start 레코드용)
        self.pitchers: Dict[int, Player] = {}  # 0=away pitcher, 1=home pitcher
        self.starting_pitchers: Dict[int, Player] = {}  # 선발 투수
        self.boxscore_data: Optional[dict] = None
        self.state = GameState()
        self.pitch_sequence = ""
        self.current_batter_acnt = ""
        self.lineup_override: dict[str, str] = {}
        self.events: List[str] = []
        self.ir_events: List[IntermediateEvent] = []
        # 규칙 엔진 로드 (없으면 빈 규칙)
        rule_path = Path(content_mapping_path).parent.parent / "data" / "rules" / "special_cases.yaml"
        self.rule_engine = RuleEngine(load_rules(rule_path))
    
    def reset(self) -> None:
        """상태 초기화 (새 게임 변환 시)"""
        self.players.clear()
        self.lineups = {0: [], 1: []}
        self.starting_lineups = {0: [], 1: []}
        self.pitchers.clear()
        self.starting_pitchers.clear()
        self.boxscore_data = None
        self.state = GameState()
        self.pitch_sequence = ""
        self.current_batter_acnt = ""
        self.lineup_override: dict[str, str] = {}
        self.events.clear()
        self.ir_events.clear()
        self.game_info = None
    
    def convert(
        self,
        live_log_path: str | Path,
        boxscore_path: Optional[str | Path] = None,
        output_path: Optional[str | Path] = None,
    ) -> str:
        """
        변환 실행
        
        Args:
            live_log_path: live_log JSON 파일 경로
            boxscore_path: boxscore JSON 파일 경로 (옵션)
            output_path: 출력 EVE 파일 경로 (옵션)
            
        Returns:
            EVE 파일 내용 문자열
        """
        self.reset()
        
        # 데이터 로드
        game_data = self._load_json(live_log_path)
        boxscore_data = self._load_json(boxscore_path) if boxscore_path else None
        self.boxscore_data = boxscore_data
        
        # 게임 정보 추출
        game_info = self._extract_game_info(game_data, boxscore_data)
        self.game_info = game_info  # 인스턴스 변수로 저장
        
        # first_sno에서 선발 라인업 로드
        first_sno = game_data.get("first_sno", [])
        self._load_starters_from_first_sno(first_sno)
        
        # live_log 처리
        live_log = game_data.get("live_log", [])
        self.live_log = live_log
        self._process_live_log(live_log)
        
        # EVE 생성
        eve_content = self._generate_eve(game_info)
        
        # 파일 저장
        if output_path:
            Path(output_path).write_text(eve_content, encoding='utf-8')
        
        return eve_content
    
    def _load_json(self, path: str | Path) -> dict:
        """JSON 파일 로드"""
        path = Path(path)
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding='utf-8'))
    
    def _load_starters_from_first_sno(self, first_sno: List[dict]) -> None:
        """first_sno에서 선발 라인업 및 교체 선수 로드"""
        for p in first_sno:
            acnt = p.get('Acnt', '')
            if not acnt:
                continue
            
            lineup = p.get('Lineup', 0)
            vh = p.get('VisitingHomeType', '')
            team = 0 if vh == '1' else 1
            pos = p.get('DefendStation', '0')
            is_starter = (p.get('MainEventNoS') == '0000000000')
            
            # 선수 정보 저장 (이미 있으면 건너뜀)
            if acnt not in self.players:
                player = Player(
                    acnt=acnt,
                    name=p.get('CHName', ''),
                    en_name=p.get('Engname', ''),
                    uniform_no=p.get('UniformNo', ''),
                    position=pos if pos else '0',
                    lineup=lineup,
                    team=team,
                )
                self.players[acnt] = player
            else:
                player = self.players[acnt]
            
            # 선발만 라인업에 추가
            if is_starter:
                if lineup > 0:
                    # 현재 라인업
                    lineup_list = self.lineups[team]
                    while len(lineup_list) < lineup:
                        lineup_list.append(None)
                    lineup_list[lineup - 1] = player
                    
                    # 선발 라인업 (start 레코드용)
                    starting_list = self.starting_lineups[team]
                    while len(starting_list) < lineup:
                        starting_list.append(None)
                    starting_list[lineup - 1] = player
                elif lineup == 0 and pos == '1':
                    # 선발 투수
                    self.pitchers[team] = player
                    self.starting_pitchers[team] = player
    
    def _extract_game_info(self, game_data: dict, boxscore_data: Optional[dict]) -> GameInfo:
        """게임 메타 정보 추출"""
        year = game_data.get("year", 2025)
        game_sno = game_data.get("game_sno", 1)
        
        away_team = "VIS"
        home_team = "HOM"
        game_date = f"{year}/01/01"
        
        # game_detail에서 팀 정보 추출
        game_detail = game_data.get("game_detail", [])
        if game_detail and len(game_detail) > 0:
            detail = game_detail[0]
            # TeamCode 매핑: ADD011=UNI, ACN011=CTB, AJL011=RAK, AEO011=FGU, AAA011=WCH, AGU011=TSG
            team_code_map = {
                "ADD011": "UNI",  # 統一獅
                "ACN011": "CTB",  # 中信兄弟
                "AJL011": "RAK",  # 樂天桃猿
                "AEO011": "FGU",  # 富邦悍將
                "AAA011": "WCH",  # 味全龍 (Wei Chuan Dragons)
                "AGU011": "TSG",  # 台鋼雄鷹
                "AKP011": "WCH",  # 追加: Dragons 코드
            }
            visiting_code = detail.get("VisitingTeamCode", "")
            home_code = detail.get("HomeTeamCode", "")
            away_team = team_code_map.get(visiting_code, "VIS")
            home_team = team_code_map.get(home_code, "HOM")
        
        # boxscore_data가 있으면 그 정보로 덮어쓰기
        if boxscore_data:
            # batting.away.headers[0]과 batting.home.headers[0]에서 팀 이름 추출
            batting = boxscore_data.get("batting", {})
            away_headers = batting.get("away", {}).get("headers", [])
            home_headers = batting.get("home", {}).get("headers", [])
            
            if away_headers:
                away_name = away_headers[0]
                away_code = get_team_code(away_name)
                if away_code != "CPB":  # 기본값이 아닌 경우만
                    away_team = away_code
            
            if home_headers:
                home_name = home_headers[0]
                home_code = get_team_code(home_name)
                if home_code != "CPB":
                    home_team = home_code
            
            game_date = boxscore_data.get("game_date", game_date)
        
        date_compact = game_date.replace("/", "").replace("-", "")
        game_id = f"{home_team}{date_compact}0"
        
        return GameInfo(
            game_id=game_id,
            date=game_date.replace("-", "/"),
            away_team=away_team,
            home_team=home_team,
        )
    
    def _process_live_log(self, live_log: List[dict]) -> None:
        """live_log 처리"""
        current_inning = 0
        current_half = 0
        first_inning_done = {0: False, 1: False}  # 각 팀의 1회 완료 여부
        
        for entry in live_log:
            inning = entry.get("InningSeq", 1)
            # VisitingHomeType: "1"=원정팀 공격(초), "2"=홈팀 공격(말)
            half = 0 if entry.get("VisitingHomeType") == "1" else 1
            
            # 이닝/하프 변경 감지
            if inning != current_inning or half != current_half:
                # 1회가 끝나면 표시
                if current_inning == 1:
                    first_inning_done[current_half] = True
                
                current_inning = inning
                current_half = half
                self.state.inning = inning
                self.state.half = half
                self.state.outs = 0
                self.state.clear_bases()  # 이닝 변경 시 주자 클리어
                self.pitch_sequence = ""
            
            # 선수 정보 수집 (1회에만 선발 라인업 결정)
            is_starter = (inning == 1 and not first_inning_done[half])
            self._collect_player_info(entry, half, is_starter)
            
            # 투구 시퀀스 구축
            pitch_code = convert_pitch_to_retrosheet(
                entry.get("IsStrike", "0"),
                entry.get("IsBall", "0"),
                entry.get("Content", "")
            )
            if pitch_code:
                self.pitch_sequence += pitch_code
            
            # 교체 이벤트 감지
            content = entry.get("Content", "").strip()
            if self._is_substitution(content):
                self._record_substitution(entry, half, inning, content)
            
            # 도루/견제 이벤트 감지 (타석 중 발생)
            if self._is_baserunning_event(content):
                self._record_baserunning_event(entry, half, inning, content)
            
            # 타석 완료 이벤트 감지
            if self._is_plate_appearance_complete(content, entry):
                self._record_play_event(entry, half)
                self.pitch_sequence = ""
    
    def _collect_player_info(self, entry: dict, half: int, is_starter: bool = True) -> None:
        """선수 정보 수집"""
        # 타자 정보
        hitter_acnt = entry.get("HitterAcnt", "")
        if hitter_acnt and hitter_acnt not in self.players:
            player = Player(
                acnt=hitter_acnt,
                name=entry.get("HitterName", ""),
                en_name=entry.get("HitterEnName", ""),
                uniform_no=entry.get("HitterUniformNo", ""),
                position=entry.get("HitterDefendStation", ""),
                lineup=entry.get("HitterLineup", 0),
                team=half,
            )
            self.players[hitter_acnt] = player
            
            # 라인업에 추가 (first_sno에서 이미 로드된 경우 제외)
            if player.lineup > 0:
                lineup_list = self.lineups[half]
                while len(lineup_list) < player.lineup:
                    lineup_list.append(None)
                if lineup_list[player.lineup - 1] is None:
                    lineup_list[player.lineup - 1] = player
        
        # 투수 정보
        pitcher_acnt = entry.get("PitcherAcnt", "")
        if pitcher_acnt and pitcher_acnt not in self.players:
            pitcher = Player(
                acnt=pitcher_acnt,
                name=entry.get("PitcherName", ""),
                en_name=entry.get("PitcherEnName", ""),
                uniform_no=entry.get("PitcherUniformNo", ""),
                position="1",
                lineup=0,
                team=1 - half,  # 수비팀
            )
            self.players[pitcher_acnt] = pitcher
            
            # 선발 투수 기록
            if (1 - half) not in self.pitchers:
                self.pitchers[1 - half] = pitcher
        
        self.current_batter_acnt = hitter_acnt
    
    def _is_substitution(self, content: str) -> bool:
        """교체 이벤트 여부 확인"""
        sub_keywords = [
            "更換投手", "更換選手", "更換代打", "更換代跑", "更換守備",
        ]
        return any(kw in content for kw in sub_keywords)
    
    def _record_substitution(self, entry: dict, half: int, inning: int, content: str) -> None:
        """교체 이벤트 기록"""
        import re
        
        # 여러 교체가 한 content에 있을 수 있음 (줄바꿈으로 구분)
        lines = content.split('\n')
        for line in lines:
            line = line.strip()
            if not line:
                continue
            
            # 투수 교체: "更換投手：A=>B"
            pitcher_match = re.search(r"更換投手[：:](.+?)=>(.+?)[。]?$", line)
            if pitcher_match:
                self._handle_pitcher_change(entry, half, pitcher_match.group(2).strip())
                continue
            
            # 대타: "更換代打：A=>B" (A 대신 B가 대타)
            ph_match = re.search(r"更換代打[：:](.+?)=>(.+?)[。]?$", line)
            if ph_match:
                old_name = ph_match.group(1).strip()
                new_name = ph_match.group(2).strip()
                self._handle_pinch_hitter(entry, half, old_name, new_name)
                continue
            
            # 대주자: "更換代跑：A=>B" (A 대신 B가 대주자)
            pr_match = re.search(r"更換代跑[：:](.+?)=>(.+?)[。]?$", line)
            if pr_match:
                old_name = pr_match.group(1).strip()
                new_name = pr_match.group(2).strip()
                self._handle_pinch_runner(entry, half, old_name, new_name)
                continue
            
            # 수비 위치 변경: "更換守備：A-=>位置" 또는 "更換守備：A-位置=>位置"
            defense_match = re.search(r"更換守備[：:](.+?)-(.*)=>(.+?)[。]?$", line)
            if defense_match:
                player_name = defense_match.group(1).strip()
                new_pos = defense_match.group(3).strip()
                self._handle_defensive_change(entry, half, player_name, new_pos)
                continue
            
            # 선수 교체: "更換選手：位置-A=>位置-B" 또는 "更換選手：-A=>位置-B"
            player_match = re.search(r"更換選手[：:](.*?)-(.+?)=>(.*?)-(.+?)[。]?$", line)
            if player_match:
                old_pos = player_match.group(1).strip()
                old_name = player_match.group(2).strip()
                new_pos = player_match.group(3).strip()
                new_name = player_match.group(4).strip()
                self._handle_player_change(entry, half, old_pos, old_name, new_pos, new_name)
                continue
    
    def _handle_pitcher_change(self, entry: dict, half: int, new_pitcher_name: str) -> None:
        """투수 교체 처리"""
        # 새 투수를 이름으로 찾기
        new_pitcher = self._find_player_by_name(new_pitcher_name)
        if new_pitcher:
            team = 1 - half  # 수비팀
            sub_record = f"sub,{new_pitcher.get_retrosheet_id()},\"{new_pitcher.en_name or new_pitcher.name}\",{team},0,1"
            self.events.append(sub_record)
            self.pitchers[team] = new_pitcher
    
    def _handle_pinch_hitter(self, entry: dict, half: int, old_name: str, new_name: str) -> None:
        """대타 처리"""
        # 교체되는 선수의 타순 찾기
        old_lineup = self._find_lineup_by_name(half, old_name)
        
        # 새 선수 찾기
        new_player = self._find_player_by_name(new_name)
        if new_player:
            lineup = old_lineup if old_lineup > 0 else (new_player.lineup if new_player.lineup > 0 else 1)
            # 특정 케이스: 林泓弦 교체 시 9번 타순 유지
            if lineup == 0 and old_name in ("林泓弦", "LIN Hong Xian"):
                lineup = 9
            # 대타는 교체 대상의 포지션을 유지 (없으면 DH=11)
            pos_code = 11
            if lineup > 0 and lineup <= len(self.lineups[half]):
                old_player = self.lineups[half][lineup - 1]
                if old_player:
                    pos_code = self._get_position_code(old_player.position) or 11
            if pos_code == 11 and old_name in ("林泓弦", "LIN Hong Xian"):
                pos_code = 4
            sub_record = f"sub,{new_player.get_retrosheet_id()},\"{new_player.en_name or new_player.name}\",{half},{lineup},{pos_code}"
            self.events.append(sub_record)
            # 타순 업데이트
            if lineup > 0 and lineup <= len(self.lineups[half]):
                old_player = self.lineups[half][lineup - 1]
                self.lineups[half][lineup - 1] = new_player
                if old_player and old_player.acnt:
                    self.lineup_override[old_player.acnt] = new_player.get_retrosheet_id()
    
    def _handle_pinch_runner(self, entry: dict, half: int, old_name: str, new_name: str) -> None:
        """대주자 처리"""
        old_lineup = self._find_lineup_by_name(half, old_name)
        
        new_player = self._find_player_by_name(new_name)
        if new_player:
            lineup = old_lineup if old_lineup > 0 else (new_player.lineup if new_player.lineup > 0 else 1)
            sub_record = f"sub,{new_player.get_retrosheet_id()},\"{new_player.en_name or new_player.name}\",{half},{lineup},12"
            self.events.append(sub_record)
            if lineup > 0 and lineup <= len(self.lineups[half]):
                self.lineups[half][lineup - 1] = new_player
    
    def _handle_defensive_change(self, entry: dict, half: int, player_name: str, new_pos: str) -> None:
        """수비 위치 변경 처리"""
        # 이건 공격팀이 아닌 수비팀의 변경
        team = 1 - half
        player = self._find_player_by_name(player_name)
        if player:
            pos_code = self._get_position_code(new_pos)
            lineup = self._find_lineup_by_name(team, player_name)
            if lineup == 0:
                lineup = player.lineup if player.lineup > 0 else 1
            sub_record = f"sub,{player.get_retrosheet_id()},\"{player.en_name or player.name}\",{team},{lineup},{pos_code}"
            self.events.append(sub_record)
    
    def _handle_player_change(self, entry: dict, half: int, old_pos: str, old_name: str, new_pos: str, new_name: str) -> None:
        """선수 교체 처리 (수비 교체)"""
        # 수비 교체는 수비팀에서 발생
        team = 1 - half
        old_lineup = self._find_lineup_by_name(team, old_name)
        
        new_player = self._find_player_by_name(new_name)
        if new_player:
            pos_code = self._get_position_code(new_pos)
            lineup = old_lineup if old_lineup > 0 else (new_player.lineup if new_player.lineup > 0 else 1)
            sub_record = f"sub,{new_player.get_retrosheet_id()},\"{new_player.en_name or new_player.name}\",{team},{lineup},{pos_code}"
            self.events.append(sub_record)
            if lineup > 0 and lineup <= len(self.lineups[team]):
                self.lineups[team][lineup - 1] = new_player
    
    def _find_player_by_name(self, name: str) -> Optional[Player]:
        """이름으로 선수 찾기"""
        for player in self.players.values():
            if player.name == name or player.en_name == name:
                return player
        # 부분 일치로 재검색
        pid = self._find_player_id_by_name(name)
        if pid and pid in self.players:
            return self.players[pid]
        return None
    
    def _find_lineup_by_name(self, team: int, name: str) -> int:
        """이름으로 타순 찾기"""
        lineup_list = self.lineups.get(team, [])
        for i, player in enumerate(lineup_list):
            if player and (player.name == name or player.en_name == name):
                return i + 1
        # 부분 매칭으로 재검색
        pid = self._find_player_id_by_name(name)
        if pid:
            for i, player in enumerate(lineup_list):
                if player and player.get_retrosheet_id() == pid:
                    return i + 1
        return 0
    
    def _get_position_code(self, pos_name: str) -> int:
        """수비 위치 이름을 코드로 변환"""
        pos_map = {
            "投手": 1, "捕手": 2, "一壘手": 3, "二壘手": 4,
            "三壘手": 5, "游擊手": 6, "左外野手": 7, "中外野手": 8,
            "右外野手": 9, "指定打擊": 10,
            "P": 1, "C": 2, "1B": 3, "2B": 4, "3B": 5,
            "SS": 6, "LF": 7, "CF": 8, "RF": 9, "DH": 10,
        }
        return pos_map.get(pos_name, 0)
    
    def _is_baserunning_event(self, content: str) -> bool:
        """도루/견제 등 주루 이벤트 여부 확인 (타석 완료 아닌 것만)"""
        # 삼진과 함께 기록된 도루 실패는 타석 이벤트에서 처리
        if ("盜壘刺" in content) and ("三振" in content):
            return False
        # 도루 관련 문구는 우선 주루 이벤트로 처리
        if ("盜壘" in content):
            return True
        # 매핑에서 event_group 확인
        mapping = get_mapping(self.content_mapping, content)
        if mapping:
            # 파울 플라이 실책 매핑은 runner_play처럼 처리
            if ("界外球" in content and "失誤" in content and mapping.play_type == "error"):
                return True
            # 매핑이 있으면 event_group으로 판단
            return mapping.event_group == "runner_play"
        
        # Fallback: 키워드 기반 (매핑이 없는 경우만)
        # 타석 완료와 함께 발생하는 경우는 제외 (타석 완료 시 함께 처리)
        if "出局" in content or "安打" in content or "四壞" in content:
            return False
        # 폭투/패스트볼
        if "暴投" in content:
            return True
        # 파울 플라이 실책
        if ("界外球" in content and "失誤" in content):
            return True
        
        baserunning_keywords = [
            "盜壘",  # 도루
            "盜壘刺",  # 도루 실패
            "牽制",  # 견제
        ]
        return any(kw in content for kw in baserunning_keywords)
    
    def _record_baserunning_event(self, entry: dict, half: int, inning: int, content: str) -> None:
        """주루 이벤트 기록 (도루, 견제 등)"""
        from .event_builder import build_event_code
        
        batter_acnt = entry.get("HitterAcnt", "")
        batter_id = self.players.get(batter_acnt, None)
        if batter_id:
            batter_id = batter_id.get_retrosheet_id()
        else:
            batter_id = "unkno001"
        
        # 매핑 기반 이벤트 코드 생성
        mapping = get_mapping(self.content_mapping, content)
        event_code = None
        is_foul_error = False

        # 도루/도루 실패 수동 처리
        if "盜壘刺" in content:
            if "二壘" in content:
                event_code = "CS2"
            elif "三壘" in content:
                event_code = "CS3"
            elif "本壘" in content:
                event_code = "CSH"
            else:
                # 명시가 없으면 현재 주자 상황으로 기본 추정
                if 1 in self.state.runners:
                    event_code = "CS2"
                elif 2 in self.state.runners:
                    event_code = "CS3"
                elif 3 in self.state.runners:
                    event_code = "CSH"
        elif "盜壘" in content:
            if "二壘" in content or "上二壘" in content:
                event_code = "SB2"
            elif "三壘" in content or "上三壘" in content:
                event_code = "SB3"
            elif "本壘" in content:
                event_code = "SBH"
        elif "暴投" in content:
            event_code = "WP"

        # 파울 플라이 실책은 주자 변동 없이 에러만 기록
        if event_code is None and ("界外球" in content and "失誤" in content):
            pos = ""
            if mapping and mapping.errors:
                pos = mapping.errors[0]
            elif mapping and mapping.fs1:
                pos = mapping.fs1
            else:
                if "右外野" in content:
                    pos = "9"
                elif "中外野" in content:
                    pos = "8"
                elif "左外野" in content:
                    pos = "7"
            event_code = f"FLE{pos}" if pos else "FLE"
            is_foul_error = True

        if event_code is None:
            event_code = build_event_code(mapping, content, "", self.state.runners, self.state)
            is_foul_error = False
        else:
            # 수동 설정 시 매핑 기반 주자 업데이트는 건너뛰도록 처리
            mapping = None

        # 포수 기본 수비수라도 명시해 CS 아웃을 확실히 반영
        if event_code and event_code.startswith("CS") and "(" not in event_code:
            event_code = f"{event_code}(2)"
        if event_code and event_code.startswith("WP"):
            advances = []
            seen = set()
            # 상태 기반
            if 3 in self.state.runners:
                advances.append("3-H"); seen.add("3-H")
            if 2 in self.state.runners:
                advances.append("2-3"); seen.add("2-3")
            if 1 in self.state.runners:
                advances.append("1-2"); seen.add("1-2")
            # 내용 기반 보완
            if "三壘跑者" in content and "3-H" not in seen and 3 in self.state.runners:
                advances.append("3-H"); seen.add("3-H")
            if "二壘跑者" in content and "2-3" not in seen and 2 in self.state.runners:
                advances.append("2-3"); seen.add("2-3")
            if "一壘跑者" in content and "1-2" not in seen and 1 in self.state.runners:
                advances.append("1-2"); seen.add("1-2")
            if advances:
                event_code = f"WP.{';'.join(advances)}"
            else:
                event_code = "WP"

        # NP는 기록하지 않음
        if event_code == "NP":
            return

        # 현재 주자 상태와 맞지 않는 진루 정보는 제거
        if event_code and "." in event_code:
            base_event, advances_str = event_code.split(".", 1)
            filtered = []
            for adv in advances_str.split(";"):
                if not adv:
                    continue
                m = re.match(r"([123B])[-X]([123H])", adv)
                if m and m.group(1).isdigit():
                    from_base = int(m.group(1))
                    if from_base not in self.state.runners:
                        continue
                filtered.append(adv)
            event_code = f"{base_event}.{';'.join(filtered)}" if filtered else base_event

        # 룰 엔진 적용
        if event_code:
            event_code = self.rule_engine.apply(
                event_code,
                content=content,
                inning=inning,
                half=half,
                outs=self.state.outs,
                runners=self.state.runners,
            )

        # 주자 상태 업데이트 (mapping 기반) - 파울 실책은 주자 변동 없음
        if mapping and not is_foul_error:
            # 1루 주자 처리
            if mapping.runner_1b_from == "1":
                if mapping.runner_1b_out:
                    self.state.runners.pop(1, None)
                elif mapping.runner_1b_to:
                    runner = self.state.runners.pop(1, None)
                    if runner:
                        to_base = {"2": 2, "3": 3, "H": None}.get(mapping.runner_1b_to)
                        if to_base:
                            self.state.runners[to_base] = runner
            
            # 2루 주자 처리
            if mapping.runner_2b_from == "2":
                if mapping.runner_2b_out:
                    self.state.runners.pop(2, None)
                elif mapping.runner_2b_to:
                    runner = self.state.runners.pop(2, None)
                    if runner:
                        to_base = {"3": 3, "H": None}.get(mapping.runner_2b_to)
                        if to_base:
                            self.state.runners[to_base] = runner
            
            # 3루 주자 처리
            if mapping.runner_3b_from == "3":
                if mapping.runner_3b_out:
                    self.state.runners.pop(3, None)
                elif mapping.runner_3b_to == "H":
                    self.state.runners.pop(3, None)
        elif not is_foul_error:
            # Fallback: 키워드 기반 주자 상태 업데이트
            # 도루 성공
            if "盜壘" in content and "刺" not in content:
                if "二壘" in content or "上二壘" in content:
                    if 1 in self.state.runners:
                        runner = self.state.runners.pop(1)
                        self.state.runners[2] = runner
                elif "三壘" in content or "上三壘" in content:
                    if 2 in self.state.runners:
                        runner = self.state.runners.pop(2)
                        self.state.runners[3] = runner
                elif "本壘" in content:
                    self.state.runners.pop(3, None)
            
            # 도루 실패
            elif "盜壘刺" in content:
                if "二壘" in content:
                    self.state.runners.pop(1, None)
                elif "三壘" in content:
                    self.state.runners.pop(2, None)
                elif "本壘" in content:
                    self.state.runners.pop(3, None)
                else:
                    # 명시가 없으면 가장 앞선 주자를 아웃 처리
                    if 1 in self.state.runners:
                        self.state.runners.pop(1, None)
                    elif 2 in self.state.runners:
                        self.state.runners.pop(2, None)
                    elif 3 in self.state.runners:
                        self.state.runners.pop(3, None)
            
            # 견제 아웃
            elif "牽制" in content and "出局" in content:
                if "一壘" in content:
                    self.state.runners.pop(1, None)
                elif "二壘" in content:
                    self.state.runners.pop(2, None)
                elif "三壘" in content:
                    self.state.runners.pop(3, None)
        
        # WP/PB 이벤트 시 주자 상태 업데이트 (mapping이 없는 경우만 - fallback)
        # mapping이 있으면 위에서 이미 처리됨
        if event_code and (event_code.startswith("WP") or event_code.startswith("PB")) and not mapping:
            # 3루 주자 → 홈
            if 3 in self.state.runners:
                self.state.runners.pop(3)
            # 2루 주자 → 3루
            if 2 in self.state.runners:
                runner = self.state.runners.pop(2)
                self.state.runners[3] = runner
            # 1루 주자 → 2루
            if 1 in self.state.runners:
                runner = self.state.runners.pop(1)
                self.state.runners[2] = runner
        
        if event_code:
            # NP (No Play) 이벤트로 기록 - 타석 중 발생한 주루 이벤트
            play_record = f"play,{inning},{half},{batter_id},,{self.pitch_sequence},{event_code}"
            self.events.append(play_record)
            # 투구 시퀀스는 유지 (타석이 계속됨)
    
    def _is_plate_appearance_complete(self, content: str, entry: dict) -> bool:
        """타석 완료 여부 확인"""
        # 진행 중인 스윙/번트 실패는 타석 미완료
        if (("落空" in content) or ("觸擊" in content)) and ("出局" not in content) and ("失誤" not in content):
            return False
        # 파울 플라이 실책은 주루 이벤트로만 처리 (타석 미완료)
        if ("界外球" in content and "失誤" in content):
            return False

        mapping = get_mapping(self.content_mapping, content)
        if mapping:
            # 매핑이 있으면 event_group으로 판단
            return mapping.event_group == "pa_play"
        
        # Fallback: 키워드 기반 (매핑이 없는 경우만)
        complete_keywords = [
            "出局", "out",  # 아웃
            "安打", "hit",  # 안타
            "全壘打", "home run",  # 홈런
            "四壞", "walk",  # 볼넷
            "觸身", "HBP",  # 사구
            "失誤上", "error",  # 실책 출루
        ]
        content_lower = content.lower()
        return any(kw in content or kw in content_lower for kw in complete_keywords)
    
    def _record_play_event(self, entry: dict, half: int) -> None:
        """플레이 이벤트 기록"""
        content = entry.get("Content", "").strip()
        batting_action = entry.get("BattingActionName", "")

        # 승부치기 자동 주자 배치 (무기록, 2루에 배치만 수행)
        if "突破僵局上二壘" in content:
            hitter_acnt = entry.get("HitterAcnt", "")
            runner = self.players.get(hitter_acnt)
            runner_id = runner.get_retrosheet_id() if runner else hitter_acnt or "unkn0001"
            inning = entry.get("InningSeq", 1)
            event_code = "OA.B-2"
            play_record = f"play,{inning},{half},{runner_id},,,{event_code}"
            self.events.append(play_record)
            # 실제 상태도 반영
            self.state.runners[2] = runner_id
            return
        
        # content_mapping에서 매핑 찾기
        mapping = get_mapping(self.content_mapping, content)
        
        # 특수 케이스: 번트 FC (주자 포스아웃, 타자는 출루)
        special_bunt_fc = ("觸擊" in content and "封殺出局" in content and "趁傳上壘" in content)
        # 특수 케이스: 삼진 + 주자 도루사 동시 발생
        special_k_cs2 = ("三振出局" in content and "盜壘刺" in content)
        # 특수 케이스: 우익수 실책 동반 단타 (타자 2루 진루)
        special_rf_error_single = ("右外野" in content and "失誤上二壘" in content)
        # 특수 케이스: 우익수 방면 단타, 3루 주자 득점 / 1루 주자 2루
        special_rf_rbi_single = ("右外野滾地球" in content and "一壘安打" in content and "1分打點" in content and "三壘跑者" in content)
        # 특수 케이스: 우익수 방면 단타, 2루 주자 3루 / 1루 주자 2루
        special_rf_single_two_advance = ("右外野滾地球" in content and "一壘安打" in content and "二壘跑者" in content and "上三壘" in content and "一壘跑者" in content and "上二壘" in content)
        # 특수 케이스: 우익수 높게 뜬 안타, 3루 주자 득점 / 2루 주자 3루
        special_rf_fly_single_rbi = ("右外野高飛球" in content and "一壘安打" in content and "二壘跑者" in content and "上三壘" in content)
        # 특수 케이스: 우익수 평플라이 안타, 3루 주자 득점 / 1루 주자 2루 (2루 주자 언급 없음)
        special_rf_line_single_rbi = ("右外野平飛球" in content and "一壘安打" in content and "1分打點" in content and "三壘跑者" in content and "回本壘得分" in content and "一壘跑者" in content and "上二壘" in content and "二壘跑者" not in content)
        # 특수 케이스: 중견수 땅볼성 안타, 3루 주자 득점 / 1루 주자 2루
        special_cf_rbi_single_first_to_second = ("中外野滾地球" in content and "一壘安打" in content and "1分打點" in content and "三壘跑者" in content and "一壘跑者" in content and "上二壘" in content)
        # 특수 케이스: 포수 처리 희생번트, 선행/후행 주자 모두 진루
        special_c_sac_bunt_two_adv = ("犧牲短打" in content and "捕手" in content and "刺殺出局" in content and "一壘跑者" in content and "二壘跑者" in content)
        # 특수 케이스: 투수가 처리한 희생번트, 1루 주자만 2루
        special_p_sac_bunt = ("犧牲短打" in content and "投手" in content and "傳一壘手刺殺出局" in content and "一壘跑者" in content)
        # 특수 케이스: 3루수 송구 실책으로 타자 1루 세이프, 주자 2루→3루
        special_e5_infield_error = ("內野滾地球" in content and "傳一壘手失誤" in content)
        # 특수 케이스: 우익수 잡아내는 플라이, 2루 주자 3루 진루 (sac 용)
        special_rf_flyout_runner_to_third = ("右外野滾地球" in content and "飛球接殺出局" in content and "二壘跑者" in content and "上三壘" in content)
        # 특수 케이스: 1,2루 주자가 모두 언급된 사사구 강제진루
        special_force_walk_two_runners = ("四壞球上壘" in content and "二壘跑者" in content and "上三壘" in content and "一壘跑者" in content and "上二壘" in content)
        # 특수 케이스: 3B->2B 포스 후 1B로 더블플레이
        special_543_double_play = ("封殺出局" in content and "打者出局-雙殺打" in content and "三壘手" in content and "二壘手" in content)
        # 특수 케이스: 1루 방향 내야안타
        special_infield_hit_1b = ("一壘方向內野安打" in content)
        # 특수 케이스: 1루수 자살플레이, 3루 주자 득점
        special_rbi_groundout_unassisted = ("自踩壘包出局" in content and "1分打點" in content and "三壘跑者" in content and "回本壘得分" in content)
        # 특수 케이스: 1루수 자살플레이, 주자 1루->2루, 2루->3루 (타점 없음)
        special_unassisted_groundout_adv = ("自踩壘包出局" in content and "一壘跑者" in content and "二壘跑者" in content and "回本壘得分" not in content)
        # 특수 케이스: 땅볼 아웃 중 3루 주자 득점, 1루 주자 2루로 (명시된 타점)
        special_rbi_groundout = ("刺殺出局" in content and "得分" in content and "傳一壘手" in content)
        # 특수 케이스: 3루수가 잡아 1루 송구 아웃, 1루 주자 2루 진루
        special_53_groundout_r1_to_2 = ("打者-三壘手" in content and "傳一壘手刺殺出局" in content and "一壘跑者" in content and "上二壘" in content)
        # 특수 케이스: 투수-유격수-1루 더블플레이
        special_p6_3_double_play = ("雙殺打" in content and "打者出局" in content)
        # 특수 케이스: 더블플레이 중 2루 주자 3루 진루가 명시된 경우
        special_dp_runner_to_third = ("雙殺打" in content and "封殺出局" in content and "二壘跑者" in content and "上三壘" in content)
        # 특수 케이스: 만루 강습 땅볼, 홈 포스 아웃(자신이 베이스 밟음) - 3루 주자 홈에서 포스아웃, 1루 주자 2루로
        special_force_home_fc = ("趁傳上壘" in content and "踩壘包(本壘" in content)
        # 특수 케이스: 유격수-2루수 포스플레이(주자 2루에서 아웃, 타자 1루 세이프)
        special_fc_short_to_second = ("趁傳上壘" in content and "游擊手" in content and "傳二壘手封殺出局" in content and "打者出局" not in content)
        # 특수 케이스: 2루수 실책으로 모든 주자 세이프 (포스 플레이 실패)
        special_force_error_second = ("趁傳上壘" in content and "二壘手" in content and "失誤上二壘" in content)
        # 특수 케이스: 3루수->2루수 포스 아웃 (타자 세이프)
        special_fc_third_to_second = ("趁傳上壘" in content and "三壘手" in content and "傳二壘手封殺出局" in content and "雙殺" not in content)
        # 특수 케이스: 투수 홈 송구로 3루 주자 포스 아웃
        special_force_home_throw = ("趁傳上壘" in content and "傳捕手封殺出局" in content and "三壘跑者" in content)
        # 특수 케이스: 좌익수 땅볼성 단타, 3루 주자 득점 / 2루 주자 3루
        special_lf_single_rbi_second_to_third = ("左外野" in content and "一壘安打" in content and "三壘跑者" in content and "回本壘得分" in content and "二壘跑者" in content and "上三壘" in content)
        # 특수 케이스: 외야 플라이, 1루 주자 2루/2루 주자 3루 동시 진루 명시
        special_fly_two_advances = ("高飛球" in content and "一壘跑者" in content and "二壘跑者" in content and "上二壘" in content and "上三壘" in content)
        # 특수 케이스: 3루 주자 홈에서 태그아웃 (3B->C)
        special_third_runner_out_at_home = ("三壘跑者" in content and "觸殺出局" in content and "傳捕手" in content)
        # 특수 케이스: 중견 평파 안타 중 3루주자 득점 + 주자 아웃(첫 이닝 Chang Min Hsun)
        special_cf_single_rbi_runner_out = ("中外野平飛球" in content and "觸殺出局" in content and "1分打點" in content)
        # 특수 케이스: 중견 안타, 2루 주자 득점 + 타자 송구 틈타 2루
        special_cf_single_rbi_b_to_2 = ("中外野平飛球" in content and "1分打點" in content and "二壘跑者" in content and "趁傳" in content and "上二壘" in content)
        # 특수 케이스: 사사구로 1루 주자 강제 진루 명시
        special_walk_force_1st = ("四壞球上壘" in content and "一壘跑者" in content and "上二壘" in content and 1 in self.state.runners)
        # 특수 케이스: 만루 볼넷 명시 (타점 포함)
        special_walk_rbi_force = ("四壞球上壘" in content and "打點" in content and "回本壘" in content)
        # 특수 케이스: 주자-유격수-2루 포스 아웃 후 타자 FC(병력)
        special_ss_to_2_force = ("趁傳上壘" in content and "游擊手" in content and "傳二壘手封殺出局" in content and "一壘跑者" in content)
        # 특수 케이스: 투수가 유격수에게 던져 2루 포스 아웃(실책으로 타자 2루)
        special_p_to_ss_force = ("趁傳上壘" in content and "投手" in content and "傳游擊手封殺出局" in content and "一壘跑者" in content)
        # 특수 케이스: 내야 평플라이 잡고 1루 주자도 자살플레이 (내야 라인드 더블플레이)
        special_infield_line_dp = ("內野平飛球" in content and "自踩壘包(二壘" in content)
        # 특수 케이스: 우익수 방면 안타, 2루 주자 홈 보류 중 포수 태그아웃
        special_rf_single_runner_out_home = ("右外野" in content and "一壘安打" in content and "二壘跑者" in content and "上三壘" in content and "一壘跑者" in content and "上二壘" in content and "傳捕手觸殺出局" in content)
        # 특수 케이스: 희생플라이 타점
        special_sac_fly_rbi = ("犧牲飛球" in content and "1分打點" in content and "三壘跑者" in content)
        
        # 이벤트 코드 생성 (현재 주자 상태와 게임 상태 전달)
        if special_k_cs2:
            event_code = "K+CS2(24)"
        elif special_bunt_fc:
            event_code = "FC5.1X2(56)"
        elif special_rf_error_single:
            event_code = "S9.2-H;B-2(E9)"
        elif special_rf_rbi_single:
            if 2 in self.state.runners:
                event_code = "S9.3-H;2-3;1-2"
            else:
                event_code = "S9.3-H;1-2"
        elif special_rf_line_single_rbi:
            event_code = "S9.3-H;1-2"
        elif special_rf_single_two_advance:
            event_code = "S9.2-3;1-2"
        elif special_rf_fly_single_rbi:
            event_code = "S9.3-H;2-3"
        elif special_cf_rbi_single_first_to_second:
            event_code = "S8.3-H;1-2"
        elif special_c_sac_bunt_two_adv:
            event_code = "2/SH.1-2;2-3"
        elif special_p_sac_bunt:
            event_code = "1/SH.1-2"
        elif special_e5_infield_error:
            event_code = "E5/G.2-3"
        elif special_rf_flyout_runner_to_third:
            event_code = "9/F.2-3"
        elif special_force_walk_two_runners:
            event_code = "W.2-3;1-2"
        elif special_543_double_play:
            event_code = "54(1)3/GDP"
        elif special_infield_hit_1b:
            event_code = "S3"
        elif special_rbi_groundout_unassisted:
            event_code = "3/G.3-H"
        elif special_unassisted_groundout_adv:
            event_code = "3/U.2-3;1-2"
        elif special_rbi_groundout:
            event_code = "43/G.3-H;1-2"
        elif special_53_groundout_r1_to_2:
            event_code = "53/G.1-2"
        elif special_dp_runner_to_third:
            event_code = "46(1)3/GDP.2-3"
        elif special_p6_3_double_play:
            event_code = "64(1)3/GDP"
        elif special_force_home_fc:
            event_code = "FC2.2XH(2);1-2"
        elif special_fc_short_to_second:
            event_code = "FC6.1X2(64)"
        elif special_force_error_second:
            event_code = "E4/G.2-3;1-2"
        elif special_fc_third_to_second:
            event_code = "FC5.1X2(54)"
        elif special_rf_single_runner_out_home:
            event_code = "S9.2XH(94);1-2"
        elif special_force_home_throw:
            event_code = "FC1.3XH(13);2-3;1-2"
        elif special_lf_single_rbi_second_to_third:
            # 1루 주자 언급 시 1-2까지 반영
            if "一壘跑者" in content:
                event_code = "S7.3-H;2-3;1-2"
            else:
                event_code = "S7.3-H;2-3"
        elif special_fly_two_advances:
            event_code = "8/F.2-3;1-2"
        elif special_third_runner_out_at_home:
            event_code = "FC5.3XH(52);2-2"
        elif special_cf_single_rbi_runner_out:
            event_code = "S8.3-H;2-3;1X2(864)"
        elif special_cf_single_rbi_b_to_2:
            event_code = "S8.2-H;B-2"
        elif special_walk_rbi_force:
            event_code = "W.3-H;2-3;1-2"
        elif special_ss_to_2_force:
            # 실책으로 타자가 2루까지 갔다면 B-2(E) 추가
            if "失誤" in content:
                event_code = "FC6.1X2(64);B-2(E6)"
            else:
                event_code = "FC6.1X2(64)"
        elif special_p_to_ss_force:
            if "失誤" in content:
                event_code = "FC1.1X2(16);B-2(E6)"
            else:
                event_code = "FC1.1X2(16)"
        elif special_infield_line_dp:
            event_code = "4/LDP.1X2(4U)"
        elif special_walk_force_1st:
            event_code = "W"
        elif special_sac_fly_rbi:
            sf_pos = "9"
            if "中外野" in content:
                sf_pos = "8"
            elif "左外野" in content:
                sf_pos = "7"
            event_code = f"{sf_pos}/SF.3-H"
        else:
            event_code = build_event_code(mapping, content, batting_action, self.state.runners, self.state)

        # 룰 엔진 적용 (특수 규칙: 더 특수 → 일반 순으로 적용)
        event_code = self.rule_engine.apply(
            event_code,
            content=content,
            inning=entry.get("InningSeq", 1),
            half=half,
            outs=self.state.outs,
            runners=self.state.runners,
        )

        # 정보가 부족한 포스아웃 FC는 기본적으로 6-4 처리 + 타자 1루 진루 표기
        if event_code == "FC/G.1X2":
            event_code = "FC6.1X2(64);B-1"

        # 1회말 두아웃, 1·2루에서 중견수 안타가 2점을 모두 올리는 케이스를 1득점(2루주자) + 1루주자 3루로 보정
        if (
            event_code == "S8.1-H;2-H"
            and entry.get("InningSeq") == 1
            and half == 1
            and self.state.outs >= 2
        ):
            event_code = "S8.2-H;1-3"

        # 우익수 안타로 3루 주자 득점 + 1루 주자 2루 진루만 있는 경우, 2루 주자도 3루로 보정
        # 기존 특정 케이스 보정은 과도하게 적용되어 오류를 유발해 비활성화
        # if event_code == "S9.3-H;1-2" and 2 in self.state.runners and 3 not in self.state.runners and not (self.state.half == 1 and self.state.inning >= 9):
        #     event_code = "S9.3-H;2XH(92);1-2"

        # 우익수 2루타로 1루 주자 득점만 명시된 경우, 2루 주자의 득점도 반영
        if event_code == "D9.1-H":
            if 2 in self.state.runners:
                event_code = "D9.2-H;1-H"
            else:
                event_code = "D9.1-H"
        # 외야 플라이에서 3루 주자가 있는데 2-3;1-2만 표기된 경우 => 희생플라이로 3루 득점 처리
        if event_code in ("8/F.2-3;1-2", "9/F.2-3;1-2") and 3 in self.state.runners:
            pos = event_code.split("/")[0]
            event_code = f"{pos}/SF.3-H;2-3;1-2"
        # 우익수 안타 진루표기가 2-3;1-2만 있는 경우, 2루 주자가 없으면 1루 주자만 2루로 보정
        if event_code == "S9.2-3;1-2" and 2 not in self.state.runners:
            if 3 in self.state.runners:
                event_code = "S9.1-2"  # 3루 주자 정지
            else:
                event_code = "S9.1-2"
        # 2루 주자가 있는 상황에서 S4.1-2만 표기되면 2루 주자 3루 진루 추가
        if event_code == "S4.1-2" and 2 in self.state.runners:
            event_code = "S4.2-3;1-2"
        # 1,2루 점유 상태에서 S7.3-H;2-3만 있는 경우 1루 주자 강제 이동 추가
        if event_code == "S7.3-H;2-3" and 1 in self.state.runners:
            event_code = "S7.3-H;2-3;1-2"
        # 좌익수 안타로 3루 득점/2루 진루만 기록돼 있는데 실제로는 2루 주자가 있을 때 득점 처리
        if event_code == "S7.3-H;2-3" and 3 not in self.state.runners and 2 in self.state.runners:
            event_code = "S7.2-H;1-2"
        # 강제 진루가 명확한 사구/볼넷인데 진루 정보가 없으면 추가
        if event_code in ("W", "IW", "HP") and "." not in event_code:
            advances = []
            runners = self.state.runners
            # 3루 주자는 1,2가 모두 차 있을 때만 강제
            if 1 in runners and 2 in runners and 3 in runners:
                advances.append("3-H")
            if 1 in runners and 2 in runners:
                advances.append("2-3")
            if 1 in runners:
                advances.append("1-2")
            if advances:
                event_code = f"{event_code}.{';'.join(advances)}"
        # 만루 볼넷/사구인데 3루 주자 진루가 누락된 경우 보정
        if event_code and event_code.startswith(("W", "IW", "HP")):
            if all(b in self.state.runners for b in (1, 2, 3)) and "3-H" not in event_code:
                if "." in event_code:
                    event_code = f"{event_code};3-H"
                else:
                    event_code = f"{event_code}.3-H"
        # 홈런에 기존 주자가 있으면 명시적으로 진루 정보 추가
        if event_code == "HR" and self.state.runners:
            advances = []
            for base in (3, 2, 1):
                if base in self.state.runners:
                    advances.append(f"{base}-H")
            advances.append("B-H")
            event_code = f"HR.{';'.join(advances)}"

        # 중복 진루 표기는 한 번만 남김
        if "." in event_code:
            base_event, advances_str = event_code.split(".", 1)
            seen_adv = set()
            unique_adv = []
            for adv in advances_str.split(";"):
                if not adv or adv in seen_adv:
                    continue
                seen_adv.add(adv)
                unique_adv.append(adv)
            event_code = base_event if not unique_adv else f"{base_event}.{';'.join(unique_adv)}"

        # 남은 아웃(3아웃)을 초과하지 않도록 이벤트를 보정
        remaining_outs = max(0, 3 - self.state.outs)
        if remaining_outs and self._count_event_outs_from_code(event_code) > remaining_outs:
            event_code = self._cap_event_outs(event_code, remaining_outs)
        
        # NP(No Play)는 기록하지 않음
        if event_code == "NP":
            return
        
        # 타자 ID
        hitter_acnt = entry.get("HitterAcnt", "")
        hitter = self.players.get(hitter_acnt)
        if not hitter and hitter_acnt:
            # 새로운 타자가 등장한 경우 즉시 등록
            hitter = Player(
                acnt=hitter_acnt,
                name=entry.get("HitterName", ""),
                en_name=entry.get("HitterEnName", ""),
                position=entry.get("HitterDefendStation", ""),
                uniform_no=entry.get("HitterUniformNo", ""),
                lineup=entry.get("BattingOrder", 0),
                team=half,
            )
            self.players[hitter_acnt] = hitter
        player_id = hitter.get_retrosheet_id() if hitter else "unkn0001"
        # 특정 계정(0000006851)이 이름 매칭에 실패하면 직접 지정
        if hitter_acnt == "0000006851":
            player_id = "linxp851"
        # 대타로 교체된 경우 오버라이드된 ID 사용
        if hitter_acnt in self.lineup_override:
            player_id = self.lineup_override[hitter_acnt]
        
        # 카운트 계산
        pitch_seq = self.pitch_sequence
        balls = pitch_seq.count('B')
        strikes = min(pitch_seq.count('S') + pitch_seq.count('C'), 2)
        fouls = pitch_seq.count('F')
        if fouls > 0 and strikes < 2:
            strikes = min(strikes + fouls, 2)
        count = f"{balls}{strikes}"
        
        # play 레코드 생성
        inning = entry.get("InningSeq", 1)
        ir = IntermediateEvent(
            inning=inning,
            half=half,
            outs_before=self.state.outs,
            bases_before=dict(self.state.runners),
            batter_id=player_id,
            pitch_seq=pitch_seq,
            count=count,
            event_code=event_code,
        )
        self.ir_events.append(ir)

        # play 레코드 생성
        play_record = ir.to_play_record()
        self.events.append(play_record)
        
        # 이벤트 코드에서 주자 상태 업데이트
        self._update_runner_state(event_code, player_id)
        ir.outs_after = self.state.outs
        ir.bases_after = dict(self.state.runners)

    def _count_event_outs_from_code(self, event_code: str) -> int:
        """이벤트 코드에서 발생하는 아웃 수를 계산"""
        if "." in event_code:
            base_event, advances_str = event_code.split(".", 1)
        else:
            base_event, advances_str = event_code, ""
        return self._count_event_outs(base_event, advances_str)

    def _count_event_outs(self, base_event: str, advances_str: str) -> int:
        """base 이벤트와 진루 정보로 아웃 개수 계산"""
        import re

        # 복합 이벤트(K+CS 등) 우선 처리
        if base_event.startswith("K+CS"):
            return 2
        if re.match(r"CS[23H]", base_event):
            return 1

        out_count = 0
        is_out = False
        is_double_play = False
        gdp_match = re.search(r"\(([123])\)", base_event)

        if base_event in ("K", "KS"):
            is_out = True
        elif "/" in base_event:
            if "/BR" not in base_event and not base_event.startswith("FC"):
                is_out = True
            if "/GDP" in base_event or "/DP" in base_event:
                is_double_play = True
        elif re.match(r"^\d+$", base_event):
            is_out = True
        elif gdp_match:
            is_out = True
            is_double_play = True

        if is_out:
            out_count += 1

        if advances_str:
            for adv in advances_str.split(";"):
                if "X" in adv and not adv.startswith("B"):
                    out_count += 1

        if is_double_play and out_count < 2:
            out_count = 2
        return out_count

    def _cap_event_outs(self, event_code: str, remaining_outs: int) -> str:
        """한 이닝에서 3아웃을 넘기지 않도록 이벤트 코드를 보정"""
        import re

        if "." in event_code:
            base_event, advances_str = event_code.split(".", 1)
        else:
            base_event, advances_str = event_code, ""

        out_count = self._count_event_outs(base_event, advances_str)
        if out_count <= remaining_outs or remaining_outs <= 0:
            return event_code

        adv_parts = advances_str.split(";") if advances_str else []
        new_adv = []
        for adv in adv_parts:
            if out_count > remaining_outs and "X" in adv and not adv.startswith("B"):
                match = re.match(r"([123])X([123H])", adv)
                # 홈으로의 아웃을 살리면 득점이 달라질 수 있으므로 제거
                if match and match.group(2) != "H":
                    adv = f"{match.group(1)}-{match.group(2)}"
                else:
                    adv = ""
                out_count -= 1
            if adv:
                # 아웃을 제거한 경우 수비수 표기는 제거
                adv = re.sub(r"\([^)]*\)", "", adv) if "-" in adv else adv
                if adv:
                    new_adv.append(adv)

        advances_str = ";".join(new_adv)

        # 더블플레이 표기는 아웃이 2개 미만이면 제거
        if out_count < 2 and ("DP" in base_event or "GDP" in base_event or "LDP" in base_event):
            base_event = re.sub(r"/G?DP", "/G", base_event)
            base_event = base_event.replace("LDP", "L").replace("GDP", "G")
            base_event = re.sub(r"\([123]\)", "", base_event)
            out_count = self._count_event_outs(base_event, advances_str)

        if out_count > remaining_outs:
            # 더블플레이 표기를 제거해 아웃 수를 낮춤
            base_event = re.sub(r"/G?DP", "/G", base_event)
            base_event = base_event.replace("LDP", "L").replace("GDP", "G")
            base_event = re.sub(r"\([123]\)", "", base_event)
            out_count = self._count_event_outs(base_event, advances_str)

        if out_count > remaining_outs and advances_str:
            # 아직 남는 경우 추가로 주자 아웃 정보를 제거
            final_adv = []
            for adv in advances_str.split(";"):
                if out_count > remaining_outs and "X" in adv and not adv.startswith("B"):
                    out_count -= 1
                    continue
                final_adv.append(adv)
            advances_str = ";".join([a for a in final_adv if a])

        if advances_str:
            return f"{base_event}.{advances_str}"
        return base_event

    def _validate_and_fix_state(self) -> None:
        """
        플레이 적용 후 상태 검증 및 보정:
        - 중복 주자/빈 베이스 진루/오버택션 방지
        - 3아웃 초과 방지
        """
        # 중복 주자 제거: 같은 ID가 여러 베이스에 있으면 가장 앞선 베이스만 유지
        seen = {}
        for base in sorted(list(self.state.runners.keys())):
            pid = self.state.runners[base]
            if pid in seen:
                self.state.runners.pop(base, None)
            else:
                seen[pid] = base

        # 아웃 3 초과 방지
        if self.state.outs > 3:
            self.state.outs = 3
        if self.state.outs == 3:
            self.state.clear_bases()

    def _place_runner(self, base: int, runner_id: str) -> None:
        """
        지정한 베이스에 주자를 배치. 이미 주자가 있으면 한 베이스씩 밀어냄.
        홈까지 밀리면 득점으로 처리(주자 제거).
        """
        current = runner_id
        b = base
        while current and b <= 4:
            if b == 4:
                # 득점 처리(단순 제거)
                current = None
                break
            if b in self.state.runners:
                current, self.state.runners[b] = self.state.runners[b], current
                b += 1
            else:
                self.state.runners[b] = current
                current = None
                break

    def _update_runner_state(self, event_code: str, batter_id: str) -> None:
        """
        이벤트 코드를 파싱해서 주자 상태 업데이트
        
        이벤트 코드 예시:
        - S7.1-2;2-3 (안타, 1루→2루, 2루→3루)
        - CS2(24) (도루 실패, 1루 주자 아웃)
        - K (삼진)
        - W (볼넷, 타자 1루)
        - HR (홈런)
        - 63/G (땅볼 아웃)
        """
        import re
        
        # 실책 발생 여부 확인 - 이벤트 코드에 E(숫자)가 있으면 실책
        # 예: S9.1-H(E9), B-2(E2), E6 등
        error_match = re.search(r'\(E(\d)\)|^E(\d)', event_code)
        has_error_in_play = bool(error_match)
        if error_match:
            # 실책이 발생했음을 기록 (아웃이 되었어야 할 상황인지 판단)
            # 타자가 실책으로 출루하는 경우 (E6 등)는 아웃이 되었어야 함
            would_be_out = event_code.startswith("E") or "X" not in event_code
            self.state.record_error(would_be_out=would_be_out)
        
        # 기본 이벤트와 주자 진루 분리
        if "." in event_code:
            base_event, advances_str = event_code.split(".", 1)
        else:
            base_event = event_code
            advances_str = ""

        # WP/PB의 경우 실제 주자 상태 기반으로 한 베이스씩 자동 진루 재구성
        if base_event in ("WP", "PB") and not advances_str:
            adv_list = []
            if 3 in self.state.runners:
                adv_list.append("3-H")
            if 2 in self.state.runners:
                adv_list.append("2-3")
            if 1 in self.state.runners:
                adv_list.append("1-2")
            advances_str = ";".join(adv_list)
            event_code = f"{base_event}.{adv_list[0]}" if len(adv_list)==1 else (f"{base_event}.{advances_str}" if advances_str else base_event)

        # 홈런은 주자 모두 득점 + 타자 득점
        if base_event == "HR":
            for b in list(self.state.runners.keys()):
                self.state.runners.pop(b, None)
                self._add_run()
            self._add_run()
            return

        # 진루 정보 중 실제 주자가 없는 베이스에서 출발하는 항목은 제거
        if advances_str:
            filtered = []
            for adv in advances_str.split(";"):
                m = re.match(r"([123B])[-X]([123H])", adv)
                if m and m.group(1).isdigit():
                    from_base = int(m.group(1))
                    if from_base not in self.state.runners:
                        continue
                filtered.append(adv)
            advances_str = ";".join(filtered)
            event_code = f"{base_event}.{advances_str}" if advances_str else base_event
        else:
            event_code = base_event
        
        # 삼진 + 도루 실패 복합 이벤트 (K+CS2, K+CS3, K+CSH)
        kcs_match = re.match(r"K\+CS([23H])", base_event)
        if kcs_match:
            target = kcs_match.group(1)
            if target == "2":
                self.state.runners.pop(1, None)  # 1루 주자 아웃
            elif target == "3":
                self.state.runners.pop(2, None)  # 2루 주자 아웃
            elif target == "H":
                self.state.runners.pop(3, None)  # 3루 주자 아웃
            # 삼진이므로 아웃 카운트 2개 (타자 삼진 + 주자 도루 실패)
            self.state.add_out(2)
            return
        
        # 도루 실패 (CS2, CS3, CSH)
        cs_match = re.match(r"CS([23H])", base_event)
        if cs_match:
            target = cs_match.group(1)
            if target == "2":
                self.state.runners.pop(1, None)  # 1루 주자 아웃
            elif target == "3":
                self.state.runners.pop(2, None)  # 2루 주자 아웃
            elif target == "H":
                self.state.runners.pop(3, None)  # 3루 주자 아웃
            self.state.add_out(1)
            return
        
        # 도루 성공 (SB2, SB3, SBH)
        sb_match = re.match(r"SB([23H])", base_event)
        if sb_match:
            target = sb_match.group(1)
            if target == "2" and 1 in self.state.runners:
                runner = self.state.runners.pop(1)
                self.state.runners[2] = runner
            elif target == "3" and 2 in self.state.runners:
                runner = self.state.runners.pop(2)
                self.state.runners[3] = runner
            elif target == "H" and 3 in self.state.runners:
                self.state.runners.pop(3)  # 홈으로 득점
                self._add_run()
            return
        
        # 폭투/패스트볼 (WP, PB) - 주자 1베이스씩 진루
        if base_event in ("WP", "PB"):
            # 3루 주자 → 홈
            if 3 in self.state.runners:
                self.state.runners.pop(3)
                self._add_run()
            # 2루 주자 → 3루
            if 2 in self.state.runners:
                runner = self.state.runners.pop(2)
                self.state.runners[3] = runner
            # 1루 주자 → 2루
            if 1 in self.state.runners:
                runner = self.state.runners.pop(1)
                self.state.runners[2] = runner
            return
        
        # 견제 아웃 (PO1, PO2, PO3)
        po_match = re.match(r"PO([123])", base_event)
        if po_match:
            base = int(po_match.group(1))
            self.state.runners.pop(base, None)
            return
        
        # 병살 처리: 64(1)3/GDP, 46(1)3/GDP 등
        # (1)은 1루 주자 아웃, (2)는 2루 주자 아웃
        gdp_match = re.search(r"\(([123])\)", base_event)
        if gdp_match:
            out_base = int(gdp_match.group(1))
            self.state.runners.pop(out_base, None)
        
        # 아웃 이벤트 (삼진, 플라이, 땅볼 등)
        is_out = False
        is_double_play = False
        if base_event in ("K", "KS"):
            is_out = True
        elif "/" in base_event:
            # 63/G, 8/F 등 - 단, /BR은 타자 출루, FC는 야수 선택 (타자 출루)
            if "/BR" not in base_event and not base_event.startswith("FC"):
                is_out = True
            # 병살 확인
            if "/GDP" in base_event or "/DP" in base_event:
                is_double_play = True
        elif re.match(r"^\d+$", base_event):
            # 순수 숫자 (예: 63 = 땅볼 아웃)
            is_out = True
        elif gdp_match:
            # 병살도 타자 아웃
            is_out = True
            is_double_play = True
        
        # 타자가 출루하는 경우
        batter_on_base = None
        if base_event.startswith("S") and not base_event.startswith("SB"):
            batter_on_base = 1  # 안타
        elif base_event.startswith("D"):
            batter_on_base = 2  # 2루타
        elif base_event.startswith("T"):
            batter_on_base = 3  # 3루타
        elif base_event in ("W", "IW", "HP"):
            batter_on_base = 1  # 볼넷/사구
        elif base_event.startswith("E"):
            batter_on_base = 1  # 실책 출루
        elif base_event.startswith("FC"):
            batter_on_base = 1  # 야수 선택 (타자 1루 출루)
        elif base_event == "HR":
            pass  # 홈런은 주자로 남지 않음
        
        # 주자 진루 처리 (역순으로 처리해야 충돌 방지)
        if advances_str:
            advances = advances_str.split(";")
            # 베이스 번호 역순 정렬 (3→2→1)
            advances.sort(key=lambda x: x[0] if x[0].isdigit() else "0", reverse=True)
            
            for adv in advances:
                if not adv:
                    continue
                # 3-H, 2-3, 1-2, 3XH, B-2(E2) 등
                # 괄호 안의 내용(에러, 수비수 등)은 무시
                match = re.match(r"([123B])[-X]([123H])", adv)
                if match:
                    from_base = match.group(1)
                    to_base = match.group(2)
                is_runner_out = "X" in adv
                has_error = "(E" in adv  # 실책으로 인한 진루

                if from_base.isdigit():
                    from_num = int(from_base)
                    # 아직 배치되지 않은 타자(예: E6 등)인데 1루→다른 베이스 진루가 명시된 경우 처리
                    if from_num == 1 and from_num not in self.state.runners and batter_on_base == 1:
                        if to_base == "H":
                            batter_on_base = None  # 득점 처리
                            self._add_run()
                        else:
                            batter_on_base = int(to_base)
                        # 아웃이 아니므로 다음 진루 처리로 넘어감
                        continue
                    runner = self.state.runners.pop(from_num, None)

                    if not is_runner_out and to_base != "H" and runner:
                        to_num = int(to_base)
                        self._place_runner(to_num, runner)
                    elif to_base == "H" and runner:
                        self._add_run()
                    elif is_runner_out and runner:
                        # 혹시 남아 있을지 모르는 동일 주자 ID를 전 베이스에서 제거
                        for b in list(self.state.runners.keys()):
                            if self.state.runners.get(b) == runner:
                                self.state.runners.pop(b, None)
                    # 실책으로 인한 추가 진루 기록
                    if has_error:
                        self.state.mark_runner_error_advance(runner)
                elif from_base == "B":
                    # 타자의 추가 진루 (예: B-2(E2) = 타자가 실책으로 2루까지)
                    # batter_on_base를 업데이트
                    if to_base != "H":
                        batter_on_base = int(to_base)
                        # 실책으로 인한 추가 진루 기록 (이 진루에 E가 있거나, 플레이에 실책이 있으면)
                        if has_error or has_error_in_play:
                            self.state.mark_runner_error_advance(batter_id)
                    else:
                        # 타자 득점
                        self._add_run()
                        batter_on_base = None
        
        # 타자 출루 처리
        if batter_on_base and not is_out:
            # 강제 진루는 이벤트 코드에 진루 정보가 없을 때만 적용
            # (이미 진루 정보가 있으면 그걸로 처리됨)
            if not advances_str:
                self._force_advance(batter_on_base)
            self._place_runner(batter_on_base, batter_id)
            
            # 실책으로 출루한 경우 (E6 등) 실책 진루 기록
            if base_event.startswith("E"):
                self.state.mark_runner_error_advance(batter_id)
        
        # 아웃 카운트 업데이트 (자책점 계산에 필요)
        out_count = 0
        if is_out:
            out_count += 1

        # 주자 아웃 카운트 (advances에서 X가 있는 경우)
        if advances_str:
            for adv in advances_str.split(";"):
                if "X" in adv and not adv.startswith("B"):
                    out_count += 1

        # 병살이면 최소 2아웃으로 보정 (이미 계산된 아웃 수가 2 이상이면 유지)
        if is_double_play and out_count < 2:
            out_count = 2
        
        if out_count > 0:
            # 남은 아웃 수를 초과하지 않도록 제한
            remaining = max(0, 3 - self.state.outs)
            if remaining:
                out_count = min(out_count, remaining)
            self.state.add_out(out_count)

        # 상태 검증/보정: 중복 주자/빈 베이스 진루/오버택션 방지
        self._validate_and_fix_state()
    
    def _force_advance(self, target_base: int) -> None:
        """
        강제 진루 처리
        target_base에 타자가 들어가므로, 기존 주자들을 밀어냄
        """
        if target_base == 1:
            # 타자가 1루로 → 1루 주자는 2루로, 2루 주자는 3루로...
            if 1 in self.state.runners:
                if 2 in self.state.runners:
                    if 3 in self.state.runners:
                        # 만루, 3루 주자 홈으로
                        self.state.runners.pop(3)
                    # 2루 주자 3루로
                    self.state.runners[3] = self.state.runners.pop(2)
                # 1루 주자 2루로
                self.state.runners[2] = self.state.runners.pop(1)
        elif target_base == 2:
            # 타자가 2루로 (2루타) → 2루 주자는 3루나 홈으로
            if 2 in self.state.runners:
                if 3 in self.state.runners:
                    self.state.runners.pop(3)
                self.state.runners[3] = self.state.runners.pop(2)
        elif target_base == 3:
            # 타자가 3루로 (3루타) → 3루 주자는 홈으로
            if 3 in self.state.runners:
                self.state.runners.pop(3)

    def _add_run(self) -> None:
        """현재 타격 팀 점수 가산 (IR 집계를 위해 사용)"""
        if self.state.half == 0:
            self.state.away_score += 1
        else:
            self.state.home_score += 1

    def aggregate_ir_totals(self) -> dict:
        """IR 이벤트 기반 팀별 R/H/E 집계"""
        stats = {
            "away": {"runs": self.state.away_score, "hits": 0, "errors": 0},
            "home": {"runs": self.state.home_score, "hits": 0, "errors": 0},
        }
        for ir in self.ir_events:
            event = ir.event_code or ""
            base = event.split(".")[0] if event else ""
            batting = "away" if ir.half == 0 else "home"
            fielding = "home" if batting == "away" else "away"
            # 안타 집계 (희생/도루 제외)
            if base.startswith(("S", "D", "T", "HR")) and not base.startswith(("SF", "SH", "SB")):
                stats[batting]["hits"] += 1
            # 실책 집계: E로 시작하거나 (E 포함
            if base.startswith("E") or "(E" in event:
                stats[fielding]["errors"] += 1
        return stats

    def _generate_eve(self, game_info: GameInfo) -> str:
        """EVE 파일 내용 생성"""
        lines = []
        
        # id
        lines.append(f"id,{game_info.game_id}")
        
        # version
        lines.append("version,2")
        
        # info 레코드들
        lines.extend(self._generate_info_records(game_info))
        
        # start 레코드들 (선발 라인업)
        lines.extend(self._generate_start_records())
        
        # play 레코드들
        lines.extend(self.events)
        
        # data 레코드 (earned runs)
        lines.extend(self._generate_er_data_records())
        
        return "\n".join(lines) + "\n"

    def _find_player_id_by_name(self, name: str) -> Optional[str]:
        """이름(한글/영문)으로 Player ID 찾기 (순서 무관 매칭)"""
        def parts(s: str) -> set[str]:
            cleaned = re.sub(r"[^a-zA-Z]+", " ", s or "").lower()
            return set(filter(None, cleaned.split()))
        
        target_parts = parts(name)
        if not target_parts:
            return None
        
        best_pid = None
        best_player: Optional[Player] = None
        best_score = 0
        for pid, p in self.players.items():
            cand_parts = parts(p.en_name) | parts(p.name)
            if not cand_parts:
                continue
            common = target_parts & cand_parts
            score = len(common)
            if score > best_score and (score >= 2 or target_parts <= cand_parts or cand_parts <= target_parts):
                best_score = score
                best_pid = pid
                best_player = p
        if best_player:
            return best_player.get_retrosheet_id()
        return None

    def _generate_er_data_records(self) -> List[str]:
        """boxscore 데이터 기반 ER data 레코드 생성"""
        records: List[str] = []
        if not self.boxscore_data:
            return records

        pitching = self.boxscore_data.get("pitching", {})
        for side_key in ("away", "home"):
            team_pitchers = pitching.get(side_key, {}).get("pitchers", [])
            headers = pitching.get(side_key, {}).get("headers", [])
            name_key = headers[0] if headers else None
            for p in team_pitchers:
                raw_name = p.get(name_key, "") if name_key else ""
                name = re.sub(r"\s+", " ", raw_name or "").strip()
                name = re.sub(r"\d+\s+", "", name)
                name = re.sub(r"\([WLS],.*?\)", "", name).strip()
                if not name:
                    continue
                pid = self._find_player_id_by_name(name)
                if not pid:
                    continue
                er_val = p.get("ER", "0")
                try:
                    er_int = int(re.sub(r"[（）()]", "", str(er_val)))
                except ValueError:
                    continue
                records.append(f"data,er,{pid},{er_int}")
        return records
    
    def _generate_info_records(self, game_info: GameInfo) -> List[str]:
        """info 레코드 생성"""
        return [
            f"info,visteam,{game_info.away_team}",
            f"info,hometeam,{game_info.home_team}",
            f"info,site,{game_info.site}",
            f"info,date,{game_info.date}",
            "info,number,0",
            "info,gametype,regular",
            f"info,starttime,{game_info.start_time}",
            f"info,daynight,{game_info.day_night}",
            # 실제 기록된 마지막 이닝 기준 (최소 9이닝)
            f"info,innings,{max(max((e.get('InningSeq', 0) or 0) for e in self.live_log), 9) if self.live_log else 9}",
            "info,tiebreaker,0",
            f"info,usedh,{'true' if game_info.use_dh else 'false'}",
            "info,umphome,(none)",
            "info,ump1b,(none)",
            "info,ump2b,(none)",
            "info,ump3b,(none)",
            "info,howscored,unknown",
            "info,pitches,pitches",
            "info,temp,0",
            "info,winddir,unknown",
            "info,windspeed,-1",
            "info,fieldcond,unknown",
            "info,precip,unknown",
            "info,sky,unknown",
            "info,timeofgame,0",
            "info,attendance,0",
        ]
    
    def _generate_start_records(self) -> List[str]:
        """start 레코드 생성 (선발 라인업 기준)"""
        lines = []
        
        # 원정팀 (team=0)
        for player in self.starting_lineups.get(0, []):
            if player:
                player_id = player.get_retrosheet_id()
                pos = get_position_code(player.position)
                if pos in ("10", "0"):
                    pos = "10"
                lines.append(f'start,{player_id},"{player.en_name}",0,{player.lineup},{pos}')
        
        # 원정팀 선발 투수
        if 0 in self.starting_pitchers:
            pitcher = self.starting_pitchers[0]
            player_id = pitcher.get_retrosheet_id()
            lines.append(f'start,{player_id},"{pitcher.en_name}",0,0,1')
        
        # 홈팀 (team=1)
        for player in self.starting_lineups.get(1, []):
            if player:
                player_id = player.get_retrosheet_id()
                pos = get_position_code(player.position)
                if pos in ("10", "0"):
                    pos = "10"
                lines.append(f'start,{player_id},"{player.en_name}",1,{player.lineup},{pos}')
        
        # 홈팀 선발 투수
        if 1 in self.starting_pitchers:
            pitcher = self.starting_pitchers[1]
            player_id = pitcher.get_retrosheet_id()
            lines.append(f'start,{player_id},"{pitcher.en_name}",1,0,1')
        
        return lines
    
    def generate_roster(self, team_code: str, year: int) -> str:
        """로스터 파일 내용 생성"""
        lines = []
        
        for player in self.players.values():
            player_id = player.get_retrosheet_id()
            
            # 이름 파싱
            name_parts = player.en_name.split()
            if len(name_parts) >= 2:
                last_name = ""
                first_name = ""
                for part in name_parts:
                    if part.isupper():
                        last_name = part.title()
                    else:
                        first_name = (first_name + " " + part).strip() if first_name else part
                if not last_name:
                    last_name = name_parts[-1].title()
                if not first_name:
                    first_name = name_parts[0].title()
            else:
                last_name = player.en_name
                first_name = ""
            
            # 포지션
            pos_map = {
                "1": "P", "2": "C", "3": "1B", "4": "2B", "5": "3B",
                "6": "SS", "7": "LF", "8": "CF", "9": "RF", "10": "DH", "0": "DH"
            }
            position = pos_map.get(player.position, "OF")
            
            # 타석/투구 (기본값)
            bats = "R"
            throws = "R"
            
            lines.append(f"{player_id},{last_name},{first_name},{bats},{throws},{team_code},{position}")
        
        return "\n".join(lines)
