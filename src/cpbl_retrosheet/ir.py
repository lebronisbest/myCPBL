from __future__ import annotations

from dataclasses import dataclass, asdict, field
from typing import Dict, Optional


@dataclass
class IntermediateEvent:
    """플레이 이벤트의 중간 표현(IR). 상태 검증/디버깅에 사용."""

    inning: int
    half: int
    outs_before: int
    bases_before: Dict[int, str]
    batter_id: str
    pitch_seq: str
    count: str
    event_code: str
    outs_after: Optional[int] = None
    bases_after: Dict[int, str] = field(default_factory=dict)
    note: Optional[str] = None

    def to_play_record(self) -> str:
        """EVE play 레코드 문자열 생성."""
        return f"play,{self.inning},{self.half},{self.batter_id},{self.count},{self.pitch_seq},{self.event_code}"

    def to_dict(self) -> dict:
        """JSON 덤프용 dict."""
        data = asdict(self)
        # 정렬을 위해 base 상태는 키순으로 정리
        data["bases_before"] = {k: self.bases_before[k] for k in sorted(self.bases_before)}
        data["bases_after"] = {k: self.bases_after[k] for k in sorted(self.bases_after)} if self.bases_after else {}
        return data
