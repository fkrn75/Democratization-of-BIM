# SPDX-License-Identifier: MPL-2.0
"""뷰의 디자인 옵션 판정을 그래프 질의로 낸다 (W2 예순두 번째 PR, VIEW-23). 규칙·저장 규약은 dopts.py.

가시성·그래픽 재정의(viewvg)가 이 모듈의 hidden_set 으로 그 뷰에서 옵션이 숨기는 요소를 얻어 요소를 그리지 않는다. 숨길 요소가 없으면(옵션 세트가 없거나 모든 옵션 요소가
이 뷰에서 보임) None 이라 호출한 쪽은 이전 경로 그대로다(바이트 불변). 위상 판정(viewphase)과 같은 틀이다: 질의는 그래프 질의라 바뀐 요소·뷰만 다시 계산되고,
요소별 판정은 질의 노드를 따로 만들지 않는다. ifcopenshell 을 import 하지 않는다.
호스트 따르기(W2 예순일곱 번째 PR, baseline.md 126절): 옵션 소속이 없는 문·창은 호스트 벽의 소속을 따른다. 판정은 옵션 표 option_map 이 아니라 호스트 따르기를 더한 option_eff 를 읽는다.
"""
from __future__ import annotations

from dobim_core import dopts as DO
from dobim_core import drawing as D
from dobim_core import queries as Q


def option_sets(g) -> tuple:
    """프로젝트 옵션 세트 ((세트 이름, 옵션들, 주 옵션) ...). 행이 없으면 빈 튜플."""
    r = Q.el(g, DO.ID)
    return DO.sets_of(r["params"] if r is not None and r["kind"] == "doptions" else None)


def option_map(g) -> dict:
    """옵션 속성이 있는 요소 -> (세트 이름 또는 None, 옵션 이름 또는 None). 입력 ("dopts",)는 IFC 속성셋 DesignOption 을 한 번 훑은 표다:
    옵션 속성을 쓰는 효과가 있을 때만 바뀐다(다른 속성·요소 편집은 이 질의를 흔들지 않는다)."""
    return g.input(("dopts",))


def option_followers(g) -> dict:
    """옵션 소속이 없어 호스트 벽의 옵션 소속을 따르는 문·창 {개구 id: 호스트 벽 id}(W2 예순일곱 번째 PR). 옵션 세트가 없으면 옵션 표를 읽지 않고 빈 사전이다.
    위상(viewphase.phase_followers)과 따로 판정한다: 문이 위상 속성은 없고 옵션 소속만 있을 수 있다."""
    from dobim_core import viewphase as PHV
    return PHV.opening_hosts(g, g.q(option_map)) if g.q(option_sets) else {}


def option_eff(g) -> dict:
    """옵션 표 option_map 에 호스트 따르기를 더한 표: 옵션 소속이 없는 문·창은 호스트 벽의 (세트, 옵션)을 가진다(자기 소속이 있으면 option_map 그대로).
    옵션 판정(숨김 집합·일람표·간섭·상태 명령)은 모두 이 표를 읽는다. 따를 개구가 없으면 option_map 객체 그대로다(복사하지 않는다)."""
    om = g.q(option_map)
    fo = g.q(option_followers)
    return {**om, **{d: om[w] for d, w in fo.items()}} if fo else om


def view_selection(g, v):
    """뷰에 지금 적용되는 design_options 값({세트: 옵션}) 또는 None(뷰가 정하지 않았다). 템플릿이 키를 가지면 템플릿 값이다(지워진 템플릿은 없는 것으로 본다)."""
    row = Q.el(g, v)
    if row is None or row["kind"] != "view":
        return None
    p = row["params"]
    tp = None
    t = p.get("template")
    if t is not None:
        tr = Q.el(g, t)
        if tr is not None and tr["kind"] == "vtemplate":
            tp = tr["params"]
    return DO.view_key(p, tp)


def view_choice(g, v) -> dict:
    """뷰 v 에서 세트별로 보일 옵션 {세트: 옵션}(정하지 않았으면 주 옵션). 옵션 세트가 없으면 빈 사전."""
    sets = g.q(option_sets)
    return DO.choice_of(sets, g.q(view_selection, v)) if sets else {}


def hidden_set(g, v):
    """뷰 v 에서 옵션이 숨기는 요소의 frozenset 또는 None(숨길 요소가 없다 = 이전 경로). 주 모델 요소는 숨기지 않고 옵션 요소는 뷰가 그 세트에서 고른 옵션일 때만 보인다."""
    sets = g.q(option_sets)
    if not sets:
        return None
    row = Q.el(g, v)
    if row is None or row["kind"] != "view":
        return None
    hid = DO.hidden_ids(sets, g.q(option_eff), DO.choice_of(sets, g.q(view_selection, v)))   # 호스트 따르기를 더한 표(W2 예순일곱 번째 PR): 옵션 소속이 없는 문·창은 숨은 호스트 벽을 따라 숨는다
    return hid or None


def annot_hidden(g, v, a, hid) -> bool:
    """뷰 v 에서 주석 a(태그·치수)가 가리키는 요소 중 옵션이 숨기는 것(hid)이 있는가. 요소가 숨으면 그 요소에 붙은 주석도 그리지 않는다
    (위상 거르기 viewphase.annot_hidden 과 같은 길). 레벨·통심선·참조 평면 같이 옵션이 없는 참조는 거르지 않는다. 질의 노드를 따로 만들지 않는 보통 함수다."""
    from dobim_core import viewphase as PHV
    row = Q.el(g, a)
    if row is None or row["kind"] not in ("tag", "dim"):
        return False
    return any(PHV.follow(g, t) in hid for t in PHV.annot_targets(row))   # 벽 스윕·리빌에 단 태그는 호스트 벽의 옵션을 따른다(W2 예순다섯 번째 PR)


# 뷰를 지우면 뷰에 딸린 질의 노드를 치운다(drawing.forget_views 가 이 집합을 본다)
D.VIEW_SCOPED = D.VIEW_SCOPED | frozenset({view_selection, view_choice, hidden_set})
