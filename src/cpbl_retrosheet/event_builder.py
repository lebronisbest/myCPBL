"""
Retrosheet 이벤트 코드 생성

레트로시트 이벤트 코드 형식:
- 플라이아웃: 7/F (좌익수 플라이), 9/F (우익수 플라이)
- 땅볼아웃: 63/G (유격수→1루), 43/G (2루수→1루)
- 삼진: K
- 볼넷: W
- 안타: S7 (좌전안타), D8 (중전2루타)
- 홈런: HR
- 병살: 64(1)3/GDP
- 도루: SB2, SB3, SBH
- 도루실패: CS2(24), CS3(25)
"""

from typing import Optional, Dict, TYPE_CHECKING
from .models import ContentMapping
from .constants import get_fielder_from_location

if TYPE_CHECKING:
    from .models import GameState


def build_event_code(
    mapping: Optional[ContentMapping],
    content: str,
    batting_action: str = "",
    runners: Optional[Dict[int, str]] = None,
    game_state: Optional["GameState"] = None
) -> str:
    """
    ContentMapping에서 Retrosheet 이벤트 코드 생성
    
    Args:
        mapping: ContentMapping 객체 (없으면 content 텍스트 분석)
        content: 원본 content 텍스트
        batting_action: BattingActionName 필드 값
        runners: 현재 주자 상태 {1: player_id, 2: player_id, 3: player_id}
        game_state: 경기 상태 (실책 추적용)
        
    Returns:
        Retrosheet 이벤트 코드 문자열
    """
    if runners is None:
        runners = {}
    
    if not mapping:
        return _analyze_content_fallback(content, batting_action)
    
    event_group = mapping.event_group
    pa_like_types = {
        "fielders_choice", "walk", "hit_by_pitch", "strikeout",
        "single", "double", "triple", "home_run",
        "sacrifice_fly", "sacrifice_bunt",
        "ground_out", "fly_out", "pop_out", "line_out",
        "error", "interference",
    }
    runner_only_types = {"caught_stealing", "stolen_base", "pickoff", "wild_pitch", "passed_ball", "foul_error"}
    if event_group == "runner_play" and (mapping.play_type in pa_like_types or (mapping.play_type and mapping.play_type not in runner_only_types) or mapping.is_batter_out):
        event_group = "pa_play"
    
    # === no_play ===
    if event_group == "no_play":
        # no_play로 분류되었지만 실제로는 플레이인 경우 체크
        if "四壞" in content or "保送" in content:
            return "W"
        if "觸身" in content:
            return "HP"
        return "NP"
    
    # === runner_play (도루, 견제 등) ===
    if event_group == "runner_play":
        return _build_runner_play_event(mapping, content)
    
    # === substitution ===
    if event_group == "substitution":
        return "NP"
    
    # === game_end ===
    if event_group == "game_end":
        return "NP"
    
    # === pa_play (타석 완료 이벤트) ===
    return _build_pa_play_event(mapping, content, runners, game_state)


def _build_runner_play_event(mapping: ContentMapping, content: str) -> str:
    """주자 플레이 이벤트 코드 생성 (mapping 기반)"""
    
    play_type = mapping.play_type
    
    # 파울플라이 실책 등 타석이 이어지는 수비 실책
    if play_type == "foul_error":
        error_pos = mapping.errors[0] if mapping.errors else ""
        return f"FLE{error_pos}" if error_pos else "FLE"
    
    # 도루 실패 (Caught Stealing)
    if play_type == "caught_stealing":
        # 1루 주자 도루 실패
        if mapping.runner_1b_out and mapping.runner_1b_from == "1":
            return "CS2(24)"
        # 2루 주자 도루 실패
        if mapping.runner_2b_out and mapping.runner_2b_from == "2":
            return "CS3(25)"
        # 3루 주자 도루 실패
        if mapping.runner_3b_out and mapping.runner_3b_from == "3":
            return "CSH(25)"
        return "CS2(24)"  # 기본값
    
    # 도루 성공
    if play_type == "stolen_base":
        # 1루 주자 도루 성공
        if mapping.runner_1b_from == "1":
            # 도루 후 실책으로 추가 진루 (1→2→3 또는 1→2→H)
            if mapping.runner_1b_to in ("3", "H") and mapping.err1_pos:
                # 1루 주자가 도루 후 실책으로 추가 진루: SB2.1-3(E4)
                error_suffix = f".1-{mapping.runner_1b_to}(E{mapping.err1_pos})"
                return f"SB2{error_suffix}"
            elif mapping.runner_1b_to == "2":
                return "SB2"
            else:
                return "SB2"  # 기본값
        # 2루 주자 도루 성공
        if mapping.runner_2b_from == "2":
            if mapping.runner_2b_to == "H" and mapping.err1_pos:
                # 도루 후 실책으로 홈 득점: SB3.2-H(E4)
                return f"SB3.2-H(E{mapping.err1_pos})"
            elif mapping.runner_2b_to == "3":
                return "SB3"
        # 3루 주자 도루 성공
        if mapping.runner_3b_from == "3" and mapping.runner_3b_to == "H":
            return "SBH"
        return "SB2"  # 기본값
    
    # 견제
    if play_type == "pickoff":
        # 아웃 관련 표현이 없으면 시도만 한 것으로 간주
        if ("出局" not in content) and ("刺殺" not in content):
            return "NP"
        # 견제 아웃인 경우만 기록
        if mapping.runner_1b_out:
            return "PO1(13)"
        elif mapping.runner_2b_out:
            return "PO2(14)"
        elif mapping.runner_3b_out:
            return "PO3(15)"
        # 견제 시도만 하고 아웃 아니면 NP (기록 안 함)
        return "NP"
    
    # 폭투
    if play_type == "wild_pitch":
        advances = _build_wp_pb_advances(mapping)
        # 특정 케이스(UR 플래그)에서 비자책 표시 추가
        if mapping.errors and mapping.errors[0].upper() == "UR":
            advances = [adv + "(UR)" if adv.endswith("H") else adv for adv in advances]
        if advances:
            return f"WP.{';'.join(advances)}"
        return "WP"
    
    # 패스트볼 (포일)
    if play_type == "passed_ball":
        advances = _build_wp_pb_advances(mapping)
        if mapping.errors and mapping.errors[0].upper() == "UR":
            advances = [adv + "(UR)" if adv.endswith("H") else adv for adv in advances]
        if advances:
            return f"PB.{';'.join(advances)}"
        return "PB"
    
    return "NP"


def _build_wp_pb_advances(mapping: ContentMapping) -> list[str]:
    """WP/PB 이벤트의 주자 진루 문자열 생성"""
    advances = []
    
    # 3루 주자 → 홈
    if mapping.runner_3b_from == "3" and mapping.runner_3b_to == "H":
        advances.append("3-H")
    
    # 2루 주자 → 3루
    if mapping.runner_2b_from == "2" and mapping.runner_2b_to == "3":
        advances.append("2-3")
    
    # 1루 주자 → 2루
    if mapping.runner_1b_from == "1" and mapping.runner_1b_to == "2":
        advances.append("1-2")
    
    return advances


def _build_pa_play_event(mapping: ContentMapping, content: str, runners: Dict[int, str], game_state: Optional["GameState"] = None) -> str:
    """타석 완료 이벤트 코드 생성"""
    
    fs_list = mapping.fielders
    hit_loc = mapping.hit_location
    play_type = mapping.play_type

    # 잘못 매핑된 사구 텍스트(觸身死球)가 볼넷으로 들어온 경우 보정
    if play_type == "walk" and "觸身死球" in content:
        play_type = "hit_by_pitch"
    
    # 주자 아웃 체크
    runner1_out = mapping.runner_1b_out and mapping.runner_1b_from == "1"
    runner2_out = mapping.runner_2b_out and mapping.runner_2b_from == "2"
    
    # === play_type 기반 처리 (우선) ===
    if play_type:
        # 볼넷/사구
        if play_type == "walk":
            return _build_walk_event(mapping, runners, game_state)
        if play_type == "hit_by_pitch":
            return _build_hbp_event(mapping, runners, game_state)

    # 야수 선택: 주자 진루/포스 정보가 있을 때만 FC로 처리, 없으면 일반 아웃으로 간주
    if play_type == "fielders_choice":
        has_runner_info = (
            mapping.runner_1b_from or mapping.runner_2b_from or mapping.runner_3b_from
            or mapping.runner_1b_to or mapping.runner_2b_to or mapping.runner_3b_to
            or mapping.runner_1b_out or mapping.runner_2b_out or mapping.runner_3b_out
        )
        if has_runner_info:
            return _build_fielders_choice_event(mapping, fs_list, runners, game_state)
        # 주자 정보가 없으면 단순 땅볼/내야 아웃으로 처리 (fs가 없으면 4-3 가정)
        base_event = ""
        if fs_list:
            if len(fs_list) > 1:
                base_event = f"{''.join(fs_list)}/G"
            else:
                base_event = f"{fs_list[0]}3/G" if fs_list[0] != "3" else "3/G"
        else:
            base_event = "43/G"
        return base_event

    # 수비 방해 (interference)
    if play_type == "interference":
        return _build_interference_event(mapping, runners)
    
    # 삼진
    if play_type == "strikeout":
        # 삼진 + 도루 실패 복합 이벤트 처리
        if mapping.runner_1b_out and mapping.runner_1b_from == "1" and 1 in runners:
            # Retrosheet 표준에 따라 K+CS2(24) 유지
            return "K+CS2(24)"  # 삼진 + 1루 주자 도루 실패
        if mapping.runner_2b_out and mapping.runner_2b_from == "2" and 2 in runners:
            return "K+CS3(25)"  # 삼진 + 2루 주자 도루 실패
        return "K"
    
    # 안타류
    if play_type in ("single", "double", "triple", "home_run"):
        return _build_hit_event(mapping, fs_list, hit_loc, runners, game_state)
    
    # 희생 플라이/번트
    if play_type == "sacrifice_fly":
        return _build_sacrifice_fly_event(mapping, fs_list, hit_loc, runners, game_state)
    if play_type == "sacrifice_bunt":
        return _build_sacrifice_bunt_event(mapping, fs_list, runners, game_state)
    
    # 아웃류
    if play_type in ("ground_out", "fly_out", "pop_out", "line_out"):
        return _build_batter_out_event(mapping, content, fs_list, hit_loc, runner1_out, runner2_out, runners, game_state)
    
    # 실책 출루
    if play_type == "error":
        error_code = f"E{mapping.errors[0]}" if mapping.errors else "E"
        # 희생번트 시도 중 실책이면 /SH 추가
        if mapping.is_sacrifice:
            error_code += "/SH"
        # 주자 진루 처리
        advances = _build_runner_advances_with_force_and_ur(mapping, runners, 1, game_state)
        if advances:
            return f"{error_code}.{';'.join(advances)}"
        return error_code
    
    # === Fallback: 기존 로직 ===
    # 타자 아웃
    if mapping.is_batter_out:
        return _build_batter_out_event(mapping, content, fs_list, hit_loc, runner1_out, runner2_out, runners, game_state)
    
    # 볼넷/사구 (content 기반)
    if "四壞" in content or "保送" in content or "walk" in content.lower():
        return _build_walk_event(mapping, runners, game_state)
    if "觸身" in content or "hit by pitch" in content.lower():
        return _build_hbp_event(mapping, runners, game_state)
    
    # 야수 선택 (content 기반)
    if "趁傳上壘" in content and mapping.batter_advance and (runner1_out or runner2_out):
        return _build_fielders_choice_event(mapping, fs_list, runners, game_state)
    
    # 안타
    if mapping.batter_advance:
        return _build_hit_event(mapping, fs_list, hit_loc, runners, game_state)
    
    # 실책
    if mapping.errors:
        return f"E{mapping.errors[0]}"
    
    # Fallback
    return _analyze_content_fallback(content, "")


def _build_batter_out_event(
    mapping: ContentMapping,
    content: str,
    fs_list: list[str],
    hit_loc: str,
    runner1_out: bool,
    runner2_out: bool,
    runners: Dict[int, str],
    game_state: Optional["GameState"] = None
) -> str:
    """타자 아웃 이벤트 코드 생성"""
    
    base_event = ""
    
    # 병살 체크 먼저! (is_double_play 플래그 또는 주자 아웃)
    if mapping.is_double_play or (runner1_out and mapping.is_batter_out):
        # 병살타: 주자 아웃 + 타자 아웃
        if len(fs_list) >= 3:
            # 예: 6-4-3 병살 -> 64(1)3/GDP (6→4로 1루 주자 아웃, 4→3으로 타자 아웃)
            return f"{fs_list[0]}{fs_list[1]}(1){fs_list[2]}/GDP"
        elif len(fs_list) >= 2:
            # 예: 5-4 병살 -> 54(1)/GDP (5→4로 1루 주자 아웃, 타자도 아웃)
            # 또는 4-3 병살 -> 4(1)3/GDP
            return f"{fs_list[0]}(1){fs_list[1]}/GDP"
        else:
            # fs가 부족하면 기본 병살 형식
            return "64(1)3/GDP"
    
    # 삼진 (fs가 없거나 2-3 시퀀스)
    if not fs_list or (len(fs_list) == 2 and fs_list[0] == "2" and fs_list[1] == "3"):
        if "三振" in content or "strikeout" in content.lower() or not hit_loc:
            return "K"
    
    # 플라이/라인드라이브 아웃
    if hit_loc:
        loc_type = hit_loc[0] if hit_loc else ""
        
        if loc_type in ("F", "L"):
            if fs_list:
                base_event = f"{fs_list[0]}/F"
            else:
                base_event = "99/F"  # fs1 없으면 99 (테스트용)
        
        elif loc_type == "P":
            if fs_list:
                base_event = f"{fs_list[0]}/P"
            else:
                base_event = "99/P"  # fs1 없으면 99 (테스트용)
        
        elif loc_type == "G":
            if len(fs_list) >= 2:
                base_event = f"{''.join(fs_list)}/G"
            elif fs_list:
                if fs_list[0] != "3":
                    base_event = f"{fs_list[0]}3/G"
                else:
                    base_event = "3/G"
            else:
                base_event = "99/G"  # fs1 없으면 99 (테스트용)
    
    # hit_loc이 없는 경우 fs로 판단
    if not base_event:
        if fs_list:
            if len(fs_list) >= 2:
                base_event = f"{''.join(fs_list)}/G"
            else:
                fielder = fs_list[0]
                if fielder in ("7", "8", "9"):
                    base_event = f"{fielder}/F"
                else:
                    base_event = f"{fielder}3/G" if fielder != "3" else "3/G"
        else:
            base_event = "99/G"  # fs1 없으면 99 (테스트용)
    
    # 태그업 진루 처리 (타자 아웃 시 주자 진루)
    advances = _build_runner_advances_with_ur(mapping, runners, game_state)
    if advances:
        return f"{base_event}.{';'.join(advances)}"
    
    return base_event


def _build_fielders_choice_event(mapping: ContentMapping, fs_list: list[str], runners: Dict[int, str], game_state: Optional["GameState"] = None) -> str:
    """야수 선택 이벤트 코드 생성 (타자 출루 + 주자 아웃)

    Retrosheet 형식: FC/G{fielder}.{runner}X{dest}({fielders});B-1
    예: FC/G6.1X2(64);B-1 = FC, 1루 주자 2루에서 아웃 (6-4), 타자 1루 출루
    """

    # 기본 이벤트: FC/G{fielder}
    if fs_list:
        base_event = f"FC/G{fs_list[0]}"
    else:
        base_event = "FC/G"
    
    # 에러 정보 확인
    error_pos = mapping.errors[0] if mapping.errors else None
    
    # 비자책점 여부 확인
    is_unearned = game_state.is_unearned_run() if game_state else False
    
    # 주자 진루/아웃 정보
    advances = []
    
    # 3루 주자
    if mapping.runner_3b_from == "3" and mapping.runner_3b_to and 3 in runners:
        if mapping.runner_3b_out:
            fielder_seq = "".join(fs_list) if fs_list else ""
            advances.append(f"3X{mapping.runner_3b_to}({fielder_seq})" if fielder_seq else f"3X{mapping.runner_3b_to}")
        else:
            # 에러로 인한 진루인 경우
            ur_suffix = "(UR)" if is_unearned and mapping.runner_3b_to == "H" else ""
            if error_pos:
                advances.append(f"3-{mapping.runner_3b_to}(E{error_pos}){ur_suffix}")
            else:
                advances.append(f"3-{mapping.runner_3b_to}{ur_suffix}")
    
    # 2루 주자
    if mapping.runner_2b_from == "2" and mapping.runner_2b_to and 2 in runners:
        if mapping.runner_2b_out:
            fielder_seq = "".join(fs_list) if fs_list else ""
            advances.append(f"2X{mapping.runner_2b_to}({fielder_seq})" if fielder_seq else f"2X{mapping.runner_2b_to}")
        else:
            ur_suffix = "(UR)" if is_unearned and mapping.runner_2b_to == "H" else ""
            if error_pos:
                advances.append(f"2-{mapping.runner_2b_to}(E{error_pos}){ur_suffix}")
            else:
                advances.append(f"2-{mapping.runner_2b_to}{ur_suffix}")
    
    # 1루 주자
    if mapping.runner_1b_from == "1" and 1 in runners:
        if mapping.runner_1b_out:
            out_dest = mapping.runner_1b_to or "2"
            fielder_seq = "".join(fs_list) if fs_list else ""
            advances.append(f"1X{out_dest}({fielder_seq})" if fielder_seq else f"1X{out_dest}")
        elif mapping.runner_1b_to:
            # 에러로 인한 진루인 경우
            ur_suffix = "(UR)" if is_unearned and mapping.runner_1b_to == "H" else ""
            if error_pos:
                advances.append(f"1-{mapping.runner_1b_to}(E{error_pos}){ur_suffix}")
            else:
                advances.append(f"1-{mapping.runner_1b_to}{ur_suffix}")
    
    # 타자 진루 추가 (B-1) - FC는 타자가 1루 출루가 이미 내포되어 있으므로 생략
    # advances.append("B-1")
    
    # 진루 순서 정렬: 아웃이 먼저, 진루가 나중 (1X2 → 2-3)
    # cwbox 검증을 위해 아웃 이벤트를 먼저 처리
    def advance_sort_key(adv: str) -> int:
        if "X" in adv:  # 아웃 이벤트 먼저
            return 0
        else:  # 진루 이벤트 나중
            return 1
    advances.sort(key=advance_sort_key)
    
    if advances:
        return f"{base_event}.{';'.join(advances)}"
    return base_event


def _build_hit_event(mapping: ContentMapping, fs_list: list[str], hit_loc: str, runners: Dict[int, str], game_state: Optional["GameState"] = None) -> str:
    """안타 이벤트 코드 생성"""
    
    # 수비수 결정
    fielder = ""
    if fs_list:
        fielder = fs_list[0]
    elif hit_loc:
        fielder = get_fielder_from_location(hit_loc)
    
    # 기본 안타 코드 - play_type에 따라 결정
    play_type = mapping.play_type
    advance = mapping.batter_advance
    error_pos = mapping.errors[0] if mapping.errors else None
    
    # play_type이 명시적으로 지정된 경우 그에 따름
    if play_type == "single":
        base_event = f"S{fielder}" if fielder else "S"
        base_batter_to = 1  # 안타는 기본 1루
    elif play_type == "double":
        base_event = f"D{fielder}" if fielder else "D"
        base_batter_to = 2
    elif play_type == "triple":
        base_event = f"T{fielder}" if fielder else "T"
        base_batter_to = 3
    elif play_type == "home_run":
        base_event = "HR"
        base_batter_to = 4
    else:
        # play_type이 없으면 batter_advance로 결정
        if advance == "1":
            base_event = f"S{fielder}" if fielder else "S"
            base_batter_to = 1
        elif advance == "2":
            base_event = f"D{fielder}" if fielder else "D"
            base_batter_to = 2
        elif advance == "3":
            base_event = f"T{fielder}" if fielder else "T"
            base_batter_to = 3
        elif advance == "H":
            base_event = "HR"
            base_batter_to = 4
        else:
            base_event = "S"
            base_batter_to = 1
    
    # 실제 타자 도착 베이스 (실책으로 추가 진루 가능)
    actual_batter_to = int(advance) if advance and advance.isdigit() else base_batter_to
    if advance == "H":
        actual_batter_to = 4
    
    # 주자 진루 정보 추가 (실제 주자 상태 확인 + 강제 진루 + UR 표시)
    # 강제 진루 계산은 기본 타자 위치 기준
    runner_advances = _build_runner_advances_with_force_and_ur(mapping, runners, base_batter_to, game_state)
    
    # 주자가 아웃된 경우 /BR 수정자 추가 (Batter Runner - 타자는 출루)
    has_runner_out = any("X" in adv for adv in runner_advances)
    if has_runner_out and base_batter_to == 1:
        # 안타인데 주자가 아웃 -> /BR 추가
        base_event = f"{base_event}/BR"
    
    # 타자 추가 진루 처리 (안타 후 추가 진루 - 실책 또는 중계 플레이 틈)
    # 예: 2루타로 2루 출루 후 3루까지 -> D8.B-3
    # 예: 안타로 1루 출루 후 실책으로 3루까지 -> S9.B-3(E9)
    if actual_batter_to > base_batter_to:
        # 타자가 기본 위치보다 더 진루한 경우
        error_already_shown = any(f"(E{error_pos})" in adv for adv in runner_advances) if error_pos else False
        if error_pos and not error_already_shown:
            # 실책으로 인한 추가 진루
            if actual_batter_to == 4:
                runner_advances.append(f"B-H(E{error_pos})")
            else:
                runner_advances.append(f"B-{actual_batter_to}(E{error_pos})")
        else:
            # 실책 없이 추가 진루 (중계 플레이 틈 등)
            if actual_batter_to == 4:
                runner_advances.append("B-H")
            else:
                runner_advances.append(f"B-{actual_batter_to}")
    
    if runner_advances:
        return f"{base_event}.{';'.join(runner_advances)}"
    return base_event


def _build_runner_advances(mapping: ContentMapping, runners: Dict[int, str]) -> list[str]:
    """
    주자 진루 문자열 리스트 생성 (베이스 역순: 3→2→1)
    실제 주자 상태를 확인해서 유효한 진루만 생성
    
    CSV 구조 (직관적인 변수명):
    - runner_1b = 1루 주자 (runner_1b_from="1")
    - runner_2b = 2루 주자 (runner_2b_from="2")
    - runner_3b = 3루 주자 (runner_3b_from="3")
    
    Args:
        mapping: ContentMapping 객체
        runners: 현재 주자 상태 {1: player_id, 2: player_id, 3: player_id}
    """
    advances = []
    
    # 3루 주자 (가장 먼저 처리)
    if mapping.runner_3b_from == "3" and mapping.runner_3b_to and 3 in runners:
        if mapping.runner_3b_out:
            advances.append(f"3X{mapping.runner_3b_to}")
        else:
            advances.append(f"3-{mapping.runner_3b_to}")
    
    # 2루 주자 - 3루 주자가 아웃되지 않은 경우만 처리
    # 3루 주자가 아웃되면 2루 주자는 3루로 진루할 수 없음
    if mapping.runner_2b_from == "2" and mapping.runner_2b_to and 2 in runners:
        # 3루 주자가 아웃되지 않았는지 확인
        if not (mapping.runner_3b_from == "3" and mapping.runner_3b_out):
            if mapping.runner_2b_out:
                advances.append(f"2X{mapping.runner_2b_to}")
            else:
                advances.append(f"2-{mapping.runner_2b_to}")
    
    # 1루 주자 - 2루 주자가 아웃되지 않은 경우만 처리
    # 2루 주자가 아웃되면 1루 주자는 2루로 진루할 수 없음
    if mapping.runner_1b_from == "1" and mapping.runner_1b_to and 1 in runners:
        # 2루 주자가 아웃되지 않았는지 확인
        if not (mapping.runner_2b_from == "2" and mapping.runner_2b_out):
            if mapping.runner_1b_out:
                advances.append(f"1X{mapping.runner_1b_to}")
            else:
                advances.append(f"1-{mapping.runner_1b_to}")
    
    return advances


def _build_runner_advances_with_ur(mapping: ContentMapping, runners: Dict[int, str], game_state: Optional["GameState"] = None) -> list[str]:
    """
    주자 진루 문자열 리스트 생성 (UR 표시 포함)
    
    Args:
        mapping: ContentMapping 객체
        runners: 현재 주자 상태 {1: player_id, 2: player_id, 3: player_id}
        game_state: 경기 상태 (실책 추적용)
    """
    advances = []
    is_unearned = game_state.is_unearned_run() if game_state else False
    
    # 3루 주자 (가장 먼저 처리)
    if mapping.runner_3b_from == "3" and mapping.runner_3b_to and 3 in runners:
        if mapping.runner_3b_out:
            advances.append(f"3X{mapping.runner_3b_to}")
        else:
            ur_suffix = "(UR)" if is_unearned and mapping.runner_3b_to == "H" else ""
            advances.append(f"3-{mapping.runner_3b_to}{ur_suffix}")
    
    # 2루 주자 - 3루 주자가 아웃되지 않은 경우만 처리
    # 3루 주자가 아웃되면 2루 주자는 3루로 진루할 수 없음
    if mapping.runner_2b_from == "2" and mapping.runner_2b_to and 2 in runners:
        # 3루 주자가 아웃되지 않았는지 확인
        if not (mapping.runner_3b_from == "3" and mapping.runner_3b_out):
            if mapping.runner_2b_out:
                advances.append(f"2X{mapping.runner_2b_to}")
            else:
                ur_suffix = "(UR)" if is_unearned and mapping.runner_2b_to == "H" else ""
                advances.append(f"2-{mapping.runner_2b_to}{ur_suffix}")
    
    # 1루 주자 - 2루 주자가 아웃되지 않은 경우만 처리
    # 2루 주자가 아웃되면 1루 주자는 2루로 진루할 수 없음
    if mapping.runner_1b_from == "1" and mapping.runner_1b_to and 1 in runners:
        # 2루 주자가 아웃되지 않았는지 확인
        if not (mapping.runner_2b_from == "2" and mapping.runner_2b_out):
            if mapping.runner_1b_out:
                advances.append(f"1X{mapping.runner_1b_to}")
            else:
                ur_suffix = "(UR)" if is_unearned and mapping.runner_1b_to == "H" else ""
                advances.append(f"1-{mapping.runner_1b_to}{ur_suffix}")
    
    return advances


def _build_runner_advances_with_force(mapping: ContentMapping, runners: Dict[int, str], batter_to: int) -> list[str]:
    """
    주자 진루 문자열 생성 (강제 진루 포함)
    
    타자가 출루할 때, CSV에 주자 진루 정보가 없더라도
    실제 주자가 있으면 강제 진루를 추가
    
    Args:
        mapping: ContentMapping 객체
        runners: 현재 주자 상태 {1: player_id, 2: player_id, 3: player_id}
        batter_to: 타자가 도착하는 베이스 (1=1루, 2=2루, 3=3루, 4=홈)
    """
    return _build_runner_advances_with_force_and_ur(mapping, runners, batter_to, None)


def _build_runner_advances_with_force_and_ur(mapping: ContentMapping, runners: Dict[int, str], batter_to: int, game_state: Optional["GameState"] = None) -> list[str]:
    """
    주자 진루 문자열 생성 (강제 진루 + UR 표시 포함)
    
    타자가 출루할 때, CSV에 주자 진루 정보가 없더라도
    실제 주자가 있으면 강제 진루를 추가
    
    Args:
        mapping: ContentMapping 객체
        runners: 현재 주자 상태 {1: player_id, 2: player_id, 3: player_id}
        batter_to: 타자가 도착하는 베이스 (1=1루, 2=2루, 3=3루, 4=홈)
        game_state: 경기 상태 (실책 추적용)
    """
    # CSV에서 명시된 진루 정보 수집 (실제 주자가 있는 경우만)
    # 직관적인 변수명: runner_1b = 1루 주자, runner_2b = 2루 주자, runner_3b = 3루 주자
    csv_advances = {}  # {from_base: (to_base, is_out)}
    
    # 1루 주자
    if mapping.runner_1b_from == "1" and mapping.runner_1b_to and 1 in runners:
        csv_advances[1] = (mapping.runner_1b_to, mapping.runner_1b_out)
    
    # 2루 주자
    if mapping.runner_2b_from == "2" and mapping.runner_2b_to and 2 in runners:
        csv_advances[2] = (mapping.runner_2b_to, mapping.runner_2b_out)
    
    # 3루 주자
    if mapping.runner_3b_from == "3" and mapping.runner_3b_to and 3 in runners:
        csv_advances[3] = (mapping.runner_3b_to, mapping.runner_3b_out)
    
    advances = []
    fs_list = mapping.fielders  # 수비수 정보
    
    # 실책 정보 - 주자 득점 시 실책으로 인한 것인지 표시
    error_pos = mapping.errors[0] if mapping.errors else None
    
    # 비자책점 여부 확인 함수 (주자별로 확인)
    def check_unearned(base: int) -> bool:
        """해당 베이스의 주자 득점이 비자책점인지 확인"""
        if not game_state:
            return False
        runner_id = runners.get(base)
        return game_state.is_unearned_run(runner_id)
    
    # 강제 진루 계산: 타자가 들어갈 베이스부터 연쇄적으로 밀어냄
    # CSV 진루 정보가 있더라도, 목표 베이스가 막혀있으면 강제 진루 체인 필요
    force_advances = {}  # {from_base: to_base}
    
    # 타자가 1루로 가는 경우 (단타, 볼넷 등) - 1루 주자는 2루로
    if batter_to == 1 and 1 in runners:
        # 1루 주자의 목표 베이스 확인
        r1_target = csv_advances.get(1, (None, False))[0] if 1 in csv_advances else "2"
        r1_target_num = {"2": 2, "3": 3, "H": 4}.get(r1_target, 2)
        
        # 목표 베이스에 주자가 있는지 확인
        if r1_target_num == 2 and 2 in runners:
            # 2루에 주자가 있으면 2루 주자도 진루해야 함
            if 2 not in csv_advances:
                # CSV에 2루 주자 진루 정보 없음 -> 강제 진루
                if 3 in runners and 3 not in csv_advances:
                    force_advances[3] = "H"
                force_advances[2] = "3"
            force_advances[1] = "2"
        elif 1 not in csv_advances:
            # CSV에 1루 주자 진루 정보 없음 -> 강제 진루
            force_advances[1] = "2"
    
    # 아웃 시 수비수 정보 (없으면 기본값)
    def get_fielders_for_out(to_base: str) -> str:
        if fs_list:
            return "".join(fs_list)
        # 기본값: 목표 베이스에 따라
        if to_base == "2":
            return "4"  # 2루수
        elif to_base == "3":
            return "5"  # 3루수
        elif to_base == "H":
            return "2"  # 포수
        return ""
    
    # 3루 주자 처리 (실제로 3루에 주자가 있을 때만)
    if 3 in runners:
        if 3 in csv_advances:
            to, is_out = csv_advances[3]
            if is_out:
                # 아웃 시 수비수 정보 추가
                fielders = get_fielders_for_out(to)
                advances.append(f"3X{to}({fielders})")
            else:
                ur_suffix = "(UR)" if check_unearned(3) and to == "H" else ""
                advances.append(f"3-{to}{ur_suffix}")
        elif 3 in force_advances:
            ur_suffix = "(UR)" if check_unearned(3) and force_advances[3] == "H" else ""
            advances.append(f"3-{force_advances[3]}{ur_suffix}")
        elif batter_to >= 3:
            # 타자가 3루 이상으로 가면 3루 주자는 무조건 홈
            ur_suffix = "(UR)" if check_unearned(3) else ""
            advances.append(f"3-H{ur_suffix}")
    
    # 2루 주자 처리 (실제로 2루에 주자가 있을 때만)
    if 2 in runners:
        if 2 in csv_advances:
            to, is_out = csv_advances[2]
            if is_out:
                fielders = get_fielders_for_out(to)
                advances.append(f"2X{to}({fielders})")
            else:
                ur_suffix = "(UR)" if check_unearned(2) and to == "H" else ""
                advances.append(f"2-{to}{ur_suffix}")
        elif 2 in force_advances:
            ur_suffix = "(UR)" if check_unearned(2) and force_advances[2] == "H" else ""
            advances.append(f"2-{force_advances[2]}{ur_suffix}")
        elif batter_to >= 2:
            # 타자가 2루 이상으로 가면 2루 주자는 최소 3루로
            advances.append("2-3")
    
    # 1루 주자 처리 (실제로 1루에 주자가 있을 때만)
    if 1 in runners:
        if 1 in csv_advances:
            to, is_out = csv_advances[1]
            if is_out:
                fielders = get_fielders_for_out(to)
                advances.append(f"1X{to}({fielders})")
            else:
                # 목표 베이스에 주자가 있고 그 주자가 진루하지 않으면 스킵
                to_num = {"2": 2, "3": 3}.get(to)
                if to_num and to_num in runners and to_num not in csv_advances and to_num not in force_advances:
                    pass  # 목표 베이스가 막혀있음 - 진루 불가
                else:
                    # 실책으로 인한 득점인 경우 (E{error_pos})(UR) 추가 - 비자책점
                    if to == "H" and error_pos:
                        advances.append(f"1-H(E{error_pos})(UR)")
                    else:
                        ur_suffix = "(UR)" if check_unearned(1) and to == "H" else ""
                        advances.append(f"1-{to}{ur_suffix}")
        elif 1 in force_advances:
            ur_suffix = "(UR)" if check_unearned(1) and force_advances[1] == "H" else ""
            advances.append(f"1-{force_advances[1]}{ur_suffix}")
        elif batter_to >= 2:
            # 타자가 2루 이상으로 가면 1루 주자도 강제 진루
            # 2루타: 1루 주자 → 3루
            # 3루타/홈런: 1루 주자 → 홈
            if batter_to >= 3:
                ur_suffix = "(UR)" if check_unearned(1) else ""
                advances.append(f"1-H{ur_suffix}")
            else:
                advances.append("1-3")
    
    return advances


def _build_walk_event(mapping: ContentMapping, runners: Dict[int, str], game_state: Optional["GameState"] = None) -> str:
    """볼넷 이벤트 코드 생성"""
    # 볼넷은 타자가 1루로 가므로 강제 진루 적용
    advances = _build_runner_advances_with_force_and_ur(mapping, runners, 1, game_state)
    if advances:
        return f"W.{';'.join(advances)}"
    return "W"


def _build_hbp_event(mapping: ContentMapping, runners: Dict[int, str], game_state: Optional["GameState"] = None) -> str:
    """사구 이벤트 코드 생성"""
    # 사구도 타자가 1루로 가므로 강제 진루 적용
    advances = _build_runner_advances_with_force_and_ur(mapping, runners, 1, game_state)
    if advances:
        return f"HP.{';'.join(advances)}"
    return "HP"


def _build_interference_event(mapping: ContentMapping, runners: Dict[int, str]) -> str:
    """수비 방해 이벤트 코드 생성"""
    # C/INT = Catcher's Interference (타자 1루 출루)
    # 주자 아웃이 있으면 해당 정보도 추가
    advances = []
    
    # 1루 주자 아웃
    if mapping.runner_1b_out and mapping.runner_1b_from == "1" and 1 in runners:
        out_base = mapping.runner_1b_to if mapping.runner_1b_to else "2"
        advances.append(f"1X{out_base}")
    
    # 타자 진루
    if mapping.batter_advance:
        advances.append(f"B-{mapping.batter_advance}")
    
    if advances:
        return f"C/INT.{';'.join(advances)}"
    return "C/INT"


def _build_sacrifice_fly_event(mapping: ContentMapping, fs_list: list[str], hit_loc: str, runners: Dict[int, str], game_state: Optional["GameState"] = None) -> str:
    """희생 플라이 이벤트 코드 생성
    
    Retrosheet 형식: {fielder}/SF.{runner advances}
    예: 8/SF.3-H = 중견수 희생 플라이, 3루 주자 득점
    """
    # 수비수 결정
    fielder = ""
    if fs_list:
        fielder = fs_list[0]
    elif hit_loc:
        fielder = get_fielder_from_location(hit_loc)
    if not fielder:
        fielder = "8"  # 기본값: 중견수
    
    base_event = f"{fielder}/SF"
    
    # 주자 진루 (희생 플라이는 보통 3루 주자가 득점)
    advances = _build_runner_advances_with_ur(mapping, runners, game_state)
    
    if advances:
        return f"{base_event}.{';'.join(advances)}"
    return base_event


def _build_sacrifice_bunt_event(mapping: ContentMapping, fs_list: list[str], runners: Dict[int, str], game_state: Optional["GameState"] = None) -> str:
    """희생 번트 이벤트 코드 생성
    
    Retrosheet 형식: {fielders}/SH.{runner advances}
    예: 13/SH.1-2 = 투수-1루수 희생 번트, 1루 주자 2루로
    """
    # 수비수 결정
    if len(fs_list) >= 2:
        fielders = "".join(fs_list[:2])
    elif fs_list:
        fielders = f"{fs_list[0]}3"  # 기본: 수비수 -> 1루수
    else:
        fielders = "13"  # 기본값: 투수-1루수
    
    base_event = f"{fielders}/SH"
    
    # 주자 진루 (희생 번트는 보통 주자를 진루시킴)
    advances = _build_runner_advances_with_ur(mapping, runners, game_state)
    
    if advances:
        return f"{base_event}.{';'.join(advances)}"
    return base_event


def _analyze_content_fallback(content: str, batting_action: str) -> str:
    """Content 텍스트 기반 간단 추론 (매핑 없을 때만 사용)"""
    c = content or ""
    c_lower = c.lower()
    ba_lower = batting_action.lower() if batting_action else ""

    # 삼진 (포수 1루 송구 포함)
    if ("三振" in c) or ("揮棒落空" in c) or ("strikeout" in c_lower):
        return "K"

    # 볼넷
    if ("四壞" in c) or ("保送" in c) or ("四壞球" in c) or ("walk" in c_lower):
        return "W"

    # 사구
    if ("觸身" in c) or ("死球" in c) or ("hit by pitch" in c_lower):
        return "HP"

    # 홈런
    if ("全壘打" in c) or ("全壘" in c) or ("home run" in c_lower):
        return "HR"

    # 명시적 서술이 있는 장타 (문자 인코딩 문제 대비: 유니코드 이스케이프 사용)
    if (("\u4e8c\u58d8\u5b89\u6253" in c) or ("\u4e8c\u58d8\u6253" in c)) and ("\u4e00\u58d8\u8dd1\u8005" in c) and ("\u56de\u672c\u58d8" in c):
        adv_list = ["1-H"]
        if "\u4e8c\u58d8\u8dd1\u8005" in c and (("\u4e0a\u4e09\u58d8" in c) or ("\u9032\u58d8\u4e0a\u4e09\u58d8" in c)):
            adv_list.append("2-3")
        return f"D9.{';'.join(adv_list)}"

    # 흔한 주루 문구가 포함된 장타 (구체적 서술)
    if ("二壘安打" in c or "二壘打" in c) and ("一壘跑者" in c) and ("回本壘" in c):
        adv_list = ["1-H"]
        if "二壘跑者" in c and ("上三壘" in c or "進壘上三壘" in c):
            adv_list.append("2-3")
        return f"D9.{';'.join(adv_list)}"

    # 기본 이벤트/위치 추정
    base_event = ""
    if ("三壘打" in c) or ("三壘安打" in c) or ("triple" in c_lower):
        base_event = "T"
    elif ("二壘打" in c) or ("二壘安打" in c) or ("double" in c_lower):
        base_event = "D"
    elif ("安打" in c) or ("一壘安打" in c) or ("base hit" in c_lower) or ("single" in c_lower):
        base_event = "S"

    # 위치 추정
    if base_event:
        if ("左" in c) or ("left" in c_lower) or ("lf" in ba_lower):
            base_event += "7"
        elif ("中" in c) or ("center" in c_lower) or ("cf" in ba_lower):
            base_event += "8"
        elif ("右" in c) or ("right" in c_lower) or ("rf" in ba_lower):
            base_event += "9"

    # 야수 선택 / 포스 아웃 암시 (타구 종류가 확정되지 않은 경우에만)
    if (not base_event) and (("野手選擇" in c) or ("封殺" in c) or ("趁傳" in c)):
        return "FC/G.1X2"

    # 뜬공/플라이 (안타/아웃 구분 어려우면 플라이 아웃 기본)
    if not base_event and (("飛球" in c) or ("高飛" in c) or ("平飛" in c) or ("fly" in c_lower)):
        if ("左" in c) or ("left" in c_lower) or ("lf" in ba_lower):
            return "7/F"
        if ("中" in c) or ("center" in c_lower) or ("cf" in ba_lower):
            return "8/F"
        if ("右" in c) or ("right" in c_lower) or ("rf" in ba_lower):
            return "9/F"
        return "8/F"

    # 땅볼/내야 아웃
    if not base_event and (("滾地" in c) or ("滾向" in c) or ("內野滾" in c) or ("ground" in c_lower)):
        if ("游擊" in c) or ("遊擊" in c) or ("ss" in ba_lower):
            return "63/G"
        if ("二壘" in c) or ("二壘手" in c) or ("2b" in ba_lower):
            return "43/G"
        if ("三壘" in c) or ("三壘手" in c) or ("3b" in ba_lower):
            return "53/G"
        if ("一壘" in c) or ("一壘手" in c) or ("1b" in ba_lower):
            return "3/G"
        return "63/G"

    # 병살
    if ("雙殺" in c) or ("double play" in c_lower):
        return "GDP"

    # 주루 진루 힌트
    advances = []
    if "一壘跑者" in c:
        if "回本壘" in c:
            advances.append("1-H")
        elif "上三壘" in c:
            advances.append("1-3")
        elif "上二壘" in c:
            advances.append("1-2")
    if "二壘跑者" in c:
        if "回本壘" in c:
            advances.append("2-H")
        elif "上三壘" in c or "進壘上三壘" in c:
            advances.append("2-3")
    if "三壘跑者" in c and "回本壘" in c:
        advances.append("3-H")

    if base_event:
        if advances:
            return f"{base_event}.{';'.join(advances)}"
        return base_event

    return "NP"


def convert_pitch_to_retrosheet(is_strike: str, is_ball: str, content: str) -> str:
    """투구 결과를 레트로시트 코드로 변환"""
    if is_ball == "1":
        return "B"
    elif is_strike == "1":
        if "揮棒落空" in content or "swing" in content.lower():
            return "S"  # Swinging strike
        elif "界外" in content or "foul" in content.lower():
            return "F"  # Foul
        else:
            return "C"  # Called strike
    return ""
