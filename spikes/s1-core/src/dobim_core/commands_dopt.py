# SPDX-License-Identifier: MPL-2.0
"""디자인 옵션 기초 커맨드 (W2 예순두 번째 PR, 계획표 VIEW-23). 저장 규약·판정은 dopts.py, 뷰 그림에 거는 질의는 viewopt.py, 설계는 baseline.md 121절.

- dopt.list         옵션 세트 목록(세트마다 옵션·주 옵션·그 옵션에 속한 요소 수·고른 뷰 수)
- dopt.set.add      옵션 세트를 더한다(옵션 이름들과 주 옵션)
- dopt.set.rename   세트 이름을 바꾼다(요소 속성·뷰·뷰 템플릿의 선택이 함께 바뀐다)
- dopt.set.delete   세트를 지운다(쓰는 요소·뷰·템플릿이 없을 때만)
- dopt.add          세트에 옵션을 더한다
- dopt.rename       옵션 이름을 바꾼다(요소 속성·뷰·템플릿의 선택·주 옵션이 함께 바뀐다)
- dopt.main         세트의 주 옵션을 바꾼다
- dopt.delete       옵션을 지운다(주 옵션이 아니고 쓰는 요소·뷰·템플릿이 없을 때만)
- dopt.assign       요소를 옵션에 넣는다(호스트 벽에 놓인 문·창은 함께)
- dopt.unassign     요소를 옵션에서 뺀다(주 모델로 돌아간다)
- dopt.copy         한 옵션의 요소들을 같은 세트의 다른 옵션으로 복사한다(문·창 포함, 새 id, 한 트랜잭션, W2 예순네 번째 PR)
- dopt.work.set     작업 옵션을 정한다(새 요소가 그 옵션에 속한다, W2 예순세 번째 PR. 없으면 주 모델)
- dopt.status       뷰 기준으로 옵션이 보이게·숨기게 하는 요소 수와 요소별 판정
- view.dopt.set     뷰(또는 뷰 템플릿)가 세트마다 보일 옵션을 정한다
요소의 소속 옵션은 속성셋 DesignOption 이라 undo·병합·IFC 내보내기·가져오기가 보통 속성과 같게 따라간다. 세트 목록은 비 IFC 의도 요소(doptions, 프로젝트당 하나, 세트가 없으면 행이 없다).
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from collections import Counter

from pydantic import Field, model_validator

from dobim_core import dopts as DO
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import viewopt as OPV
from dobim_core import viewphase as PHV
from dobim_core.commands import A, Id, Name, command, row
from dobim_core.errors import DobimError

SAMPLE_MAX = 5   # 오류 details 에 싣는 쓰는 요소 id 표본 수
STATUS_ITEMS_MAX = 200


# ---------------------------------------------------------------- 공용
def _sets(ctx) -> list:
    """세트 목록 [{name, options, main}](행이 없으면 빈 목록). 호출한 쪽이 고쳐도 저장 행은 바뀌지 않게 복사한다."""
    return [{"name": n, "options": list(o), "main": m} for n, o, m in DO.sets_of(DO.row_params(ctx.st))]


_KEEP = object()


def _put_sets(ctx, sets, work=_KEEP) -> None:
    """세트 목록 행을 쓴다. 세트가 없으면 행을 지운다: 옵션을 쓰지 않은 프로젝트와 저장 바이트가 같다. 작업 옵션(work)은 따로 주지 않으면 지금 것을 그대로 둔다
    (세트·옵션을 지우거나 이름을 바꾸는 명령은 작업 옵션을 쓰는 곳이라 지우기를 거절하고 이름 바꾸기는 함께 고친다)."""
    old = DO.row_params(ctx.st)
    new = DO.params_of(sets, DO.work_of(old) if work is _KEEP else work)
    if new is None:
        ctx.put_el(DO.ID, None)
        return
    if old is None and ctx.external_def(DO.ID):
        ctx.warn("가져온 파일에 디자인 옵션 세트 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
    ctx.put_el(DO.ID, row("doptions", "", "project.doptions", new))


def _marks(ctx) -> dict:
    """옵션 속성을 가진 요소 -> (세트, 옵션). 지금 프로젝트에 있는 요소만."""
    return {e: m for e, m in ctx.eng.ifc.prop_map(DO.PSET, (DO.P_SET, DO.P_OPTION)).items() if e in ctx.st.el}


def _unknown_set(name, sets, path) -> DobimError:
    return DobimError("DOPT_UNKNOWN", f"옵션 세트 목록에 없는 세트다: {name}", path=path, hint="dopt.list 로 세트 이름을 확인하거나 dopt.set.add 로 세트를 더하세요",
                      details={"set": name, "sets": [s["name"] for s in sets]})


def _unknown_option(sname, name, opts, path) -> DobimError:
    return DobimError("DOPT_UNKNOWN", f"세트 {sname} 에 없는 옵션이다: {name}", path=path, hint="dopt.list 로 옵션 이름을 확인하거나 dopt.add 로 옵션을 더하세요",
                      details={"set": sname, "option": name, "options": list(opts)})


def _find(sets, name, path="/set") -> dict:
    for s in sets:
        if s["name"] == name:
            return s
    raise _unknown_set(name, sets, path)


def _sel_users(ctx, kinds_key: str, sname: str, option: str | None = None) -> list:
    """뷰(view)·뷰 템플릿(vtemplate)이 세트 sname(의 옵션 option)을 고른 것."""
    out = []
    for v in sorted(ctx.st.by_kind.get(kinds_key, ())):
        sel = ctx.st.el[v]["params"].get(DO.VIEW_KEY)
        if sel is not None and sname in sel and (option is None or sel[sname] == option):
            out.append(v)
    return out


def _usage(ctx, sname: str, option: str | None = None) -> dict:
    """세트(또는 그 옵션)를 쓰는 곳: 소속 요소·고른 뷰·고른 뷰 템플릿."""
    els = sorted(e for e, (s, o) in _marks(ctx).items() if s == sname and (option is None or o == option))
    w = DO.work_of(DO.row_params(ctx.st))   # 작업 옵션(W2 예순세 번째 PR): 세트(또는 그 옵션)가 작업 옵션이면 쓰는 곳이다
    return {"elements": els, "views": _sel_users(ctx, "view", sname, option), "templates": _sel_users(ctx, "vtemplate", sname, option),
            "work": w is not None and w[0] == sname and (option is None or w[1] == option)}


def _in_use(use) -> bool:
    return bool(use["elements"] or use["views"] or use["templates"] or use["work"])


def _in_use_error(what: str, use, path, details) -> DobimError:
    return DobimError("DOPT_IN_USE", f"{what}을 쓰는 곳이 있다: 소속 요소 {len(use['elements'])}개, 뷰 {len(use['views'])}개"
                      + (f", 뷰 템플릿 {len(use['templates'])}개" if use["templates"] else "") + (", 작업 옵션" if use["work"] else ""), path=path,
                      hint="dopt.unassign 으로 요소를 옵션에서 빼고 view.dopt.set 으로 뷰의 선택을 풀거나 바꾸고 dopt.work.set 으로 작업 옵션을 바꾼 뒤 지우세요",
                      details={**details, "elements": len(use["elements"]), "views": len(use["views"]), "templates": len(use["templates"]), "sample": use["elements"][:SAMPLE_MAX],
                               **({"work": True} if use["work"] else {})})


def _rename_sel(ctx, ids, sname, old_set, old_opt, new_set, new_opt) -> None:
    """뷰·템플릿의 선택에서 세트·옵션 이름을 바꾼다(종속 뷰의 복사본도 같은 값을 가지므로 모두 직접 바꾼다). old_opt 가 None 이면 세트 이름만 바꾼다."""
    for v in ids:
        r = ctx.st.el[v]
        sel = dict(r["params"][DO.VIEW_KEY])
        if old_opt is None:
            sel = {(new_set if k == old_set else k): x for k, x in sel.items()}
        else:
            sel[old_set] = new_opt
        ctx.put_el(v, dict(r, params={**r["params"], DO.VIEW_KEY: sel}))


def _rename_props(ctx, eids, set_to=None, option_to=None) -> None:
    for eid in eids:
        if set_to is not None:
            ctx.set_prop(eid, DO.PSET, DO.P_SET, set_to)
        if option_to is not None:
            ctx.set_prop(eid, DO.PSET, DO.P_OPTION, option_to)


def _phaseable(ctx, eid: str) -> dict:
    r = ctx.row(eid)
    if r["kind"] not in PH.phaseable_kinds():
        raise DobimError("CONSTRAINT", f"디자인 옵션에 넣을 수 없는 요소다({r['kind']}): {eid}", path="/ids",
                         hint="도면이 그리는 모델 요소(벽·문·슬래브·계단·지붕·패밀리 인스턴스·외래 요소 등)만 옵션에 속한다")
    return r


# ================================================================ dopt.list
class DoptList(A):
    pass


@command("dopt.list", kind="query", risk="read", group="project.doptions",
         summary="디자인 옵션 세트 목록: 세트마다 옵션·주 옵션·그 옵션에 속한 요소 수·그 옵션을 고른 뷰 수·뷰 템플릿 수. 옵션을 쓰지 않았으면 빈 목록. 요소 수는 자기 소속만 센다: 호스트 벽의 옵션을 따르는 문·창은 있을 때만 별도 키(elements.following·세트·옵션의 follows)로 낸다",
         args=DoptList, idempotent=True, since="0.62", examples=[{}])
def dopt_list(ctx, a: DoptList):
    sets = _sets(ctx)
    marks = _marks(ctx)
    known = {(s["name"], o) for s in sets for o in s["options"]}
    n_el = Counter(m for m in marks.values() if m in known)
    unknown = sum(1 for m in marks.values() if m not in known)
    items = []
    for i, s in enumerate(sets):
        vs, ts = Counter(), Counter()
        for v in ctx.st.by_kind.get("view", ()):
            sel = ctx.st.el[v]["params"].get(DO.VIEW_KEY)
            if sel is not None and sel.get(s["name"]) in s["options"]:
                vs[sel[s["name"]]] += 1
        for t in ctx.st.by_kind.get("vtemplate", ()):
            sel = ctx.st.el[t]["params"].get(DO.VIEW_KEY)
            if sel is not None and sel.get(s["name"]) in s["options"]:
                ts[sel[s["name"]]] += 1
        items.append({"index": i, "name": s["name"], "main": s["main"], "elements": sum(n_el[(s["name"], o)] for o in s["options"]),
                      "options": [{"name": o, "main": o == s["main"], "elements": n_el[(s["name"], o)], "views": vs[o], "templates": ts[o]} for o in s["options"]]})
    out = {"sets": items, "default": not sets, "id": DO.ID if sets else None,
           "elements": {"in_options": sum(n_el.values()), "unknown_names": unknown}}
    # 호스트 벽의 옵션 소속을 따르는 문·창(W2 예순여덟 번째 PR, baseline.md 127절): elements 는 자기 소속만 센다(이전과 같다). 따르는 요소는 별도 키로 더한다.
    # 소속 없는 문·창이 옵션 호스트에 놓인 일이 없는 프로젝트의 응답은 이전과 같다
    fol = ctx.g.q(OPV.option_followers)
    if fol:
        fc = Counter(marks[w] for w in fol.values() if w in marks and marks[w] in known)
        for it, s in zip(items, sets):
            it["follows"] = sum(fc[(s["name"], o)] for o in s["options"])
            for ot in it["options"]:
                ot["follows"] = fc[(s["name"], ot["name"])]
        out["elements"]["following"] = len(fol)
    w = DO.work_of(DO.row_params(ctx.st))
    if w is not None:   # 작업 옵션을 정한 프로젝트에만 나오는 키(W2 예순세 번째 PR): 정하지 않은 프로젝트의 응답은 그대로다
        out["work"] = {"set": w[0], "option": w[1]}
    return out


# ================================================================ dopt.set.add
class DoptSetAdd(A):
    forbid_null = True
    name: Name = Field(description=f"더할 옵션 세트 이름(이미 있는 이름은 안 된다. 최대 {DO.SETS_MAX}개). 예: 로비 배치")
    options: list[Name] = Field(min_length=1, max_length=DO.OPTIONS_MAX, description="세트의 옵션 이름들(서로 달라야 한다). 예: [A안, B안]")
    main: Name | None = Field(None, description="주 옵션 이름(options 중 하나). 생략하면 첫 옵션")

    @model_validator(mode="after")
    def _ok(self):
        if len(set(self.options)) != len(self.options):
            raise ValueError("옵션 이름이 겹친다")
        if self.main is not None and self.main not in self.options:
            raise ValueError("main 은 options 중 하나여야 한다")
        return self


@command("dopt.set.add", kind="mutation", risk="write", group="project.doptions",
         summary="디자인 옵션 세트를 더한다: 같은 자리의 대안들(예: 로비 배치 A·B)을 옵션으로 두고 주 옵션을 하나 정한다. 옵션에 넣은 요소는 뷰가 그 옵션을 골랐을 때만 보이고 옵션에 넣지 않은 요소(주 모델)는 늘 보인다",
         args=DoptSetAdd, since="0.62", examples=[{"name": "로비 배치", "options": ["A안", "B안"]}])
def dopt_set_add(ctx, a: DoptSetAdd):
    sets = _sets(ctx)
    if any(s["name"] == a.name for s in sets):
        raise DobimError("CONSTRAINT", f"이미 있는 옵션 세트다: {a.name}", path="/name")
    if len(sets) >= DO.SETS_MAX:
        raise DobimError("CONSTRAINT", f"옵션 세트는 {DO.SETS_MAX}개까지다", path="/name")
    main = a.main if a.main is not None else a.options[0]
    sets.append({"name": a.name, "options": list(a.options), "main": main})
    _put_sets(ctx, sets)
    return {"name": a.name, "options": list(a.options), "main": main, "index": len(sets) - 1}


# ================================================================ dopt.set.rename
class DoptSetRename(A):
    name: Name = Field(description="바꿀 세트 이름")
    new_name: Name = Field(description="새 이름(다른 세트와 같으면 안 된다)")


@command("dopt.set.rename", kind="mutation", risk="write", group="project.doptions",
         summary="옵션 세트 이름을 바꾼다. 그 세트의 옵션에 속한 요소의 속성, 그 세트를 고른 뷰·뷰 템플릿의 선택이 함께 바뀐다(한 번의 실행 취소로 모두 돌아온다)",
         args=DoptSetRename, since="0.62", examples=[{"name": "로비 배치", "new_name": "로비 안"}])
def dopt_set_rename(ctx, a: DoptSetRename):
    sets = _sets(ctx)
    s = _find(sets, a.name, "/name")
    if a.new_name == a.name:
        return {"changed": False, "name": a.name, "elements": 0, "views": 0}
    if any(x["name"] == a.new_name for x in sets):
        raise DobimError("CONSTRAINT", f"이미 있는 옵션 세트 이름이다: {a.new_name}", path="/new_name")
    use = _usage(ctx, a.name)
    s["name"] = a.new_name
    w = DO.work_of(DO.row_params(ctx.st))
    _put_sets(ctx, sets, (a.new_name, w[1]) if w is not None and w[0] == a.name else _KEEP)   # 작업 옵션이 이 세트의 옵션이면 함께 바뀐다
    _rename_props(ctx, use["elements"], set_to=a.new_name)
    _rename_sel(ctx, use["views"] + use["templates"], None, a.name, None, a.new_name, None)
    out = {"changed": True, "name": a.new_name, "elements": len(use["elements"]), "views": len(use["views"])}
    if use["templates"]:
        out["templates"] = len(use["templates"])
    return out


# ================================================================ dopt.set.delete
class DoptSetDelete(A):
    name: Name = Field(description="지울 세트 이름")


@command("dopt.set.delete", kind="mutation", risk="write", group="project.doptions",
         summary="옵션 세트를 지운다. 그 세트의 옵션에 속한 요소, 그 세트를 고른 뷰·뷰 템플릿이 하나라도 있으면 거절한다(DOPT_IN_USE)",
         args=DoptSetDelete, since="0.62", examples=[{"name": "로비 배치"}])
def dopt_set_delete(ctx, a: DoptSetDelete):
    sets = _sets(ctx)
    _find(sets, a.name, "/name")
    use = _usage(ctx, a.name)
    if _in_use(use):
        raise _in_use_error(f"옵션 세트 {a.name}", use, "/name", {"set": a.name})
    rest = [s for s in sets if s["name"] != a.name]
    _put_sets(ctx, rest)
    return {"deleted": a.name, "sets": [s["name"] for s in rest]}


# ================================================================ dopt.add
class DoptAdd(A):
    forbid_null = True
    set: Name = Field(description="옵션을 더할 세트 이름")
    name: Name = Field(description=f"더할 옵션 이름(세트 안에서 겹치면 안 된다. 최대 {DO.OPTIONS_MAX}개)")
    main: bool = Field(False, description="참이면 이 옵션을 세트의 주 옵션으로 정한다")


@command("dopt.add", kind="mutation", risk="write", group="project.doptions",
         summary="세트에 옵션을 맨 뒤에 더한다(main 이면 주 옵션으로 정한다)", args=DoptAdd, since="0.62", examples=[{"set": "로비 배치", "name": "C안"}])
def dopt_add(ctx, a: DoptAdd):
    sets = _sets(ctx)
    s = _find(sets, a.set)
    if a.name in s["options"]:
        raise DobimError("CONSTRAINT", f"세트 {a.set} 에 이미 있는 옵션이다: {a.name}", path="/name")
    if len(s["options"]) >= DO.OPTIONS_MAX:
        raise DobimError("CONSTRAINT", f"옵션은 세트마다 {DO.OPTIONS_MAX}개까지다", path="/name")
    s["options"].append(a.name)
    if a.main:
        s["main"] = a.name
    _put_sets(ctx, sets)
    return {"set": a.set, "name": a.name, "index": len(s["options"]) - 1, "main": s["main"], "options": list(s["options"])}


# ================================================================ dopt.rename
class DoptRename(A):
    set: Name = Field(description="옵션이 있는 세트 이름")
    name: Name = Field(description="바꿀 옵션 이름")
    new_name: Name = Field(description="새 이름(세트 안의 다른 옵션과 같으면 안 된다)")


@command("dopt.rename", kind="mutation", risk="write", group="project.doptions",
         summary="옵션 이름을 바꾼다. 그 옵션에 속한 요소의 속성, 그 옵션을 고른 뷰·뷰 템플릿의 선택, 주 옵션이 함께 바뀐다(한 번의 실행 취소로 모두 돌아온다)",
         args=DoptRename, since="0.62", examples=[{"set": "로비 배치", "name": "A안", "new_name": "원안"}])
def dopt_rename(ctx, a: DoptRename):
    sets = _sets(ctx)
    s = _find(sets, a.set)
    if a.name not in s["options"]:
        raise _unknown_option(a.set, a.name, s["options"], "/name")
    if a.new_name == a.name:
        return {"changed": False, "options": list(s["options"]), "elements": 0, "views": 0}
    if a.new_name in s["options"]:
        raise DobimError("CONSTRAINT", f"세트 {a.set} 에 이미 있는 옵션 이름이다: {a.new_name}", path="/new_name")
    use = _usage(ctx, a.set, a.name)
    s["options"] = [a.new_name if o == a.name else o for o in s["options"]]
    if s["main"] == a.name:
        s["main"] = a.new_name
    _put_sets(ctx, sets, (a.set, a.new_name) if use["work"] else _KEEP)   # 작업 옵션이 이 옵션이면 함께 바뀐다
    _rename_props(ctx, use["elements"], option_to=a.new_name)
    _rename_sel(ctx, use["views"] + use["templates"], a.set, a.set, a.name, a.set, a.new_name)
    out = {"changed": True, "options": list(s["options"]), "main": s["main"], "elements": len(use["elements"]), "views": len(use["views"])}
    if use["templates"]:
        out["templates"] = len(use["templates"])
    return out


# ================================================================ dopt.main
class DoptMain(A):
    set: Name = Field(description="세트 이름")
    name: Name = Field(description="주 옵션으로 삼을 옵션 이름")


@command("dopt.main", kind="mutation", risk="write", group="project.doptions",
         summary="세트의 주 옵션을 바꾼다(세트마다 주 옵션은 정확히 하나). 뷰가 그 세트에서 옵션을 정하지 않았으면 주 옵션이 보인다",
         args=DoptMain, since="0.62", examples=[{"set": "로비 배치", "name": "B안"}])
def dopt_main(ctx, a: DoptMain):
    sets = _sets(ctx)
    s = _find(sets, a.set)
    if a.name not in s["options"]:
        raise _unknown_option(a.set, a.name, s["options"], "/name")
    changed = s["main"] != a.name
    s["main"] = a.name
    if changed:
        _put_sets(ctx, sets)
    return {"set": a.set, "main": a.name, "changed": changed}


# ================================================================ dopt.work.set
class DoptWorkSet(A):
    forbid_null = True
    set: Name | None = Field(None, description="작업 옵션의 세트 이름")
    option: Name | None = Field(None, description="작업 옵션 이름(세트의 옵션). 이 뒤에 만드는 새 요소가 이 옵션에 속한다")
    reset: bool = Field(False, description="참이면 작업 옵션을 없앤다(새 요소는 주 모델에 속한다). 다른 필드와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _ok(self):
        if self.reset:
            if self.set is not None or self.option is not None:
                raise ValueError("reset 은 set·option 과 함께 줄 수 없다")
        elif self.set is None or self.option is None:
            raise ValueError("set 과 option 을 함께 주거나 reset 을 준다")
        return self


@command("dopt.work.set", kind="mutation", risk="write", group="project.doptions",
         summary="작업 옵션을 정한다: 이 뒤에 *.create·*.place 로 만드는 새 요소(위상의 생성 위상을 표시하는 것과 같은 명령 묶음)가 그 옵션에 속한다(같은 트랜잭션, 한 번의 실행 취소). reset 이면 없앤다(새 요소는 주 모델). 복사·분할로 나온 요소는 원본의 소속을 따른다",
         args=DoptWorkSet, since="0.63", examples=[{"set": "로비 배치", "option": "B안"}, {"reset": True}])
def dopt_work_set(ctx, a: DoptWorkSet):
    sets = _sets(ctx)
    work = None
    if not a.reset:
        s = _find(sets, a.set)
        if a.option not in s["options"]:
            raise _unknown_option(a.set, a.option, s["options"], "/option")
        work = (a.set, a.option)
    elif not sets:
        return {"work": None, "changed": False}
    changed = DO.work_of(DO.row_params(ctx.st)) != work
    if changed:
        _put_sets(ctx, sets, work)
    return {"work": None if work is None else {"set": work[0], "option": work[1]}, "changed": changed}


# ================================================================ dopt.delete
class DoptDelete(A):
    set: Name = Field(description="옵션이 있는 세트 이름")
    name: Name = Field(description="지울 옵션 이름")


@command("dopt.delete", kind="mutation", risk="write", group="project.doptions",
         summary="옵션을 지운다. 주 옵션은 지울 수 없고(dopt.main 으로 바꾼 뒤), 속한 요소·그 옵션을 고른 뷰·뷰 템플릿이 하나라도 있으면 거절한다(DOPT_IN_USE)",
         args=DoptDelete, since="0.62", examples=[{"set": "로비 배치", "name": "B안"}])
def dopt_delete(ctx, a: DoptDelete):
    sets = _sets(ctx)
    s = _find(sets, a.set)
    if a.name not in s["options"]:
        raise _unknown_option(a.set, a.name, s["options"], "/name")
    if a.name == s["main"]:
        raise DobimError("CONSTRAINT", f"주 옵션은 지울 수 없다: {a.name}", path="/name",
                         hint="dopt.main 으로 다른 옵션을 주 옵션으로 바꾼 뒤 지우거나, 세트 전체를 지우려면 dopt.set.delete 를 쓴다")
    use = _usage(ctx, a.set, a.name)
    if _in_use(use):
        raise _in_use_error(f"옵션 {a.set}/{a.name}", use, "/name", {"set": a.set, "option": a.name})
    s["options"] = [o for o in s["options"] if o != a.name]
    _put_sets(ctx, sets)
    return {"set": a.set, "deleted": a.name, "options": list(s["options"])}


# ================================================================ dopt.assign / dopt.unassign
def _hosted_of(ctx, eid) -> list:
    """벽이 호스트하는 문·창(관계 hosts)."""
    return sorted(ctx.rels_out("hosts", eid)) if ctx.st.el.get(eid, {}).get("kind") == "wall" else []


def _targets(ctx, ids, hosted: bool) -> tuple:
    """(직접 고른 요소들, 호스트를 따라 함께 가는 요소들) — 중복 없이 순서 유지."""
    direct = []
    for eid in dict.fromkeys(ids):
        _phaseable(ctx, eid)
        direct.append(eid)
    extra = []
    if hosted:
        seen = set(direct)
        for eid in direct:
            for h in _hosted_of(ctx, eid):
                if h not in seen and h in ctx.st.el:
                    seen.add(h)
                    extra.append(h)
    return direct, extra


def _own(ctx, eid):
    """요소의 지금 소속 (세트, 옵션) 또는 None."""
    props = ctx.psets(eid).get(DO.PSET, {})
    s, o = props.get(DO.P_SET), props.get(DO.P_OPTION)
    return (s, o) if s is not None or o is not None else None


class DoptAssign(A):
    forbid_null = True
    ids: list[Id] = Field(min_length=1, max_length=2000, description="옵션에 넣을 요소 id(도면이 그리는 모델 요소·외래 요소). 요소는 옵션 하나에만 속하므로 이미 다른 옵션에 있으면 옮긴다")
    set: Name = Field(description="옵션 세트 이름")
    option: Name = Field(description="세트의 옵션 이름")
    hosted: bool = Field(True, description="참이면 벽에 놓인 문·창도 같은 옵션에 넣는다(호스트가 숨으면 그 문·창만 떠 있지 않게). 기본 참")


@command("dopt.assign", kind="mutation", risk="write", group="project.doptions",
         summary="요소를 디자인 옵션에 넣는다(속성셋 DesignOption 으로 저장되고 IFC 에 실린다). 요소는 옵션 하나에만 속한다. 옵션에 넣은 요소는 뷰가 그 옵션을 골랐을 때만 보인다. 세트·옵션은 목록에 있어야 한다(DOPT_UNKNOWN)",
         args=DoptAssign, since="0.62", examples=[{"ids": [F.W1], "set": "로비 배치", "option": "A안"}])
def dopt_assign(ctx, a: DoptAssign):
    sets = _sets(ctx)
    s = _find(sets, a.set)
    if a.option not in s["options"]:
        raise _unknown_option(a.set, a.option, s["options"], "/option")
    direct, extra = _targets(ctx, a.ids, a.hosted)
    changed = []
    for eid in direct + extra:
        moved = ctx.set_prop(eid, DO.PSET, DO.P_SET, a.set)
        moved |= ctx.set_prop(eid, DO.PSET, DO.P_OPTION, a.option)
        if moved:
            changed.append(eid)
    return {"set": a.set, "option": a.option, "changed": changed, "unchanged": len(direct) + len(extra) - len(changed), "hosted": extra}


class DoptUnassign(A):
    forbid_null = True
    ids: list[Id] = Field(min_length=1, max_length=2000, description="옵션에서 뺄 요소 id. 빼면 주 모델로 돌아가 모든 뷰에 보인다. 단 호스트 벽이 옵션에 속하면 소속이 없는 문·창은 호스트 벽의 옵션을 따른다(응답의 follows)")
    hosted: bool = Field(True, description="참이면 벽에 놓인 문·창 중 벽과 같은 옵션에 속한 것도 함께 뺀다. 기본 참")


@command("dopt.unassign", kind="mutation", risk="write", group="project.doptions",
         summary="요소를 디자인 옵션에서 뺀다(주 모델로 돌아간다. 소속이 없는 문·창은 호스트 벽이 옵션에 속하면 호스트 벽의 옵션을 따른다: 자기 소속을 가진 문·창을 호스트 따르기로 되돌리는 길). 옵션에 속하지 않은 요소는 그대로 둔다",
         args=DoptUnassign, since="0.62", examples=[{"ids": [F.W1]}, {"ids": [F.D2]}])   # 마지막: 소속이 없는 문 D2 는 B안 호스트 W3 의 소속을 따른다(응답의 follows, W2 예순여덟 번째 PR)
def dopt_unassign(ctx, a: DoptUnassign):
    direct = []
    for eid in dict.fromkeys(a.ids):
        _phaseable(ctx, eid)
        direct.append(eid)
    extra = []
    if a.hosted:
        seen = set(direct)
        for eid in direct:
            mine = _own(ctx, eid)
            for h in _hosted_of(ctx, eid):
                if h not in seen and h in ctx.st.el and mine is not None and _own(ctx, h) == mine:   # 벽과 같은 옵션인 문·창만(따로 다른 옵션에 둔 것은 건드리지 않는다)
                    seen.add(h)
                    extra.append(h)
    changed = []
    for eid in direct + extra:
        moved = ctx.set_prop(eid, DO.PSET, DO.P_SET, None)
        moved |= ctx.set_prop(eid, DO.PSET, DO.P_OPTION, None)
        if moved:
            changed.append(eid)
    out = {"changed": changed, "unchanged": len(direct) + len(extra) - len(changed), "hosted": extra}
    fol = {}   # 소속을 뺀 요소 중 지금 호스트 벽의 옵션을 따르는 문·창(W2 예순여덟 번째 PR). 따르는 것이 없으면 키를 두지 않는다(이전 응답과 같다)
    for eid in direct + extra:
        h = PH.follows_host(ctx, eid, DO.PSET)
        if h is not None:
            fol[eid] = h
    if fol:
        out["follows"] = fol
    return out


# ================================================================ dopt.copy (W2 예순네 번째 PR)
SKIP_MAX = 20   # 응답에 싣는 건너뛴 요소 표본 수


class DoptCopy(A):
    forbid_null = True
    set: Name = Field(description="옵션 세트 이름(원본·대상 옵션이 모두 이 세트의 옵션이다. 다른 세트로는 복사하지 않는다)")
    from_option: Name = Field(description="복사해 올 옵션 이름(원본 요소가 속한 옵션)")
    to_option: Name = Field(description="복사본이 속할 같은 세트의 다른 옵션 이름")
    ids: list[Id] | None = Field(None, min_length=1, max_length=200, description="복사할 요소 id(모두 from_option 에 속해야 한다. 벽을 고르면 거기 놓인 문·창이 함께 간다). 생략하면 from_option 에 속한 복사할 수 있는 요소 전부")
    new_ids: list[Id] | None = Field(None, max_length=500, description="새 id(복사본 순서). 비우면 자동. 실행 뒤 기록에는 실제 새 id 가 남아 재생이 같은 id 를 만든다")


@command("dopt.copy", kind="mutation", risk="write", group="project.doptions",
         summary="한 옵션의 요소들을 같은 세트의 다른 옵션으로 복사한다: 새 id 로 같은 자리에 복사하고(벽에 놓인 문·창 포함) 복사본을 대상 옵션에 넣는다. 한 트랜잭션이라 실행 취소 한 번에 모두 돌아온다. 없는 세트·옵션은 DOPT_UNKNOWN, 원본·대상이 같거나 원본 옵션에 없는 요소를 고르면 CONSTRAINT",
         args=DoptCopy, since="0.64", examples=[{"set": "로비 배치", "from_option": "B안", "to_option": "A안"}])
def dopt_copy(ctx, a: DoptCopy):
    from dobim_core import commands_edit as CE
    from dobim_core import xform as X
    sets = _sets(ctx)
    s = _find(sets, a.set)
    for name, path in ((a.from_option, "/from_option"), (a.to_option, "/to_option")):
        if name not in s["options"]:
            raise _unknown_option(a.set, name, s["options"], path)   # 대상 옵션이 다른 세트의 것이어도 이 세트에 없으면 여기서 거절한다
    if a.from_option == a.to_option:
        raise DobimError("CONSTRAINT", f"원본과 대상 옵션이 같다: {a.from_option}", path="/to_option", hint="같은 세트의 다른 옵션을 주세요")
    marks = _marks(ctx)
    mine = {e for e, m in marks.items() if m == (a.set, a.from_option)}
    skipped = []
    if a.ids is not None:
        for i, eid in enumerate(a.ids):
            ctx.row(eid)
            if eid not in mine:
                m = marks.get(eid)
                raise DobimError("CONSTRAINT", f"옵션 {a.set}/{a.from_option} 에 속하지 않은 요소다: {eid}" + (f" (소속 {m[0]}/{m[1]})" if m else " (주 모델)"), path=f"/ids/{i}",
                                 hint="dopt.list·dopt.status 로 소속을 확인하세요. 다른 세트나 주 모델의 요소는 이 명령으로 복사하지 않는다(element.copy)",
                                 details={"element": eid, "set": m[0] if m else None, "option": m[1] if m else None})
        picks = list(dict.fromkeys(a.ids))
    else:   # 복사할 수 있는 요소 전부: 호스트 없이는 못 가는 문·창과 복사 대상이 아닌 종류는 건너뛰고 알린다
        picks = []
        for eid in sorted(mine):
            r = ctx.st.el[eid]
            host = ctx.rels_in("hosts", eid)
            why = None
            if host and host[0] in mine:
                continue   # 호스트(벽)와 함께 간다
            if host:
                why = "호스트 벽이 원본 옵션에 없다"
            elif r["kind"] not in CE.EDIT_KINDS or r["kind"] in CE.NO_COPY_KINDS:
                why = "복사할 수 없는 종류"
            elif r["kind"] == "slab" and r["params"].get("use") == "pad":
                why = "건물 패드는 겹쳐 복사할 수 없다"
            else:
                try:
                    CE._pick(ctx, [eid], "옵션 복사", copy=True)
                except DobimError as ex:
                    why = ex.message
            if why is not None:
                skipped.append({"id": eid, "kind": r["kind"], "reason": why})
            else:
                picks.append(eid)
    if not picks:
        return {"set": a.set, "from_option": a.from_option, "to_option": a.to_option, "count": 0, "ids": [], "sources": [], "skipped": skipped[:SKIP_MAX]}
    sel = CE._pick(ctx, picks, "옵션 복사", copy=True)
    if len(sel) > CE.COPY_MAX:
        raise DobimError("CONSTRAINT", f"한 번에 {CE.COPY_MAX}개까지 만든다(이번 {len(sel)}개)", path="/ids")
    new = CE._copy_set(ctx, sel, X.move(0.0, 0.0), None, CE._new_ids(ctx, a.new_ids, len(sel)), [])
    for nid in new:   # 복사본은 원본의 속성(위상 등)을 이어받고 소속만 대상 옵션으로 바꾼다
        ctx.set_prop(nid, DO.PSET, DO.P_SET, a.set)
        ctx.set_prop(nid, DO.PSET, DO.P_OPTION, a.to_option)
    a.new_ids = new   # 로그에 새 id 를 남겨 재생이 같은 id 를 만든다
    out = {"set": a.set, "from_option": a.from_option, "to_option": a.to_option, "count": len(new), "ids": new[:CE.ANS_IDS], "sources": sel[:CE.ANS_IDS],
           "skipped": skipped[:SKIP_MAX]}
    if len(new) > CE.ANS_IDS:
        out["truncated"] = True
    return out


# ================================================================ view.dopt.set
class ViewDoptSet(A):
    forbid_null = True
    id: Id = Field(description="평면·단면·입면·배치도 뷰 id(종속 뷰는 부모 뷰에서 정한다) 또는 뷰 템플릿 id(템플릿이 선택을 가지면 따르는 뷰는 그 값을 쓴다. 템플릿이 정한 선택을 따르는 뷰에서는 못 고친다)")
    set: Name | None = Field(None, description="옵션 세트 이름")
    option: Name | None = Field(None, description="이 뷰가 그 세트에서 보일 옵션 이름. 정하지 않은 세트는 주 옵션이 보인다")
    clear: bool = Field(False, description="참이면 선택을 푼다: set 을 주면 그 세트만 주 옵션으로 돌리고, set 없이 주면 모든 세트의 선택을 푼다. option 과 함께 줄 수 없다")

    @model_validator(mode="after")
    def _ok(self):
        if self.clear:
            if self.option is not None:
                raise ValueError("clear 는 option 과 함께 줄 수 없다")
        elif self.set is None or self.option is None:
            raise ValueError("set 과 option 을 함께 주거나 clear 를 준다")
        return self


def _dopt_view(ctx, vid):
    r = ctx.st.el.get(vid)
    if r is not None and r["kind"] == "vtemplate":   # 뷰 템플릿: 템플릿이 선택을 가지면 따르는 뷰가 그 값을 쓴다
        return r
    r = ctx.row(vid, "view")
    if r["params"]["type"] in ("legend", "drafting"):
        raise DobimError("CONSTRAINT", "범례 뷰·제도 뷰는 모델을 그리지 않아 디자인 옵션을 쓰지 않는다", path="/id")
    if r["params"].get("dependent_of") is not None:
        raise DobimError("CONSTRAINT", "이 뷰는 부모 뷰를 따른다: 디자인 옵션 선택은 부모 뷰에서 고친다", path="/id",
                         hint=f"부모 뷰 {r['params']['dependent_of']} 에 같은 커맨드를 쓰거나 view.dependent.detach 로 독립 뷰로 굳힌다")
    return r


@command("view.dopt.set", kind="mutation", risk="write", group="view.dopt",
         summary="뷰(또는 뷰 템플릿)가 세트마다 보일 디자인 옵션을 정한다(clear 면 푼다). 정하지 않은 세트는 주 옵션이 보인다. 뷰는 주 모델과 자기가 고른 옵션의 요소만 그리고 그 요소에 붙은 태그·치수도 같다. 템플릿이 정한 선택은 따르는 뷰가 쓴다",
         args=ViewDoptSet, since="0.62", examples=[{"id": F.V1, "set": "로비 배치", "option": "B안"}, {"id": F.V1, "clear": True}])
def view_dopt_set(ctx, a: ViewDoptSet):
    r = _dopt_view(ctx, a.id)
    sets = _sets(ctx)
    if a.set is not None:
        s = _find(sets, a.set)
        if a.option is not None and a.option not in s["options"]:
            raise _unknown_option(a.set, a.option, s["options"], "/option")
    if r["kind"] == "view":
        tr = ctx.st.el.get(r["params"].get("template"))
        if tr is not None and tr["kind"] == "vtemplate" and DO.VIEW_KEY in tr["params"]:
            raise DobimError("CONSTRAINT", "이 뷰는 뷰 템플릿을 따르고 템플릿이 디자인 옵션 선택을 정한다: 템플릿에서 고친다", path="/id",
                             hint=f"템플릿 {r['params']['template']} 에 같은 커맨드를 쓰거나 view.template.apply 에 template=null 을 주어 템플릿을 뗀다")
    p = dict(r["params"])
    sel = dict(p.get(DO.VIEW_KEY) or {})
    if a.clear:
        if a.set is None:
            sel = {}
        else:
            sel.pop(a.set, None)
    else:
        sel[a.set] = a.option
    if sel:
        p[DO.VIEW_KEY] = sel
    else:
        p.pop(DO.VIEW_KEY, None)
    ctx.put_el(a.id, dict(r, params=p))
    out = {"id": a.id, "design_options": p.get(DO.VIEW_KEY), "active": DO.VIEW_KEY in p}
    if r["kind"] == "vtemplate":   # 따르는 뷰(종속 뷰 포함)는 템플릿을 직접 읽어 따라온다: 뷰 행은 바뀌지 않는다
        out["views"] = sorted(v for v in ctx.st.by_kind.get("view", ()) if ctx.st.el[v]["params"].get("template") == a.id)
        return out
    from dobim_core import viewdep as VDP   # 종속 뷰는 부모의 설정을 복사본으로 따른다: 있으면 같은 트랜잭션에서 맞춘다(없으면 아무 효과도 없다)
    VDP.sync(ctx, a.id)
    return out


# ================================================================ dopt.status
class DoptStatus(A):
    view: Id = Field(description="판정 기준 뷰(뷰의 선택. 선택이 없으면 모든 세트의 주 옵션이 보인다)")
    ids: list[Id] | None = Field(None, max_length=STATUS_ITEMS_MAX, description=f"요소별 판정을 볼 요소 id(최대 {STATUS_ITEMS_MAX}개). 생략하면 개수만")


@command("dopt.status", kind="query", risk="read", group="project.doptions",
         summary="뷰 기준 디자인 옵션 판정: 세트마다 이 뷰가 보이는 옵션(출처: 뷰·템플릿·주 옵션)과 뷰가 그리는 모델 요소 중 옵션이 숨기는 수, ids 를 주면 요소별 소속과 보임 여부",
         args=DoptStatus, idempotent=True, since="0.62", examples=[{"view": F.V1}, {"view": F.V1, "ids": [F.W1]}, {"view": F.V1, "ids": [F.W3, F.D2]}])   # 마지막: 옵션 소속이 없는 문 D2 는 호스트 벽 W3 의 소속을 따른다(W2 예순일곱 번째 PR)
def dopt_status(ctx, a: DoptStatus):
    from dobim_core import kinds as K
    from dobim_core import scene as SC
    r = ctx.row(a.view, "view")
    sets = _sets(ctx)
    g = ctx.g
    choice = g.q(OPV.view_choice, a.view)
    vp = r["params"]
    tr = ctx.st.el.get(vp.get("template"))
    tp = tr["params"] if tr is not None and tr["kind"] == "vtemplate" else None
    sel = DO.view_key(vp, tp) or {}
    src = "template" if tp is not None and DO.VIEW_KEY in tp else "view"
    per = [{"set": s["name"], "option": choice.get(s["name"]), "main": s["main"], "source": src if sel.get(s["name"]) in s["options"] else "main"} for s in sets]
    hid = g.q(OPV.hidden_set, a.view) or frozenset()
    omap = g.q(OPV.option_eff)   # 옵션 소속이 없는 문·창은 호스트 벽의 소속(W2 예순일곱 번째 PR)
    fol = g.q(OPV.option_followers)
    shown = hidden = 0
    if sets:
        for kind, e, _ml, _fl, _tx, _its, _bb in g.q(SC.view_scene, a.view):
            if kind in K.VG_ANNO_CATS or kind == "view":
                continue
            if (PHV.follow(g, e) if kind in PH.HOST_FOLLOW_KINDS else e) in hid:   # 벽 스윕·리빌은 호스트 벽의 옵션으로 센다(W2 예순다섯 번째 PR)
                hidden += 1
            else:
                shown += 1
    out = {"view": a.view, "active": bool(sets), "sets": per, "shown": shown, "hidden": hidden}
    if a.ids is not None:
        items = []
        for eid in a.ids:
            rr = ctx.row(eid)
            he = PHV.follow(g, eid) if rr["kind"] in PH.HOST_FOLLOW_KINDS else eid   # 스윕·리빌은 호스트 벽의 소속(W2 예순다섯 번째 PR)
            m = DO.membership(DO.sets_of(DO.row_params(ctx.st)), omap.get(he))
            it = {"id": eid, "kind": rr["kind"], "set": m[0] if m else None, "option": m[1] if m else None, "shown": he not in hid}
            if eid in fol:   # 옵션 소속이 없는 문·창은 호스트 벽의 소속을 따른다(W2 예순일곱 번째 PR): 따르는 호스트를 알린다(따르지 않는 요소의 응답은 이전과 같다)
                it["follows"] = fol[eid]
            items.append(it)
        out["items"] = items
    return out
