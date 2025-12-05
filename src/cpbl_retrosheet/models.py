"""
데이터 모델 정의
"""

from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class Player:
    """선수 정보"""
    acnt: str  # 선수 계정 ID
    name: str  # 이름 (중국어)
    en_name: str  # 영문 이름
    uniform_no: str  # 등번호
    position: str  # 수비 포지션 (1-9, 10=DH)
    lineup: int  # 타순 (0=투수)
    team: int  # 0=원정, 1=홈
    
    def get_retrosheet_id(self) -> str:
        """레트로시트 스타일 선수 ID 생성 (성4글자 + 이름1글자 + 3자리 숫자)"""
        import re
        
        parts = self.en_name.split()
        if len(parts) >= 2:
            last_name = ""
            first_name = ""
            for part in parts:
                if part.isupper() or (len(part) > 1 and part[0].isupper() and part[1:].islower()):
                    if not last_name:
                        last_name = part
                    else:
                        first_name = part
                        break
                else:
                    first_name = part
            
            if not last_name:
                last_name = parts[-1]
            if not first_name:
                first_name = parts[0] if parts[0] != last_name else "X"
        else:
            last_name = self.en_name
            first_name = "X"
        
        last_name = re.sub(r'[^a-zA-Z]', '', last_name).lower()
        first_name = re.sub(r'[^a-zA-Z]', '', first_name).lower()
        
        last_part = (last_name[:4] if len(last_name) >= 4 else last_name.ljust(4, 'x'))
        first_part = first_name[0] if first_name else 'x'
        num_part = self.acnt[-3:] if self.acnt else "001"
        
        return f"{last_part}{first_part}{num_part}"


@dataclass
class GameState:
    """경기 상태 추적"""
    inning: int = 1
    half: int = 0  # 0=초(원정 공격), 1=말(홈 공격)
    outs: int = 0
    runners: Dict[int, str] = field(default_factory=dict)  # base(1,2,3) -> player_id
    home_score: int = 0
    away_score: int = 0
    
    # 자책점 계산을 위한 상태
    error_in_inning: bool = False  # 이닝 내 실책 발생 여부
    outs_at_error: int = 0  # 실책 발생 시점의 아웃 카운트
    hypothetical_outs: int = 0  # 실책 없었을 때의 가상 아웃 카운트
    runners_would_be: Dict[int, str] = field(default_factory=dict)  # 실책 없었을 때의 가상 주자 상태
    runners_on_error_advance: set = field(default_factory=set)  # 실책으로 추가 진루한 주자들의 ID
    runner_origin_error: set = field(default_factory=set)  # 실책으로 출루한 주자 ID
    
    def clear_bases(self) -> None:
        """이닝 종료 시 주자 클리어"""
        self.runners.clear()
        self.outs = 0
        # 이닝 종료 시 실책 상태도 초기화
        self.error_in_inning = False
        self.outs_at_error = 0
        self.hypothetical_outs = 0
        self.runners_would_be.clear()
        self.runners_on_error_advance.clear()
        self.runner_origin_error.clear()
    
    def add_out(self, count: int = 1) -> bool:
        """아웃 추가, 3아웃이면 True 반환"""
        self.outs += count
        # 실책이 발생한 이닝에서는 가상 아웃도 증가
        if self.error_in_inning:
            self.hypothetical_outs += count
        if self.outs >= 3:
            self.clear_bases()
            return True
        return False
    
    def set_runner(self, base: int, player_id: Optional[str]) -> None:
        """주자 설정 (None이면 제거)"""
        if player_id is None:
            self.runners.pop(base, None)
        else:
            self.runners[base] = player_id
    
    def advance_runner(self, from_base: int, to_base: int) -> Optional[str]:
        """주자 진루, 홈이면 득점 처리"""
        player_id = self.runners.pop(from_base, None)
        if player_id and to_base < 4:  # 1, 2, 3루
            self.runners[to_base] = player_id
        return player_id
    
    def record_error(self, would_be_out: bool = True) -> None:
        """실책 발생 기록
        
        Args:
            would_be_out: 실책이 없었다면 아웃이 되었을 상황인지
        """
        if not self.error_in_inning:
            self.error_in_inning = True
            self.outs_at_error = self.outs
            self.hypothetical_outs = self.outs
            # 현재 주자 상태를 가상 상태로 복사
            self.runners_would_be = dict(self.runners)
        
        # 실책이 없었다면 아웃이었을 상황이면 가상 아웃 증가
        if would_be_out:
            self.hypothetical_outs += 1
    
    def is_unearned_run(self, runner_id: Optional[str] = None) -> bool:
        """현재 득점이 비자책점인지 판단
        
        Args:
            runner_id: 득점하는 주자의 ID (None이면 일반 판단)
        
        Returns:
            비자책점이면 True
        
        비자책점 조건:
        1. 실책이 발생한 후, 실책 없이 3아웃이 되었을 상황이면 비자책점
        2. 실책으로 인해 추가 진루한 주자가 득점하면 비자책점
        """
        if not self.error_in_inning:
            return False
        
        # 조건 1: 실책 없었을 때의 가상 아웃이 3 이상이면 비자책점
        if self.hypothetical_outs >= 3:
            return True
        
        # 조건 2: 실책으로 추가 진루한 주자가 득점하면 비자책점
        if runner_id and runner_id in self.runners_on_error_advance:
            return True
        
        return False
    
    def mark_runner_error_origin(self, runner_id: str) -> None:
        """실책으로 베이스에 있게 된 주자 표시"""
        if runner_id:
            self.runner_origin_error.add(runner_id)
    
    def mark_runner_error_advance(self, runner_id: str) -> None:
        """주자가 실책으로 인해 추가 진루했음을 기록"""
        self.runners_on_error_advance.add(runner_id)


@dataclass
class ContentMapping:
    """content_mapping.csv의 매핑 정보"""
    content: str
    en: str
    event_group: str  # no_play, pa_play, runner_play, substitution, game_end
    play_type: str  # strikeout, walk, single, fielders_choice, etc.
    sub_type: str  # pitcher_change, pinch_hitter, etc.
    hit_location: str  # FL, FM, FR, GL, GM, GR, L, P, etc.
    
    # 수비수 순서 (fielding sequence)
    fs1: str
    fs2: str
    fs3: str
    fs4: str
    
    # 주자 이동 (runner advance) - 직관적인 변수명 사용
    # batter = 타자 (from="B")
    # runner_1b = 1루 주자 (from="1")
    # runner_2b = 2루 주자 (from="2")
    # runner_3b = 3루 주자 (from="3")
    batter_from: str  # "B" (batter)
    batter_to: str    # "1", "2", "3", "H"
    batter_out: bool
    
    runner_1b_from: str  # "1" (1st base runner)
    runner_1b_to: str    # "2", "3", "H"
    runner_1b_out: bool
    
    runner_2b_from: str  # "2" (2nd base runner)
    runner_2b_to: str    # "3", "H"
    runner_2b_out: bool
    
    runner_3b_from: str  # "3" (3rd base runner)
    runner_3b_to: str    # "H"
    runner_3b_out: bool
    
    # 에러 포지션
    err1_pos: str
    err2_pos: str
    err3_pos: str
    
    # 추가 플래그
    is_double_play: bool = False
    is_sacrifice: bool = False
    
    @property
    def fielders(self) -> list[str]:
        """유효한 수비수 리스트"""
        return [f for f in [self.fs1, self.fs2, self.fs3, self.fs4] if f]
    
    @property
    def errors(self) -> list[str]:
        """유효한 에러 포지션 리스트"""
        return [e for e in [self.err1_pos, self.err2_pos, self.err3_pos] if e]
    
    @property
    def is_batter_out(self) -> bool:
        """타자 아웃 여부"""
        return self.batter_out and self.batter_from == "B"
    
    @property
    def batter_advance(self) -> str:
        """타자 진루 베이스 (아웃이면 빈 문자열)"""
        if self.batter_from == "B" and not self.batter_out:
            return self.batter_to
        return ""
    
    @property
    def is_fielders_choice(self) -> bool:
        """야수 선택 여부"""
        return self.play_type == "fielders_choice"
    
    @property
    def is_interference(self) -> bool:
        """수비 방해 여부"""
        return self.play_type == "interference"


@dataclass
class GameInfo:
    """경기 메타 정보"""
    game_id: str
    date: str  # YYYY/MM/DD
    away_team: str  # 3글자 코드
    home_team: str  # 3글자 코드
    site: str = "TPE01"
    start_time: str = "6:35PM"
    day_night: str = "night"
    use_dh: bool = True
    
    @classmethod
    def from_boxscore(cls, boxscore: dict, year: int, game_num: int) -> "GameInfo":
        """boxscore JSON에서 GameInfo 생성"""
        from .constants import get_team_code
        
        away_team = get_team_code(boxscore.get("away_team", ""))
        home_team = get_team_code(boxscore.get("home_team", ""))
        
        # 날짜 파싱
        game_date = boxscore.get("game_date", "")
        if game_date:
            # 예: "2025-03-29" -> "2025/03/29"
            date = game_date.replace("-", "/")
        else:
            date = f"{year}/01/01"
        
        # 게임 ID 생성
        date_compact = date.replace("/", "")
        game_id = f"{home_team}{date_compact}0"
        
        return cls(
            game_id=game_id,
            date=date,
            away_team=away_team,
            home_team=home_team,
        )
