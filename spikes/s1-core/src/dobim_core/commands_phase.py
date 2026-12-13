# SPDX-License-Identifier: MPL-2.0
"""위상(단계) 기초 커맨드 (W2 예순 번째 PR, 계획표 VIEW-22). 저장 규약·판정은 phases.py, 뷰 그림에 거는 질의는 viewphase.py, 설계는 baseline.md 119절.

- phase.list      프로젝트 위상 목록(번호·이름·그 위상을 생성·철거 위상으로 쓰는 요소 수·뷰 수), 새 요소가 받을 위상, 위상 필터 정의
- phase.add       위상을 목록 맨 뒤에 더한다(before·after 로 끼우기: W2 일흔여섯 번째 PR, baseline.md 135절)
- phase.move      위상의 순서를 바꾼다(첫 위상이 바뀌면 표시 없는 요소에 지금의 첫 위상 이름을 새긴다. 철거가 생성보다 앞서는 요소는 거절하거나 clamp)
- phase.rename    위상 이름을 바꾼다(그 이름을 쓰는 요소 속성·뷰·새 요소 기준이 함께 바뀐다)
- phase.delete    위상을 지운다(쓰는 요소·뷰·기준이 없고 첫 위상이 아닐 때만. into 로 이웃 위상에 합쳐 지울 수도 있다)
- phase.set       요소의 생성 위상·철거 위상을 정하거나 지운다(철거 위상은 생성 위상보다 앞일 수 없다). ids 대신 select 로 조건 선택, follow_hosted 로 호스트 따르기 정리
- phase.work.set  새 요소가 생성 위상을 어디서 받을지 정한다(뷰의 위상 / 이름 / 기본 = 마지막 위상)
- phase.status    뷰 기준으로 요소를 기존·신설·철거·(임시)·미래·이미 철거로 판정한 개수와 요소별 판정(임시 = 같은 위상에서 짓고 헐린 요소, baseline.md 130절)
- view.phase.set  뷰의 위상과 위상 필터(내장 또는 사용자 필터)를 정한다(위상 설정이 없는 뷰는 이전과 같이 그린다)
- phase.filter.set 프로젝트의 사용자 위상 필터를 만들고 고치고 이름을 바꾸고 지운다(상태별 표시·재정의·숨김, W2 일흔두 번째 PR, baseline.md 131절)
- phase.graphic.set 상태별 위상 그래픽(선 색·파선·굵기·하프톤)을 고친다(내장 필터와 사용자 필터의 재정의가 이 표를 쓴다)
요소의 위상은 속성셋 Phasing 이라 undo·병합·IFC 내보내기·가져오기가 보통 속성과 같게 따라간다. 위상 목록은 비 IFC 의도 요소(phases, 프로젝트당 하나, 기본이면 행이 없다).
사용자 필터·그래픽도 같은 phases 행의 선택 키(filters·graphics)라 저장·IFC 왕복·실행 취소·병합을 그대로 탄다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from collections import Counter
from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import phases as PH
from dobim_core import viewphase as PHV
from dobim_core.commands import A, Id, Name, command, row
from dobim_core.errors import DobimError

PhaseStatusName = Literal["existing", "new", "demolished", "temporary"]
PhaseMode = Literal["show", "override", "hide"]
GraphicKey = Literal["color", "dash", "cut_weight", "proj_weight", "halftone"]
assert set(PhaseStatusName.__args__) == set(PH.FILTER_STATUSES) and set(PhaseMode.__args__) == set(PH.MODES) and set(GraphicKey.__args__) == set(PH.GRAPHIC_KEYS)
Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$", description='선·채움 색 "#rrggbb"')]
Weight = Annotated[float, Field(ge=K.VG_WEIGHT[0], le=K.VG_WEIGHT[1], allow_inf_nan=False, description="선 굵기(용지 mm)")]
SAMPLE_MAX = 5   # 오류 details 에 싣는 쓰는 요소 id 표본 수
STATUS_ITEMS_MAX = 200
_KEEP = object()   # _put_list: 이 값은 지금 행의 것을 그대로 둔다


# ---------------------------------------------------------------- 공용
def _names(ctx) -> list:
    return list(PH.names_of(PH.row_params(ctx.st)))


def _marks(ctx) -> dict:
    """위상 속성을 가진 요소 -> (생성 위상, 철거 위상). 지금 프로젝트에 있는 요소만."""
    return {e: m for e, m in ctx.eng.ifc.prop_map(PH.PSET, (PH.P_CREATED, PH.P_DEMOLISHED)).items() if e in ctx.st.el}


def _put_list(ctx, names, work_view=None, work_phase=None, filters=_KEEP, graphics=_KEEP) -> None:
    """위상 목록 행을 쓴다. 기본 목록(위상 하나·기준 없음·사용자 설정 없음)이면 행을 지운다: 위상을 쓰지 않은 프로젝트와 저장 바이트가 같다.
    사용자 필터·그래픽(W2 일흔두 번째 PR)은 따로 주지 않으면 지금 행의 것을 그대로 둔다(이름·기준만 바꾸는 명령이 설정을 잃지 않는다)."""
    old = PH.row_params(ctx.st)
    if filters is _KEEP:
        filters = old.get("filters") if old is not None else None
    if graphics is _KEEP:
        graphics = old.get("graphics") if old is not None else None
    new = PH.params_of(names, work_view, work_phase, filters, graphics)
    if new is None:
        ctx.put_el(PH.ID, None)
        return
    if old is None and ctx.external_def(PH.ID):
        ctx.warn("가져온 파일에 위상 목록 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
    ctx.put_el(PH.ID, row("phases", "", "project.phases", new))


def _unknown(name, names, path) -> DobimError:
    return DobimError("PHASE_UNKNOWN", f"위상 목록에 없는 이름이다: {name}", path=path, hint="phase.list 로 위상 이름을 확인하거나 phase.add 로 위상을 더하세요",
                      details={"phase": name, "phases": list(names)})


def _usage(ctx, name: str) -> dict:
    """위상 이름 name 을 쓰는 곳: 생성 위상·철거 위상으로 쓰는 요소, 뷰, 새 요소 기준."""
    marks = _marks(ctx)
    cre = sorted(e for e, (c, _d) in marks.items() if c == name)
    dem = sorted(e for e, (_c, d) in marks.items() if d == name)
    views = sorted(v for v in ctx.st.by_kind.get("view", ()) if ctx.st.el[v]["params"].get("phase") == name)
    tmpl = sorted(t for t in ctx.st.by_kind.get("vtemplate", ()) if ctx.st.el[t]["params"].get("phase") == name)   # 뷰 템플릿이 정하는 뷰 위상(W2 예순한 번째 PR, 120절)
    p = PH.row_params(ctx.st)
    return {"created": cre, "demolished": dem, "views": views, "templates": tmpl, "work": p is not None and p.get("work_phase") == name}


def _filter_unknown(name, cfg, path) -> DobimError:
    return DobimError("PHASE_FILTER_UNKNOWN", f"위상 필터가 없다: {name}", path=path, hint="phase.list 의 filters 로 이름을 확인하거나 phase.filter.set 으로 사용자 필터를 만드세요",
                      details={"filter": name, "filters": list(PH.FILTERS) + list(PH.user_names(cfg))})


def _filter_usage(ctx) -> dict:
    """사용자 필터 이름 -> 쓰는 뷰·뷰 템플릿 {"views": [id], "templates": [id]}(내장 필터는 세지 않는다). 종속 뷰의 복사본도 같은 값이라 모두 센다."""
    use: dict = {}
    for kind, key in (("view", "views"), ("vtemplate", "templates")):
        for v in sorted(ctx.st.by_kind.get(kind, ())):
            f = ctx.st.el[v]["params"].get("phase_filter")
            if f is not None and f not in PH.FILTER_SHOWS:
                use.setdefault(f, {"views": [], "templates": []})[key].append(v)
    return use


def _phaseable(ctx, eid: str) -> dict:
    r = ctx.row(eid)
    if r["kind"] not in PH.phaseable_kinds():
        raise DobimError("CONSTRAINT", f"위상을 가질 수 없는 요소다({r['kind']}): {eid}", path="/ids",
                         hint="도면이 그리는 모델 요소(벽·문·슬래브·계단·지붕·패밀리 인스턴스·외래 요소 등)만 위상을 가진다")
    return r


# ================================================================ phase.list
class PhaseList(A):
    pass


@command("phase.list", kind="query", risk="read", group="project.phases",
         summary="프로젝트 위상(단계) 목록: 번호·이름·그 위상을 생성·철거 위상으로 쓰는 요소 수·쓰는 뷰 수, 새 요소가 받을 위상, 위상 필터. 위상을 쓰지 않았으면 기본 위상 하나. 요소 수는 자기 속성만 센다: 호스트 벽의 위상을 따르는 문·창은 있을 때만 별도 키(elements.following·phases[].follows_created·follows_demolished)로 낸다",
         args=PhaseList, idempotent=True, since="0.60", examples=[{}])
def phase_list(ctx, a: PhaseList):
    p = PH.row_params(ctx.st)
    names = list(PH.names_of(p))
    marks = _marks(ctx)
    cre = Counter(c for c, _d in marks.values() if c in names)
    dem = Counter(d for _c, d in marks.values() if d in names)
    unknown = sum(1 for c, d in marks.values() for x in (c, d) if x is not None and x not in names)
    nv = Counter(ctx.st.el[v]["params"]["phase"] for v in ctx.st.by_kind.get("view", ()) if ctx.st.el[v]["params"].get("phase") in names)
    kinds = PH.phaseable_kinds()
    total = sum(ctx.st.count.get(k, 0) for k in kinds)
    marked_c = sum(1 for c, _d in marks.values() if c in names)
    tgt, src = PH.new_target(ctx.st)
    items = [{"index": i, "name": n, "created": cre[n], "demolished": dem[n], "views": nv[n], "first": i == 0, "last": i == len(names) - 1} for i, n in enumerate(names)]
    out = {"phases": items, "default": p is None, "id": PH.ID if p is not None else None,
           "new": {"phase": tgt, "source": src, "view": p.get("work_view") if src == "view" else None},   # 지워진 뷰를 가리키는 기준은 없는 것으로 보고 마지막 위상을 쓴다
           "elements": {"phaseable": total, "marked_created": marked_c, "first_phase_implicit": total - marked_c, "unknown_names": unknown},
           "filters": [{"name": f, "label": PH.FILTER_LABEL[f], "shows": [s for s in PH.STATUSES if s in PH.FILTER_SHOWS[f]]} for f in PH.FILTERS]}
    cfg = PH.cfg_of(p)
    if cfg is not None:   # 사용자 필터·그래픽을 쓴 프로젝트에만 나오는 키(W2 일흔두 번째 PR): 쓰지 않은 프로젝트의 응답은 이전과 같다
        use = _filter_usage(ctx)
        for n, modes in cfg[0]:
            md = dict(zip(PH.FILTER_STATUSES, modes))
            out["filters"].append({"name": n, "label": n, "shows": [s for s in PH.STATUSES if md.get(s, "hide") != "hide"], "custom": True, "modes": md,
                                   "views": len(use.get(n, {}).get("views", ())), "templates": len(use.get(n, {}).get("templates", ()))})
        if cfg[1]:
            out["graphics"] = {s: dict(g) for s, g in PH.graphic_table(cfg).items()}   # 실제로 쓰이는 상태별 위상 그래픽(그래픽이 없는 상태는 빠진다)
            out["graphics_custom"] = [s for s, _g in cfg[1]]   # 기본과 다르게 고친 상태
    # 호스트 벽의 위상을 따르는 문·창(W2 예순여덟 번째 PR, baseline.md 127절): created·demolished 는 자기 속성만 센다(이전과 같다). 따르는 요소는 별도 키로 더한다.
    # 위상 속성이 없는 문·창을 쓰지 않는 프로젝트(따르는 것이 없다)의 응답은 이전과 같다
    fol = ctx.g.q(PHV.phase_followers)
    if fol:
        fc = Counter(marks[w][0] for w in fol.values() if w in marks and marks[w][0] in names)
        fd = Counter(marks[w][1] for w in fol.values() if w in marks and marks[w][1] in names)
        for it in items:
            it["follows_created"], it["follows_demolished"] = fc[it["name"]], fd[it["name"]]
        out["elements"]["following"] = len(fol)
    return out


# ================================================================ 순서 바꾸기·끼우기·합치기의 공용 (W2 일흔여섯 번째 PR, baseline.md 135절)
LIST_MAX = 200   # 응답에 싣는 요소 id 목록의 길이(넘으면 개수만 알린다)


def _stamp_targets(ctx, marks: dict, names: list) -> list:
    """첫 위상이 바뀔 때 생성 위상을 명시해야 하는 요소: "생성 위상이 없다 = 첫 위상" 규칙(119.2)에서 첫 위상이 달라지면 표시 없는 요소의 위상이 따라 바뀌므로,
    지금의 첫 위상(names[0])을 이름으로 새겨 두어야 그림이 그대로다. ① 위상 속성셋은 있는데 생성 위상이 없거나 목록에 없는 요소 ② 위상 속성셋이 아예 없는 도면 요소·외래 요소.
    호스트에 놓였고 자기 속성이 없는 문·창은 호스트를 따르므로(호스트가 표시되면 같은 값을 따른다) 건너뛴다. 읽기는 모두 지금 상태(그래프 질의 아님)다."""
    ents = ctx.eng.ifc.ents
    out = {e for e, (c, _d) in marks.items() if c not in names}
    for kind in PH.phaseable_kinds():
        for e in ctx.st.by_kind.get(kind, ()):
            if e not in marks and e in ents and not ctx.rels_in("hosts", e):
                out.add(e)
    return sorted(out)


def _stamp(ctx, marks: dict, names: list) -> int:
    """_stamp_targets 의 요소에 현재 첫 위상 이름을 생성 위상으로 새긴다. 새긴 요소 수."""
    ts = _stamp_targets(ctx, marks, names)
    for e in ts:
        ctx.set_prop(e, PH.PSET, PH.P_CREATED, names[0])
    return len(ts)


def _order_conflicts(old: list, new: list, marks: dict) -> list:
    """새 순서에서 철거 위상이 생성 위상보다 앞서게 되는 요소 [(id, 생성 위상, 철거 위상)](id 순). 생성 위상이 없거나 목록에 없으면 지금의 첫 위상이다(그 요소는 첫 위상이 바뀌면 이름으로 새겨진다)."""
    out = []
    for e, (c, d) in marks.items():
        if d not in new:
            continue
        ce = c if c in old else old[0]
        if new.index(ce) > new.index(d):
            out.append((e, ce, d))
    return sorted(out)


# ================================================================ phase.add
class PhaseAdd(A):
    forbid_null = True
    name: Name = Field(description=f"더할 위상 이름(이미 있는 이름은 안 된다. 최대 {PH.NAMES_MAX}개). before·after 를 주지 않으면 목록 맨 뒤에 붙는다")
    before: Name | None = Field(None, description="이 위상 바로 앞에 끼운다(Revit 위상 대화상자의 Insert Before). 첫 위상 앞에 끼우면 새 위상이 첫 위상이 되고, 표시 없는 요소는 지금의 첫 위상 이름이 새겨진다(그림이 그대로다)")
    after: Name | None = Field(None, description="이 위상 바로 뒤에 끼운다(Insert After)")

    @model_validator(mode="after")
    def _ok(self):
        if self.before is not None and self.after is not None:
            raise ValueError("before·after 는 함께 줄 수 없다")
        return self


@command("phase.add", kind="mutation", risk="write", group="project.phases",
         summary="위상을 목록 맨 뒤에 더한다(before·after 로 지정한 위상 앞·뒤에 끼울 수도 있다). 위상을 처음 더하면 기본 위상(신설)이 첫 위상이 되고 이전에 있던 요소는 모두 첫 위상에 속한다(리모델링이면 phase.rename 으로 첫 위상을 '기존'으로 바꾼다). "
                 "첫 위상 앞에 끼우면 표시 없는 요소에 지금의 첫 위상 이름을 생성 위상으로 새겨 그림이 그대로이게 한다(응답의 stamped)",
         args=PhaseAdd, since="0.60", examples=[{"name": "철거"}, {"name": "기존", "before": "신설"}])
def phase_add(ctx, a: PhaseAdd):
    names = _names(ctx)
    if a.name in names:
        raise DobimError("CONSTRAINT", f"이미 있는 위상이다: {a.name}", path="/name")
    if len(names) >= PH.NAMES_MAX:
        raise DobimError("CONSTRAINT", f"위상은 {PH.NAMES_MAX}개까지다", path="/name")
    pos = len(names)
    for key, off in (("before", 0), ("after", 1)):
        ref = getattr(a, key)
        if ref is not None:
            if ref not in names:
                raise _unknown(ref, names, f"/{key}")
            pos = names.index(ref) + off
    new = names[:pos] + [a.name] + names[pos:]
    stamped = _stamp(ctx, _marks(ctx), names) if pos == 0 else 0   # 새 위상이 첫 위상이 되면 표시 없는 요소의 소속(= 첫 위상)이 바뀌는 것을 막는다
    p = PH.row_params(ctx.st) or {}
    _put_list(ctx, new, p.get("work_view"), p.get("work_phase"))
    out = {"name": a.name, "index": pos, "phases": new}
    if stamped:   # 첫 위상 앞에 끼워 요소에 생성 위상을 새긴 때만 나오는 키(그 밖의 응답은 이전과 같다)
        out["stamped"] = stamped
    return out


# ================================================================ phase.move (W2 일흔여섯 번째 PR, baseline.md 135절)
class PhaseMove(A):
    forbid_null = True
    name: Name = Field(description="옮길 위상 이름")
    before: Name | None = Field(None, description="이 위상 바로 앞으로 옮긴다")
    after: Name | None = Field(None, description="이 위상 바로 뒤로 옮긴다")
    index: int | None = Field(None, ge=0, lt=PH.NAMES_MAX, description="옮긴 뒤의 번호(0 이 첫 위상). 목록 길이보다 크면 CONSTRAINT")
    conflicts: Literal["reject", "clamp"] = Field("reject", description="새 순서에서 철거 위상이 생성 위상보다 앞서게 되는 요소의 처리. reject(기본) = 거절하고 아무것도 바꾸지 않는다(PHASE_ORDER, 표본을 알린다). "
                                                                          "clamp = 그 요소의 철거 위상을 생성 위상으로 당긴다(같은 위상에서 짓고 헐리는 임시 요소가 된다: Revit 에서 위상을 합칠 때 같아지는 것과 같다)")

    @model_validator(mode="after")
    def _ok(self):
        if sum(x is not None for x in (self.before, self.after, self.index)) != 1:
            raise ValueError("before·after·index 중 정확히 하나만 준다")
        if self.name in (self.before, self.after):
            raise ValueError("자기 자신을 기준으로 옮길 수 없다")
        return self


@command("phase.move", kind="mutation", risk="write", group="project.phases",
         summary="위상의 순서를 바꾼다(before·after·index 중 하나로 위치를 정한다). 요소·뷰·새 요소 기준은 위상 이름을 가리키므로 그대로이고 순서만 바뀐다. 첫 위상이 바뀌면 표시 없는 요소에 지금의 첫 위상 이름을 생성 위상으로 새겨 그림이 그대로이게 한다(stamped). "
                 "새 순서에서 철거 위상이 생성 위상보다 앞서는 요소가 있으면 기본은 거절하고(PHASE_ORDER) conflicts=clamp 이면 그 요소의 철거 위상을 생성 위상으로 당긴다. 한 트랜잭션이라 실행 취소 한 번에 돌아온다",
         args=PhaseMove, since="0.76", examples=[{"name": "철거", "after": "신설"}, {"name": "철거", "index": 0}, {"name": "철거", "before": "신설", "conflicts": "clamp"}])   # 준비: 위상 [신설, 철거](_PH1)
def phase_move(ctx, a: PhaseMove):
    names = _names(ctx)
    for key, v in (("name", a.name), ("before", a.before), ("after", a.after)):
        if v is not None and v not in names:
            raise _unknown(v, names, f"/{key}")
    rest = [n for n in names if n != a.name]
    if a.index is not None:
        if a.index >= len(names):
            raise DobimError("CONSTRAINT", f"번호가 위상 개수({len(names)})를 넘는다: {a.index}", path="/index", hint="0 부터 개수-1 까지")
        pos = a.index
    else:
        pos = rest.index(a.before if a.before is not None else a.after) + (0 if a.before is not None else 1)
    new = rest[:pos] + [a.name] + rest[pos:]
    if new == names:
        return {"changed": False, "moved": a.name, "from": names.index(a.name), "index": pos, "phases": names, "stamped": 0, "conflicts": 0}
    marks = _marks(ctx)
    bad = _order_conflicts(names, new, marks)
    if bad and a.conflicts == "reject":
        raise DobimError("PHASE_ORDER", f"순서를 바꾸면 철거 위상이 생성 위상보다 앞서는 요소가 {len(bad)}개 생긴다(예: {bad[0][0]}: 생성 {bad[0][1]}, 철거 {bad[0][2]})", path="/name",
                         hint="conflicts=clamp 로 그 요소의 철거 위상을 생성 위상으로 당기거나, phase.set 으로 그 요소의 위상을 먼저 고치세요",
                         details={"phase": a.name, "conflicts": len(bad), "sample": [{"element": e, "created": c, "demolished": d} for e, c, d in bad[:SAMPLE_MAX]], "phases": new})
    stamped = _stamp(ctx, marks, names) if new[0] != names[0] else 0   # 첫 위상이 바뀌면 표시 없는 요소가 따라 옮겨 가지 않게 이름을 새긴다
    for e, c, _d in bad:   # clamp: 철거 위상을 생성 위상으로(같은 위상에서 짓고 헐리는 임시 요소가 된다)
        ctx.set_prop(e, PH.PSET, PH.P_CREATED, c)
        ctx.set_prop(e, PH.PSET, PH.P_DEMOLISHED, c)
    p = PH.row_params(ctx.st) or {}
    _put_list(ctx, new, p.get("work_view"), p.get("work_phase"))
    out = {"changed": True, "moved": a.name, "from": names.index(a.name), "index": pos, "phases": new, "stamped": stamped, "conflicts": len(bad)}
    if bad:
        out["clamped"] = [e for e, _c, _d in bad[:LIST_MAX]]
    return out


# ================================================================ phase.rename
class PhaseRename(A):
    name: Name = Field(description="바꿀 위상 이름")
    new_name: Name = Field(description="새 이름(다른 위상과 같으면 안 된다)")


@command("phase.rename", kind="mutation", risk="write", group="project.phases",
         summary="위상 이름을 바꾼다. 그 이름을 생성·철거 위상으로 쓰는 요소의 속성, 그 위상을 쓰는 뷰, 새 요소 기준이 함께 바뀐다(위상 속성이 없는 요소는 첫 위상이라 그대로다)",
         args=PhaseRename, since="0.60", examples=[{"name": "신설", "new_name": "기존"}])
def phase_rename(ctx, a: PhaseRename):
    names = _names(ctx)
    if a.name not in names:
        raise _unknown(a.name, names, "/name")
    if a.new_name == a.name:
        return {"changed": False, "phases": names, "elements": 0, "views": 0}
    if a.new_name in names:
        raise DobimError("CONSTRAINT", f"이미 있는 위상 이름이다: {a.new_name}", path="/new_name")
    use = _usage(ctx, a.name)
    p = PH.row_params(ctx.st) or {}
    wp = a.new_name if p.get("work_phase") == a.name else p.get("work_phase")
    _put_list(ctx, [a.new_name if n == a.name else n for n in names], p.get("work_view"), wp)
    for eid in use["created"]:
        ctx.set_prop(eid, PH.PSET, PH.P_CREATED, a.new_name)
    for eid in use["demolished"]:
        ctx.set_prop(eid, PH.PSET, PH.P_DEMOLISHED, a.new_name)
    for v in use["views"] + use["templates"]:   # 종속 뷰의 복사본도 같은 값을 가지므로 모두 직접 바꾼다. 뷰 템플릿이 정한 뷰 위상도 같다
        r = ctx.st.el[v]
        ctx.put_el(v, dict(r, params={**r["params"], "phase": a.new_name}))
    out = {"changed": True, "phases": [a.new_name if n == a.name else n for n in names],
           "elements": len(set(use["created"]) | set(use["demolished"])), "views": len(use["views"])}
    if use["templates"]:   # 뷰 템플릿이 그 위상을 정한 프로젝트에만 나오는 키(위상을 쓰지 않는 템플릿의 응답은 그대로)
        out["templates"] = len(use["templates"])
    return out


# ================================================================ phase.delete
class PhaseDelete(A):
    forbid_null = True
    name: Name = Field(description="지울 위상 이름")
    into: Name | None = Field(None, description="합칠 이웃 위상(바로 앞 또는 바로 뒤 위상만, Revit 의 Combine with Previous/Next). 주면 지우는 위상을 쓰던 요소의 생성·철거 위상·뷰(템플릿 포함)·새 요소 기준이 이 위상으로 옮겨진 뒤 지워진다. "
                                              "첫 위상도 바로 뒤 위상으로 합쳐 지울 수 있다(표시 없는 요소는 새 첫 위상에 속한다). 합친 위상에서 짓고 헐리던 요소는 임시 요소가 된다. 이웃이 아니면 CONSTRAINT")


@command("phase.delete", kind="mutation", risk="write", group="project.phases",
         summary="위상을 지운다. 생성·철거 위상으로 쓰는 요소, 쓰는 뷰, 새 요소 기준이 하나라도 있으면 거절한다(PHASE_IN_USE). 첫 위상은 지울 수 없다(속성이 없는 요소가 첫 위상이다). "
                 "into 로 바로 앞·뒤 이웃 위상을 주면 지우는 위상의 요소·뷰·기준을 그 위상으로 옮기며 합쳐 지운다(첫 위상도 된다). 한 트랜잭션이라 실행 취소 한 번에 돌아온다",
         args=PhaseDelete, since="0.60", examples=[{"name": "철거"}, {"name": "철거", "into": "신설"}])
def phase_delete(ctx, a: PhaseDelete):
    names = _names(ctx)
    if a.name not in names:
        raise _unknown(a.name, names, "/name")
    if a.into is not None:
        return _merge_delete(ctx, a, names)
    if names.index(a.name) == 0:
        raise DobimError("PHASE_IN_USE", f"첫 위상은 지울 수 없다: {a.name}(위상 속성이 없는 요소가 모두 첫 위상에 속한다)", path="/name",
                         hint="이름을 바꾸려면 phase.rename 을 쓴다", details={"phase": a.name, "first": True})
    use = _usage(ctx, a.name)
    if use["created"] or use["demolished"] or use["views"] or use["templates"] or use["work"]:
        raise DobimError("PHASE_IN_USE", f"위상 {a.name} 을 쓰는 곳이 있다: 생성 위상 {len(use['created'])}개·철거 위상 {len(use['demolished'])}개 요소, 뷰 {len(use['views'])}개"
                         + (f", 뷰 템플릿 {len(use['templates'])}개" if use["templates"] else "") + (", 새 요소 기준" if use["work"] else ""), path="/name",
                         hint="phase.set 으로 요소의 위상을 바꾸고 view.phase.set 으로 뷰의 위상을 바꾸고 phase.work.set 으로 기준을 바꾼 뒤 지우세요",
                         details={"phase": a.name, "created": len(use["created"]), "demolished": len(use["demolished"]), "views": len(use["views"]), "work": use["work"],
                                  "sample": sorted(set(use["created"]) | set(use["demolished"]))[:SAMPLE_MAX],
                                  **({"templates": len(use["templates"])} if use["templates"] else {})})
    p = PH.row_params(ctx.st) or {}
    rest = [n for n in names if n != a.name]
    _put_list(ctx, rest, p.get("work_view"), p.get("work_phase"))
    return {"deleted": a.name, "phases": rest}


def _merge_delete(ctx, a: PhaseDelete, names: list):
    """phase.delete into: 위상 a.name 을 바로 앞·뒤 이웃 a.into 로 합쳐 지운다(W2 일흔여섯 번째 PR, baseline.md 135절). 이웃으로만 합치는 이유: 이웃으로 옮기는 사상은 순서를 지키므로
    (c <= d 이던 쌍이 c' <= d') 철거 위상이 생성 위상보다 앞서는 요소가 생기지 않는다(먼 위상으로 합치면 그 사이 위상에 철거되는 요소가 모순이 된다)."""
    if a.into not in names:
        raise _unknown(a.into, names, "/into")
    i, j = names.index(a.name), names.index(a.into)
    if abs(i - j) != 1:
        raise DobimError("CONSTRAINT", f"합칠 위상은 바로 앞·뒤 이웃이어야 한다: {a.name} 의 이웃은 {[names[k] for k in (i - 1, i + 1) if 0 <= k < len(names)]}", path="/into",
                         hint="먼 위상으로 합치려면 phase.move 로 이웃이 되게 옮긴 뒤 합친다", details={"phase": a.name, "into": a.into, "neighbors": [names[k] for k in (i - 1, i + 1) if 0 <= k < len(names)]})
    use = _usage(ctx, a.name)
    marks = _marks(ctx)
    rest = [n for n in names if n != a.name]

    def mp(nm):   # 합친 뒤의 이름: 지우는 위상은 이웃으로
        return a.into if nm == a.name else nm
    temp = 0   # 합친 뒤 같은 위상에서 짓고 헐리게 된 요소(합치기 전에는 아니었다). 생성 위상이 없거나 목록에 없으면 첫 위상(phases.status 와 같은 규칙), 철거가 없거나 목록에 없으면 철거 없음
    for _e, (c, d) in marks.items():
        if d not in names:
            continue
        ce = c if c in names else names[0]
        temp += names.index(ce) != names.index(d) and rest.index(mp(ce)) == rest.index(mp(d))
    p = PH.row_params(ctx.st) or {}
    wp = a.into if p.get("work_phase") == a.name else p.get("work_phase")
    _put_list(ctx, rest, p.get("work_view"), wp)
    for eid in use["created"]:
        ctx.set_prop(eid, PH.PSET, PH.P_CREATED, a.into)
    for eid in use["demolished"]:
        ctx.set_prop(eid, PH.PSET, PH.P_DEMOLISHED, a.into)
    for v in use["views"] + use["templates"]:
        r = ctx.st.el[v]
        ctx.put_el(v, dict(r, params={**r["params"], "phase": a.into}))
    return {"deleted": a.name, "phases": rest, "merged_into": a.into,
            "moved": {"created": len(use["created"]), "demolished": len(use["demolished"]), "views": len(use["views"]), "templates": len(use["templates"]), "work": use["work"]},
            "temporary": temp}


# ================================================================ phase.set
def _levels_of(ctx, eid: str, hosts: list) -> list:
    """요소가 놓인 레벨 id: 요소 행의 level(패밀리 인스턴스 등)이나 레벨 관계(on_level), 호스트에 놓인 문·창은 호스트 벽의 레벨."""
    lv = ctx.st.el[eid]["params"].get("level")
    if isinstance(lv, str):
        return [lv]
    out = ctx.rels_out("on_level", eid)
    if not out and hosts:
        out = ctx.rels_out("on_level", hosts[0])
    return out


def _select_targets(ctx, sel, names: list, marks: dict) -> list:
    """phase.set select 가 뽑는 요소 id(정렬). 위상을 가질 수 있는 종류(phases.phaseable_kinds)의 IFC 요소 중 조건을 모두 만족하는 것. 지금의 위상은 자기 속성(marks)만 본다:
    생성 위상이 없거나 목록에 없으면 첫 위상이다. 속성이 없고 호스트에 놓인 문·창은 호스트를 따르므로 뽑지 않는다."""
    ok_kinds = PH.phaseable_kinds()
    if sel.kinds is not None:
        bad = [k for k in sel.kinds if k not in ok_kinds]
        if bad:
            raise DobimError("CONSTRAINT", f"위상을 가질 수 없는 종류다: {bad}", path="/select/kinds", hint="도면이 그리는 모델 요소(벽·문·슬래브·계단·지붕·패밀리 인스턴스·외래 요소 등)만 위상을 가진다")
    for key, v in (("created", sel.created), ("demolished", sel.demolished)):
        if v is not None and v not in names:
            raise _unknown(v, names, f"/select/{key}")
    if sel.level is not None:
        ctx.row(sel.level, "level")
    kinds = set(sel.kinds) if sel.kinds is not None else ok_kinds
    ents = ctx.eng.ifc.ents
    out = []
    for kind in kinds:
        for e in ctx.st.by_kind.get(kind, ()):
            if e not in ents:
                continue
            m = marks.get(e)
            hosts = ctx.rels_in("hosts", e)
            if m is None and hosts:
                continue   # 속성이 없는 문·창은 호스트를 따른다
            c, d = m if m is not None else (None, None)
            if sel.created is not None and (c if c in names else names[0]) != sel.created:
                continue
            if sel.demolished is not None and d != sel.demolished:
                continue
            if sel.level is not None and sel.level not in _levels_of(ctx, e, hosts):
                continue
            out.append(e)
    return sorted(out)


class PhaseSelect(A):
    """phase.set 의 선택 조건(W2 일흔여섯 번째 PR, baseline.md 135절): 여러 조건을 모두 만족하는 요소. 위상 속성이 없고 호스트에 놓인 문·창은 호스트를 따르므로 뽑지 않는다(호스트를 바꾸면 따라온다)."""
    forbid_null = True
    kinds: list[Annotated[str, Field(min_length=1, max_length=40)]] | None = Field(None, min_length=1, max_length=40, description="요소 종류(wall·slab·door·finst·foreign …: 위상을 가질 수 있는 종류만)")
    level: Id | None = Field(None, description="이 레벨의 요소(요소의 level, 호스트에 놓인 문·창은 호스트 벽의 level)")
    created: Name | None = Field(None, description="지금 생성 위상이 이 위상인 요소(생성 위상이 없으면 첫 위상)")
    demolished: Name | None = Field(None, description="지금 철거 위상이 이 위상인 요소")

    @model_validator(mode="after")
    def _ok(self):
        if self.kinds is None and self.level is None and self.created is None and self.demolished is None:
            raise ValueError("선택 조건이 하나도 없다(kinds·level·created·demolished 중 하나 이상)")
        return self


class PhaseSet(A):
    forbid_null = True
    ids: list[Id] | None = Field(None, min_length=1, max_length=2000, description="위상을 정할 요소 id(도면이 그리는 모델 요소·외래 요소). select 와 함께 줄 수 없다")
    select: PhaseSelect | None = Field(None, description="ids 대신 조건으로 요소를 뽑아 한꺼번에 정한다(종류·레벨·지금의 생성·철거 위상). ids 와 함께 줄 수 없다. 응답의 matched 가 뽑힌 요소 수이고 changed 는 앞 200개만 싣는다")
    follow_hosted: bool = Field(False, description="참이면 바뀐 호스트 벽에 놓인 문·창 중 자기 위상 속성이 벽의 이전 값과 같은 것(따로 정하지 않고 벽을 따라 다니던 것)의 속성을 지워 새 벽 값을 따르게 한다. "
                                                  "벽의 이전 값과 다른 속성은 건드리지 않고 알린다(hosted.kept). 같은 요청에서 직접 바뀌는 문·창은 대상이 아니다")
    created: Name | None = Field(None, description="생성 위상(그 요소를 짓는 위상). 생략하면 그대로")
    demolished: Name | None = Field(None, description="철거 위상(그 요소를 헐어내는 위상: 이 위상의 뷰에서 철거로 보이고 다음 위상부터 사라진다). 생성 위상과 같거나 뒤여야 한다. 생략하면 그대로")
    unset: list[Literal["created", "demolished"]] = Field(default_factory=list, max_length=2,
                                                         description="지울 위상 속성. created 를 지우면 첫 위상에서 지은 것으로, demolished 를 지우면 철거하지 않는 것으로 돌아간다")
    clear: bool = Field(False, description="참이면 요소의 위상 속성(생성·철거)을 모두 지운다(unset 에 둘 다 주는 것과 같다). 속성이 없는 문·창은 호스트 벽의 위상을 따르고(응답의 follows), "
                                           "그 밖의 요소는 첫 위상에서 지은 것·철거 없음으로 돌아간다. created·demolished·unset 과 함께 줄 수 없다")

    @model_validator(mode="after")
    def _ok(self):
        if (self.ids is None) == (self.select is None):
            raise ValueError("ids·select 중 정확히 하나만 준다")
        if self.clear and (self.created is not None or self.demolished is not None or self.unset):
            raise ValueError("clear 는 created·demolished·unset 과 함께 줄 수 없다")
        if not self.clear and self.created is None and self.demolished is None and not self.unset:
            raise ValueError("바꿀 위상 속성이 하나도 없다(created·demolished·unset·clear 중 하나)")
        if ("created" in self.unset and self.created is not None) or ("demolished" in self.unset and self.demolished is not None):
            raise ValueError("같은 속성을 정하면서 지울 수 없다")
        return self


@command("phase.set", kind="mutation", risk="write", group="project.phases",
         summary="요소의 생성 위상·철거 위상을 정하거나 지운다(clear 는 둘 다 지운다: 위상 속성이 없는 문·창은 호스트 벽의 위상을 따른다). 철거 위상은 생성 위상보다 앞일 수 없다(PHASE_ORDER). 위상 이름은 목록에 있어야 한다(PHASE_UNKNOWN). 속성셋 Phasing 으로 저장되고 IFC 에 실린다. ids 대신 select(종류·레벨·지금의 생성·철거 위상)로 요소를 뽑아 한꺼번에 정할 수 있고, follow_hosted 면 바뀐 벽의 이전 값을 따라 다니던 문·창이 새 벽 값을 따르게 한다",
         args=PhaseSet, since="0.60",
         examples=[{"ids": [F.W1], "created": "신설"}, {"ids": [F.W2, F.D1], "demolished": "신설"}, {"ids": [F.W2], "unset": ["demolished"]}, {"ids": [F.D2], "clear": True},   # 위상 속성이 없는 문 D2 를 지우면 호스트 벽 W3 의 철거 판정을 따른다(응답의 follows, W2 예순여덟 번째 PR)
                   {"select": {"kinds": ["wall"], "created": "신설"}, "created": "철거"}, {"select": {"kinds": ["wall"]}, "demolished": "철거", "follow_hosted": True}])   # 조건 선택·호스트 따르기(W2 일흔여섯 번째 PR, baseline.md 135절)
def phase_set(ctx, a: PhaseSet):
    names = _names(ctx)
    for key, v in (("created", a.created), ("demolished", a.demolished)):
        if v is not None and v not in names:
            raise _unknown(v, names, f"/{key}")
    changed, same = [], 0
    unset = ("created", "demolished") if a.clear else a.unset   # clear 는 두 속성을 모두 지운다
    marks = _marks(ctx) if a.select is not None or a.follow_hosted else None   # 선택·호스트 따르기는 속성 표를 한 번 읽어 쓴다(요소마다 속성셋을 읽지 않는다)
    targets = _select_targets(ctx, a.select, names, marks) if a.select is not None else list(dict.fromkeys(a.ids))
    old_pair = {}   # follow_hosted: 바뀌기 전 호스트 벽의 (생성, 철거)
    for eid in targets:
        if a.select is None:
            _phaseable(ctx, eid)
        cur = ({PH.P_CREATED: marks.get(eid, (None, None))[0], PH.P_DEMOLISHED: marks.get(eid, (None, None))[1]} if marks is not None else ctx.psets(eid).get(PH.PSET, {}))
        if a.follow_hosted and ctx.st.el[eid]["kind"] == "wall":
            old_pair[eid] = (cur.get(PH.P_CREATED), cur.get(PH.P_DEMOLISHED))
        c = cur.get(PH.P_CREATED) if "created" not in unset else None
        d = cur.get(PH.P_DEMOLISHED) if "demolished" not in unset else None
        c = a.created if a.created is not None else c
        d = a.demolished if a.demolished is not None else d
        if d is not None and names.index(c if c in names else names[0]) > names.index(d):
            raise DobimError("PHASE_ORDER", f"철거 위상({d})이 생성 위상({c if c in names else names[0]})보다 앞이다: {eid}", path="/demolished",
                             hint="철거 위상은 생성 위상과 같거나 뒤여야 한다(phase.list 의 순서)", details={"element": eid, "created": c if c in names else names[0], "demolished": d})
        moved = False
        for prop, val in ((PH.P_CREATED, c), (PH.P_DEMOLISHED, d)):
            if val is None:
                moved |= ctx.set_prop(eid, PH.PSET, prop, None)
            else:
                moved |= ctx.set_prop(eid, PH.PSET, prop, val)
        if moved:
            changed.append(eid)
        else:
            same += 1
    out = {"changed": changed if a.select is None else changed[:LIST_MAX], "unchanged": same}
    if a.select is not None:   # 조건 선택일 때만 나오는 키: 뽑힌 요소 수와 바뀐 요소 수(changed 는 앞 200개만 싣는다)
        out["matched"], out["changed_count"] = len(targets), len(changed)
    if a.follow_hosted:   # 벽이 바뀌었으니 벽을 따라 다니던 문·창(자기 값 = 벽의 이전 값)이 새 값을 따르게 한다. 같은 요청에서 직접 바뀐 것은 대상이 아니다
        tset = set(targets)
        cleared, kept = [], []
        for w, old in old_pair.items():
            for d in sorted(ctx.rels_out("hosts", w)):
                if d in tset:
                    continue
                own = _prop_pair(ctx, d, PH.PSET, PH.P_CREATED, PH.P_DEMOLISHED)
                if own == (None, None):
                    continue   # 이미 호스트를 따른다
                if own == old:
                    ctx.set_prop(d, PH.PSET, PH.P_CREATED, None)
                    ctx.set_prop(d, PH.PSET, PH.P_DEMOLISHED, None)
                    cleared.append(d)
                else:
                    kept.append({"id": d, "host": w, "own": {"created": own[0], "demolished": own[1]}, "host_before": {"created": old[0], "demolished": old[1]}})
        out["hosted"] = {"cleared": cleared[:LIST_MAX], "cleared_count": len(cleared), "kept_count": len(kept), "kept": kept[:FOLLOW_KEPT_MAX]}
    if unset:   # 속성을 지운 요소 중 지금 호스트 벽의 위상을 따르는 문·창(W2 예순여덟 번째 PR). 따르는 것이 없으면 키를 두지 않는다(이전 응답과 같다)
        fol = {}
        for eid in targets:
            h = PH.follows_host(ctx, eid, PH.PSET)
            if h is not None:
                fol[eid] = h
        if fol:
            out["follows"] = fol
    return out


# ================================================================ phase.follow_host (W2 일흔 번째 PR, baseline.md 129절)
FOLLOW_KEPT_MAX = 50   # 응답에 싣는 "호스트와 다른 값이라 건드리지 않은" 요소 표본 수(전체 개수는 kept_count)


class PhaseFollowHost(A):
    forbid_null = True
    ids: list[Id] | None = Field(None, min_length=1, max_length=2000,
                                 description="대상 문·창 id 또는 호스트 벽 id(벽을 주면 그 벽에 놓인 문·창 전부). 생략하면 프로젝트의 호스트에 놓인 문·창 전부")
    attrs: list[Literal["phase", "option"]] = Field(default_factory=lambda: ["phase", "option"], min_length=1, max_length=2,
                                                    description="되돌릴 속성: phase(생성·철거 위상), option(디자인 옵션 소속). 기본은 둘 다")
    same_effect: bool = Field(False, description="true = 값이 글자 그대로 같지 않아도 그림에 미치는 효과(위상: 생성·철거 위상의 번호, 옵션: 알려진 소속)가 호스트와 같으면 지운다"
                                                 "(예: 호스트에 위상 속성이 없고 문 자신의 생성 위상이 첫 위상인 경우). false(기본) = 글자 그대로 같은 값만. 지운 요소의 그림·일람표는 어느 쪽이든 달라지지 않는다")


def _prop_pair(ctx, eid, pset, p1, p2):
    cur = ctx.psets(eid).get(pset, {})
    return cur.get(p1), cur.get(p2)


def _effect_key(key, names, sets, pair):
    """속성 쌍의 판정 효과(같은 효과면 같은 값). 위상: (생성 번호, 철거 번호 또는 None) — 판정(phases.status)이 이름을 번호로 바꾸는 규칙과 같다(속성이 없거나 목록에 없는 생성은 첫 위상,
    없거나 목록에 없는 철거는 철거 없음). 옵션: 알려진 (세트, 옵션) 소속, 없거나 모르는 값이면 None(주 모델처럼 늘 보인다, dopts.membership)."""
    if key == "phase":
        c, d = pair
        return (names.index(c) if isinstance(c, str) and c in names else 0, names.index(d) if isinstance(d, str) and d in names else None)
    from dobim_core import dopts as DO
    return DO.membership(sets, pair if pair != (None, None) else None)


@command("phase.follow_host", kind="mutation", risk="write", group="project.phases",
         summary="문·창의 위상·옵션 속성을 호스트 벽과 같은 것만 한꺼번에 지워 호스트 따르기로 바꾼다(ids 를 생략하면 프로젝트 전체, 벽을 주면 그 벽의 문·창). 호스트와 값이 다른 문·창은 건드리지 않고 kept 로 알린다. "
                 "지운 속성의 판정은 호스트와 같은 값이었으므로 그림·일람표는 달라지지 않는다. 한 트랜잭션이라 실행 취소 한 번에 돌아오고 dry_run 으로 미리 볼 수 있다",
         args=PhaseFollowHost, since="0.70",
         examples=[{}, {"ids": [F.W3]}, {"ids": [F.D2], "attrs": ["phase"]}, {"ids": [F.D2], "same_effect": True}])   # 준비: 호스트 벽 W3 와 그 문 D2 가 같은 철거 위상을 자기 속성으로 가진다(_PH3·_PH4)
def phase_follow_host(ctx, a: PhaseFollowHost):
    from dobim_core import dopts as DO
    attrs = set(a.attrs)
    pairs: dict = {}   # 문·창 -> 호스트 벽(입력 순서, 중복 없이)
    skipped = []
    if a.ids is None:
        for w in sorted(ctx.st.by_kind.get("wall", ())):
            for d in sorted(ctx.rels_out("hosts", w)):
                pairs.setdefault(d, w)
    else:
        for eid in dict.fromkeys(a.ids):
            r = ctx.row(eid)
            if r["kind"] == "wall":
                for d in sorted(ctx.rels_out("hosts", eid)):
                    pairs.setdefault(d, eid)
                continue
            hs = ctx.rels_in("hosts", eid)
            if hs:
                pairs.setdefault(eid, hs[0])
            else:
                skipped.append(eid)   # 호스트 벽에 놓이지 않은 요소(자립 인스턴스·슬래브 등): 따를 호스트가 없다
    spec = {"phase": (PH.PSET, PH.P_CREATED, PH.P_DEMOLISHED, "created", "demolished"),
            "option": (DO.PSET, DO.P_SET, DO.P_OPTION, "set", "option")}
    out = {"openings": len(pairs)}
    changed = set()
    names = _names(ctx) if a.same_effect else None   # 효과 비교(same_effect)에 쓸 위상 이름 목록·옵션 세트
    sets = None
    if a.same_effect:
        from dobim_core import viewopt as OPV
        sets = ctx.g.q(OPV.option_sets)
    for key in ("phase", "option"):
        if key not in attrs:
            continue
        pset, p1, p2, n1, n2 = spec[key]
        cleared, kept, already, by_effect = [], [], 0, []
        for d, w in pairs.items():
            own = _prop_pair(ctx, d, pset, p1, p2)
            if own == (None, None):
                already += 1   # 자기 속성이 없다: 이미 호스트를 따른다(호스트에 속성이 없으면 둘 다 기본 판정)
                continue
            host = _prop_pair(ctx, w, pset, p1, p2)
            if own != host:   # 호스트와 값이 다르면 자기 것이다: 건드리지 않는다. same_effect 면 효과가 같은 값은 지운다(그림이 같다)
                if not (a.same_effect and _effect_key(key, names, sets, own) == _effect_key(key, names, sets, host)):
                    kept.append({"id": d, "host": w, "own": {n1: own[0], n2: own[1]}, "host_value": {n1: host[0], n2: host[1]}})
                    continue
                by_effect.append(d)
            ctx.set_prop(d, pset, p1, None)
            ctx.set_prop(d, pset, p2, None)
            cleared.append(d)
        changed.update(cleared)
        out[key] = {"cleared": cleared, "already": already, "kept_count": len(kept), "kept": kept[:FOLLOW_KEPT_MAX]}
        if a.same_effect:
            out[key]["by_effect"] = by_effect   # 글자는 달랐지만 효과가 같아 지운 요소(same_effect 를 켰을 때만 이 키가 나온다)
    out["changed"] = [d for d in pairs if d in changed]
    if skipped:
        out["skipped"] = skipped[:FOLLOW_KEPT_MAX]
    if not pairs:
        ctx.warn("호스트 벽에 놓인 문·창이 없다")
    return out


# ================================================================ phase.work.set
class PhaseWorkSet(A):
    forbid_null = True
    view: Id | None = Field(None, description="이 뷰의 위상을 따른다(뷰에 위상을 정하지 않았으면 마지막 위상). 새 요소를 만드는 작업 뷰에 해당한다")
    phase: Name | None = Field(None, description="이 이름의 위상을 쓴다")
    reset: bool = Field(False, description="참이면 기본(마지막 위상)으로 되돌린다. 다른 필드와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _ok(self):
        given = [self.view is not None, self.phase is not None, self.reset]
        if sum(given) != 1:
            raise ValueError("view·phase·reset 중 정확히 하나만 준다")
        return self


@command("phase.work.set", kind="mutation", risk="write", group="project.phases",
         summary="새 요소가 생성 위상을 어디서 받을지 정한다: 뷰의 위상 / 위상 이름 / 기본(마지막 위상). 위상이 둘 이상일 때 *.create·*.place 로 만든 새 요소에 생성 위상이 표시된다(첫 위상은 표시가 없는 것과 같다)",
         args=PhaseWorkSet, since="0.60", examples=[{"phase": "신설"}, {"reset": True}])
def phase_work_set(ctx, a: PhaseWorkSet):
    names = _names(ctx)
    wv = wp = None
    if a.view is not None:
        v = ctx.row(a.view, "view")
        if v["params"]["type"] in ("legend", "drafting"):
            raise DobimError("CONSTRAINT", "범례 뷰·제도 뷰는 모델 요소를 놓지 않아 위상 기준이 될 수 없다", path="/view")
        wv = a.view
    elif a.phase is not None:
        if a.phase not in names:
            raise _unknown(a.phase, names, "/phase")
        wp = a.phase
    _put_list(ctx, names, wv, wp)
    tgt, src = PH.new_target(ctx.st)
    return {"phase": tgt, "source": src, "view": wv}


# ================================================================ view.phase.set
class ViewPhaseSet(A):
    forbid_null = True
    id: Id = Field(description="평면·단면·입면·배치도 뷰 id(종속 뷰는 부모 뷰에서 정한다) 또는 뷰 템플릿 id(템플릿이 위상·필터를 가지면 따르는 뷰는 그 값을 쓴다. "
                               "템플릿이 정한 키를 따르는 뷰에서는 못 고친다)")
    phase: Name | None = Field(None, description="뷰의 위상 이름. 요소의 상태(기존·신설·철거·미래)가 이 위상을 기준으로 판정된다. 정하지 않으면(위상 필터만 주면) 마지막 위상")
    filter: Name | None = Field(None, description="위상 필터: all(전체 보기: 기존·신설·철거를 모두, 기존은 회색·철거는 파선), new(신설만), existing_new(기존+신설: 철거 숨김), "
                                                "demolition(철거 표시: 기존+철거, 신설 숨김)이거나 phase.filter.set 으로 만든 사용자 필터 이름(없는 이름은 PHASE_FILTER_UNKNOWN). "
                                                "같은 위상에서 짓고 헐린 임시 요소는 all 에서만 보인다(파선). 정하지 않으면(위상만 주면) all")
    clear: bool = Field(False, description="참이면 뷰의 위상 설정을 모두 지운다(이전처럼 위상과 무관하게 그린다). 다른 필드와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _ok(self):
        if self.clear and (self.phase is not None or self.filter is not None):
            raise ValueError("clear 는 phase·filter 와 함께 줄 수 없다")
        if not self.clear and self.phase is None and self.filter is None:
            raise ValueError("바꿀 것이 없다(phase·filter·clear 중 하나)")
        return self


def _template_params(st, vp):
    """뷰 params 가 따르는 뷰 템플릿의 params(없거나 지워진 템플릿이면 None)."""
    tr = st.el.get(vp.get("template"))
    return tr["params"] if tr is not None and tr["kind"] == "vtemplate" else None


def _phase_view(ctx, vid):
    r = ctx.st.el.get(vid)
    if r is not None and r["kind"] == "vtemplate":   # 뷰 템플릿(W2 예순한 번째 PR, 120절): 템플릿이 위상·필터를 가지면 따르는 뷰가 그 값을 쓴다
        return r
    r = ctx.row(vid, "view")
    if r["params"]["type"] in ("legend", "drafting"):
        raise DobimError("CONSTRAINT", "범례 뷰·제도 뷰는 모델을 그리지 않아 위상을 쓰지 않는다", path="/id")
    if r["params"].get("dependent_of") is not None:
        raise DobimError("CONSTRAINT", "이 뷰는 부모 뷰를 따른다: 위상은 부모 뷰에서 고친다", path="/id",
                         hint=f"부모 뷰 {r['params']['dependent_of']} 에 같은 커맨드를 쓰거나 view.dependent.detach 로 독립 뷰로 굳힌다")
    return r


def _template_forces(ctx, r, a) -> None:
    """뷰가 따르는 템플릿이 정한 키를 바꾸려 하면 거절한다(가시성·필터·스타일과 같은 문장 규약: 템플릿이 정한다). 템플릿이 정하지 않은 키는 뷰 자신의 값이라 고칠 수 있다."""
    tp = _template_params(ctx.st, r["params"])
    if tp is None:
        return
    want = {"phase": a.phase is not None or a.clear, "phase_filter": a.filter is not None or a.clear}
    forced = [k for k in PH.VIEW_KEYS if k in tp and want[k]]
    if forced:
        raise DobimError("CONSTRAINT", f"이 뷰는 뷰 템플릿을 따르고 템플릿이 위상 설정({', '.join(forced)})을 정한다: 템플릿에서 고친다", path="/id",
                         hint=f"템플릿 {r['params']['template']} 에 같은 커맨드를 쓰거나 view.template.apply 에 template=null 을 주어 템플릿을 뗀다")


@command("view.phase.set", kind="mutation", risk="write", group="view.phase",
         summary="뷰(또는 뷰 템플릿)의 위상과 위상 필터를 정한다(clear 면 지운다). 템플릿이 정한 키는 따르는 뷰가 그 값을 쓴다. 위상 설정이 있는 뷰는 요소를 기존(회색)·신설·철거(파선)로 판정해 필터가 거른 것은 숨기고 그린다. 설정이 없는 뷰는 이전과 같다",
         args=ViewPhaseSet, since="0.60", examples=[{"id": F.V1, "phase": "신설", "filter": "existing_new"}, {"id": F.V1, "clear": True}, {"id": F.VT1, "phase": "철거", "filter": "demolition"},
                   {"id": F.V1, "phase": "신설", "filter": "검토용"}])   # 마지막: 사용자 위상 필터(준비: phase.filter.set 으로 만든 "검토용", W2 일흔두 번째 PR)
def view_phase_set(ctx, a: ViewPhaseSet):
    r = _phase_view(ctx, a.id)
    names = _names(ctx)
    if a.phase is not None and a.phase not in names:
        raise _unknown(a.phase, names, "/phase")
    if a.filter is not None:
        cfg = PH.cfg_of(PH.row_params(ctx.st))
        if not PH.filter_known(cfg, a.filter):   # 내장 필터이거나 프로젝트의 사용자 필터여야 한다(W2 일흔두 번째 PR)
            raise _filter_unknown(a.filter, cfg, "/filter")
    if r["kind"] == "view":
        _template_forces(ctx, r, a)
    p = dict(r["params"])
    if a.clear:
        p.pop("phase", None)
        p.pop("phase_filter", None)
    else:
        if a.phase is not None:
            p["phase"] = a.phase
        if a.filter is not None:
            p["phase_filter"] = a.filter
    ctx.put_el(a.id, dict(r, params=p))
    if r["kind"] == "vtemplate":   # 따르는 뷰(종속 뷰 포함)는 템플릿을 직접 읽어 따라온다: 뷰 행은 바뀌지 않는다
        return {"id": a.id, "phase": p.get("phase"), "filter": p.get("phase_filter"), "active": "phase" in p or "phase_filter" in p,
                "views": sorted(v for v in ctx.st.by_kind.get("view", ()) if ctx.st.el[v]["params"].get("template") == a.id)}
    from dobim_core import viewdep as VDP   # 종속 뷰는 부모의 설정을 복사본으로 따른다: 있으면 같은 트랜잭션에서 맞춘다(없으면 아무 효과도 없다)
    VDP.sync(ctx, a.id)
    return {"id": a.id, "phase": p.get("phase"), "filter": p.get("phase_filter"), "active": "phase" in p or "phase_filter" in p}


# ================================================================ phase.status
class PhaseStatus(A):
    view: Id = Field(description="판정 기준 뷰(뷰의 위상·위상 필터. 위상 설정이 없으면 마지막 위상·전체 보기로 판정만 해 본다)")
    ids: list[Id] | None = Field(None, max_length=STATUS_ITEMS_MAX, description=f"요소별 판정을 볼 요소 id(최대 {STATUS_ITEMS_MAX}개). 생략하면 개수만")


@command("phase.status", kind="query", risk="read", group="project.phases",
         summary="뷰 기준 위상 판정: 뷰가 그리는 모델 요소의 기존·신설·철거·미래·이미 철거 개수(같은 위상에서 짓고 헐린 임시 요소가 있을 때만 temporary 키가 더해진다)와 필터가 거른 요소 수, ids 를 주면 요소별 생성·철거 위상과 판정",
         args=PhaseStatus, idempotent=True, since="0.60", examples=[{"view": F.V1}, {"view": F.V1, "ids": [F.W1]}, {"view": F.V1, "ids": [F.W3, F.D2]}])   # 마지막: 위상 속성이 없는 문 D2 는 호스트 벽 W3 의 판정을 따른다(W2 예순일곱 번째 PR)
def phase_status(ctx, a: PhaseStatus):
    from dobim_core import kinds as K
    from dobim_core import scene as SC
    ctx.row(a.view, "view")
    names = _names(ctx)
    ph = ctx.g.q(PHV.view_phase, a.view)
    vi, flt = ph if ph is not None else (len(names) - 1, "all")
    pm = ctx.g.q(PHV.phase_eff)   # 위상 속성이 없는 문·창은 호스트 벽의 위상(W2 예순일곱 번째 PR)
    fol = ctx.g.q(PHV.phase_followers)
    shows = ctx.g.q(PHV.filter_rule, flt)[0]   # 필터 판정은 한 곳(PHV.filter_rule): 내장·사용자 필터가 그림·일람표와 같은 규칙을 쓴다(W2 일흔두 번째 PR)

    def judge(eid):
        c, d = pm.get(eid, (None, None))
        s = PH.status(tuple(names), c, d, vi)
        return c, d, s
    counts = {s: 0 for s in PH.STATUSES}
    for kind, e, _ml, _fl, _tx, _its, _bb in ctx.g.q(SC.view_scene, a.view):
        if kind in K.VG_ANNO_CATS or kind == "view" or kind in PH.REFERENCE_KINDS:   # 기준 요소(통심선 등)는 위상 판정 대상이 아니다(W2 예순네 번째 PR)
            continue
        counts[judge(PHV.follow(ctx.g, e) if kind in PH.HOST_FOLLOW_KINDS else e)[2]] += 1   # 벽 스윕·리빌은 호스트 벽의 상태로 센다(W2 예순다섯 번째 PR)
    if not counts["temporary"]:
        del counts["temporary"]   # 임시(W2 일흔한 번째 PR) 요소가 없으면 키를 내지 않는다: 임시를 쓰지 않은 프로젝트의 응답은 이전과 같다(baseline.md 130절)
    shown = sum(n for s, n in counts.items() if s in shows)
    vp = ctx.st.el[a.view]["params"]
    tp = _template_params(ctx.st, vp)
    eff = PH.view_keys(vp, tp)
    out = {"view": a.view, "active": ph is not None, "phase": names[vi], "phase_index": vi,
           "phase_source": ("template" if tp is not None and "phase" in tp else "view") if ph is not None and eff[0] in names else "last",   # 템플릿이 위상을 정하면 출처가 템플릿이다(120절)
           "filter": flt, "filter_label": PH.FILTER_LABEL.get(flt, flt),
           "filter_source": "template" if tp is not None and "phase_filter" in tp else ("view" if "phase_filter" in vp else "default"),
           "counts": counts, "shown": shown, "hidden": sum(counts.values()) - shown}
    if not PH.filter_known(PH.cfg_of(PH.row_params(ctx.st)), flt):   # 지운 사용자 필터를 쥔 뷰(가져온 파일 등)는 전체 보기로 그린다: 있을 때만 알린다
        out["filter_missing"] = True
    if a.ids is not None:
        items = []
        for eid in a.ids:
            r = ctx.row(eid)
            if r["kind"] in PH.REFERENCE_KINDS:   # 기준 요소: 위상이 없고 늘 보인다(status 없음)
                items.append({"id": eid, "kind": r["kind"], "created": None, "demolished": None, "status": None, "shown": True})
                continue
            c, d, s = judge(PHV.follow(ctx.g, eid) if r["kind"] in PH.HOST_FOLLOW_KINDS else eid)   # 스윕·리빌은 호스트 벽의 생성·철거 위상과 판정(W2 예순다섯 번째 PR)
            it = {"id": eid, "kind": r["kind"], "created": c, "demolished": d, "status": s, "shown": s in shows}
            if eid in fol:   # 위상 속성이 없는 문·창은 호스트 벽의 위상을 따른다(W2 예순일곱 번째 PR): 따르는 호스트를 알린다(따르지 않는 요소의 응답은 이전과 같다)
                it["follows"] = fol[eid]
            items.append(it)
        out["items"] = items
    return out


# ================================================================ phase.filter.set (W2 일흔두 번째 PR, baseline.md 131절)
class PhaseFilterSet(A):
    forbid_null = True
    name: Name = Field(description="사용자 위상 필터 이름(없으면 만든다). 내장 필터 이름(all·new·existing_new·demolition)·일람표 전용 이름(existing·demolished·temporary)·표시 이름은 쓸 수 없다")
    shows: dict[PhaseStatusName, PhaseMode] | None = Field(None, min_length=1, description="상태별 방식: show(요소 원래 그래픽으로 보임)·override(상태의 위상 그래픽으로 보임: phase.graphic.set 의 표)·hide(숨김). "
                                                                                    "상태는 existing(기존)·new(신설)·demolished(철거)·temporary(임시). 만들 때 적지 않은 상태는 show, 고칠 때 적지 않은 상태는 그대로다. 미래·이미 철거는 어느 필터에서나 숨는다")
    rename_to: Name | None = Field(None, description="이 이름으로 바꾼다(그 필터를 쓰는 뷰·뷰 템플릿의 필터 이름도 함께 바뀐다). 내장 필터 이름·이미 있는 이름은 안 된다")
    delete: bool = Field(False, description="참이면 필터를 지운다(뷰·뷰 템플릿이 쓰고 있으면 PHASE_FILTER_IN_USE 로 거절한다: 아무것도 바뀌지 않는다). shows·rename_to 와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _ok(self):
        if self.delete and (self.shows is not None or self.rename_to is not None):
            raise ValueError("delete 는 shows·rename_to 와 함께 줄 수 없다")
        if not self.delete and self.shows is None and self.rename_to is None:
            raise ValueError("바꿀 것이 없다(shows·rename_to·delete 중 하나)")
        return self


def _reserved_error(name, path) -> DobimError:
    return DobimError("CONSTRAINT", f"내장 위상 필터 이름이라 쓸 수 없다: {name}", path=path,
                      hint="내장 필터(all·new·existing_new·demolition)는 만들거나 고치거나 지울 수 없다. 다른 이름으로 사용자 필터를 만드세요", details={"filter": name, "reserved": sorted(PH.RESERVED)})


@command("phase.filter.set", kind="mutation", risk="write", group="project.phases",
         summary="프로젝트의 사용자 위상 필터를 만들고 고치고 이름을 바꾸고 지운다(Revit 의 위상 필터 표). 필터마다 기존·신설·철거·임시 상태를 show(원래 그래픽)·override(위상 그래픽)·hide(숨김)로 정하고 "
                 "view.phase.set filter 로 뷰에 건다. 내장 필터는 만들거나 고치거나 지울 수 없다. 쓰는 뷰가 있는 필터를 지우면 거절한다(PHASE_FILTER_IN_USE). 한 트랜잭션이라 실행 취소 한 번에 돌아온다",
         args=PhaseFilterSet, since="0.72",
         examples=[{"name": "신설 확인", "shows": {"existing": "hide", "new": "override", "demolished": "hide", "temporary": "show"}}, {"name": "검토용", "shows": {"temporary": "override"}},
                   {"name": "검토용", "rename_to": "철거 검토"}, {"name": "검토용", "delete": True}])   # 준비(parity.PRE): "검토용" 필터 하나(예시마다 새 프로젝트에서 돈다)
def phase_filter_set(ctx, a: PhaseFilterSet):
    p = PH.row_params(ctx.st)
    names = _names(ctx)
    cfg = PH.cfg_of(p)
    filters = [{"name": f["name"], "shows": dict(f["shows"])} for f in (p.get("filters") if p is not None else None) or ()]
    idx = next((i for i, f in enumerate(filters) if f["name"] == a.name), None)
    if a.name in PH.RESERVED:
        raise _reserved_error(a.name, "/name")
    wv, wp = (p.get("work_view"), p.get("work_phase")) if p is not None else (None, None)
    if a.delete:
        if idx is None:
            raise _filter_unknown(a.name, cfg, "/name")
        use = _filter_usage(ctx).get(a.name)
        if use is not None:
            raise DobimError("PHASE_FILTER_IN_USE", f"위상 필터 {a.name} 을 쓰는 곳이 있다: 뷰 {len(use['views'])}개" + (f", 뷰 템플릿 {len(use['templates'])}개" if use["templates"] else ""), path="/name",
                             hint="view.phase.set 으로 그 뷰·템플릿의 필터를 바꾼 뒤 지우세요", details={"filter": a.name, "views": len(use["views"]), "templates": len(use["templates"]),
                                                                                              "sample": (use["views"] + use["templates"])[:SAMPLE_MAX]})
        del filters[idx]
        _put_list(ctx, names, wv, wp, filters=filters)
        return {"deleted": a.name, "filters": [f["name"] for f in filters]}
    created = idx is None
    if created:
        if a.rename_to is not None:
            raise _filter_unknown(a.name, cfg, "/name")
        if len(filters) >= PH.FILTERS_MAX:
            raise DobimError("CONSTRAINT", f"사용자 위상 필터는 {PH.FILTERS_MAX}개까지다", path="/name")
        old_shows = None
        shows = {s: "show" for s in PH.FILTER_STATUSES}
    else:
        old_shows = filters[idx]["shows"]
        shows = dict(old_shows)
    if a.shows is not None:
        shows.update(a.shows)
    new_name = a.rename_to if a.rename_to is not None else a.name
    if new_name != a.name:
        if new_name in PH.RESERVED:
            raise _reserved_error(new_name, "/rename_to")
        if any(f["name"] == new_name for f in filters):
            raise DobimError("CONSTRAINT", f"이미 있는 위상 필터 이름이다: {new_name}", path="/rename_to")
    renamed = new_name != a.name
    changed = created or renamed or shows != old_shows
    out = {"name": new_name, "created": created, "changed": changed, "renamed": renamed, "modes": shows, "shows": [s for s in PH.STATUSES if shows.get(s, "hide") != "hide"]}
    if not changed:
        return out
    ent = {"name": new_name, "shows": shows}
    if created:
        filters.append(ent)
    else:
        filters[idx] = ent
    _put_list(ctx, names, wv, wp, filters=filters)
    if renamed:   # 그 필터를 쓰는 뷰·템플릿(종속 뷰의 복사본 포함)의 이름도 바꾼다(phase.rename 과 같은 방식)
        use = _filter_usage(ctx).get(a.name)
        if use is not None:
            for v in use["views"] + use["templates"]:
                r = ctx.st.el[v]
                ctx.put_el(v, dict(r, params={**r["params"], "phase_filter": new_name}))
            out["views"] = len(use["views"])
            if use["templates"]:
                out["templates"] = len(use["templates"])
    return out


# ================================================================ phase.graphic.set (W2 일흔두 번째 PR, baseline.md 131절)
class PhaseGraphicSet(A):
    forbid_null = True
    status: PhaseStatusName = Field(description="그래픽을 정할 상태: existing(기존, 기본 회색)·new(신설)·demolished(철거, 기본 파선)·temporary(임시, 기본 파선)")
    color: Color | None = Field(None, description='선(과 절단면 채움) 색 "#rrggbb"')
    dash: bool | None = Field(None, description="참이면 외곽선을 파선 조각으로 그린다(채움·해치선은 그리지 않는다). 거짓이면 파선을 뗀다")
    cut_weight: Weight | None = Field(None, description="절단선 굵기(용지 mm)")
    proj_weight: Weight | None = Field(None, description="투영·기호·해치 선 굵기(용지 mm)")
    halftone: bool | None = Field(None, description="참이면 하프톤(색을 흰색 쪽으로 절반). 거짓이면 뗀다")
    unset: list[GraphicKey] = Field(default_factory=list, max_length=5, description="지울 항목")
    reset: bool = Field(False, description="참이면 이 상태의 그래픽을 기본(기존 회색·철거와 임시 파선·신설 없음)으로 되돌린다. 다른 필드와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _ok(self):
        given = {k for k in PH.GRAPHIC_KEYS if getattr(self, k) is not None}
        if self.reset and (given or self.unset):
            raise ValueError("reset 은 다른 그래픽 필드와 함께 줄 수 없다")
        if not (self.reset or given or self.unset):
            raise ValueError("바꿀 그래픽이 하나도 없다(color·dash·cut_weight·proj_weight·halftone·unset·reset 중 하나 이상)")
        if given & set(self.unset):
            raise ValueError("같은 항목을 주면서 지울 수 없다")
        return self


@command("phase.graphic.set", kind="mutation", risk="write", group="project.phases",
         summary="상태(기존·신설·철거·임시)별 위상 그래픽(선 색·파선·절단/투영 선 굵기·하프톤)을 프로젝트 단위로 고친다(Revit 의 위상 그래픽 재정의). 내장 필터와 사용자 필터의 override 상태가 이 표를 쓰고 "
                 "show 상태는 요소 원래 그래픽을 쓴다. reset 으로 기본(기존 회색·철거와 임시 파선)으로 되돌린다. 기본과 같아지면 저장하지 않는다. 한 트랜잭션이라 실행 취소 한 번에 돌아온다",
         args=PhaseGraphicSet, since="0.72",
         examples=[{"status": "existing", "color": "#3366aa", "proj_weight": 0.25}, {"status": "demolished", "color": "#cc0000", "dash": True}, {"status": "existing", "reset": True}])
def phase_graphic_set(ctx, a: PhaseGraphicSet):
    p = PH.row_params(ctx.st)
    names = _names(ctx)
    wv, wp = (p.get("work_view"), p.get("work_phase")) if p is not None else (None, None)
    gr = dict(p.get("graphics") or {}) if p is not None else {}
    default = PH.STYLE.get(a.status, {})
    old = gr.get(a.status, default)
    if a.reset:
        new = dict(default)
    else:
        new = dict(old)
        for k in PH.GRAPHIC_KEYS:
            v = getattr(a, k)
            if v is None:
                continue
            if v is False:
                new.pop(k, None)
            else:
                new[k] = v.lower() if k == "color" else (float(v) if k in ("cut_weight", "proj_weight") else True)
        for k in a.unset:
            new.pop(k, None)
    if new == default:
        gr.pop(a.status, None)
    else:
        gr[a.status] = new
    changed = new != old
    if changed:
        _put_list(ctx, names, wv, wp, graphics=gr)
    return {"status": a.status, "graphic": new, "default": new == default, "changed": changed, "custom": [s for s in PH.FILTER_STATUSES if s in gr]}
