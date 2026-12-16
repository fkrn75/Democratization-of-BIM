# SPDX-License-Identifier: MPL-2.0
"""일람표·수량이 디자인 옵션과 위상(단계)을 따르는 규약 (W2 예순다섯·예순여섯 번째 PR, baseline.md 124·125절).

일람표(schedule.table·takeoff·export·categories·rows·summary)는 옵션을 몰라 A안·B안의 같은 벽이 함께 세어졌고, 위상은 view 인자로만 닿았다.
이 모듈이 "이 일람표에서 빼는 요소"를 정한다.

  options 인자(요소 소속 옵션만 본다)
    생략·"main" : 주 모델 + 세트마다 주 옵션(옵션 세트가 없는 프로젝트는 아무것도 빼지 않는다 = 이전과 같다)
    {세트: 옵션}: 적은 세트는 그 옵션, 적지 않은 세트는 주 옵션(뷰의 선택 design_options 와 같은 규칙)
    "all"       : 아무것도 빼지 않는다(이전 동작: 모든 옵션 요소)
  view 인자(options·phase·phase_filter 와 함께 줄 수 없다)
    그 뷰가 지금 보이는 요소만: 뷰(또는 뷰 템플릿)의 옵션 선택과 위상 필터(drawing._hidden_pred 와 같은 판정)를 따른다. 도면에 안 보이면 일람표에서도 뺀다.
  phase·phase_filter 인자(옵션과 함께 쓸 수 있다)
    phase = 기준 위상 이름(생략하면 마지막 위상, 뷰의 규칙과 같다), phase_filter = 위상 필터. 요소의 상태(phases.classify)가 필터가 보이는 상태에 없으면 뺀다.
    필터 이름은 뷰의 위상 필터(all·new·existing_new·demolition)와 같고 일람표에는 철거만(demolished)·기존만(existing)·임시만(temporary)이 더해진다
    (뷰의 "철거 표시"는 기존 + 철거를 함께 보이지만 철거 물량은 철거 상태만 세야 한다. 임시는 그 위상에서 짓고 헐린 요소라 철거 물량에 들지 않는다, baseline.md 130절).
    둘 다 생략하면 위상으로 거르지 않는다(이전과 같다).
    phase_filter 는 phase.filter.set 으로 만든 사용자 필터 이름도 받는다(W2 일흔세 번째 PR): 숨김(hide)이 아닌 상태를 센다(없는 이름은 PHASE_FILTER_UNKNOWN). 내장 이름은 이전과 같다.
  phase_status 필드
    일람표 열(그룹·정렬·필터에 쓴다): 기준 위상에서 본 요소의 상태 이름(기존·신설·철거·임시·미래·이전 철거). 뷰를 주면 그 뷰의 위상이 기준이다.

간섭 검토(clash.*)와 모델 점검(model.check)도 같은 options 규약을 쓴다: option_filter 가 구성(빼는 요소)을, coexist_conflict·member_of 가 "한 구성에 함께 있을 수 없는 쌍"(같은 세트의 다른 옵션)을 정한다.
모델 점검의 view 인자(W2 여든일곱 번째 PR, baseline.md 146절)는 일람표의 view 와 같은 규약(options·phase 와 함께 못 쓴다)이고, 뷰의 위상(phase_clash 에 phase 로 넘긴다)과 옵션 선택(option_filter 에 options 로 넘긴다)만 따른다(위상 필터는 걸지 않는다).
간섭 검토는 위상도 안다(W2 여든네 번째 PR, baseline.md 143절): phase_clash 가 "어느 위상이 끝났을 때도 함께 남지 않는 쌍"(한쪽이 다른 쪽을 짓기 전에 철거)과 phase 인자의 구성(그 위상 끝에 남은 요소)을 정한다.

판정은 요소 자신의 소속·위상을 보되 소속·위상 속성이 없는 문·창은 호스트 벽의 것을 따른다(W2 예순일곱 번째 PR, 도면과 같다: viewphase.phase_eff·viewopt.option_eff. 자기 속성이 있으면 자기 것이고
위상·옵션은 각각 따로 판정한다. dopt.assign 의 hosted 는 문·창에 자기 소속을 주는 길로 남는다).
기준 요소(phases.REFERENCE_KINDS)는 위상으로 거르지 않고 호스트 종속 요소(phases.HOST_FOLLOW_KINDS)는 호스트 벽의 판정을 따른다(일람표 행은 이 종류가 아니라 방어이다).
순수 질의다(시각·파일 접근 없음). 뺄 요소가 없으면 None 을 돌려 호출한 쪽이 이전 경로 그대로 돈다.
"""
from __future__ import annotations

from dobim_core import dopts as DO
from dobim_core import phases as PH
from dobim_core import viewopt as OPV
from dobim_core.errors import DobimError

OPTIONS_MODES = ("main", "all")
PHASE_FIELD = "phase_status"   # 일람표 필드(기준 위상에서 본 상태). 범주마다 있는 필드가 아니라 어느 범주·다중 범주 일람표에서나 쓴다(schedule.categories 의 필드 목록에는 싣지 않는다)
SCHED_FILTERS = PH.FILTERS + ("existing", "demolished", "temporary")   # 일람표의 위상 필터: 뷰의 필터 + 기존만·철거만·임시만(임시는 W2 일흔한 번째 PR)
SCHED_FILTER_LABEL = {**PH.FILTER_LABEL, "existing": "기존만", "demolished": "철거만", "temporary": "임시만"}
SCHED_SHOWS = {**PH.FILTER_SHOWS, "existing": frozenset({"existing"}), "demolished": frozenset({"demolished"}), "temporary": frozenset({"temporary"})}
STATUS_LABEL = {"existing": "기존", "new": "신설", "demolished": "철거", "temporary": "임시", "future": "미래", "gone": "이전 철거"}   # phase_status 열의 값(phases.STATUSES 와 같은 여섯 가지)


def _unknown(sets, s, o):
    ss = [n for n, _o, _m in sets]
    opts = next((list(x) for n, x, _m in sets if n == s), None)
    if opts is None:
        return DobimError("DOPT_UNKNOWN", f"옵션 세트가 없다: {s!r}", path="/options",
                          hint="dopt.list 로 세트·옵션 이름을 확인하세요(옵션을 쓰지 않은 프로젝트는 options 를 생략하거나 main·all 을 쓴다)",
                          details={"set": s, "option": o, "sets": ss})
    return DobimError("DOPT_UNKNOWN", f"세트 {s!r} 에 옵션이 없다: {o!r}", path="/options", hint="dopt.list 로 옵션 이름을 확인하세요",
                      details={"set": s, "option": o, "sets": ss, "options": opts})


def choice_for(g, options):
    """options 인자 -> (세트별 보일 옵션 {세트: 옵션}, 모드 이름). 목록에 없는 세트·옵션은 DOPT_UNKNOWN."""
    sets = g.q(OPV.option_sets)
    if isinstance(options, dict):
        for s, o in options.items():
            if not any(n == s and o in opts for n, opts, _m in sets):
                raise _unknown(sets, s, o)
        return DO.choice_of(sets, options), "select"
    return DO.choice_of(sets, None), ("all" if options == "all" else "main")


def _option_hidden_q(g, items) -> frozenset:
    """option_hidden 의 그래프 질의 본체(인자 items = 정렬한 (세트, 옵션) 튜플). 같은 문서 상태·같은 선택이면 한 번만 계산한다(W2 예순일곱 번째 PR)."""
    return DO.hidden_ids(g.q(OPV.option_sets), g.q(OPV.option_eff), dict(items))


def option_hidden(g, choice) -> frozenset:
    """이 선택(세트별 보일 옵션)이 숨기는 요소. 옵션 소속이 없는 문·창은 호스트 벽의 소속을 따른다(OPV.option_eff)."""
    return g.q(_option_hidden_q, tuple(sorted(choice.items())))


# ================================================================ 위상
def phase_ref(g, phase):
    """(위상 이름 목록, 기준 위상 번호). phase 가 없으면 마지막 위상(뷰의 규칙과 같다). 목록에 없는 이름은 PHASE_UNKNOWN."""
    from dobim_core import viewphase as PHV
    names = g.q(PHV.phase_names)
    if phase is not None and phase not in names:
        raise DobimError("PHASE_UNKNOWN", f"위상 목록에 없는 이름이다: {phase}", path="/phase", hint="phase.list 로 위상 이름을 확인하세요",
                         details={"phase": phase, "phases": list(names)})
    return names, PH.view_index(names, phase)


def _phase_pred_q(g, phase, flt):
    """phase_hidden 의 그래프 질의 본체: (판정 함수, 기준 위상 이름). 같은 문서 상태·같은 인자(phase·flt)면 판정 함수(와 그 안의 (생성, 철거) 판정 표)를 다시 만들지 않고
    재사용한다(W2 예순일곱 번째 PR: 호출마다 새로 만들어 위상 필터를 건 일람표의 캐시된 둘째 호출이 main 보다 늘었다). 위상 표·위상 목록이 바뀌면 질의가 다시 계산된다."""
    from dobim_core import queries as Q
    from dobim_core import viewphase as PHV
    names, vi = phase_ref(g, phase)
    shows = SCHED_SHOWS.get(flt)
    if shows is None:   # 프로젝트의 사용자 위상 필터(W2 일흔세 번째 PR): 숨김(hide)이 아닌 상태를 센다(보임·재정의의 구분은 그림 몫이다). 이름이 있는지는 phase_hidden 이 먼저 본다
        shows = g.q(PHV.filter_rule, flt)[0]
    pm = g.q(PHV.phase_eff)   # 위상 속성이 없는 문·창은 호스트 벽의 위상(W2 예순일곱 번째 PR)
    out = PHV.hidden_of(names, shows, vi)
    default_out = out(None, None)   # 위상 속성이 없는 요소의 판정(첫 위상에서 짓고 철거 없음)

    def hid(e):
        t = pm.get(e)
        if t is not None:
            return out(t[0], t[1])
        if not default_out:
            return False
        r = Q.el(g, e)
        k = r["kind"] if r is not None else None
        if k in PH.REFERENCE_KINDS:   # 기준 요소는 위상 속성을 줄 수 없어 필터를 받지 않는다
            return False
        if k in PH.HOST_FOLLOW_KINDS:   # 스윕·리빌은 호스트 벽의 판정을 따른다
            h = PHV.follow(g, e)
            if h != e:
                c, d = pm.get(h, (None, None))
                return out(c, d)
        return True
    return hid, names[vi]


def phase_hidden(g, phase, flt):
    """위상 인자가 빼는 요소 판정 함수(요소 id -> 빼는가)와 응답 설명. 표를 한 번만 읽어 쥐고 요소마다 판정한다(drawing._hidden_pred 와 같은 식: PHV.hidden_of).
    위상 속성이 없는 요소(표에 없음)는 늘 같은 첫 위상 판정이라 한 번만 계산한다: 거기서 거르면 종류를 확인해 기준 요소는 남기고 스윕은 호스트를 따른다.
    위상 속성이 없는 문·창은 호스트 벽의 판정을 쓴다(PHV.phase_eff)."""
    flt = flt or "all"
    phase_ref(g, phase)   # 목록에 없는 위상 이름은 질의 노드를 만들기 전에 PHASE_UNKNOWN 으로 거절한다
    if flt not in SCHED_SHOWS:   # 내장·일람표 전용 이름이 아니면 프로젝트의 사용자 필터여야 한다(없는 이름은 PHASE_FILTER_UNKNOWN, 아무것도 계산하지 않는다)
        from dobim_core import viewphase as PHV
        cfg = g.q(PHV.phase_cfg)
        if not PH.filter_known(cfg, flt):
            raise DobimError("PHASE_FILTER_UNKNOWN", f"위상 필터가 없다: {flt}", path="/phase_filter",
                             hint="phase.list 의 filters 로 이름을 확인하거나 phase.filter.set 으로 사용자 필터를 만드세요",
                             details={"filter": flt, "filters": list(SCHED_FILTERS) + list(PH.user_names(cfg))})
    hid, name = g.q(_phase_pred_q, phase, flt)
    return hid, {"phase": name, "filter": flt}


def status_labeler(g, phase, view):
    """phase_status 열 값 함수(요소 id -> 상태 이름). 기준 위상은 view 가 있으면 그 뷰의 위상(설정이 없으면 마지막 위상), 아니면 phase(없으면 마지막 위상)."""
    from dobim_core import viewphase as PHV
    if view is not None:
        names = g.q(PHV.phase_names)
        vp = g.q(PHV.view_phase, view)
        vi = vp[0] if vp is not None else len(names) - 1
    else:
        names, vi = phase_ref(g, phase)
    pm = g.q(PHV.phase_eff)   # 위상 속성이 없는 문·창은 호스트 벽의 위상(W2 예순일곱 번째 PR)
    cls = PH.status
    memo: dict = {}   # 같은 (생성, 철거) 쌍은 한 번만 판정한다(PHV.hidden_of 와 같은 이유)

    def label(e):
        t = pm.get(e, (None, None))
        r = memo.get(t)
        if r is None:
            r = memo[t] = STATUS_LABEL[cls(names, t[0], t[1], vi)]
        return r
    return label


def bound_resolve(g, phase, options):
    """실 경계·면적 계산(area.legal·area.export)이 벽을 모을 때 빼는 요소 (판정 함수 또는 None, 응답에 더할 설명 dict).
    phase = 기준 위상 이름(None 이면 위상으로 거르지 않는다, 목록에 없으면 PHASE_UNKNOWN), options = 일람표와 같은 옵션 인자(생략·main = 주 모델 + 주 옵션, {세트: 옵션}, all = 거르지 않음).
    설명은 위상을 줬을 때 phase(이름), 옵션 세트가 있을 때 options_used({세트: 옵션}, all 이면 "all") 키만 가진다. 판정은 면적 평면(viewphase.view_bound_pred)과 같은 함수(viewphase.bound_pred)다."""
    from dobim_core import viewphase as PHV
    oh, oinfo = option_filter(g, options)
    vi = None
    info: dict = {}
    if phase is not None:
        names, vi = phase_ref(g, phase)
        info["phase"] = names[vi]
    if oinfo is not None:
        info["options_used"] = "all" if oinfo["mode"] == "all" else dict(oinfo["choice"])
    return PHV.bound_pred(g, vi, oh), info


def either(h1, h2):
    if h1 is None:
        return h2
    if h2 is None:
        return h1
    return lambda e: h1(e) or h2(e)


# ================================================================ 간섭·모델 검사(W2 예순여섯 번째 PR)
def coexist_conflict(g):
    """두 요소가 한 구성에 함께 있을 수 없는가 판정 함수 (a, b) -> 참/거짓, 옵션 세트가 없으면 None. 같은 세트의 서로 다른 옵션에 속한 두 요소는
    함께 있을 수 없다(뷰가 세트마다 옵션 하나만 고른다). 주 모델 요소·알 수 없는 세트나 옵션의 요소·다른 세트끼리는 늘 함께 있을 수 있다."""
    sets = g.q(OPV.option_sets)
    if not sets:
        return None
    omap = g.q(OPV.option_eff)   # 옵션 소속이 없는 문·창은 호스트 벽의 소속(W2 예순일곱 번째 PR)
    if not omap:
        return None

    def member(e):
        return DO.membership(sets, omap.get(e))

    def conflict(a, b):
        ma = member(a)
        if ma is None:
            return False
        mb = member(b)
        return mb is not None and ma[0] == mb[0] and ma[1] != mb[1]
    return conflict


def member_of(g):
    """요소 id -> (세트, 옵션) 또는 None(주 모델·알 수 없는 소속) 함수. 옵션 세트가 없으면 None."""
    sets = g.q(OPV.option_sets)
    if not sets:
        return None
    omap = g.q(OPV.option_eff)   # 옵션 소속이 없는 문·창은 호스트 벽의 소속(W2 예순일곱 번째 PR)
    return lambda e: DO.membership(sets, omap.get(e))


def phase_clash(g, phase=None):
    """간섭 검토가 위상으로 거르는 판정 (W2 여든네 번째 PR, baseline.md 143절) -> (빼는 요소 판정 또는 None, 함께 없는 쌍 판정 (a, b) -> 참/거짓 또는 None, 기준 위상 이름 또는 None).
    판정은 면적 평면·실 경계와 같은 함수(viewphase.bound_pred: 한 위상이 끝났을 때 남아 있는 요소 = 기존·신설)이고 새 판정을 만들지 않는다.
    phase 를 주면 그 위상이 끝났을 때 남지 않은 요소(철거·임시·미래·이미 철거)가 빠진다(요소 판정 = 묶음에서 뺀다, 쌍 판정 = 한쪽이라도 빠진 요소면 뺀다).
    phase 를 생략하면 요소는 빼지 않고, 어느 위상이 끝났을 때도 두 요소가 함께 남지 않는 쌍(한쪽이 다른 쪽을 짓기 전에 철거: 위상은 구간이라 같은 위상의 선후는 모르고
    철거는 그 위상 안에서 끝난다)만 뺀다. 요소마다 "남는 위상 집합"(비트)을 한 번만 구해 쥔다. 위상을 쓰지 않은 프로젝트(bound_pred 가 아무것도 빼지 않는다)는 (None, None, 이름)이라
    호출한 쪽이 이전 경로 그대로 돈다. 목록에 없는 위상 이름은 PHASE_UNKNOWN."""
    from dobim_core import viewphase as PHV
    names = g.q(PHV.phase_names)
    if phase is not None:
        vi = phase_ref(g, phase)[1]
        hid = PHV.bound_pred(g, vi)
        if hid is None:
            return None, None, names[vi]
        return hid, (lambda a, b: hid(a) or hid(b)), names[vi]
    preds = [PHV.bound_pred(g, v) for v in range(len(names))]
    if preds[0] is None:   # 위상 판정이 늘 같은 한 방식이라 한 위상이 None 이면 모두 None 이다(위상 속성이 없는 프로젝트)
        return None, None, None
    memo: dict = {}

    def alive(e):
        m = memo.get(e)
        if m is None:
            m = 0
            for v, h in enumerate(preds):
                if not h(e):
                    m |= 1 << v
            memo[e] = m
        return m

    def apart(a, b):
        return not (alive(a) & alive(b))
    apart.alive = alive   # 쌍 판정이 쥔 "남는 위상 집합"(비트) 판정: 큰 중복 묶음을 위상 구간으로 나눌 때(commands_check._interval_cliques) 같은 판정을 쓴다
    return None, apart, None


# ================================================================ 일람표 범위
def option_filter(g, options):
    """옵션 인자만 푼 (빼는 요소 판정 함수 또는 None, 설명 dict 또는 None). 이전 resolve 의 옵션 쪽 그대로다."""
    sets = g.q(OPV.option_sets)
    if not sets:
        if isinstance(options, dict) and options:   # 세트가 없는 프로젝트에서 세트를 지정하면 모르는 세트다
            s0 = next(iter(options))
            raise _unknown(sets, s0, options[s0])
        return None, None
    if options == "all":   # 전체: 아무것도 빼지 않는다(세트별 선택이 없다)
        return None, {"mode": "all"}
    choice, mode = choice_for(g, options)
    info = {"mode": mode, "choice": choice}
    hid = option_hidden(g, choice)
    return (hid.__contains__ if hid else None), info


def resolve(g, options, view, phase=None, phase_filter=None):
    """(빼는 요소 판정 함수 또는 None, 응답에 더할 설명 dict 또는 None).
    판정 함수 = 요소 id -> 빼는가. None 이면 아무것도 빼지 않는다. 설명은 옵션 세트가 있거나 view·위상 인자를 줬을 때만 있다(그 밖은 응답이 이전과 같다).
    위상 인자를 주면 설명에 phase({phase, filter})가 더해진다(옵션 세트가 없는 프로젝트는 mode main·choice 빈 사전으로 시작한다)."""
    from dobim_core import drawing as D
    from dobim_core import viewphase as PHV
    if view is not None:
        info = {"mode": "view", "view": view, "choice": g.q(OPV.view_choice, view)}
        ph = g.q(PHV.view_phase, view)
        if ph is not None:
            info["phase"] = {"phase": g.q(PHV.phase_names)[ph[0]], "filter": ph[1]}
        return D._hidden_pred(g, view), info
    hid, info = option_filter(g, options)
    if phase is None and phase_filter is None:
        return hid, info
    ph_hid, ph_info = phase_hidden(g, phase, phase_filter)
    info = dict(info) if info is not None else {"mode": "all" if options == "all" else "main", "choice": {}}
    info["phase"] = ph_info
    return either(hid, ph_hid), info
