"""
Special-case rule engine for CPBL converter.

Rules are defined in YAML/JSON under data/rules/special_cases.{yaml,json}.
Priority 숫자가 높을수록 먼저 적용되며, 기존 규칙을 건드리지 않고 “더 특수한 규칙”을 위에 쌓는 것을 목표로 한다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None


@dataclass
class RuleCondition:
    keywords: List[str] = field(default_factory=list)
    base_event: Optional[str] = None
    inning_min: Optional[int] = None
    inning_max: Optional[int] = None
    half: Optional[int] = None  # 0=away(초), 1=home(말)
    outs_max: Optional[int] = None
    runners: Optional[List[int]] = None  # 존재해야 하는 베이스 목록


@dataclass
class RuleAction:
    set_event: Optional[str] = None  # 전체 event_code 덮어쓰기
    append_advances: Optional[str] = None  # 기존 이벤트에 추가 진루(;로 이어붙임)
    action: Optional[str] = None  # 'reconstruct_from_state' 등


@dataclass
class Rule:
    id: str
    priority: int
    condition: RuleCondition
    action: RuleAction


class RuleEngine:
    def __init__(self, rules: List[Rule]):
        # priority 내림차순 정렬
        self.rules = sorted(rules, key=lambda r: r.priority, reverse=True)

    def apply(self, event_code: str, *, content: str, inning: int, half: int, outs: int, runners: Dict[int, str]) -> str:
        """
        event_code에 규칙을 적용하여 수정된 코드를 반환.
        """
        for rule in self.rules:
            if not self._match(rule.condition, content, event_code, inning, half, outs, runners):
                continue
            event_code = self._apply_action(rule.action, event_code, runners)
            # 첫 매칭 규칙만 적용 (우선순위 정렬로 특수 → 일반)
            break
        return event_code
        return event_code

    def _match(self, cond: RuleCondition, content: str, event_code: str, inning: int, half: int, outs: int, runners: Dict[int, str]) -> bool:
        base = event_code.split(".")[0] if event_code else ""
        if cond.base_event and base != cond.base_event:
            return False
        if cond.keywords and not all(k in content for k in cond.keywords):
            return False
        if cond.inning_min and inning < cond.inning_min:
            return False
        if cond.inning_max and inning > cond.inning_max:
            return False
        if cond.half is not None and cond.half != half:
            return False
        if cond.outs_max is not None and outs > cond.outs_max:
            return False
        if cond.runners:
            if not all(b in runners for b in cond.runners):
                return False
        return True

    def _apply_action(self, act: RuleAction, event_code: str, runners: Dict[int, str]) -> str:
        base_event = event_code.split(".")[0] if event_code else ""

        if act.action == "reconstruct_from_state" and base_event in ("WP", "PB"):
            adv = []
            if 3 in runners:
                adv.append("3-H")
            if 2 in runners:
                adv.append("2-3")
            if 1 in runners:
                adv.append("1-2")
            # 기존 advances 여부와 상관없이 상태 기반으로 덮어쓰기
            return f"{base_event}.{';'.join(adv)}" if adv else base_event

        if act.set_event:
            event_code = act.set_event
        if act.append_advances:
            if "." in event_code:
                event_code = f"{event_code};{act.append_advances}"
            else:
                event_code = f"{event_code}.{act.append_advances}"
        return event_code


def load_rules(rule_path: Path) -> List[Rule]:
    if not rule_path.exists():
        return []
    data: Any
    if rule_path.suffix.lower() in (".yaml", ".yml"):
        if not yaml:
            raise ImportError("PyYAML is required to load YAML rules")
        data = yaml.safe_load(rule_path.read_text(encoding="utf-8"))
    else:
        data = json.loads(rule_path.read_text(encoding="utf-8"))

    rules: List[Rule] = []
    for entry in data or []:
        cond = entry.get("when", {})
        act = entry.get("then", {})
        rules.append(
            Rule(
                id=entry.get("id", "rule"),
                priority=int(entry.get("priority", 0)),
                condition=RuleCondition(
                    keywords=cond.get("keywords", []) or [],
                    base_event=cond.get("base_event"),
                    inning_min=cond.get("inning_min"),
                    inning_max=cond.get("inning_max"),
                    half=cond.get("half"),
                    outs_max=cond.get("outs_max"),
                    runners=cond.get("runners"),
                ),
                action=RuleAction(
                    set_event=act.get("set_event"),
                    append_advances=act.get("append_advances"),
                    action=act.get("action"),
                ),
            )
        )
    return rules
