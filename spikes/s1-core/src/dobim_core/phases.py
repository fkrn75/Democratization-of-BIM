# SPDX-License-Identifier: MPL-2.0
"""위상(단계, phase) 기초 (W2 예순 번째 PR, 계획표 VIEW-22).

리모델링·증축 도면은 기존·신설·철거를 나눠 그린다(기존은 회색, 철거는 파선, 신설은 실선). 이 모듈은 위상의 저장 규약·값 검사·판정(순수 계산)과
명령이 끝난 직후 거는 엔진 훅(새 요소에 생성 위상 표시, 위상 속성 검사)을 맡는다. 명령은 commands_phase.py, 그래프 질의는 viewphase.py.
ifcopenshell 을 import 하지 않는다.

저장
  - 프로젝트 위상 목록: 비 IFC 의도 요소 `phases`(고정 id ID, 프로젝트당 하나, 정의는 DoBIM_Defs 로 IFC 를 왕복한다)
        params = {"name": "phases", "names": [위상 이름 ...], ["work_view": 뷰 id], ["work_phase": 위상 이름]}
    names 는 순서 있는 이름 목록(1~NAMES_MAX 개, 서로 다르다). **기본은 위상 하나(DEFAULT)이고 기본이면 행이 없다**: 위상을 한 번도 건드리지 않은 프로젝트의
    저장 파일·IFC·해시·도면은 이전과 같다(baseline.md 119.2). work_view·work_phase 는 새 요소가 받는 생성 위상의 기준(둘 중 하나만)이다.
  - 요소의 위상: 속성셋 `Phasing` 의 `PhaseCreated`(생성 위상)·`PhaseDemolished`(철거 위상) 글(위상 이름). 보통 속성이라 pset.set·undo·병합·IFC 내보내기·가져오기가 그대로 따라가고
    (속성 이름 규칙 때문에 공백 없는 이름을 쓴다) 위상을 쓰지 않은 요소는 속성셋 자체가 없다 = IFC 에 아무것도 싣지 않는다.
    생성 위상이 없으면 **첫 위상**이다(위상을 더하기 전부터 있던 요소가 기존이 된다). 철거 위상이 없으면 철거되지 않는다.
  - 뷰의 위상: 뷰 params 의 선택 키 `phase`(위상 이름, 없으면 마지막 위상)와 `phase_filter`(FILTERS 중 하나 또는 프로젝트의 사용자 필터 이름, 없으면 all). 둘 다 없으면 위상 설정이 없는 뷰라
    도면은 이전과 바이트까지 같다.
  - 사용자 필터·그래픽(W2 일흔두 번째 PR, baseline.md 131절): 같은 phases 행의 선택 키 `filters`·`graphics`. 설정을 쓰지 않으면 키가 없고 내장 규칙(FILTER_SHOWS·STYLE) 그대로다.
    필터 판정은 rule(cfg, 이름) 한 곳을 거친다(viewphase.filter_rule 이 질의로 부른다).

판정(status): 요소의 (생성 번호 c, 철거 번호 d)와 뷰 위상 번호 v 로
    c > v            -> future     (아직 짓지 않았다: 안 보인다)
    d < v            -> gone       (이미 철거했다: 안 보인다)
    d == v, c == v   -> temporary  (임시: 같은 위상에서 짓고 헐린 것. W2 일흔한 번째 PR 전에는 철거로 판정했다)
    d == v           -> demolished (철거: 이 위상에서 헐린다)
    c == v           -> new        (신설)
    그 밖(c < v)      -> existing   (기존)
위상 이름이 목록에 없으면(외래 파일 등) 생성은 첫 위상, 철거는 없는 것으로 본다.
"""
from __future__ import annotations

import hashlib

NAME = "phases"
DEFAULT = "신설"                   # 기본 위상 하나의 이름(위상을 쓰지 않은 프로젝트의 목록). 리모델링이면 이름을 바꿔(phase.rename) 첫 위상을 "기존"으로 쓰고 뒤에 "신설"을 더한다
NAMES_MAX = 20
NAME_MAX = 64
PSET = "Phasing"
P_CREATED = "PhaseCreated"
P_DEMOLISHED = "PhaseDemolished"

STATUSES = ("existing", "new", "demolished", "temporary", "future", "gone")   # temporary(임시)는 W2 일흔한 번째 PR: 뷰 위상에서 짓고 같은 위상에서 헐린 요소(baseline.md 130절)
FILTERS = ("all", "new", "existing_new", "demolition")
FILTER_LABEL = {"all": "전체 보기", "new": "신설만", "existing_new": "기존+신설", "demolition": "철거 표시"}
# 임시(Revit 의 Temporary: 같은 위상에서 짓고 헐린 것, 위상 필터 표에서 별도 줄)는 전체 보기에서만 보인다. 신설만·기존+신설·철거 표시에서는 숨는다: 임시는 기존도 신설도 철거 대상도 아닌 공사 중 가설물이다(baseline.md 130절 규약표)
FILTER_SHOWS = {"all": frozenset({"existing", "new", "demolished", "temporary"}), "new": frozenset({"new"}),
                "existing_new": frozenset({"existing", "new"}), "demolition": frozenset({"existing", "demolished"})}
GRAY = "#808080"
STYLE = {"existing": {"color": GRAY}, "demolished": {"dash": True}, "temporary": {"dash": True}}   # 상태별 기본 그래픽(없으면 재정의 없음). dash 는 위상만 만드는 내부 재정의다(선을 파선 조각으로 나눈다). 임시는 이전(철거로 판정)과 같은 파선이라 전체 보기 그림이 바뀌지 않는다
REFERENCE_KINDS = frozenset({"grid", "refplane", "level", "modelline", "modeltext"})   # 기준·주석 요소(W2 예순네 번째 PR): 위상·옵션 속성을 줄 수 없는 종류라 위상 필터·위상 그래픽(회색·파선)·옵션 숨김을 받지 않는다(통심선·참조 평면·레벨·모델 선·모델 문자). 늘 첫 위상으로 판정돼 "신설만" 뷰에서 사라지던 것을 막는다
HOST_FOLLOW_KINDS = frozenset({"wallsweep"})   # 호스트 종속 요소(W2 예순다섯 번째 PR): 위상·옵션 속성을 줄 수 없고 호스트 벽의 판정(필터·회색·파선·옵션 숨김)을 그대로 따른다(viewphase.follow). 벽 스윕·리빌 인스턴스 행. 문·창은 속성을 줄 수 있어 이 집합이 아니라 속성이 없을 때만 따른다(W2 예순일곱 번째 PR: viewphase.phase_eff·viewopt.option_eff)
STAMP_EXTRA = frozenset({"space.from_walls", "railing.from_stair", "railing.from_slab", "beam.grid"})   # 이름이 .create·.place 가 아니어도 새 요소를 만드는 커맨드


def _det_id(*parts) -> str:
    """commands._det_id 와 같은 규칙(22자 id). 이 모듈이 commands 를 import 하지 않게 한 벌 둔다(시험이 같음을 확인한다)."""
    alpha = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
    n = int.from_bytes(hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()[:16], "big")
    out = []
    for _ in range(22):
        out.append(alpha[n & 63])
        n >>= 6
    return "".join(reversed(out))


ID = _det_id("phases", "project")   # 위상 목록 행의 고정 id(프로젝트당 하나)


# ================================================================ 값 검사 (kinds 가 부른다)
def _text_ok(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= NAME_MAX and "\x00" not in v


def _id_ok(v) -> bool:
    return isinstance(v, str) and len(v) == 22 and all(c.isascii() and (c.isalnum() or c in "_$") for c in v)


# ================================================================ 프로젝트 단위 사용자 설정 (W2 일흔두 번째 PR, baseline.md 131절)
# 위상 필터 표(필터마다 상태별 표시·재정의·숨김)와 위상 그래픽 재정의 표(상태별 선 그래픽)를 프로젝트가 정한다(Revit 의 Phase Filters·Graphic Overrides).
# 설정을 쓰지 않은 프로젝트는 위 FILTER_SHOWS·STYLE 그대로이고 phases 행에 두 키가 없다(저장·그림·해시가 이전과 같다).
#   filters  = [{"name": 사용자 필터 이름, "shows": {상태: "show"|"override"|"hide"}}] 네 상태(FILTER_STATUSES)를 모두 적는다
#   graphics = {상태: 그래픽} 기본(STYLE)과 다른 상태만. 그래픽 = {"color": "#rrggbb", "dash": true, "cut_weight": mm, "proj_weight": mm, "halftone": true} 일부(없으면 원래 그래픽)
FILTER_STATUSES = ("existing", "new", "demolished", "temporary")   # 필터 표가 정하는 상태(미래·이미 철거는 어느 필터에서도 늘 숨는다)
MODES = ("show", "override", "hide")   # show = 요소 원래 그래픽으로 보임, override = 상태의 위상 그래픽으로 보임, hide = 숨김
FILTERS_MAX = 20
GRAPHIC_KEYS = ("color", "dash", "cut_weight", "proj_weight", "halftone")
SCHED_ONLY = ("existing", "demolished", "temporary")   # 일람표 전용 필터 이름(schedopt.SCHED_FILTERS): 사용자 필터 이름과 겹치지 않게 막는다
SCHED_ONLY_LABEL = ("기존만", "철거만", "임시만")
RESERVED = frozenset(FILTERS) | frozenset(SCHED_ONLY) | frozenset(FILTER_LABEL.values()) | frozenset(SCHED_ONLY_LABEL)   # 내장 필터 이름·표시 이름: 사용자 필터가 덮거나 흉내 낼 수 없다


def graphic_error(status, g) -> str | None:
    """상태 하나의 위상 그래픽 값 검사(없으면 None). 빈 그래픽은 기본에 그래픽이 있는 상태에서 '원래 그래픽으로 보기'를 뜻한다."""
    from dobim_core import kinds as K
    if status not in FILTER_STATUSES or not isinstance(g, dict) or not set(g) <= set(GRAPHIC_KEYS):
        return f"phases.graphics[{status}] 값이 올바르지 않다"
    if not g and not STYLE.get(status):
        return f"phases.graphics[{status}] 가 기본 그래픽과 같다(기본은 저장하지 않는다)"
    for k, v in g.items():
        ok = (K.color_ok(v) if k == "color" else v is True if k in ("dash", "halftone") else (isinstance(v, float) and K.VG_WEIGHT[0] <= v <= K.VG_WEIGHT[1]))
        if not ok:
            return f"phases.graphics[{status}].{k} 값이 올바르지 않다"
    if g == STYLE.get(status, {}):
        return f"phases.graphics[{status}] 가 기본 그래픽과 같다(기본은 저장하지 않는다)"
    return None


def cfg_error(p) -> str | None:
    """phases 행의 사용자 설정 키(filters·graphics) 값 검사(없으면 None)."""
    from dobim_core import kinds as K
    if "filters" in p:
        fl = p["filters"]
        if not isinstance(fl, list) or not 1 <= len(fl) <= FILTERS_MAX:
            return f"phases.filters 는 필터 1~{FILTERS_MAX}개 목록이어야 한다(없으면 키를 두지 않는다)"
        names = []
        for f in fl:
            if not isinstance(f, dict) or set(f) != {"name", "shows"} or not K.text_ok(f["name"], 1, NAME_MAX) or f["name"] in RESERVED:
                return "phases.filters 의 필터 이름·모양이 올바르지 않다(내장 필터 이름은 쓸 수 없다)"
            sh = f["shows"]
            if not isinstance(sh, dict) or set(sh) != set(FILTER_STATUSES) or not all(m in MODES for m in sh.values()):   # 키 순서는 정의 글(키 정렬 JSON)을 왕복하면 사라지므로 보지 않는다
                return f"phases.filters[{f['name']}].shows 는 네 상태 {list(FILTER_STATUSES)} 를 모두 적고 값은 {list(MODES)} 중 하나여야 한다"
            names.append(f["name"])
        if len(set(names)) != len(names):
            return "phases.filters 의 이름이 겹친다"
    if "graphics" in p:
        gr = p["graphics"]
        if not isinstance(gr, dict) or not gr:
            return "phases.graphics 는 비어 있지 않은 {상태: 그래픽}이어야 한다(없으면 키를 두지 않는다)"
        for s, g in gr.items():
            if (e := graphic_error(s, g)) is not None:
                return e
    return None


def params_error(p) -> str | None:
    """phases 행 params 의 문제(없으면 None). 기본 목록·기준 없음·사용자 설정 없음은 정규형이 아니라 거절한다(그런 프로젝트는 행이 없다)."""
    if not isinstance(p, dict) or p.get("name") != NAME or not {"name", "names"} <= set(p) or not set(p) <= {"name", "names", "work_view", "work_phase", "filters", "graphics"}:
        return "phases 의 파라미터 이름이 다르다"
    names = p["names"]
    if not isinstance(names, list) or not 1 <= len(names) <= NAMES_MAX or not all(_text_ok(n) for n in names) or len(set(names)) != len(names):
        return f"phases.names 는 서로 다른 위상 이름 1~{NAMES_MAX}개여야 한다"
    if "work_view" in p and "work_phase" in p:
        return "phases 는 work_view 와 work_phase 를 함께 가질 수 없다"
    if "work_view" in p and not _id_ok(p["work_view"]):
        return "phases.work_view 값이 올바르지 않다"
    if "work_phase" in p and p["work_phase"] not in names:
        return "phases.work_phase 가 위상 목록에 없다"
    if (e := cfg_error(p)) is not None:
        return e
    if names == [DEFAULT] and not ({"work_view", "work_phase", "filters", "graphics"} & set(p)):
        return "phases 가 기본 목록과 같다(기본 목록은 저장하지 않는다)"
    return None


def params_of(names, work_view=None, work_phase=None, filters=None, graphics=None) -> dict | None:
    """저장 params(정규형). 기본 목록이고 기준·사용자 설정이 없으면 None(행이 없다). filters·graphics 가 비어 있으면(None·빈 목록·빈 사전) 키를 두지 않는다."""
    names = list(names)
    if names == [DEFAULT] and work_view is None and work_phase is None and not filters and not graphics:
        return None
    out = {"name": NAME, "names": names}
    if work_view is not None:
        out["work_view"] = work_view
    elif work_phase is not None:
        out["work_phase"] = work_phase
    if filters:
        out["filters"] = [{"name": f["name"], "shows": dict(f["shows"])} for f in filters]
    if graphics:
        out["graphics"] = {s: dict(graphics[s]) for s in FILTER_STATUSES if s in graphics}
    return out


def view_keys_error(p) -> str | None:
    """뷰 params 의 위상 키(phase·phase_filter) 값 검사(kinds 의 뷰 검사가 부른다). 이름이 목록에 있는지는 명령이 본다."""
    if "phase" in p and not _text_ok(p["phase"]):
        return "view.phase 값이 올바르지 않다"
    if "phase_filter" in p and not _text_ok(p["phase_filter"]):   # 내장 필터 이름 또는 프로젝트의 사용자 필터 이름(W2 일흔두 번째 PR). 어느 이름이 있는지는 프로젝트가 정하므로 명령이 본다(PHASE_FILTER_UNKNOWN)
        return "view.phase_filter 값이 올바르지 않다"
    return None


# ================================================================ 읽기 도우미
def names_of(params) -> tuple:
    """위상 이름 목록(행이 없으면 기본 하나)."""
    return tuple(params["names"]) if params is not None else (DEFAULT,)


def row_params(st):
    """상태(State)에서 위상 행 params 또는 None."""
    r = st.el.get(ID)
    return r["params"] if r is not None and r["kind"] == "phases" else None


def view_index(names, name) -> int:
    """뷰 위상 번호: 이름이 목록에 있으면 그 번호, 없으면(설정 없음·지워진 이름) 마지막 위상."""
    return names.index(name) if isinstance(name, str) and name in names else len(names) - 1


VIEW_KEYS = ("phase", "phase_filter")   # 뷰·뷰 템플릿의 위상 키(둘 다 선택). 템플릿이 가진 키는 따르는 뷰의 값을 이긴다(baseline.md 120절)


def view_keys(p, tp=None) -> tuple:
    """뷰 params(p) 와 그 뷰가 따르는 템플릿 params(tp, 없으면 None) -> 지금 적용되는 (위상 이름, 위상 필터) 각각 없으면 None.
    템플릿이 가진 키는 템플릿 값이고(뷰 자신의 값은 무시) 템플릿에 없는 키는 뷰 자신의 값이다: 위상 키가 없는 템플릿(이전 템플릿 전부)은 뷰 설정에 아무 영향이 없다."""
    return tuple((tp[k] if tp is not None and k in tp else p.get(k)) for k in VIEW_KEYS)


def classify(c: int, d, v: int) -> str:
    """생성 번호 c·철거 번호 d(없으면 None)·뷰 위상 번호 v -> 상태(모듈 설명의 표)."""
    if c > v:
        return "future"
    if d is not None:
        if d < v:
            return "gone"
        if d == v:
            return "temporary" if c == v else "demolished"   # c > v 는 위에서 미래로 갔다: 여기서 c == v 면 생성 = 철거 = 뷰 위상
    return "new" if c == v else "existing"


def status(names, created, demolished, v: int) -> str:
    """요소의 위상 속성 값(이름 또는 None)과 뷰 위상 번호로 상태를 판정한다."""
    c = names.index(created) if isinstance(created, str) and created in names else 0
    d = names.index(demolished) if isinstance(demolished, str) and demolished in names else None
    return classify(c, d, v)


# ---------------------------------------------------------------- 필터 조회 (한 곳: 그림·장면·집기·스냅·일람표·주석이 모두 이 판정을 거친다)
def cfg_of(params):
    """phases 행 params -> 사용자 설정 (필터 튜플, 그래픽 튜플) 또는 None(사용자 설정 없음 = 이전과 같다). 값 비교로 질의가 끊기도록 순수 튜플이다:
    필터 = ((이름, (네 상태의 방식 ...)) ...), 그래픽 = ((상태, ((키, 값) ...)) ...)."""
    if params is None:
        return None
    fl, gr = params.get("filters"), params.get("graphics")
    if not fl and not gr:
        return None
    return (tuple((f["name"], tuple(f["shows"][s] for s in FILTER_STATUSES)) for f in fl or ()),
            tuple((s, tuple(sorted(gr[s].items()))) for s in FILTER_STATUSES if gr and s in gr))   # 키 순서와 무관하게 늘 같은 값(저장 글을 왕복하면 키 순서가 바뀐다)


def graphic_table(cfg) -> dict:
    """상태 -> 위상 그래픽(기본 STYLE 위에 프로젝트 설정을 덮은 것). 설정이 없으면 STYLE 그 자체다."""
    if cfg is None or not cfg[1]:
        return STYLE
    t = dict(STYLE)
    for s, items in cfg[1]:
        t[s] = dict(items)
    return t


def user_names(cfg) -> tuple:
    """사용자 필터 이름(만든 순서)."""
    return tuple(n for n, _m in cfg[0]) if cfg is not None else ()


def filter_known(cfg, name) -> bool:
    """뷰·명령이 쓸 수 있는 필터 이름인가(내장 또는 사용자)."""
    return name in FILTER_SHOWS or (cfg is not None and any(n == name for n, _m in cfg[0]))


def rule(cfg, name) -> tuple:
    """필터 name 의 규칙 (보이는 상태 집합, {상태: 위상 그래픽}). 보이는 상태의 그래픽은 style.get(상태, {}) 이다(없으면 요소 원래 그래픽).
    내장 필터는 보이는 모든 상태에 위상 그래픽을 건다(이전과 같다: 설정이 없으면 (FILTER_SHOWS[name], STYLE) 그 객체). 사용자 필터는 상태마다 show(원래 그래픽)·
    override(위상 그래픽)·hide(숨김). 이름을 모르면(지운 필터를 쥔 뷰·가져온 파일) 전체 보기(all)로 본다: 어느 경우에도 예외를 내지 않는다."""
    table = graphic_table(cfg)
    s = FILTER_SHOWS.get(name)
    if s is not None:
        return s, table
    if cfg is not None:
        for n, modes in cfg[0]:
            if n == name:
                return (frozenset(st for st, m in zip(FILTER_STATUSES, modes) if m != "hide"),
                        {st: table.get(st, {}) for st, m in zip(FILTER_STATUSES, modes) if m == "override"})
    return FILTER_SHOWS["all"], table


def new_target(st) -> tuple:
    """새 요소가 받을 생성 위상 (이름, 출처 "last"|"view"|"phase"). 행이 없거나 위상이 하나면 목록의 마지막(= 첫) 위상이다."""
    p = row_params(st)
    names = names_of(p)
    if p is not None:
        wv = p.get("work_view")
        if wv is not None:
            vr = st.el.get(wv)
            if vr is not None and vr["kind"] == "view":
                tr = st.el.get(vr["params"].get("template"))   # 템플릿이 뷰 위상을 정하면 그 값이다(120절)
                n = view_keys(vr["params"], tr["params"] if tr is not None and tr["kind"] == "vtemplate" else None)[0]
                return (n, "view") if n in names else (names[-1], "view")
        wp = p.get("work_phase")
        if wp in names:
            return wp, "phase"
    return names[-1], "last"


def follows_host(ctx, eid: str, pset: str):
    """속성셋 pset(위상 Phasing 또는 디자인 옵션 DesignOption)이 없어 호스트 벽의 판정을 따르는 문·창 eid 의 호스트 벽 id, 아니면 None(W2 예순여덟 번째 PR).
    viewphase.opening_hosts 와 같은 규약이다: 자기 속성셋이 없고 hosts 관계의 호스트 벽이 그 속성셋을 가지면 따른다. 커맨드가 속성을 지운 직후의 상태를 읽어
    "지운 요소가 이제 어디를 따르는가"를 응답에 싣는 데 쓴다(속성셋이 비면 엔진이 지우므로 속성이 없는 요소만 따른다)."""
    if pset in ctx.psets(eid):
        return None
    for h in ctx.rels_in("hosts", eid):
        if pset in ctx.psets(h):
            return h
    return None


# ================================================================ 엔진 훅
def phaseable_kinds() -> frozenset:
    """위상 속성을 가질 수 있는 요소 종류: 도면이 그리는 모델 요소(geometric)와 외래 요소. 종류 표(kinds)는 이 모듈을 import 하므로 부를 때 읽는다."""
    from dobim_core import kinds as K
    return frozenset(k for k, v in K.ELEMENT_KINDS.items() if v.geometric) | {"foreign"}


def stamps(name: str) -> bool:
    """이 커맨드가 만든 새 요소에 생성 위상을 표시하는가(새 요소를 처음부터 만드는 커맨드만). 복사·분할처럼 기존 요소에서 나온 요소는 원본의 속성이 따라오는 대로 둔다."""
    return name.endswith((".create", ".place")) or name in STAMP_EXTRA


def enforce(ctx, name: str) -> None:
    """엔진 훅: 커맨드 하나가 끝난 직후. ① 위상 목록이 둘 이상이면 새 요소에 생성 위상을 표시한다 ② 이 커맨드가 위상 속성을 쓴 요소의 값을 검사한다:
    이름이 위상 목록에 있어야 하고(PHASE_UNKNOWN) 철거 위상이 생성 위상보다 앞일 수 없다(PHASE_ORDER). 오류면 트랜잭션이 되돌아가 아무것도 바뀌지 않는다.
    되돌리기·병합이 만든 효과는 이미 검사를 거친 값의 복원이라 건너뛴다. 위상 속성도 새 요소도 없는 커맨드는 효과 한 번 훑고 끝난다."""
    from dobim_core.errors import DobimError
    if name.startswith(("history.", "merge.")) or not ctx.effects:
        return
    st = ctx.st
    touched: set = set()
    born: list = []
    for e in ctx.effects:
        t = e[0]
        if t == "pset":
            if e[2] == PSET:
                touched.add(e[1])
        elif t == "el" and e[2] is None and e[3] is not None:
            born.append(e[1])
    p = row_params(st) if st.ph else None   # st.ph: 위상 목록 행 색인(엔진 State). 위상을 쓰지 않은 프로젝트는 행을 찾지 않는다
    if born and p is not None and len(p["names"]) > 1 and stamps(name) and not name.startswith("phase."):
        target, _src = new_target(st)
        if target != p["names"][0]:   # 첫 위상은 표시가 없는 것과 같다
            ok_kinds = phaseable_kinds()
            for eid in born:
                r = st.el.get(eid)
                if r is None or r["kind"] not in ok_kinds or r["kind"] == "foreign":
                    continue
                if ctx.eng.ifc.get_psets(eid).get(PSET, {}).get(P_CREATED) is None:   # 복사해 온 속성이 있으면 그대로 둔다
                    ctx.set_prop(eid, PSET, P_CREATED, target)
                    touched.add(eid)
    if not touched:
        return
    names = names_of(p)
    for eid in sorted(touched):
        r = st.el.get(eid)
        if r is None or eid not in ctx.eng.ifc.ents:
            continue
        props = ctx.eng.ifc.get_psets(eid).get(PSET, {})
        c, d = props.get(P_CREATED), props.get(P_DEMOLISHED)
        for key, val in ((P_CREATED, c), (P_DEMOLISHED, d)):
            if val is not None and (not isinstance(val, str) or val not in names):
                raise DobimError("PHASE_UNKNOWN", f"{eid} 의 {key} 가 위상 목록에 없다: {val!r}", path="/id",
                                 hint="phase.list 로 위상 이름을 확인하거나 phase.add 로 위상을 더하세요", details={"element": eid, "property": key, "phase": val, "phases": list(names)})
        if d is not None and names.index(c if c is not None else names[0]) > names.index(d):
            raise DobimError("PHASE_ORDER", f"{eid} 의 철거 위상({d})이 생성 위상({c if c is not None else names[0]})보다 앞이다", path="/id",
                             hint="철거 위상은 생성 위상과 같거나 뒤여야 한다(위상 목록의 순서)", details={"element": eid, "created": c if c is not None else names[0], "demolished": d})
