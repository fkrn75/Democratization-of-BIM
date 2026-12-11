# SPDX-License-Identifier: MPL-2.0
"""위상(단계) 기초 커맨드 (W2 예순 번째 PR, 계획표 VIEW-22). 저장 규약·판정은 phases.py, 뷰 그림에 거는 질의는 viewphase.py, 설계는 baseline.md 119절.

- phase.list      프로젝트 위상 목록(번호·이름·그 위상을 생성·철거 위상으로 쓰는 요소 수·뷰 수), 새 요소가 받을 위상, 위상 필터 정의
- phase.add       위상을 목록 맨 뒤에 더한다
- phase.rename    위상 이름을 바꾼다(그 이름을 쓰는 요소 속성·뷰·새 요소 기준이 함께 바뀐다)
- phase.delete    위상을 지운다(쓰는 요소·뷰·기준이 없고 첫 위상이 아닐 때만)
- phase.set       요소의 생성 위상·철거 위상을 정하거나 지운다(철거 위상은 생성 위상보다 앞일 수 없다)
- phase.work.set  새 요소가 생성 위상을 어디서 받을지 정한다(뷰의 위상 / 이름 / 기본 = 마지막 위상)
- phase.status    뷰 기준으로 요소를 기존·신설·철거·(임시)·미래·이미 철거로 판정한 개수와 요소별 판정(임시 = 같은 위상에서 짓고 헐린 요소, baseline.md 130절)
- view.phase.set  뷰의 위상과 위상 필터를 정한다(위상 설정이 없는 뷰는 이전과 같이 그린다)
요소의 위상은 속성셋 Phasing 이라 undo·병합·IFC 내보내기·가져오기가 보통 속성과 같게 따라간다. 위상 목록은 비 IFC 의도 요소(phases, 프로젝트당 하나, 기본이면 행이 없다).
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from collections import Counter
from typing import Literal

from pydantic import Field, model_validator

from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import viewphase as PHV
from dobim_core.commands import A, Id, Name, command, row
from dobim_core.errors import DobimError

PhaseFilter = Literal["all", "new", "existing_new", "demolition"]
assert set(PhaseFilter.__args__) == set(PH.FILTERS)
SAMPLE_MAX = 5   # 오류 details 에 싣는 쓰는 요소 id 표본 수
STATUS_ITEMS_MAX = 200


# ---------------------------------------------------------------- 공용
def _names(ctx) -> list:
    return list(PH.names_of(PH.row_params(ctx.st)))


def _marks(ctx) -> dict:
    """위상 속성을 가진 요소 -> (생성 위상, 철거 위상). 지금 프로젝트에 있는 요소만."""
    return {e: m for e, m in ctx.eng.ifc.prop_map(PH.PSET, (PH.P_CREATED, PH.P_DEMOLISHED)).items() if e in ctx.st.el}


def _put_list(ctx, names, work_view=None, work_phase=None) -> None:
    """위상 목록 행을 쓴다. 기본 목록(위상 하나·기준 없음)이면 행을 지운다: 위상을 쓰지 않은 프로젝트와 저장 바이트가 같다."""
    old = PH.row_params(ctx.st)
    new = PH.params_of(names, work_view, work_phase)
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


# ================================================================ phase.add
class PhaseAdd(A):
    name: Name = Field(description=f"더할 위상 이름(목록 맨 뒤에 붙는다. 이미 있는 이름은 안 된다. 최대 {PH.NAMES_MAX}개)")


@command("phase.add", kind="mutation", risk="write", group="project.phases",
         summary="위상을 목록 맨 뒤에 더한다. 위상을 처음 더하면 기본 위상(신설)이 첫 위상이 되고 이전에 있던 요소는 모두 첫 위상에 속한다(리모델링이면 phase.rename 으로 첫 위상을 '기존'으로 바꾼다)",
         args=PhaseAdd, since="0.60", examples=[{"name": "철거"}])
def phase_add(ctx, a: PhaseAdd):
    names = _names(ctx)
    if a.name in names:
        raise DobimError("CONSTRAINT", f"이미 있는 위상이다: {a.name}", path="/name")
    if len(names) >= PH.NAMES_MAX:
        raise DobimError("CONSTRAINT", f"위상은 {PH.NAMES_MAX}개까지다", path="/name")
    p = PH.row_params(ctx.st) or {}
    _put_list(ctx, names + [a.name], p.get("work_view"), p.get("work_phase"))
    return {"name": a.name, "index": len(names), "phases": names + [a.name]}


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
    name: Name = Field(description="지울 위상 이름")


@command("phase.delete", kind="mutation", risk="write", group="project.phases",
         summary="위상을 지운다. 생성·철거 위상으로 쓰는 요소, 쓰는 뷰, 새 요소 기준이 하나라도 있으면 거절한다(PHASE_IN_USE). 첫 위상은 지울 수 없다(속성이 없는 요소가 첫 위상이다)",
         args=PhaseDelete, since="0.60", examples=[{"name": "철거"}])
def phase_delete(ctx, a: PhaseDelete):
    names = _names(ctx)
    if a.name not in names:
        raise _unknown(a.name, names, "/name")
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


# ================================================================ phase.set
class PhaseSet(A):
    forbid_null = True
    ids: list[Id] = Field(min_length=1, max_length=2000, description="위상을 정할 요소 id(도면이 그리는 모델 요소·외래 요소)")
    created: Name | None = Field(None, description="생성 위상(그 요소를 짓는 위상). 생략하면 그대로")
    demolished: Name | None = Field(None, description="철거 위상(그 요소를 헐어내는 위상: 이 위상의 뷰에서 철거로 보이고 다음 위상부터 사라진다). 생성 위상과 같거나 뒤여야 한다. 생략하면 그대로")
    unset: list[Literal["created", "demolished"]] = Field(default_factory=list, max_length=2,
                                                         description="지울 위상 속성. created 를 지우면 첫 위상에서 지은 것으로, demolished 를 지우면 철거하지 않는 것으로 돌아간다")
    clear: bool = Field(False, description="참이면 요소의 위상 속성(생성·철거)을 모두 지운다(unset 에 둘 다 주는 것과 같다). 속성이 없는 문·창은 호스트 벽의 위상을 따르고(응답의 follows), "
                                           "그 밖의 요소는 첫 위상에서 지은 것·철거 없음으로 돌아간다. created·demolished·unset 과 함께 줄 수 없다")

    @model_validator(mode="after")
    def _ok(self):
        if self.clear and (self.created is not None or self.demolished is not None or self.unset):
            raise ValueError("clear 는 created·demolished·unset 과 함께 줄 수 없다")
        if not self.clear and self.created is None and self.demolished is None and not self.unset:
            raise ValueError("바꿀 위상 속성이 하나도 없다(created·demolished·unset·clear 중 하나)")
        if ("created" in self.unset and self.created is not None) or ("demolished" in self.unset and self.demolished is not None):
            raise ValueError("같은 속성을 정하면서 지울 수 없다")
        return self


@command("phase.set", kind="mutation", risk="write", group="project.phases",
         summary="요소의 생성 위상·철거 위상을 정하거나 지운다(clear 는 둘 다 지운다: 위상 속성이 없는 문·창은 호스트 벽의 위상을 따른다). 철거 위상은 생성 위상보다 앞일 수 없다(PHASE_ORDER). 위상 이름은 목록에 있어야 한다(PHASE_UNKNOWN). 속성셋 Phasing 으로 저장되고 IFC 에 실린다",
         args=PhaseSet, since="0.60",
         examples=[{"ids": [F.W1], "created": "신설"}, {"ids": [F.W2, F.D1], "demolished": "신설"}, {"ids": [F.W2], "unset": ["demolished"]}, {"ids": [F.D2], "clear": True}])   # 마지막: 위상 속성이 없는 문 D2 를 지우면 호스트 벽 W3 의 철거 판정을 따른다(응답의 follows, W2 예순여덟 번째 PR)
def phase_set(ctx, a: PhaseSet):
    names = _names(ctx)
    for key, v in (("created", a.created), ("demolished", a.demolished)):
        if v is not None and v not in names:
            raise _unknown(v, names, f"/{key}")
    changed, same = [], 0
    unset = ("created", "demolished") if a.clear else a.unset   # clear 는 두 속성을 모두 지운다
    for eid in dict.fromkeys(a.ids):
        _phaseable(ctx, eid)
        cur = ctx.psets(eid).get(PH.PSET, {})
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
    out = {"changed": changed, "unchanged": same}
    if unset:   # 속성을 지운 요소 중 지금 호스트 벽의 위상을 따르는 문·창(W2 예순여덟 번째 PR). 따르는 것이 없으면 키를 두지 않는다(이전 응답과 같다)
        fol = {}
        for eid in dict.fromkeys(a.ids):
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
    filter: PhaseFilter | None = Field(None, description="위상 필터: all(전체 보기: 기존·신설·철거를 모두, 기존은 회색·철거는 파선), new(신설만), existing_new(기존+신설: 철거 숨김), "
                                                       "demolition(철거 표시: 기존+철거, 신설 숨김). 같은 위상에서 짓고 헐린 임시 요소는 all 에서만 보인다(파선). 정하지 않으면(위상만 주면) all")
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
         args=ViewPhaseSet, since="0.60", examples=[{"id": F.V1, "phase": "신설", "filter": "existing_new"}, {"id": F.V1, "clear": True}, {"id": F.VT1, "phase": "철거", "filter": "demolition"}])
def view_phase_set(ctx, a: ViewPhaseSet):
    r = _phase_view(ctx, a.id)
    names = _names(ctx)
    if a.phase is not None and a.phase not in names:
        raise _unknown(a.phase, names, "/phase")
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
    shows = PH.FILTER_SHOWS[flt]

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
           "filter": flt, "filter_label": PH.FILTER_LABEL[flt],
           "filter_source": "template" if tp is not None and "phase_filter" in tp else ("view" if "phase_filter" in vp else "default"),
           "counts": counts, "shown": shown, "hidden": sum(counts.values()) - shown}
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
