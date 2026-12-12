# SPDX-License-Identifier: MPL-2.0
"""뷰의 위상 판정을 그래프 질의로 낸다 (W2 예순 번째 PR, VIEW-22). 규칙·저장 규약은 phases.py.

가시성·그래픽 재정의(viewvg)가 이 모듈로 요소마다 위상 상태(기존·신설·철거·미래·이미 철거)를 판정하고, 뷰의 위상 필터가 보이지 않게 정한 요소는 숨기고
보이는 요소는 상태별 그래픽(기존 = 회색, 철거 = 파선)을 기본 재정의로 깐다. 뷰에 위상 설정(phase·phase_filter)이 없으면 view_phase 가 None 이고
호출한 쪽은 이전 경로 그대로다. 질의(phase_names·phase_map·view_phase)는 그래프 질의라 바뀐 요소·뷰만 다시 계산된다. 요소별 판정(status_of·override_of)은
질의 노드를 따로 만들지 않는 보통 함수다(요소마다 노드를 하나 더 만들지 않는다: 부른 질의의 의존으로 기록된다). ifcopenshell 을 import 하지 않는다.

호스트 따르기(W2 예순일곱 번째 PR, baseline.md 126절): 위상 속성이 없는 문·창(관계 hosts 의 끝)은 호스트 벽의 위상을 따른다. 요소별 판정은 위상 표 phase_map 이 아니라
호스트 따르기를 더한 phase_eff 를 읽는다(자기 속성이 있으면 phase_map 그대로). 벽 스윕·리빌 인스턴스(PH.HOST_FOLLOW_KINDS)는 행 자체에 속성이 없어 follow(호스트 id 로 바꿔 부른다)를 쓴다.
"""
from __future__ import annotations

from dobim_core import drawing as D
from dobim_core import phases as PH
from dobim_core import queries as Q


def phase_names(g) -> tuple:
    """프로젝트 위상 이름 목록(행이 없으면 기본 하나)."""
    r = Q.el(g, PH.ID)
    return PH.names_of(r["params"] if r is not None and r["kind"] == "phases" else None)


def phase_cfg(g):
    """프로젝트의 위상 필터·그래픽 사용자 설정(phases.cfg_of) 또는 None(설정 없음: 내장 필터·기본 그래픽 그대로)(W2 일흔두 번째 PR, baseline.md 131절).
    위상 목록·이름과 따로 끊는 질의라 이름만 바뀐 편집은 이 값을 흔들지 않는다."""
    r = Q.el(g, PH.ID)
    return PH.cfg_of(r["params"] if r is not None and r["kind"] == "phases" else None)


def filter_rule(g, flt):
    """필터 이름 flt 의 규칙 (보이는 상태 집합, {상태: 위상 그래픽})(phases.rule). 위상 필터의 판정은 모두 이 한 곳을 거친다: 도면(drawing._hidden_pred)·장면·집기·스냅
    (viewvg.row_hidden_pred)·일람표의 view 인자(schedopt.resolve)·주석 거르기(annot_hidden)·phase.status. 모르는 이름은 전체 보기(all)다."""
    return PH.rule(g.q(phase_cfg), flt)


def view_rule(g, v):
    """뷰의 위상 규칙 (위상 번호, 필터 이름, 보이는 상태 집합, {상태: 위상 그래픽}) 또는 None(위상 설정 없음). view_phase 에 필터 규칙을 더한 것이라
    요소마다 부르는 판정(override_of·_hidden_pred)이 질의 호출을 늘리지 않고 규칙을 읽는다."""
    ph = g.q(view_phase, v)
    if ph is None:
        return None
    shows, style = g.q(filter_rule, ph[1])
    return ph[0], ph[1], shows, style


def phase_map(g) -> dict:
    """위상 속성이 있는 요소 -> (생성 위상 이름 또는 None, 철거 위상 이름 또는 None). 속성이 없는 요소는 들어 있지 않다(= 첫 위상에서 짓고 철거 없음).
    입력 ("phasing",)은 IFC 속성셋 Phasing 을 한 번 훑은 표다: 위상 속성을 쓰는 효과가 있을 때만 바뀐다(다른 속성·요소 편집은 이 질의를 흔들지 않는다)."""
    return g.input(("phasing",))


def opening_hosts(g, own: dict) -> dict:
    """호스트 종속 개구(문·창: 관계 hosts 의 끝)의 호스트 따르기 대상 {개구 id: 호스트 벽 id}(W2 예순일곱 번째 PR). own 은 속성 표(요소 -> 값: 위상 표 phase_map 또는 옵션 표
    viewopt.option_map)다: 호스트 벽이 own 에 있고(자기 속성이 있다) 개구는 own 에 없는(자기 속성이 없다) 것만 담는다. 호스트도 속성이 없으면 개구와 호스트는 같은 기본
    판정이라 따를 것이 없다. 위상과 옵션은 각자의 표로 따로 부른다(문이 위상 속성은 없고 옵션 속성만 있을 수 있다). 질의 노드를 따로 만들지 않는 보통 함수다(부른 질의의 의존으로
    기록된다: 호스트의 hosts 관계와 own 이 바뀔 때 다시 계산된다)."""
    out = {}
    for w in own:
        for d in Q.rel_out(g, "hosts", w):
            if d not in own:
                out[d] = w
    return out


def phase_followers(g) -> dict:
    """위상 속성이 없어 호스트 벽의 위상 판정을 따르는 문·창 {개구 id: 호스트 벽 id}. 위상을 쓰지 않은 프로젝트(위상 표가 비었다)는 빈 사전이다."""
    return opening_hosts(g, g.q(phase_map))


def phase_eff(g) -> dict:
    """요소별 위상 표 phase_map 에 호스트 따르기를 더한 표: 위상 속성이 없는 문·창은 호스트 벽의 (생성, 철거) 위상을 가진다(자기 속성이 있으면 phase_map 그대로).
    위상 판정(도면·장면·상태·일람표)은 모두 이 표를 읽는다. 따를 개구가 없으면 phase_map 객체 그대로다(복사하지 않는다)."""
    pm = g.q(phase_map)
    fo = g.q(phase_followers)
    return {**pm, **{d: pm[w] for d, w in fo.items()}} if fo else pm


def hidden_of(names, shows, vi):
    """위상 필터가 요소를 숨기는가 판정 함수 (생성 위상 이름, 철거 위상 이름) -> 참이면 숨는다(W2 예순일곱 번째 PR). 위상 상태가 필터가 보이는 상태(shows)에 없으면 숨긴다
    (viewphase.override_of 와 같은 식). 도면(drawing._hidden_pred)·일람표(schedopt.phase_hidden)가 요소 수만큼 부르는 판정이라 같은 (생성, 철거) 쌍은 한 번만 계산해 쥔다
    (위상 속성이 있는 요소의 쌍은 몇 종류뿐이다)."""
    memo: dict = {}

    def f(c, d):
        k = (c, d)
        r = memo.get(k)
        if r is None:
            r = memo[k] = PH.status(names, c, d, vi) not in shows
        return r
    return f


BOUND_STATES = frozenset({"existing", "new"})   # 경계·면적에 드는 상태(W2 일흔세 번째 PR, baseline.md 132절): 그 위상이 끝났을 때 남아 있는 요소. 그 위상에서 철거되는(demolished)·임시(temporary)·미래·이미 철거(gone)는 들지 않는다


def bound_pred(g, vi, oh=None):
    """실 경계·면적 평면이 모으는 요소(벽·기둥·공간)를 빼는 판정 함수 e -> bool(참이면 뺀다) 또는 None(뺄 것이 없다)(W2 일흔세 번째 PR, baseline.md 132절).
    vi = 기준 위상 번호(None 이면 위상으로 거르지 않는다), oh = 옵션이 빼는 요소 판정 함수 또는 None(주 모델 + 고른 옵션 밖의 옵션 요소를 뺀다).
    위상 판정은 그림·일람표와 같은 함수(phase_eff 표·hidden_of·phases.status)이고 "보이는 상태"만 BOUND_STATES 로 다르다: 위상 필터(보이기 설정)는 걸지 않는다(면적은 모델 수량이다, 128.4).
    위상 속성이 없는 프로젝트(표가 비고 위상 없는 요소가 경계에 든다)는 위상 쪽이 아무것도 빼지 않아 oh 를 그대로 돌려준다(이전 경로)."""
    if vi is None:
        return oh
    pm = g.q(phase_eff)
    out = hidden_of(g.q(phase_names), BOUND_STATES, vi)
    if not pm and not out(None, None):
        return oh
    if oh is None:
        return lambda e: out(*pm.get(e, (None, None)))
    return lambda e: oh(e) or out(*pm.get(e, (None, None)))


def view_bound_pred(g, v):
    """뷰 v(면적 평면)의 경계 판정 함수 또는 None. 위상은 뷰의 위상 설정(없으면 위상으로 거르지 않는다), 옵션은 뷰가 고른 옵션(생략하면 주 옵션)이다(viewopt.hidden_set).
    질의 노드를 따로 만들지 않는 보통 함수다(부른 질의의 의존으로 기록된다)."""
    from dobim_core import viewopt as OPV   # 지연 import: viewopt 가 drawing 을 import 한다
    ph = g.q(view_phase, v)
    ho = g.q(OPV.hidden_set, v)
    return bound_pred(g, None if ph is None else ph[0], None if ho is None else ho.__contains__)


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


def follow(g, eid):
    """위상·옵션 판정에 쓸 요소 id(W2 예순다섯 번째 PR): 호스트 종속 요소(phases.HOST_FOLLOW_KINDS: 벽 스윕·리빌 인스턴스 행)는 호스트 벽의 id, 그 밖은 eid 그대로.
    스윕 행은 위상·옵션 속성을 줄 수 없어 그대로 두면 첫 위상(기존)으로 판정돼 신설 벽의 스윕이 사라지고 미래 벽의 스윕이 남았다.
    호스트가 없거나 벽이 아니면(끊긴 참조) eid 그대로다: 스윕 자신의 판정(= 이전 경로)으로 돌아가고 그런 행은 그려지지도 않는다(형상을 읽을 호스트가 없다).
    질의 노드를 따로 만들지 않는 보통 함수다(부른 질의의 의존으로 기록된다)."""
    r = Q.el(g, eid)
    if r is None or r["kind"] not in PH.HOST_FOLLOW_KINDS:
        return eid
    h = r["params"].get("host")
    hr = Q.el(g, h) if isinstance(h, str) else None
    return h if hr is not None and hr["kind"] == "wall" else eid


def status_of(g, v, eid):
    """요소 하나의 위상 상태(phases.STATUSES) 또는 None(뷰에 위상 설정이 없다)."""
    ph = g.q(view_phase, v)
    if ph is None:
        return None
    c, d = g.q(phase_eff).get(eid, (None, None))   # 위상 속성이 없는 문·창은 호스트 벽의 위상(W2 예순일곱 번째 PR)
    return PH.status(g.q(phase_names), c, d, ph[0])


def override_of(g, v, eid):
    """요소 하나에 위상이 거는 기본 재정의 (보임 여부, {키: 값}) 또는 None(위상 설정 없음). 보이지 않으면 재정의는 없다."""
    ph = g.q(view_rule, v)   # (위상 번호, 필터 이름, 보이는 상태, 상태별 위상 그래픽): 필터 규칙은 사용자 설정을 따른다(W2 일흔두 번째 PR)
    if ph is None:
        return None
    c, d = g.q(phase_eff).get(eid, (None, None))   # 위상 속성이 없는 문·창은 호스트 벽의 위상(W2 예순일곱 번째 PR)
    s = PH.status(g.q(phase_names), c, d, ph[0])
    if s not in ph[2]:
        return False, {}
    return True, ph[3].get(s, {})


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
        eid = follow(g, eid)   # 벽 스윕·리빌에 단 태그는 호스트 벽의 판정을 따른다(W2 예순다섯 번째 PR)
        t = Q.el(g, eid)
        if t is None or t["kind"] not in _PHASEABLE:
            continue
        o = override_of(g, v, eid)
        if o is not None and not o[0]:
            return True
    return False


# 뷰를 지우면 뷰에 딸린 질의 노드를 치운다(drawing.forget_views 가 이 집합을 본다)
D.VIEW_SCOPED = D.VIEW_SCOPED | frozenset({view_phase, view_rule})
