# SPDX-License-Identifier: MPL-2.0
"""글로벌 매개변수·요소 연결 커맨드 (W2 서른여덟 번째 PR, DATA-04).

- gparam.create / set / delete / list  요소와 무관한 프로젝트 전역 값·식(길이 mm·각도 도·수·정수·문자·참거짓). 식은 다른 글로벌 이름을 부른다.
- gparam.bind / unbind                 글로벌을 요소 매개변수(벽 height·base_offset, 문 sill·height, 레벨 elevation)에 연결·해제. 연결된 매개변수는 글로벌 값이다.
- gparam.sync                          병합·가져오기 뒤 어긋난 연결을 글로벌 값으로 다시 맞춘다.
저장 규약·평가·검사 규칙·엔진 훅은 gparams.py. 연결 값 갱신은 기존 set 경로(wall.set·door.set·level.set)를 그대로 부르므로 그 명령의 검사(호스트 문 맞춤·상단 구속·
가드)가 모두 적용되고, 하나라도 실패하면 명령 전체가 되돌아간다(원자적). 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidationError, model_validator

from dobim_core import commands as C
from dobim_core import commands_edit as CE
from dobim_core import fixture as F
from dobim_core import gparams as GP
from dobim_core import kinds as K
from dobim_core.commands import A, Id, PropValue, command, row
from dobim_core.errors import DobimError
from dobim_core.family import expr as EX

APPLIED_SHOWN = 50   # 응답에 싣는 갱신 요소 수(전체 개수는 따로)
GTYPES = Literal["length", "angle", "number", "integer", "text", "bool"]
GText = Annotated[str, Field(max_length=GP.TEXT_MAX), AfterValidator(C._text_ok)]
GGroup = Annotated[str, Field(min_length=1, max_length=GP.GROUP_MAX), AfterValidator(C._text_ok)]
GGroupSet = Annotated[str, Field(max_length=GP.GROUP_MAX), AfterValidator(C._text_ok)]   # gparam.set: 빈 문자열이면 묶음을 뗀다
GExpr = Annotated[str, Field(min_length=1, max_length=EX.MAX_LEN), AfterValidator(C._text_ok)]
GName = Annotated[str, Field(min_length=1, max_length=64, description="글로벌 매개변수 이름. 한글·영문으로 시작하고 한글·영문·숫자·밑줄만 쓴 40자 이하(식에서 그대로 쓰인다). 예약어·식 함수 이름 불가")]


# ================================================================ 도움
def _rows(st) -> dict:
    return {n: p for n, (_, p) in GP.index_of(st).items()}


def _entry(ctx, name: str):
    idx = GP.index_of(ctx.st)
    if name not in idx:
        raise DobimError("NOT_FOUND", f"글로벌 매개변수가 없다: {name}", path="/name", hint="gparam.list 로 확인하세요")
    return idx[name]


def _checked(p: dict) -> dict:
    why = K.row_params_error("gparam", p)
    if why:
        raise DobimError("CONSTRAINT", f"글로벌 매개변수가 올바르지 않다: {why}", path="/name")
    return p


def _put(ctx, gid: str, p: dict) -> None:
    ctx.put_el(gid, dict(ctx.st.el[gid], params=_checked(p)))


def _strip(p: dict, *keys) -> dict:
    return {k: v for k, v in p.items() if k not in keys}


def _fmt(v) -> str:
    return f"{v:g}" if isinstance(v, float) else str(v)


def _set_prop(ctx, g: str, kind: str, eid: str, prop: str, v: float) -> None:
    """연결된 요소 매개변수를 기존 set 경로로 쓴다. 실패는 연결 문맥을 붙여 그대로 올린다(트랜잭션 전체가 되돌아간다)."""
    where = {"global": g, "element": eid, "property": f"{kind}.{prop}", "value": v}
    try:
        if kind == "wall":
            C.wall_set(ctx, C.WallSet(id=eid, **{prop: v}))
        elif kind == "door":
            C.door_set(ctx, C.DoorSet(id=eid, **{prop: v}))
        else:
            CE.level_set(ctx, CE.LevelSet(id=eid, elevation=v))
    except ValidationError as ex:
        raise DobimError("CONSTRAINT", f"글로벌 {g} 의 값 {_fmt(v)} 을 {kind}.{prop} 에 쓸 수 없다({eid}): {ex.errors()[0]['msg']}", path="/value", details=where) from None
    except DobimError as ex:
        raise DobimError(ex.code, f"글로벌 {g} 의 값 {_fmt(v)} 을 연결된 {kind}.{prop} 에 쓸 수 없다({eid}): {ex.message}", path=ex.path or "/value",
                         hint=ex.hint, details={**ex.details, **where}) from None


def _prune(ctx) -> list:
    """없어진 요소·바뀐 종류를 가리키는 연결을 뺀다(병합·가져오기 뒤에만 생긴다: 요소를 지우는 명령은 연결도 뺀다). 뺀 참조 목록."""
    st = ctx.st
    gone = []
    for n, (gid, p) in sorted(GP.index_of(st).items()):
        binds = p.get("binds")
        if not binds:
            continue
        keep = []
        for r in binds:
            kind, eid, _ = GP.parse_ref(r)
            (keep if eid in st.el and st.el[eid]["kind"] == kind else gone).append(r)
        if len(keep) != len(binds):
            q = _strip(p, "binds")
            if keep:
                q["binds"] = keep
            _put(ctx, gid, q)
    return gone


def _apply(ctx, vals: dict, only=None) -> list:
    """연결된 요소 매개변수를 글로벌 값으로 맞춘다(다르면 기존 set 경로로 쓴다). only 가 있으면 그 연결 참조만. 바꾼 항목 목록(결정적 순서: 글로벌 이름 -> 연결 참조 순)."""
    st = ctx.st
    out = []
    for n, (gid, p) in sorted(GP.index_of(st).items()):
        for ref in p.get("binds", ()):
            if only is not None and ref not in only:
                continue
            kind, eid, prop = GP.parse_ref(ref)
            cur = GP.read_prop(st.el[eid], prop)
            if abs(cur - vals[n]) <= GP.TOL:
                continue
            _set_prop(ctx, n, kind, eid, prop, vals[n])
            out.append({"id": eid, "property": f"{kind}.{prop}", "global": n, "from": cur, "to": vals[n]})
    for n, (gid, p) in sorted(GP.index_of(st).items()):   # 마무리 점검: 갱신이 서로 영향을 줘 다시 어긋난 연결이 없어야 한다
        for ref in p.get("binds", ()):
            if only is not None and ref not in only:
                continue
            kind, eid, prop = GP.parse_ref(ref)
            cur = GP.read_prop(st.el[eid], prop)
            if abs(cur - vals[n]) > GP.TOL:
                raise DobimError("GPARAM_BOUND", f"글로벌 {n} 의 값 {_fmt(vals[n])} 을 {kind}.{prop} 에 맞출 수 없다({eid}: 지금 {_fmt(cur)})", path="/name",
                                 hint="다른 연결·구속이 같은 요소를 움직였다. 연결을 풀고 다시 시도하세요",
                                 details={"global": n, "element": eid, "property": f"{kind}.{prop}", "value": vals[n], "actual": cur})
    return out


def _shown(updated: list) -> dict:
    return {"updated": updated[:APPLIED_SHOWN], "updated_count": len(updated)}


# ================================================================ 만들기·고치기
class GpCreate(A):
    name: GName
    type: GTYPES = Field(description="값 형식: length = 길이(mm), angle = 각도(도), number = 수, integer = 정수, text = 문자열, bool = 참·거짓. 요소에 연결하려면 length")
    value: PropValue | None = Field(None, description="값(수는 소수 여섯째 자리로 반올림해 저장). value 와 expr 중 하나만")
    expr: GExpr | None = Field(None, description="식(다른 글로벌 이름·산술·비교·and/or/not·조건식 `a if 조건 else b`·min max abs round floor ceil sqrt clamp). 단위는 length mm·angle 도 수치 그대로다(차원 검사 없음)")
    group: GGroup | None = Field(None, description="묶음 이름(목록 거르기용)")
    desc: GText = Field("", description="설명")

    @model_validator(mode="after")
    def _one(self):
        if (self.value is None) == (self.expr is None):
            raise ValueError("value 와 expr 중 하나만 준다")
        return self


@command("gparam.create", kind="mutation", risk="write", group="model.gparam",
         summary="글로벌 매개변수를 만든다(요소와 무관한 프로젝트 전역 이름 있는 값 또는 식). 식은 다른 글로벌을 부를 수 있고 순환·형식 불일치는 거절한다",
         args=GpCreate, since="0.38",
         examples=[{"name": "FloorH", "type": "length", "value": 3000, "group": "층고", "desc": "표준 층고(mm)"}, {"name": "Gap", "type": "length", "expr": "min(3000, 2400) + 600"}])
def gparam_create(ctx, a: GpCreate):
    why = GP.name_error(a.name)
    if why:
        raise DobimError("CONSTRAINT", f"글로벌 매개변수 이름이 올바르지 않다: {why}", path="/name")
    idx = GP.index_of(ctx.st)
    if a.name in idx:
        raise DobimError("CONSTRAINT", f"같은 이름의 글로벌 매개변수가 있다: {a.name}", path="/name", hint="gparam.set 으로 값·식을 바꾸세요")
    if len(idx) >= GP.GPARAMS_MAX:
        raise DobimError("CONSTRAINT", f"글로벌 매개변수는 {GP.GPARAMS_MAX}개까지다", path="/name")
    p = {"name": a.name, "type": a.type}
    if a.expr is not None:
        p["expr"] = a.expr.strip()
    else:
        p["value"] = GP.coerce(a.type, a.value)
    if a.group:
        p["group"] = a.group
    if a.desc:
        p["desc"] = a.desc
    vals = GP.evaluate_all({**_rows(ctx.st), a.name: p})   # 순환(자기 참조 포함)·없는 이름·식 오류·형식 불일치는 여기서 거절한다(행 검사보다 먼저: 이유를 오류 코드로 알린다)
    _checked(p)
    gid = C._det_id("gparam", a.name)
    if gid in ctx.st.el:
        raise DobimError("CONSTRAINT", f"이미 있는 id 다: {gid}", path="/name")
    if ctx.external_def(gid):
        ctx.warn("가져온 파일에 이 이름의 글로벌 매개변수 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
    ctx.put_el(gid, row("gparam", "", "global.param", p))
    return {"id": gid, "name": a.name, "type": a.type, "value": vals[a.name], **({"expr": p["expr"]} if "expr" in p else {})}


class GpSet(A):
    forbid_null = True
    name: GName
    value: PropValue | None = Field(None, description="새 값(식이 있었으면 식을 떼고 값으로 바꾼다)")
    expr: GExpr | None = Field(None, description="새 식(값이 있었으면 값을 떼고 식으로 바꾼다)")
    group: GGroupSet | None = Field(None, description="묶음 이름. 빈 문자열이면 뗀다")
    desc: GText | None = Field(None, description="설명. 빈 문자열이면 뗀다")

    @model_validator(mode="after")
    def _any(self):
        if self.value is not None and self.expr is not None:
            raise ValueError("value 와 expr 을 함께 줄 수 없다")
        if all(v is None for v in (self.value, self.expr, self.group, self.desc)):
            raise ValueError("바꿀 필드가 하나도 없다")
        return self


@command("gparam.set", kind="mutation", risk="write", group="model.gparam",
         summary="글로벌 매개변수의 값·식·묶음·설명을 바꾼다. 값·식이 바뀌면 이를 부르는 다른 글로벌과 연결된 요소 매개변수를 같은 트랜잭션에서 모두 갱신한다(하나라도 실패하면 아무것도 바꾸지 않는다)",
         args=GpSet, since="0.38", examples=[{"name": "FloorH", "value": 3300}])
def gparam_set(ctx, a: GpSet):
    st = ctx.st
    pruned = _prune(ctx)   # 없어진 요소의 연결을 먼저 뺀다(병합·가져오기 뒤에만 있다)
    gid, p0 = _entry(ctx, a.name)
    try:
        old_vals = GP.evaluate_all(_rows(st))
    except DobimError:
        old_vals = {}   # 병합·가져오기로 깨진 프로젝트: 이번 편집이 고치는 중일 수 있다
    p = dict(p0)
    if a.value is not None:
        p["value"] = GP.coerce(p["type"], a.value)
        p.pop("expr", None)
    if a.expr is not None:
        p["expr"] = a.expr.strip()
        p.pop("value", None)
    for k, v in (("group", a.group), ("desc", a.desc)):
        if v is not None:
            if v:
                p[k] = v
            else:
                p.pop(k, None)
    rows = _rows(st)
    rows[a.name] = p
    vals = GP.evaluate_all(rows)   # 순환·없는 이름·식 오류·형식 불일치(이를 부르는 다른 글로벌의 식 포함)는 여기서 거절한다(행 검사는 _put 이 한다)
    _put(ctx, gid, p)
    updated = _apply(ctx, vals)
    changed = sorted(n for n in vals if old_vals.get(n) != vals[n])
    return {"id": gid, "name": a.name, "value": vals[a.name], "changed": changed, **_shown(updated), **({"pruned": pruned} if pruned else {})}


# ================================================================ 지우기
class GpDelete(A):
    name: GName
    unbind: bool = Field(False, description="참이면 연결된 요소 매개변수의 연결을 풀고(요소는 지금 값을 그대로 유지한다) 지운다. 거짓이면 연결이 남은 글로벌은 지우지 않는다")


@command("gparam.delete", kind="mutation", risk="write", group="model.gparam",
         summary="글로벌 매개변수를 지운다. 다른 글로벌의 식이 부르면 거절하고, 요소가 연결돼 있으면 unbind 로 연결을 값으로 풀 때만 지운다(요소는 지금 값을 유지)",
         args=GpDelete, since="0.38", examples=[{"name": "FloorH"}])
def gparam_delete(ctx, a: GpDelete):
    gid, p = _entry(ctx, a.name)
    users = GP.used_by(_rows(ctx.st))[a.name]
    if users:
        raise DobimError("GPARAM_IN_USE", f"다른 글로벌 매개변수의 식이 부르는 글로벌은 지울 수 없다: {a.name} <- {', '.join(users[:6])}", path="/name",
                         hint="그 글로벌의 식을 먼저 고치거나 지우세요", details={"used_by": users[:20]})
    binds = list(p.get("binds", ()))
    if binds and not a.unbind:
        raise DobimError("GPARAM_IN_USE", f"요소 매개변수 {len(binds)}개가 연결된 글로벌은 지울 수 없다: {a.name}", path="/name",
                         hint="unbind: true 로 연결을 풀고(요소는 지금 값을 유지) 지우거나, gparam.unbind 로 하나씩 푸세요", details={"bound": len(binds), "binds": binds[:20]})
    ctx.put_el(gid, None)
    return {"deleted": [gid], "name": a.name, "unbound": len(binds)}


# ================================================================ 연결
Prop = Literal["height", "base_offset", "sill", "elevation"]


class GpBind(A):
    name: GName
    id: Id = Field(description="연결할 요소(벽·문·레벨)")
    property: Prop = Field(description="요소 매개변수: 벽 height·base_offset(바닥 오프셋), 문 sill(문턱 높이)·height, 레벨 elevation(고도). 모두 길이(mm)")


@command("gparam.bind", kind="mutation", risk="write", group="model.gparam",
         summary="글로벌 매개변수(길이)를 요소 매개변수에 연결한다(벽 height·base_offset, 문 sill·height, 레벨 elevation). 연결하면 요소 값이 글로벌 값이 되고 직접 바꾸는 편집은 GPARAM_BOUND 로 거절한다",
         args=GpBind, since="0.38", examples=[{"name": "FloorH", "id": F.W1, "property": "height"}])
def gparam_bind(ctx, a: GpBind):
    gid, p = _entry(ctx, a.name)
    r = ctx.authored(a.id, what="글로벌 매개변수 연결")
    kind = r["kind"]
    if kind not in GP.BINDABLE or a.property not in GP.BINDABLE[kind]:
        sup = ", ".join(f"{k}: {'·'.join(v)}" for k, v in GP.BINDABLE.items())
        raise DobimError("CONSTRAINT", f"연결할 수 없는 요소 매개변수다: {kind}.{a.property}", path="/property", hint=f"연결할 수 있는 매개변수 — {sup}")
    if p["type"] != "length":
        raise DobimError("GPARAM_TYPE", f"길이 형식 글로벌만 요소의 길이 매개변수에 연결한다(이 글로벌은 {p['type']})", path="/name", details={"type": p["type"]})
    if kind == "wall" and a.property == "height" and "top_level" in r["params"]:
        raise DobimError("CONSTRAINT", "상단 레벨로 구속된 벽의 높이는 상단 레벨이 정한다", path="/id", hint="wall.set 으로 height 를 주어 구속을 떼거나 상단 레벨·오프셋을 바꾸세요")
    ref = GP.ref_of(kind, a.id, a.property)
    for n, (_, q) in sorted(GP.index_of(ctx.st).items()):
        if ref in q.get("binds", ()):
            if n == a.name:
                return {"id": a.id, "property": f"{kind}.{a.property}", "name": a.name, "changed": False, "value": GP.read_prop(r, a.property)}
            raise DobimError("GPARAM_BOUND", f"{kind}.{a.property} 는 이미 글로벌 {n} 에 연결돼 있다: {a.id}", path="/id", hint="gparam.unbind 로 풀고 다시 연결하세요",
                             details={"global": n, "element": a.id, "property": f"{kind}.{a.property}"})
    binds = sorted([*p.get("binds", ()), ref])
    if len(binds) > GP.BINDS_MAX:
        raise DobimError("CONSTRAINT", f"글로벌 하나에 연결할 수 있는 요소 매개변수는 {GP.BINDS_MAX}개까지다", path="/name")
    vals = GP.evaluate_all(_rows(ctx.st))
    cur = GP.read_prop(r, a.property)
    _put(ctx, gid, {**p, "binds": binds})
    updated = _apply(ctx, vals, only={ref})
    return {"id": a.id, "property": f"{kind}.{a.property}", "name": a.name, "changed": True, "from": cur, "value": vals[a.name], "applied": bool(updated), **_shown(updated)}


class GpUnbind(A):
    id: Id = Field(description="연결을 풀 요소")
    property: Prop


@command("gparam.unbind", kind="mutation", risk="write", group="model.gparam",
         summary="요소 매개변수의 글로벌 연결을 푼다(요소는 지금 값을 그대로 유지하고 다시 직접 바꿀 수 있다)",
         args=GpUnbind, since="0.38", examples=[{"id": F.W1, "property": "height"}])
def gparam_unbind(ctx, a: GpUnbind):
    r = ctx.row(a.id)
    ref = GP.ref_of(r["kind"], a.id, a.property)
    for n, (gid, p) in sorted(GP.index_of(ctx.st).items()):
        if ref in p.get("binds", ()):
            keep = [x for x in p["binds"] if x != ref]
            q = _strip(p, "binds")
            if keep:
                q["binds"] = keep
            _put(ctx, gid, q)
            return {"id": a.id, "property": f"{r['kind']}.{a.property}", "name": n, "changed": True}
    return {"id": a.id, "property": f"{r['kind']}.{a.property}", "name": None, "changed": False}


class GpSync(A):
    name: GName | None = Field(None, description="이 글로벌에 연결된 요소만. 생략하면 전부")


@command("gparam.sync", kind="mutation", risk="write", group="model.gparam",
         summary="연결된 요소 매개변수를 글로벌 값으로 다시 맞춘다. 병합·가져오기·되돌리기 뒤 어긋난 연결(gparam.list 의 differs)을 고치고, 없어진 요소의 연결을 뺀다",
         args=GpSync, since="0.38", examples=[{}])
def gparam_sync(ctx, a: GpSync):
    if a.name is not None:
        _entry(ctx, a.name)
    pruned = _prune(ctx)
    vals = GP.evaluate_all(_rows(ctx.st))
    only = None
    if a.name is not None:
        only = set(_entry(ctx, a.name)[1].get("binds", ()))
    updated = _apply(ctx, vals, only=only)
    return {**_shown(updated), "pruned": pruned}


# ================================================================ 목록
class GpList(A):
    name: GName | None = Field(None, description="이 이름의 글로벌만")
    group: GGroup | None = Field(None, description="이 묶음의 글로벌만")
    binds_limit: int = Field(10, ge=0, le=GP.BINDS_MAX, description="글로벌마다 보여 줄 연결 수(전체 수는 bound). 모두 보려면 name 과 함께 크게 준다")
    limit: int = Field(100, ge=1, le=GP.GPARAMS_MAX, description="최대 개수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


def _bind_item(st, vals, n, ref) -> dict:
    kind, eid, prop = GP.parse_ref(ref)
    r = st.el.get(eid)
    it = {"id": eid, "property": f"{kind}.{prop}"}
    if r is None or r["kind"] != kind:
        it["status"] = "orphan"   # 요소가 없다(병합·가져오기 뒤): gparam.sync 가 뺀다
    else:
        cur = GP.read_prop(r, prop)
        it["value"] = cur
        it["status"] = "ok" if n in vals and abs(cur - vals[n]) <= GP.TOL else "differs"   # differs = 글로벌 값과 다르다: gparam.sync 가 다시 맞춘다
    return it


@command("gparam.list", kind="query", risk="read", group="model.gparam",
         summary="글로벌 매개변수 목록(이름 순): 형식·값(식이면 계산한 값)·식·묶음·이 이름을 부르는 글로벌·연결된 요소 매개변수와 상태(ok·differs·orphan)",
         args=GpList, idempotent=True, since="0.38", examples=[{}, {"limit": 5}])
def gparam_list(ctx, a: GpList):
    st = ctx.st
    idx = GP.index_of(st)
    rows = {n: p for n, (_, p) in idx.items()}
    err = None
    try:
        vals = GP.evaluate_all(rows)
    except DobimError as ex:   # 병합·가져오기로 식이 깨진 프로젝트: 값 없이 목록은 보인다
        vals, err = {}, {"code": ex.code, "message": ex.message}
    users = GP.used_by(rows)
    names = [n for n in sorted(rows) if (a.name is None or n == a.name) and (a.group is None or rows[n].get("group") == a.group)]
    after = C._dec_cursor(a.cursor, "name")
    start = 0 if after is None else next((k for k, n in enumerate(names) if n > after), len(names))
    window = names[start:start + a.limit]
    items = []
    for n in window:
        p = rows[n]
        it = {"id": idx[n][0], "name": n, "type": p["type"]}
        it["value"] = vals.get(n)
        if "expr" in p:
            it["expr"] = p["expr"]
        for k in ("group", "desc"):
            if k in p:
                it[k] = p[k]
        it["used_by"] = users[n]
        binds = p.get("binds", ())
        it["bound"] = len(binds)
        if binds:
            it["binds"] = [_bind_item(st, vals, n, r) for r in binds[:a.binds_limit]]
        if err is not None:
            it["error"] = err
        items.append(it)
    out, cut = C._fit(items, cursor_of=lambda k: C._enc_cursor(window[k]))
    more = start + len(out) < len(names)
    return {"items": out, "page": C._page(C._enc_cursor(window[len(out) - 1]) if more and out else None, len(names), cut)}
