# SPDX-License-Identifier: MPL-2.0
"""뷰의 위상 판정을 그래프 질의로 낸다 (W2 예순 번째 PR, VIEW-22). 규칙·저장 규약은 phases.py.

가시성·그래픽 재정의(viewvg)가 이 모듈로 요소마다 위상 상태(기존·신설·철거·미래·이미 철거)를 판정하고, 뷰의 위상 필터가 보이지 않게 정한 요소는 숨기고
보이는 요소는 상태별 그래픽(기존 = 회색, 철거 = 파선)을 기본 재정의로 깐다. 뷰에 위상 설정(phase·phase_filter)이 없으면 view_phase 가 None 이고
호출한 쪽은 이전 경로 그대로다. 질의(phase_names·phase_map·view_phase)는 그래프 질의라 바뀐 요소·뷰만 다시 계산된다. 요소별 판정(status_of·override_of)은
질의 노드를 따로 만들지 않는 보통 함수다(요소마다 노드를 하나 더 만들지 않는다: 부른 질의의 의존으로 기록된다). ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from dobim_core import drawing as D
from dobim_core import phases as PH
from dobim_core import queries as Q


def phase_names(g) -> tuple:
    """프로젝트 위상 이름 목록(행이 없으면 기본 하나)."""
    r = Q.el(g, PH.ID)
    return PH.names_of(r["params"] if r is not None and r["kind"] == "phases" else None)


def phase_map(g) -> dict:
    """위상 속성이 있는 요소 -> (생성 위상 이름 또는 None, 철거 위상 이름 또는 None). 속성이 없는 요소는 들어 있지 않다(= 첫 위상에서 짓고 철거 없음).
    입력 ("phasing",)은 IFC 속성셋 Phasing 을 한 번 훑은 표다: 위상 속성을 쓰는 효과가 있을 때만 바뀐다(다른 속성·요소 편집은 이 질의를 흔들지 않는다)."""
    return g.input(("phasing",))


def view_phase(g, v):
    """뷰의 위상 설정 (위상 번호, 위상 필터 이름) 또는 None(위상 설정 없음). 번호는 뷰의 phase 이름의 위치이고 이름이 없거나 목록에 없으면 마지막 위상이다."""
    row = Q.el(g, v)
    if row is None or row["kind"] != "view":
        return None
    p = row["params"]
    if "phase" not in p and "phase_filter" not in p:
        return None
    return PH.view_index(g.q(phase_names), p.get("phase")), p.get("phase_filter", "all")


def status_of(g, v, eid):
    """요소 하나의 위상 상태(phases.STATUSES) 또는 None(뷰에 위상 설정이 없다)."""
    ph = g.q(view_phase, v)
    if ph is None:
        return None
    c, d = g.q(phase_map).get(eid, (None, None))
    return PH.status(g.q(phase_names), c, d, ph[0])


def override_of(g, v, eid):
    """요소 하나에 위상이 거는 기본 재정의 (보임 여부, {키: 값}) 또는 None(위상 설정 없음). 보이지 않으면 재정의는 없다."""
    ph = g.q(view_phase, v)
    if ph is None:
        return None
    c, d = g.q(phase_map).get(eid, (None, None))
    s = PH.status(g.q(phase_names), c, d, ph[0])
    if s not in PH.FILTER_SHOWS[ph[1]]:
        return False, {}
    return True, PH.STYLE.get(s, {})


# 뷰를 지우면 뷰에 딸린 질의 노드를 치운다(drawing.forget_views 가 이 집합을 본다)
D.VIEW_SCOPED = D.VIEW_SCOPED | frozenset({view_phase})
