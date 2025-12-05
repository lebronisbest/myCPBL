"""
상수 및 매핑 테이블
"""

# CPBL 팀 코드 매핑 (레트로시트 스타일 3글자 코드)
CPBL_TEAMS = {
    "統一7-ELEVEn獅": "UNI",
    "統一獅": "UNI",
    "U-Lions": "UNI",
    "中信兄弟": "CTB",
    "兄弟": "CTB",
    "Brothers": "CTB",
    "樂天桃猿": "RAK",
    "桃猿": "RAK",
    "Rakuten": "RAK",
    "富邦悍將": "FUB",
    "悍將": "FUB",
    "Fubon": "FUB",
    "Guardians": "FUB",
    "GUARDIANS": "FUB",
    "味全龍": "WCH",
    "龍": "WCH",
    "Dragons": "WCH",
    "DRAGONS": "WCH",
    "台鋼雄鷹": "TSG",
    "雄鷹": "TSG",
    "Hawks": "TSG",
}

# 수비 포지션 코드
POSITION_MAP = {
    "1": "1",   # Pitcher
    "2": "2",   # Catcher
    "3": "3",   # 1B
    "4": "4",   # 2B
    "5": "5",   # 3B
    "6": "6",   # SS
    "7": "7",   # LF
    "8": "8",   # CF
    "9": "9",   # RF
    "10": "10", # DH
    "0": "10",  # DH (alternate)
    "D": "10",
    "DH": "10",
    "P": "1",
    "C": "2",
    "1B": "3",
    "2B": "4",
    "3B": "5",
    "SS": "6",
    "LF": "7",
    "CF": "8",
    "RF": "9",
}

# 포지션 번호 -> 약어
POSITION_ABBREV = {
    "1": "P",
    "2": "C",
    "3": "1B",
    "4": "2B",
    "5": "3B",
    "6": "SS",
    "7": "LF",
    "8": "CF",
    "9": "RF",
    "10": "DH",
}

# hit_location -> 방향 추정 수비수
HIT_LOCATION_FIELDER = {
    "FL": "7",  # Fly Left
    "FM": "8",  # Fly Middle
    "FR": "9",  # Fly Right
    "GL": "5",  # Ground Left (3B side)
    "GM": "4",  # Ground Middle (2B/SS)
    "GR": "3",  # Ground Right (1B side)
    "L": "7",   # Line drive Left
    "P": "4",   # Pop fly (infield)
}


def get_team_code(team_name: str) -> str:
    """팀 이름에서 3글자 코드 추출"""
    for name, code in CPBL_TEAMS.items():
        if name in team_name or team_name in name:
            return code
    return "CPB"  # 기본값


def get_position_code(position: str) -> str:
    """포지션 문자열을 숫자 코드로 변환"""
    return POSITION_MAP.get(position, position)


def get_fielder_from_location(hit_location: str) -> str:
    """hit_location에서 예상 수비수 추출"""
    if not hit_location:
        return ""
    return HIT_LOCATION_FIELDER.get(hit_location, "")

