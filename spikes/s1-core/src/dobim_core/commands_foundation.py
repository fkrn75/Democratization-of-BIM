# SPDX-License-Identifier: MPL-2.0
"""구조 기초 커맨드(W2 스물아홉 번째 PR, STR-05): 독립 기초(Isolated)·줄 기초(Strip, Revit 의 Wall Foundation)·기초 유형.

fndtype.create / set / delete / list : 이름 붙은 기초 유형 = 형식(isolated·strip)·폭·길이(독립만)·두께·재료. 보 유형과 같은 설계다: 기초 행이 치수 사본을 갖고(params.ftype·
                                       width·length·thickness + 관계 of_type), 유형을 고치면 그 유형의 기초 행만 다시 쓴다(재료는 기초 재료가 된다)
foundation.isolated.create : 기둥(host: 패밀리 인스턴스 IfcColumn) 밑에 독립 기초를 놓는다. 기둥을 옮기거나 돌리면 따라가고(평면 자리는 기둥에서 매번 읽는다),
                             기둥 밑면이 기초 윗면에 닿는다. host 없이 점(center)·레벨로도 놓는다(자유 독립 기초).
foundation.strip.create     : 벽(host) 밑에 줄 기초를 놓는다. 벽의 길이·위치·곡선·조인 모서리를 따라간다(끝 연장 ext·벽 중심 기준 편심 ecc).
foundation.set / move / list : 치수·편심·연장·윗면 높이·유형·이름을 고친다 / 자유 독립 기초를 옮긴다 / 목록.
삭제는 element.delete(벽을 지우면 줄 기초도 함께, 기둥을 지우면 독립 기초는 그 자리에 호스트 없이 남는다), 복사·회전·대칭은 element.copy·rotate·mirror(호스트와 함께 고르면 기초도 함께 간다).
기초 슬래브(매트 기초)는 새 요소가 아니라 slab.create·set 의 use = foundation 이다(commands.py).
형상은 foundations.py(순수)·queries.foundation_geom(호스트 읽기)이 정하고, 도면·간섭·IFC(IfcFooting PAD_FOOTING·STRIP_FOOTING + IfcFootingType)·일람표가 같은 값을 쓴다.
기초를 쓰지 않은 프로젝트는 바이트까지 그대로다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import foundations as FD
from dobim_core import kinds as K
from dobim_core import queries as Q
from dobim_core.commands import A, Id, Name, Num, command, row
from dobim_core.errors import DobimError
from dobim_core.names import by_name, name_key

ANS_IDS = 100
Form = Literal["isolated", "strip"]
Dim = Annotated[float, Field(ge=FD.DIM_MIN, le=FD.DIM_MAX, allow_inf_nan=False, description="mm")]
Thick = Annotated[float, Field(ge=FD.THICK_MIN, le=FD.THICK_MAX, allow_inf_nan=False, description="mm")]
Ecc = Annotated[float, Field(ge=-FD.ECC_MAX, le=FD.ECC_MAX, allow_inf_nan=False)]
Coord = Annotated[float, Field(ge=-FD.COORD_MAX, le=FD.COORD_MAX, allow_inf_nan=False)]
TopOff = Annotated[float, Field(ge=-FD.TOP_MAX, le=FD.TOP_MAX, allow_inf_nan=False)]
Ext = Annotated[float, Field(ge=-FD.EXT_MAX, le=FD.EXT_MAX, allow_inf_nan=False)]
MatName = Annotated[str, Field(max_length=64)]


# ---------------------------------------------------------------- 공통 도우미
def _types(ctx) -> list:
    return sorted(ctx.st.by_kind.get("fndtype", ()))


def type_row(ctx, tid: str, path: str = "/id") -> dict:
    r = ctx.st.el.get(tid)
    if r is None or r["kind"] != "fndtype":
        raise DobimError("NOT_FOUND", f"기초 유형을 찾을 수 없다: {tid}", path=path, hint="fndtype.list 로 유형을 보세요")
    return r


def foundations_of(ctx, tid: str) -> list:
    """기초 유형 tid 를 쓰는 기초."""
    return sorted(f for f in ctx.rels_in("of_type", tid) if ctx.st.el[f]["kind"] == "foundation")


def hosted(ctx, host: str) -> list:
    """host(기둥·벽)에 놓인 기초 id(없으면 빈 목록: 기초가 없는 프로젝트는 아무것도 훑지 않는다)."""
    fs = ctx.st.by_kind.get("foundation")
    if not fs:
        return []
    return sorted(f for f in fs if ctx.st.el[f]["params"].get("host") == host)


def _name_taken(ctx, name: str, skip: str | None = None) -> None:
    for t in _types(ctx):
        if t != skip and ctx.st.el[t]["params"]["name"] == name:
            raise DobimError("CONSTRAINT", f"같은 이름의 기초 유형이 있다: {name}", path="/name")


def _check(kind: str, eid: str, q: dict, path: str) -> dict:
    why = K.row_params_error(kind, q)
    if why:
        raise DobimError("CONSTRAINT", f"{'기초' if kind == 'foundation' else '기초 유형'} {eid} 가 올바르지 않게 된다: {why}", path=path)
    return q


def _write(ctx, fid: str, q: dict, path: str) -> None:
    r = ctx.st.el[fid]
    if q != r["params"]:
        ctx.put_el(fid, dict(r, params=_check("foundation", fid, q, path)))


def _usable(ctx, fid: str, path: str) -> None:
    """고친 기초가 호스트에서 읽어 만든 형상이 단순 다각형인지(곡선 벽 안쪽 반지름·벽 길이·편심 때문에 깨지지 않는지) 확인한다."""
    if ctx.fresh().q(Q.foundation_geom, fid) is None:
        raise DobimError("CONSTRAINT", "기초 형상을 만들 수 없다(호스트가 읽히지 않거나 띠가 자기 교차한다: 폭·편심·연장을 줄이세요)", path=path)


def _material(ctx, fid: str, tp: dict | None, old_tp: dict | None = None) -> None:
    """유형 재료를 기초 재료로(유형이 재료를 잃었거나 유형을 떼면 그 재료를 뗀다)."""
    if tp is not None and "material" in tp:
        ctx.set_material(fid, tp["material"])
    elif old_tp is not None and "material" in old_tp and ctx.material(fid) == old_tp["material"]:
        ctx.set_material(fid, None)


def _retype(ctx, fid: str, tid: str | None, tp: dict | None, path: str) -> None:
    """기초 fid 에 유형 tid(params tp)를 입힌다(치수를 유형 것으로). tid 가 None 이면 유형만 뗀다(치수는 남는다)."""
    r = ctx.st.el[fid]
    p = r["params"]
    q = dict(p)
    old = p.get("ftype")
    if tid is None:
        q.pop("ftype", None)
    else:
        q.update(ftype=tid, width=tp["width"], thickness=tp["thickness"])
        if tp["form"] == "isolated":
            q["length"] = tp["length"]
        else:
            q.pop("length", None)
    _write(ctx, fid, q, path)
    if old != tid:
        if old is not None:
            ctx.rel("of_type", fid, old, False)
        if tid is not None:
            ctx.rel("of_type", fid, tid, True)


def _pub_type(ctx, tid: str) -> dict:
    p = ctx.st.el[tid]["params"]
    out = {"id": tid, "name": p["name"], "form": p["form"], "width": p["width"], "thickness": p["thickness"], "foundations": len(foundations_of(ctx, tid))}
    if "length" in p:
        out["length"] = p["length"]
    if "material" in p:
        out["material"] = p["material"]
    return out


# ---------------------------------------------------------------- 기초 유형
class FndTypeCreate(A):
    id: Id | None = None
    name: Name = Field(description="유형 이름(프로젝트 안에서 유일)")
    form: Form = Field(description="isolated 독립 기초(폭·길이·두께), strip 줄 기초(폭·두께: 길이는 벽이 정한다)")
    width: Dim = Field(description="폭 mm(독립: 기둥 좌표계 x 방향, 줄: 벽에 수직한 폭)")
    length: Dim | None = Field(None, description="길이 mm(독립 기초만: 기둥 좌표계 y 방향)")
    thickness: Thick = Field(description="두께 mm(윗면에서 아래로)")
    material: Name | None = Field(None, description="재료 이름(예: C24). 그 유형의 기초 재료가 된다")


@command("fndtype.create", kind="mutation", risk="write", group="model.foundation",
         summary="기초 유형(형식·폭·길이·두께·재료)을 만든다. 기초는 foundation.isolated.create·foundation.strip.create 의 type 으로 놓는다. IFC 는 IfcFootingType(IFC4)",
         args=FndTypeCreate, since="0.29",
         examples=[{"name": "독립 기초 2000x2000x600", "form": "isolated", "width": 2000, "length": 2000, "thickness": 600},
                   {"name": "줄 기초 900x400", "form": "strip", "width": 900, "thickness": 400, "material": "C24"}])
def fndtype_create(ctx, a: FndTypeCreate):
    if len(_types(ctx)) >= FD.TYPES_MAX:
        raise DobimError("CONSTRAINT", f"기초 유형은 {FD.TYPES_MAX}개까지다", path="/name")
    _name_taken(ctx, a.name)
    C._fresh_id(ctx, a, "fndtype")
    if ctx.external_def(a.id):
        ctx.warn("가져온 파일에 이 id 의 기초 유형 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
    p = {"name": a.name, "form": a.form, "width": float(a.width), "thickness": float(a.thickness)}
    if a.length is not None:
        p["length"] = float(a.length)
    if a.material is not None:
        p["material"] = a.material
    ctx.put_el(a.id, row("fndtype", "", "foundation.type", _check("fndtype", a.id, p, "/form")))
    return {"id": a.id, "name": a.name}


class FndTypeSet(A):
    forbid_null = True
    id: Id
    name: Name | None = None
    width: Dim | None = None
    length: Dim | None = None
    thickness: Thick | None = None
    material: MatName | None = Field(None, description="재료 이름. 빈 문자열이면 유형 재료를 뗀다")

    @model_validator(mode="after")
    def _any(self):
        if all(getattr(self, k) is None for k in ("name", "width", "length", "thickness", "material")):
            raise ValueError("바꿀 필드가 하나도 없다")
        return self


@command("fndtype.set", kind="mutation", risk="write", group="model.foundation",
         summary="기초 유형을 고친다(이름·폭·길이·두께·재료). 그 유형의 모든 기초가 따라간다(형식은 바꾸지 못한다)",
         args=FndTypeSet, since="0.29", examples=[{"id": F.FT1, "thickness": 800}, {"id": F.FT1, "material": "C27"}])
def fndtype_set(ctx, a: FndTypeSet):
    r = type_row(ctx, a.id)
    old = r["params"]
    if a.name is not None:
        _name_taken(ctx, a.name, skip=a.id)
    if a.length is not None and old["form"] != "isolated":
        raise DobimError("CONSTRAINT", "줄 기초 유형에는 length 가 없다", path="/length")
    p = dict(old)
    for k in ("name", "width", "length", "thickness"):
        v = getattr(a, k)
        if v is not None:
            p[k] = v if k == "name" else float(v)
    if a.material is not None:
        if a.material:
            p["material"] = a.material
        else:
            p.pop("material", None)
    _check("fndtype", a.id, p, "/width")
    if p == old:
        return {"id": a.id, "changed": False, "foundations": 0}
    ctx.put_el(a.id, dict(r, params=p))
    n = 0
    if any(p.get(k) != old.get(k) for k in ("width", "length", "thickness", "material")):   # 치수·재료가 바뀐 때만 기초 행을 다시 쓴다(이름은 기초 행에 없다)
        for fid in foundations_of(ctx, a.id):
            before = ctx.st.el[fid]["params"]
            _retype(ctx, fid, a.id, p, "/id")
            _usable(ctx, fid, "/id")
            if p.get("material") != old.get("material"):
                _material(ctx, fid, p, old)
            n += ctx.st.el[fid]["params"] != before
    return {"id": a.id, "changed": True, "foundations": n}


class FndTypeDelete(A):
    id: Id
    detach: bool = Field(False, description="true 면 이 유형의 기초에서 유형을 떼고(치수는 남는다) 지운다. false 면 쓰는 기초가 있을 때 거절")


@command("fndtype.delete", kind="mutation", risk="write", group="model.foundation", summary="기초 유형을 지운다(쓰는 기초가 있으면 detach 로 떼어 낸다)",
         args=FndTypeDelete, since="0.29", examples=[{"id": F.FT1, "detach": True}])
def fndtype_delete(ctx, a: FndTypeDelete):
    r = type_row(ctx, a.id)
    fs = foundations_of(ctx, a.id)
    if fs and not a.detach:
        raise DobimError("CONSTRAINT", f"기초 {len(fs)}개가 이 유형을 쓴다", path="/id", hint="detach: true 로 기초에서 떼고 지우거나 foundation.set 으로 유형을 바꾸세요",
                         details={"foundations": fs[:20]})
    for fid in fs:
        _retype(ctx, fid, None, None, "/id")
        _material(ctx, fid, None, r["params"])
    ctx.put_el(a.id, None)
    return {"deleted": [a.id], "detached": len(fs)}


class FndTypeList(A):
    limit: int = Field(100, ge=1, le=FD.TYPES_MAX, description="최대 개수")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


@command("fndtype.list", kind="query", risk="read", group="model.foundation", summary="기초 유형 일람표(이름·형식·폭·길이·두께·재료·쓰는 기초 수)",
         args=FndTypeList, idempotent=True, since="0.29", examples=[{}, {"limit": 5}])
def fndtype_list(ctx, a: FndTypeList):
    ids = sorted(_types(ctx), key=lambda t: (ctx.st.el[t]["params"]["name"], t))
    after = C._dec_cursor(a.cursor, "pair")
    keys = [[ctx.st.el[t]["params"]["name"], t] for t in ids]
    start = 0 if after is None else next((k for k, n in enumerate(keys) if n > after), len(keys))
    rows = [_pub_type(ctx, t) for t in ids[start:start + a.limit]]
    items, cut = C._fit(rows, cursor_of=lambda k: C._enc_cursor(keys[start + k]))
    more = start + len(items) < len(ids)
    return {"items": items, "page": C._page(C._enc_cursor(keys[start + len(items) - 1]) if more and items else None, len(ids), cut)}


# ---------------------------------------------------------------- 기초 만들기
def _dims(ctx, form: str, tid, width, length, thickness) -> tuple:
    """(유형 params 또는 None, 치수 dict). 유형이 있으면 치수는 유형 것이고(함께 줄 수 없다), 없으면 입력값이다."""
    if tid is not None:
        if any(v is not None for v in (width, length, thickness)):
            raise DobimError("CONSTRAINT", "type 이 있으면 width·length·thickness 는 유형이 정한다(함께 줄 수 없다)", path="/type",
                             hint="치수를 바꾸려면 fndtype.set, 유형 없이 직접 정하려면 type 을 빼세요")
        tp = type_row(ctx, tid, "/type")["params"]
        if tp["form"] != form:
            raise DobimError("CONSTRAINT", f"기초 유형 형식({tp['form']})이 이 기초({form})와 다르다", path="/type")
        d = {"width": tp["width"], "thickness": tp["thickness"]}
        if form == "isolated":
            d["length"] = tp["length"]
        return tp, d
    if width is None or thickness is None or (form == "isolated" and length is None):
        raise DobimError("CONSTRAINT", "type 또는 치수(" + ("width·length·thickness" if form == "isolated" else "width·thickness") + ")를 준다", path="/type")
    d = {"width": float(width), "thickness": float(thickness)}
    if form == "isolated":
        d["length"] = float(length)
    return None, d


def _one_per_host(ctx, host: str, skip: str | None = None) -> None:
    other = [f for f in hosted(ctx, host) if f != skip]
    if other:
        raise DobimError("CONSTRAINT", f"이 호스트에는 이미 기초가 있다: {other[0]}", path="/host", hint="foundation.set 으로 고치거나 먼저 지우세요")


class IsolatedCreate(A):
    id: Id | None = None
    host: Id | None = Field(None, description="호스트 기둥(패밀리 인스턴스 IfcColumn). 있으면 기초가 기둥을 따라간다(기둥 밑면 = 기초 윗면). 레벨은 기둥 것이다")
    level: Id | None = Field(None, description="host 가 없을 때 놓는 레벨(윗면 높이 = 레벨 + top_offset)")
    center: Annotated[list[Coord], Field(min_length=2, max_length=2)] | None = Field(None, description="host 가 없을 때 기초 중심 [x, y] mm")
    angle: Num | None = Field(None, gt=-180.0, le=180.0, description="host 가 없을 때 평면 회전(도)")
    type: Id | None = Field(None, description="기초 유형(fndtype.create, 형식 isolated). 치수는 유형이 정한다")
    width: Dim | None = None
    length: Dim | None = None
    thickness: Thick | None = None
    ecc: Annotated[list[Ecc], Field(min_length=2, max_length=2)] | None = Field(None, description="기둥(없으면 center) 중심에서 기초 중심까지의 편심 [ex, ey] mm(기둥 좌표계)")
    top_offset: TopOff | None = Field(None, description="윗면 높이 보정 mm(기둥 밑면·없으면 레벨 기준, 기본 0 = 기둥 밑면에 닿는다)")
    name: Name | None = None

    @model_validator(mode="after")
    def _where(self):
        if (self.host is None) == (self.center is None):
            raise ValueError("host(기둥) 또는 center(점) 중 하나만 준다")
        if self.host is not None and (self.angle is not None or self.level is not None):
            raise ValueError("host 가 있으면 level·angle 은 쓰지 않는다(기둥을 따라간다)")
        if self.host is None and self.level is None:
            raise ValueError("host 가 없으면 level 이 있어야 한다")
        return self


@command("foundation.isolated.create", kind="mutation", risk="write", group="model.foundation",
         summary="독립 기초를 놓는다: 호스트 기둥 밑(기둥을 옮기거나 돌리면 따라간다. 기둥 밑면 = 기초 윗면)이나 점·레벨. 폭·길이·두께는 유형 또는 직접, 기둥 좌표계 편심. IFC 는 IfcFooting PAD_FOOTING",
         args=IsolatedCreate, since="0.29",
         examples=[{"id": F.FD1, "host": F.COL1, "width": 2000, "length": 2000, "thickness": 600},
                   {"level": F.LV1, "center": [9000, 9000], "width": 1500, "length": 1800, "thickness": 500, "angle": 30}])
def foundation_isolated_create(ctx, a: IsolatedCreate):
    C._fresh_id(ctx, a, "foundation")
    tp, d = _dims(ctx, "isolated", a.type, a.width, a.length, a.thickness)
    p = {"name": a.name or f"FD-{a.id[-6:]}", "form": "isolated", **d}
    if a.host is not None:
        hr = ctx.authored(a.host, "finst", what="기둥 밑에 기초를 놓는 것")
        cb = ctx.fresh().q(Q.column_base, a.host)
        if cb is None:
            raise DobimError("CONSTRAINT", "호스트는 레벨에 서는 기둥(IfcColumn 패밀리 인스턴스)이어야 한다", path="/host", hint="family.place 로 column.section 을 놓으세요")
        _one_per_host(ctx, a.host)
        p["host"] = a.host
        lv = cb[4]
    else:
        ctx.authored(a.level, "level", what="레벨에 기초를 놓는 것")
        p["center"] = [float(a.center[0]), float(a.center[1])]
        if a.angle:
            p["angle"] = float(a.angle)
        lv = a.level
    if a.ecc is not None and any(a.ecc):
        p["ecc"] = [float(a.ecc[0]), float(a.ecc[1])]
    if a.top_offset:
        p["top_offset"] = float(a.top_offset)
    if a.type is not None:
        p["ftype"] = a.type
    ctx.put_el(a.id, row("foundation", "IfcFooting", "foundation.basic", _check("foundation", a.id, p, "/width")))
    ctx.rel("on_level", a.id, lv, True)
    if a.type is not None:
        ctx.rel("of_type", a.id, a.type, True)
        _material(ctx, a.id, tp)
    _usable(ctx, a.id, "/host")
    return {"id": a.id}


class WallFndCreate(A):
    id: Id | None = None
    host: Id = Field(description="호스트 벽(직선·곡선). 기초가 벽의 길이·위치·곡선·조인 모서리를 따라간다. 레벨은 벽 것이다")
    type: Id | None = Field(None, description="기초 유형(fndtype.create, 형식 strip). 치수는 유형이 정한다")
    width: Dim | None = None
    thickness: Thick | None = None
    ecc: Ecc | None = Field(None, description="벽 중심선에서 기초 중심선까지의 편심 mm(진행 방향 왼쪽 +)")
    ext: Annotated[list[Ext], Field(min_length=2, max_length=2)] | None = Field(None, description="끝 연장 [시작, 끝] mm(음수는 줄인다)")
    top_offset: TopOff | None = Field(None, description="윗면 높이 보정 mm(벽 밑면 기준, 기본 0 = 벽 밑면에 닿는다)")
    name: Name | None = None


@command("foundation.strip.create", kind="mutation", risk="write", group="model.foundation",
         summary="줄 기초를 벽 밑에 놓는다(벽 길이·위치·곡선·조인 모서리를 따라간다). 폭·두께는 유형 또는 직접, 벽 중심 기준 편심·끝 연장. IFC 는 IfcFooting STRIP_FOOTING",
         args=WallFndCreate, since="0.29",
         examples=[{"id": F.FD2, "host": F.W1, "width": 900, "thickness": 400}])
def foundation_wall_create(ctx, a: WallFndCreate):
    C._fresh_id(ctx, a, "foundation")
    tp, d = _dims(ctx, "strip", a.type, a.width, None, a.thickness)
    ctx.authored(a.host, "wall", what="벽 밑에 기초를 놓는 것")
    _one_per_host(ctx, a.host)
    p = {"name": a.name or f"SF-{a.id[-6:]}", "form": "strip", **d, "host": a.host}
    if a.ecc:
        p["ecc"] = float(a.ecc)
    if a.ext is not None and any(a.ext):
        p["ext"] = [float(a.ext[0]), float(a.ext[1])]
    if a.top_offset:
        p["top_offset"] = float(a.top_offset)
    if a.type is not None:
        p["ftype"] = a.type
    ctx.put_el(a.id, row("foundation", "IfcFooting", "foundation.basic", _check("foundation", a.id, p, "/width")))
    ctx.rel("on_level", a.id, ctx.rels_out("on_level", a.host)[0], True)
    if a.type is not None:
        ctx.rel("of_type", a.id, a.type, True)
        _material(ctx, a.id, tp)
    _usable(ctx, a.id, "/host")
    return {"id": a.id}


# ---------------------------------------------------------------- 고치기·옮기기
class FoundationSet(A):
    forbid_null = True
    id: Id
    type: Id | None = Field(None, description="이 기초 유형을 입힌다(치수가 유형 것이 된다)")
    detach_type: bool | None = Field(None, description="true 면 유형을 뗀다(치수는 남는다)")
    width: Dim | None = None
    length: Dim | None = None
    thickness: Thick | None = None
    ecc: list[Ecc] | Ecc | None = Field(None, description="편심. 독립 기초는 [ex, ey](기둥 좌표계), 줄 기초는 숫자(벽 중심 기준 왼쪽 +). 0 이면 없앤다")
    ext: Annotated[list[Ext], Field(min_length=2, max_length=2)] | None = Field(None, description="줄 기초 끝 연장 [시작, 끝] mm. [0, 0] 이면 없앤다")
    top_offset: TopOff | None = Field(None, description="윗면 높이 보정 mm. 0 이면 없앤다")
    center: Annotated[list[Coord], Field(min_length=2, max_length=2)] | None = Field(None, description="호스트 없는 독립 기초의 중심")
    angle: Num | None = Field(None, gt=-180.0, le=180.0, description="호스트 없는 독립 기초의 회전(도). 0 이면 없앤다")
    level: Id | None = Field(None, description="호스트 없는 독립 기초의 레벨")
    name: Name | None = None

    @model_validator(mode="after")
    def _any(self):
        if all(getattr(self, k) is None for k in ("type", "detach_type", "width", "length", "thickness", "ecc", "ext", "top_offset", "center", "angle", "level", "name")):
            raise ValueError("바꿀 필드가 하나도 없다")
        return self


@command("foundation.set", kind="mutation", risk="write", group="model.foundation",
         summary="기초를 고친다(유형·폭·길이·두께·편심·끝 연장·윗면 높이·이름, 호스트 없는 독립 기초는 중심·회전·레벨). 호스트(기둥·벽)는 바꾸지 않는다",
         args=FoundationSet, since="0.29", examples=[{"id": F.FD1, "ecc": [100, 0]}, {"id": F.FD2, "ext": [200, 200], "top_offset": -50}])
def foundation_set(ctx, a: FoundationSet):
    r = ctx.authored(a.id, "foundation", what="기초 고치기")
    p = dict(r["params"])
    form = p["form"]
    if a.type is not None and a.detach_type:
        raise DobimError("CONSTRAINT", "type 과 detach_type 을 함께 줄 수 없다", path="/type")
    dim_in = any(v is not None for v in (a.width, a.length, a.thickness))
    if form == "strip" and a.length is not None:
        raise DobimError("CONSTRAINT", "줄 기초에는 length 가 없다", path="/length")
    old_t = ctx.st.el[p["ftype"]]["params"] if "ftype" in p else None
    if a.type is not None:
        if dim_in:
            raise DobimError("CONSTRAINT", "type 이 있으면 치수는 유형이 정한다(함께 줄 수 없다)", path="/type")
        tp = type_row(ctx, a.type, "/type")["params"]
        if tp["form"] != form:
            raise DobimError("CONSTRAINT", f"기초 유형 형식({tp['form']})이 이 기초({form})와 다르다", path="/type")
        _retype(ctx, a.id, a.type, tp, "/type")
        _material(ctx, a.id, tp, old_t)
        p = dict(ctx.st.el[a.id]["params"])
    elif a.detach_type:
        if "ftype" not in p:
            raise DobimError("CONSTRAINT", "유형이 없는 기초다", path="/detach_type")
        _retype(ctx, a.id, None, None, "/detach_type")
        _material(ctx, a.id, None, old_t)
        p = dict(ctx.st.el[a.id]["params"])
    elif dim_in and "ftype" in p:
        raise DobimError("CONSTRAINT", "유형이 있는 기초의 치수는 유형이 정한다", path="/width", hint="fndtype.set 으로 유형을 고치거나 detach_type 으로 유형을 뗀 뒤 고치세요")
    for k in ("width", "length", "thickness"):
        v = getattr(a, k)
        if v is not None:
            p[k] = float(v)
    if a.name is not None:
        p["name"] = a.name
    if a.ecc is not None:
        if form == "isolated":
            if not isinstance(a.ecc, list):
                raise DobimError("CONSTRAINT", "독립 기초의 ecc 는 [ex, ey]", path="/ecc")
            if any(a.ecc):
                p["ecc"] = [float(a.ecc[0]), float(a.ecc[1])]
            else:
                p.pop("ecc", None)
        else:
            if isinstance(a.ecc, list):
                raise DobimError("CONSTRAINT", "줄 기초의 ecc 는 숫자", path="/ecc")
            if a.ecc:
                p["ecc"] = float(a.ecc)
            else:
                p.pop("ecc", None)
    if a.ext is not None:
        if form != "strip":
            raise DobimError("CONSTRAINT", "끝 연장 ext 는 줄 기초에만 쓴다", path="/ext")
        if any(a.ext):
            p["ext"] = [float(a.ext[0]), float(a.ext[1])]
        else:
            p.pop("ext", None)
    if a.top_offset is not None:
        if a.top_offset:
            p["top_offset"] = float(a.top_offset)
        else:
            p.pop("top_offset", None)
    if a.center is not None or a.angle is not None or a.level is not None:
        if "host" in p:
            raise DobimError("CONSTRAINT", "호스트가 있는 기초는 호스트를 따라간다(center·angle·level 은 호스트 없는 독립 기초만)", path="/center",
                             hint="기둥을 옮기거나 ecc 로 편심을 주세요")
        if a.center is not None:
            p["center"] = [float(a.center[0]), float(a.center[1])]
        if a.angle is not None:
            if a.angle:
                p["angle"] = float(a.angle)
            else:
                p.pop("angle", None)
    _write(ctx, a.id, p, "/id")
    if a.level is not None:
        ctx.authored(a.level, "level", what="레벨에 기초를 옮기는 것")
        old = ctx.rels_out("on_level", a.id)[0]
        if old != a.level:
            ctx.rel("on_level", a.id, old, False)
            ctx.rel("on_level", a.id, a.level, True)
    _usable(ctx, a.id, "/id")
    return {"id": a.id}


class FoundationMove(A):
    id: Id
    dx: Num = 0.0
    dy: Num = 0.0
    dz: Num = Field(0.0, description="윗면 높이(top_offset)에 더한다")


@command("foundation.move", kind="mutation", risk="write", group="model.foundation",
         summary="호스트 없는 독립 기초를 평행 이동한다(dx, dy, dz). 호스트를 따라가는 기초는 dz(윗면 높이)만 된다",
         args=FoundationMove, since="0.29", examples=[{"id": F.FD1, "dz": -100}])
def foundation_move(ctx, a: FoundationMove):
    r = ctx.authored(a.id, "foundation", what="기초 옮기기")
    p = dict(r["params"])
    if "host" in p and (a.dx or a.dy):
        raise DobimError("CONSTRAINT", "호스트를 따라가는 기초는 평면으로 옮기지 못한다(dx·dy)", path="/dx", hint="호스트를 옮기거나 foundation.set 의 ecc 를 쓰세요")
    if "host" not in p:
        p["center"] = [p["center"][0] + a.dx, p["center"][1] + a.dy]
    if a.dz:
        z = p.get("top_offset", 0.0) + a.dz
        if z:
            p["top_offset"] = z
        else:
            p.pop("top_offset", None)
    _write(ctx, a.id, p, "/dx")
    return {"id": a.id}


# ---------------------------------------------------------------- 목록
class FoundationList(A):
    level: Id | None = Field(None, description="이 레벨의 기초만")
    host: Id | None = Field(None, description="이 호스트(기둥·벽)의 기초만")
    form: Form | None = None
    limit: int = Field(200, ge=1, le=5000, description="최대 개수")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


@command("foundation.list", kind="query", risk="read", group="model.foundation",
         summary="기초 목록(형식·호스트·유형·치수·편심·연장·윗면/밑면 높이·바닥 넓이·체적·평면 외곽)", args=FoundationList, idempotent=True, since="0.29",
         examples=[{}, {"form": "isolated", "limit": 5}])
def foundation_list(ctx, a: FoundationList):
    g = ctx.g
    st = ctx.st
    ids = sorted(f for f in st.by_kind.get("foundation", ())
                 if (a.level is None or g.q(Q.foundation_level, f) == a.level) and (a.host is None or st.el[f]["params"].get("host") == a.host)
                 and (a.form is None or st.el[f]["params"]["form"] == a.form))
    after = C._dec_cursor(a.cursor, "name")
    start = 0 if after is None else next((k for k, b in enumerate(ids) if b > after), len(ids))
    rows = []
    for f in ids[start:start + a.limit]:
        p = st.el[f]["params"]
        item = {"id": f, "name": p["name"], "form": p["form"], "level": g.q(Q.foundation_level, f), "host": p.get("host"), "width": p["width"], "thickness": p["thickness"],
                "type": st.el[p["ftype"]]["params"]["name"] if "ftype" in p else None}
        for k in ("length", "ecc", "ext", "top_offset", "center", "angle"):
            if k in p:
                item[k] = p[k]
        gm = g.q(Q.foundation_geom, f)
        if gm is None:
            item["valid"] = False
        else:
            m = g.q(Q.foundation_measure, f)
            item.update(valid=True, top_z=round(gm[2], 3), bottom_z=round(gm[1], 3), area_m2=round(m[0] / 1e6, 6), volume_m3=round(m[1] / 1e9, 6),
                        polygon=[[round(x, 3), round(y, 3)] for x, y in gm[0]])
        rows.append(item)
    items, cut = C._fit(rows, cursor_of=lambda k: C._enc_cursor(ids[start + k]))
    more = start + len(items) < len(ids)
    return {"items": items, "page": C._page(C._enc_cursor(ids[start + len(items) - 1]) if more and items else None, len(ids), cut)}


# ---------------------------------------------------------------- 호스트를 지울 때
def delete_hosted(ctx, host: str) -> list:
    """벽(host)을 지울 때 그 줄 기초를 함께 지운다(Revit 의 줄 기초와 같다). 지운 id 목록."""
    gone = []
    for f in hosted(ctx, host):
        ctx.authored(f, what="호스팅된 기초의 삭제")
        C._delete_one(ctx, f)
        gone.append(f)
    return gone


def freeze_hosted(ctx, host: str) -> list:
    """기둥(host)을 지우기 전에 그 독립 기초를 호스트 없는 독립 기초로 굳힌다(지금 중심·회전·윗면 높이 그대로: Revit 의 독립 기초는 기둥을 지워도 남는다). 굳힌 id 목록."""
    out = []
    fs = hosted(ctx, host)
    if not fs:
        return out
    g = ctx.fresh()
    cb = g.q(Q.column_base, host)
    for f in fs:
        r = ctx.st.el[f]
        gm = g.q(Q.foundation_geom, f)
        if gm is None or cb is None:   # 형상이 이미 없다: 굳힐 자리가 없어 지운다
            C._delete_one(ctx, f)
            continue
        p = {k: v for k, v in r["params"].items() if k not in ("host", "ecc", "top_offset", "angle")}
        xs = [q[0] for q in gm[0]]
        ys = [q[1] for q in gm[0]]
        p["center"] = [round((min(xs) + max(xs)) / 2.0, 6), round((min(ys) + max(ys)) / 2.0, 6)]
        v = cb[2] % 360.0
        v = v - 360.0 if v > 180.0 else v
        if v:
            p["angle"] = round(v, 6)
        top = round(gm[2] - gm[4], 6)
        if top:
            p["top_offset"] = top
        ctx.put_el(f, dict(r, params=_check("foundation", f, p, "/id")))
        out.append(f)
    return out


def split_hosted(ctx, wall: str, new_wall: str) -> list:
    """벽(wall)을 둘로 나눌 때(wall.split) 그 줄 기초를 같이 나눈다: 시작 쪽 조각은 그대로 호스트가 wall 이고(끝 연장은 떼고), 끝 쪽 조각은 새 벽(new_wall)의
    새 기초가 된다(시작 연장은 떼고 끝 연장을 가진다). 새 기초 id 는 (원래 기초, 새 벽) 에서 결정적으로 얻는다. 새 기초 id 목록."""
    out = []
    for f in hosted(ctx, wall):
        r = ctx.st.el[f]
        p = r["params"]
        ext = p.get("ext", [0.0, 0.0])
        w = {k: v for k, v in p.items() if k != "ext"}
        n = {k: v for k, v in p.items() if k != "ext"}
        if ext[0]:
            w["ext"] = [ext[0], 0.0]
        if ext[1]:
            n["ext"] = [0.0, ext[1]]
        n["host"] = new_wall
        n["name"] = p["name"][:62] + "-b"
        nid = ctx.det_id(f"foundation:split:{f}:{new_wall}")
        ctx.put_el(f, dict(r, params=_check("foundation", f, w, "/at")))
        ctx.put_el(nid, dict(r, params=_check("foundation", nid, n, "/at")))
        ctx.rel("on_level", nid, ctx.rels_out("on_level", f)[0], True)
        for t in ctx.rels_out("of_type", f):
            ctx.rel("of_type", nid, t, True)
        for pset, props in by_name(ctx.psets(f).items()):
            for prop in sorted(props, key=name_key):
                ctx.set_prop(nid, pset, prop, props[prop])
        ctx.set_material(nid, ctx.material(f))
        out.append(nid)
    return out
