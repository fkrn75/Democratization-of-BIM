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
    tp = None
    t = p.get("template")
    if t is not None:   # 템플릿이 위상 키를 가지면 따르는 뷰는 그 값을 쓴다(지워진 템플릿은 없는 것으로 본다: viewvg.view_settings 와 같다)
        tr = Q.el(g, t)
        if tr is not None and tr["kind"] == "vtemplate":
            tp = tr["params"]
    ph, flt = PH.view_keys(p, tp)
    if ph is None and flt is None:
        return None
    return PH.view_index(g.q(phase_names), ph), flt if flt is not None else "all"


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


_PHASEABLE: frozenset | None = None


def annot_targets(row) -> tuple:
    """주석(태그·치수) 행이 가리키는 모델 요소 id 들. 태그는 대상 하나, 치수는 두 참조(a·b)의 요소다(참조 문법을 못 읽으면 건너뛴다)."""
    from dobim_core import annot as AN
    p = row["params"]
    if row["kind"] == "tag":
        return (p["target"],)
    out = []
    for k in ("a", "b"):
        r = AN.parse_ref(p[k]) if isinstance(p.get(k), str) else None
        if r is not None:
            out.append(r[1])
    return tuple(out)


def annot_hidden(g, v, a) -> bool:
    """뷰 v 에서 주석 a(태그·치수)가 가리키는 요소 중 위상 필터가 숨기는 것(미래·이미 철거·필터가 거른 상태)이 있는가(W2 예순한 번째 PR). 요소가 숨으면 그 요소에
    붙은 주석도 그리지 않는다. 뷰에 위상 설정이 없거나 가리키는 것이 위상을 갖지 않는 것(레벨·통심선·참조 평면)이면 거짓이다. 질의 노드를 따로 만들지 않는 보통 함수다
    (부른 질의 view_annots 의 의존으로 기록된다)."""
    global _PHASEABLE
    row = Q.el(g, a)
    if row is None or row["kind"] not in ("tag", "dim"):
        return False
    if _PHASEABLE is None:
        _PHASEABLE = PH.phaseable_kinds()
    for eid in annot_targets(row):
        t = Q.el(g, eid)
        if t is None or t["kind"] not in _PHASEABLE:
            continue
        o = override_of(g, v, eid)
        if o is not None and not o[0]:
            return True
    return False


# 뷰를 지우면 뷰에 딸린 질의 노드를 치운다(drawing.forget_views 가 이 집합을 본다)
D.VIEW_SCOPED = D.VIEW_SCOPED | frozenset({view_phase})
