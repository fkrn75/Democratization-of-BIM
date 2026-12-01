# SPDX-License-Identifier: MPL-2.0
"""참조 평면·작업 평면 커맨드 (W2 서른두 번째 PR, ARC-39).

refplane.create / set / move / delete / list : 이름 붙은 수직 무한 평면(평면에서 두 점으로 그린 선분 + 선택 수직 범위·참조 표시). 복사·회전·대칭은 element.copy·rotate·mirror 가 한다.
refplane.align                               : 벽(축·왼쪽 면·오른쪽 면)·통심선을 평면에 나란히 맞춘다(일회성 정렬: 잠금 아님)
refplane.host / unhost                       : 솔리드를 평면에 놓는다(host_plane) / 뗀다. 평면이 움직이면 놓인 솔리드가 같은 트랜잭션에서 함께 움직인다
workplane.set / get                          : 뷰의 현재 작업 평면(레벨 또는 참조 평면). solid.create 의 work_view 가 이 평면에 솔리드를 놓는다

호스트 추종 규약: 평면에 놓인 솔리드는 호스트를 읽어 파생하지 않고(솔리드는 저작 형상이 정본이다) **평면을 바꾸는 커맨드가 놓인 솔리드를 같은 강체 변환으로 옮긴다**
(refplane.set·move, element.rotate·mirror·copy 로 평면을 고르면 놓인 솔리드가 함께 간다). 평면을 바꾸는 길이 이 몇 개뿐이라 이 방식을 택했다(도면·IFC·간섭이 솔리드를 읽는 곳을 건드리지 않는다).
평면을 지우면 놓인 솔리드는 호스트 없이 그 자리에 굳고, 작업 평면으로 쓰던 뷰는 작업 평면이 풀린다.
저장: kind "refplane" 비 IFC 의도 요소(DoBIM_Defs 로 왕복). 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from math import atan2, degrees
from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import modelgeom as MG
from dobim_core import refplanes as RFP
from dobim_core import xform as X
from dobim_core.commands import A, GridCoord, Id, Name, command, row
from dobim_core.errors import DobimError

PLANES_MAX = 2000        # 참조 평면 수 상한
Line4 = Annotated[list[GridCoord], Field(min_length=4, max_length=4, description="평면 선분 [x1,y1,x2,y2] mm(길이 1mm 이상). 이 선을 지나는 수직 평면이다")]
Zr = Annotated[list[GridCoord], Field(min_length=2, max_length=2, description="수직 범위 [z0, z1] mm(프로젝트 절대 높이, z1 이 z0 보다 1mm 이상 크다). 없으면 위아래로 무한하다")]
RefKind = Literal["none", "weak", "strong"]


# ---------------------------------------------------------------- 도우미
def _planes(ctx) -> list:
    return sorted(ctx.st.by_kind.get("refplane", ()))


def _plane(ctx, rid: str, path: str = "/id") -> dict:
    r = ctx.st.el.get(rid)
    if r is None or r["kind"] != "refplane":
        raise DobimError("NOT_FOUND", f"참조 평면을 찾을 수 없다: {rid}", path=path, hint="refplane.list 로 목록을 보세요")
    return r


def _name_free(ctx, name: str, me=None) -> None:
    for rid in ctx.st.by_kind.get("refplane", ()):
        if rid != me and ctx.st.el[rid]["params"]["name"] == name:
            raise DobimError("CONSTRAINT", f"같은 이름의 참조 평면이 있다: {name}", path="/name")


def unique_name(ctx, base: str) -> str:
    """복사본의 이름(element.copy 가 쓴다): 이미 있으면 ' 복사'·' 복사 2' ... 를 붙인다."""
    return RFP.unique_name(base, {ctx.st.el[r]["params"]["name"] for r in ctx.st.by_kind.get("refplane", ())})


def _checked(p: dict, path: str = "/line") -> dict:
    why = K.row_params_error("refplane", p)
    if why:
        raise DobimError("CONSTRAINT", f"참조 평면이 올바르지 않다: {why}", path=path)
    return p


HOSTED_KINDS = ("solid", "modelline", "modeltext")   # host_plane 으로 평면에 놓일 수 있는 종류(모델 선·문자: W2 서른세 번째 PR, ARC-45)
_LABEL = {"solid": "솔리드", "modelline": "모델 선", "modeltext": "모델 문자"}


def hosted_solids(ctx, rid: str) -> list:
    """평면 rid 에 놓인 솔리드 id(정렬). 솔리드가 없으면 아무것도 훑지 않는다."""
    ss = ctx.st.by_kind.get("solid")
    if not ss:
        return []
    return sorted(s for s in ss if ctx.st.el[s]["params"].get("host_plane") == rid)


def hosted_of(ctx, rid: str, kinds=HOSTED_KINDS) -> list:
    """평면 rid 에 놓인 요소 id(솔리드·모델 선·모델 문자, 정렬). 해당 종류가 없으면 아무것도 훑지 않는다."""
    out = []
    for k in kinds:
        for s in ctx.st.by_kind.get(k, ()):
            if ctx.st.el[s]["params"].get("host_plane") == rid:
                out.append(s)
    return sorted(out)


def _verts(p: dict) -> list:
    """놓임 판정에 쓰는 꼭짓점(z 는 레벨 기준 상대값): 솔리드는 메시, 모델 문자는 외곽 상자, 모델 선은 점들(호는 세 점)."""
    if "form" in p:
        return K.SO.solid_mesh(p)[0]
    if "text" in p:
        return MG.text_box(p)
    return [tuple(q) for q in p["pts"]]


def views_using(ctx, rid: str) -> list:
    """작업 평면이 rid 인 뷰 id(정렬)."""
    return sorted(v for v in ctx.st.by_kind.get("view", ()) if ctx.st.el[v]["params"].get("workplane") == rid)


def _level_elev(ctx, lv) -> float:
    return float(ctx.st.el[lv]["params"]["elevation"]) if lv is not None and lv in ctx.st.el else 0.0


def check_touch(ctx, rid: str, p: dict, level, path: str = "/host_plane", what: str = "솔리드") -> None:
    """솔리드 params p(레벨 level 에 놓인)가 평면 rid 에 놓여 있는가: 평면에 닿거나 가로지르고(1mm 허용), 평면에 수직 범위(zr)가 있으면 그 범위와 높이가 겹친다. 아니면 CONSTRAINT."""
    r = ctx.st.el.get(rid)
    if r is None or r["kind"] != "refplane":
        raise DobimError("NOT_FOUND", f"참조 평면을 찾을 수 없다: {rid}", path=path)
    pp = r["params"]
    verts = _verts(p)
    if not RFP.touches(pp["line"], verts):
        raise DobimError("CONSTRAINT", f"{what}이 참조 평면 {pp['name']} 에 놓여 있지 않다(평면에서 1mm 안에 닿거나 평면을 가로질러야 한다)", path=path,
                         hint="평면 위에 형상을 두거나 refplane.unhost 로 평면에서 떼세요")
    zr = pp.get("zr")
    if zr is not None and verts:
        el = _level_elev(ctx, level)
        zlo, zhi = min(v[2] for v in verts) + el, max(v[2] for v in verts) + el
        if zhi < zr[0] - RFP.TOUCH_TOL or zlo > zr[1] + RFP.TOUCH_TOL:
            raise DobimError("CONSTRAINT", f"{what}이 참조 평면 {pp['name']} 의 수직 범위 [{zr[0]:g}, {zr[1]:g}] 밖이다", path=path)


def check_hosted_row(ctx, sid: str, p: dict) -> None:
    """놓인 솔리드 sid 의 새 params p 가 여전히 평면에 놓여 있는가(host_plane 이 없으면 아무것도 하지 않는다)."""
    h = p.get("host_plane") if isinstance(p, dict) else None
    if h is None or h not in ctx.st.el or ctx.st.el[h]["kind"] != "refplane":   # 평면이 없는(병합 등으로 고아가 된) 호스트는 가두지 않는다
        return
    lv = ctx.rels_out("on_level", sid)
    check_touch(ctx, h, p, lv[0] if lv else None, "/ids", f"{_LABEL[ctx.st.el[sid]['kind']]} {sid}")


def resolve_host(ctx, host_plane, work_view, level):
    """solid.create 의 host_plane·work_view 에서 놓을 참조 평면 id 를 정한다(레벨 작업 평면이면 None: 레벨에 놓는 것은 기존 규칙 그대로다)."""
    if host_plane is not None and work_view is not None:
        raise DobimError("CONSTRAINT", "host_plane 과 work_view 는 함께 줄 수 없다", path="/work_view")
    if host_plane is not None:
        _plane(ctx, host_plane, "/host_plane")
        return host_plane
    vr = ctx.row(work_view, "view")
    wp = vr["params"].get("workplane")
    if wp is None:
        if vr["params"]["type"] == "plan" and vr["params"].get("level") == level:
            return None
        raise DobimError("CONSTRAINT", "이 뷰에는 작업 평면이 없다(평면 뷰의 기본 작업 평면은 자기 레벨이다)", path="/work_view",
                         hint="workplane.set 으로 뷰의 작업 평면(참조 평면 또는 레벨)을 정하세요")
    if ctx.st.el[wp]["kind"] == "level":
        if wp != level:
            raise DobimError("CONSTRAINT", f"뷰의 작업 평면은 레벨 {ctx.st.el[wp]['params']['name']} 인데 level 이 다르다", path="/level")
        return None
    return wp


def follow(ctx, rid: str, old, new) -> list:
    """평면 rid 가 선분 old 에서 new 로 바뀌었을 때 놓인 솔리드를 같은 강체 변환으로 옮긴다. 옮긴 솔리드 id."""
    sol = hosted_of(ctx, rid)
    if not sol or [float(v) for v in old] == [float(v) for v in new]:
        return []
    xf = X.plane_motion(old, new)
    for s in sol:
        kind = ctx.st.el[s]["kind"]
        r = ctx.authored(s, kind, what=f"평면을 따라가는 {_LABEL[kind]}")
        q = X.params(kind, r["params"], xf)   # 솔리드·모델 선·모델 문자가 같은 강체 변환을 쓴다(element.rotate·mirror 와 같은 함수)
        why = K.row_params_error(kind, q)
        if why:
            raise DobimError("CONSTRAINT", f"{_LABEL[kind]} {s} 가 평면을 따라가면 올바르지 않게 된다: {why}", path="/line")
        ctx.put_el(s, dict(r, params=q))
    return sol


def release(ctx, rid: str) -> dict:
    """평면을 지우기 전에: 놓인 솔리드는 호스트 없이 그 자리에 굳히고, 작업 평면으로 쓰던 뷰는 작업 평면을 푼다. element.delete·refplane.delete 가 쓴다."""
    frozen, models, views = [], [], []
    for s in hosted_of(ctx, rid):
        kind = ctx.st.el[s]["kind"]
        r = ctx.authored(s, kind, what=f"평면에서 떼는 {_LABEL[kind]}")
        ctx.put_el(s, dict(r, params={k: v for k, v in r["params"].items() if k != "host_plane"}))
        (frozen if kind == "solid" else models).append(s)
    for v in views_using(ctx, rid):
        r = ctx.st.el[v]
        ctx.put_el(v, dict(r, params={k: x for k, x in r["params"].items() if k != "workplane"}))
        views.append(v)
    return {"solids_frozen": frozen, **({"model_frozen": models} if models else {}), "views_cleared": views}


# ---------------------------------------------------------------- 만들기
class RefPlaneCreate(A):
    id: Id | None = None
    name: Name | None = Field(None, description="참조 평면 이름(참조 평면 안에서 유일). 없으면 RP-<id 끝 6자>")
    line: Line4
    zr: Zr | None = None
    ref: RefKind = Field("none", description="참조 표시: none 참조 아님, weak 약한 참조, strong 강한 참조(Revit 의 '참조' 속성. 이번 PR 은 표시만)")


@command("refplane.create", kind="mutation", risk="write", group="model.refplane",
         summary="참조 평면 만들기: 평면에서 두 점으로 그린 선분을 지나는 이름 붙은 수직 평면. 평면·단면·입면에 파선으로 보이고 치수·배치의 기준이 된다",
         args=RefPlaneCreate, since="0.32",
         examples=[{"id": F.RP1, "name": "기준 A", "line": [-1000, -500, 8000, -500]}])
def refplane_create(ctx, a: RefPlaneCreate):
    if len(_planes(ctx)) >= PLANES_MAX:
        raise DobimError("CONSTRAINT", f"참조 평면은 {PLANES_MAX}개까지다", path="/id")
    C._fresh_id(ctx, a, "refplane")
    name = a.name or f"RP-{a.id[-6:]}"
    _name_free(ctx, name)
    p = {"name": name, "line": [float(v) for v in a.line]}
    if a.zr is not None:
        p["zr"] = [float(v) for v in a.zr]
    if a.ref != "none":
        p["ref"] = a.ref
    ctx.put_el(a.id, row("refplane", "", "ref.plane", _checked(p)))
    return {"id": a.id, "name": name}


# ---------------------------------------------------------------- 고치기·옮기기
class RefPlaneSet(A):
    forbid_null = True
    id: Id
    name: Name | None = None
    line: Line4 | None = Field(None, description="새 평면 선분. 놓인 솔리드는 평면의 시작점·방향이 바뀐 만큼(강체로) 함께 옮겨진다")
    zr: Zr | None = None
    clear_zr: bool = Field(False, description="true 면 수직 범위를 뗀다(위아래로 무한)")
    ref: RefKind | None = None

    @model_validator(mode="after")
    def _any(self):
        if all(v is None for v in (self.name, self.line, self.zr, self.ref)) and not self.clear_zr:
            raise ValueError("바꿀 필드가 하나도 없다")
        if self.zr is not None and self.clear_zr:
            raise ValueError("zr 과 clear_zr 는 함께 줄 수 없다")
        return self


def _zr_hosted_check(ctx, rid: str, p: dict) -> None:
    """수직 범위를 좁히거나 정했을 때 놓인 솔리드가 범위 안에 남는가."""
    if "zr" not in p:
        return
    for s in hosted_of(ctx, rid):
        lv = ctx.rels_out("on_level", s)
        check_touch(ctx, rid, dict(ctx.st.el[s]["params"]), lv[0] if lv else None, "/zr", f"놓인 {_LABEL[ctx.st.el[s]['kind']]} {s}")


@command("refplane.set", kind="mutation", risk="write", group="model.refplane",
         summary="참조 평면 이름·선분·수직 범위·참조 표시 고치기. 선분이 바뀌면 놓인 솔리드가 같이 움직이고 치수·정렬 참조가 따라간다",
         args=RefPlaneSet, since="0.32", examples=[{"id": F.RP1, "line": [-1000, -400, 8000, -400]}])
def refplane_set(ctx, a: RefPlaneSet):
    r = _plane(ctx, a.id)
    old = r["params"]
    p = dict(old)
    if a.name is not None:
        _name_free(ctx, a.name, a.id)
        p["name"] = a.name
    if a.line is not None:
        p["line"] = [float(v) for v in a.line]
    if a.zr is not None:
        p["zr"] = [float(v) for v in a.zr]
    if a.clear_zr:
        p.pop("zr", None)
    if a.ref is not None:
        if a.ref == "none":
            p.pop("ref", None)
        else:
            p["ref"] = a.ref
    if p == old:
        return {"id": a.id, "changed": False, "moved": []}
    _checked(p)
    ctx.put_el(a.id, dict(r, params=p))
    moved = follow(ctx, a.id, old["line"], p["line"])
    if p.get("zr") != old.get("zr"):
        _zr_hosted_check(ctx, a.id, p)
    return {"id": a.id, "changed": True, "moved": moved}


class RefPlaneMove(A):
    id: Id
    dx: Annotated[float, Field(allow_inf_nan=False, ge=-1e7, le=1e7)] = 0.0
    dy: Annotated[float, Field(allow_inf_nan=False, ge=-1e7, le=1e7)] = 0.0


@command("refplane.move", kind="mutation", risk="write", group="model.refplane",
         summary="참조 평면을 평행 이동한다(dx, dy). 놓인 솔리드가 함께 움직이고 치수가 따라간다",
         args=RefPlaneMove, since="0.32", examples=[{"id": F.RP1, "dx": 0, "dy": 600}])
def refplane_move(ctx, a: RefPlaneMove):
    r = _plane(ctx, a.id)
    x1, y1, x2, y2 = r["params"]["line"]
    q = dict(r["params"], line=[x1 + a.dx, y1 + a.dy, x2 + a.dx, y2 + a.dy])
    _checked(q)
    ctx.put_el(a.id, dict(r, params=q))
    return {"id": a.id, "line": q["line"], "moved": follow(ctx, a.id, r["params"]["line"], q["line"])}


# ---------------------------------------------------------------- 지우기
@command("refplane.delete", kind="mutation", risk="write", group="model.refplane",
         summary="참조 평면 지우기. 놓인 솔리드는 호스트 없이 그 자리에 굳고 작업 평면으로 쓰던 뷰는 작업 평면이 풀린다(치수는 고아로 남는다)",
         args=C.IdArg, since="0.32", examples=[{"id": F.RP1}])
def refplane_delete(ctx, a: C.IdArg):
    _plane(ctx, a.id)
    out = release(ctx, a.id)
    C._delete_one(ctx, a.id)
    return {"deleted": [a.id], **out}


# ---------------------------------------------------------------- 목록
class RefPlaneList(A):
    limit: int = Field(200, ge=1, le=5000, description="최대 개수")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


@command("refplane.list", kind="query", risk="read", group="model.refplane",
         summary="참조 평면 목록(이름·선분·길이·방향·수직 범위·참조 표시·놓인 솔리드·작업 평면으로 쓰는 뷰·치수 수)",
         args=RefPlaneList, idempotent=True, since="0.32", examples=[{}, {"limit": 5}])
def refplane_list(ctx, a: RefPlaneList):
    dims = {}
    for d in ctx.st.by_kind.get("dim", ()):   # 치수가 이 평면을 몇 개나 재는가
        for k in ("a", "b"):
            ref = ctx.st.el[d]["params"][k]
            if ref.startswith("refplane:"):
                dims[ref[9:31]] = dims.get(ref[9:31], 0) + 1
    items = []
    for rid in _planes(ctx):
        p = ctx.st.el[rid]["params"]
        ln = p["line"]
        e = {"id": rid, "name": p["name"], "line": list(ln), "length": round(RFP.length(ln), 3),
             "angle": round(degrees(atan2(ln[3] - ln[1], ln[2] - ln[0])), 6) + 0.0, "ref": p.get("ref", "none"),
             "hosted": hosted_solids(ctx, rid), "work_plane_of": views_using(ctx, rid), "dims": dims.get(rid, 0)}
        if "zr" in p:
            e["zr"] = list(p["zr"])
        for k, key in (("modelline", "hosted_lines"), ("modeltext", "hosted_texts")):   # 놓인 모델 선·문자(W2 서른세 번째 PR): 없으면 항목은 이전과 같다
            h = hosted_of(ctx, rid, (k,))
            if h:
                e[key] = h
        items.append(e)
    after = C._dec_cursor(a.cursor, "name")
    start = 0 if after is None else next((k for k, b in enumerate(items) if b["id"] > after), len(items))
    page = items[start:start + a.limit]
    out, cut = C._fit(page, cursor_of=lambda k: C._enc_cursor(page[k]["id"]))
    more = start + len(out) < len(items)
    return {"items": out, "page": C._page(C._enc_cursor(items[start + len(out) - 1]["id"]) if more and out else None, len(items), cut)}


# ---------------------------------------------------------------- 정렬(Align: 일회성, 잠금 아님)
class RefPlaneAlign(A):
    plane: Id = Field(description="맞출 기준이 되는 참조 평면")
    ids: Annotated[list[Id], Field(min_length=1, max_length=200)] = Field(description="평면에 맞출 직선 벽·통심선(평면과 평행해야 한다)")
    face: Literal["axis", "left", "right"] = Field("axis", description="벽의 어느 선을 평면에 맞출지: axis 축선, left 진행 방향 왼쪽 면, right 오른쪽 면(통심선은 무시)")


@command("refplane.align", kind="mutation", risk="write", group="model.refplane",
         summary="벽(축선·왼쪽 면·오른쪽 면)·통심선을 참조 평면에 나란히 맞춘다(평행 이동). 일회성 정렬이라 이후 평면을 옮겨도 따라가지 않는다(잠금은 다음 PR)",
         args=RefPlaneAlign, since="0.32", examples=[{"plane": F.RP1, "ids": [F.W1], "face": "left"}])
def refplane_align(ctx, a: RefPlaneAlign):
    pl = _plane(ctx, a.plane, "/plane")["params"]["line"]
    if len(set(a.ids)) != len(a.ids):
        raise DobimError("CONSTRAINT", "ids 에 같은 id 가 두 번 있다", path="/ids")
    ux, uy = RFP.unit(pl)
    nx, ny = -uy, ux
    plan = []
    for i, eid in enumerate(a.ids):
        r = ctx.st.el.get(eid)
        if r is None:
            raise DobimError("NOT_FOUND", f"요소를 찾을 수 없다: {eid}", path=f"/ids/{i}")
        if r["kind"] not in ("wall", "grid"):
            raise DobimError("CONSTRAINT", f"{r['kind']} 는 정렬 대상이 아니다: {eid}", path=f"/ids/{i}", hint="직선 벽·통심선만 맞춘다")
        ctx.authored(eid, r["kind"], what="평면에 정렬")
        p = r["params"]
        if "arc" in p:
            raise DobimError("CONSTRAINT", f"곡선(원호) 요소는 평면에 맞출 수 없다: {eid}", path=f"/ids/{i}")
        ln = p["axis"] if r["kind"] == "wall" else p["line"]
        off = 0.0
        if r["kind"] == "wall" and a.face != "axis":
            off = p["thickness"] / 2.0 * (1.0 if a.face == "left" else -1.0)
        gap = RFP.parallel_gap(pl, ln)
        if gap is None:
            raise DobimError("CONSTRAINT", f"평면과 평행하지 않다: {eid}", path=f"/ids/{i}", hint="평면과 0.006도 안으로 나란한 벽·통심선만 맞춘다")
        wx, wy = RFP.unit(ln)
        face_gap = gap + off * (wx * ux + wy * uy)   # 벽 왼쪽 법선(-wy, wx) 방향 오프셋의 평면 법선 쪽 성분 = 벽 방향·평면 방향(평행이라 ±1)
        plan.append((eid, r, -face_gap * nx, -face_gap * ny))
    out = []
    for eid, r, dx, dy in plan:
        p = dict(r["params"])
        key = "axis" if r["kind"] == "wall" else "line"
        x1, y1, x2, y2 = p[key]
        p[key] = [x1 + dx, y1 + dy, x2 + dx, y2 + dy]
        ctx.put_el(eid, dict(r, params=_after_move(r["kind"], p, eid)))
        out.append({"id": eid, "dx": round(dx, 6) + 0.0, "dy": round(dy, 6) + 0.0})
    return {"plane": a.plane, "aligned": out}


def _after_move(kind: str, p: dict, eid: str) -> dict:
    why = K.row_params_error(kind, p)
    if why:
        raise DobimError("CONSTRAINT", f"{kind} {eid} 가 올바르지 않게 된다: {why}", path="/ids")
    return p


# ---------------------------------------------------------------- 솔리드를 평면에 놓기·떼기
class HostArgs(A):
    plane: Id = Field(description="놓을 참조 평면")
    ids: Annotated[list[Id], Field(min_length=1, max_length=200)] = Field(description="솔리드들(평면에 닿거나 가로질러야 한다). 평면이 움직이면 같이 움직인다")


@command("refplane.host", kind="mutation", risk="write", group="model.refplane",
         summary="솔리드를 참조 평면에 놓는다(host_plane). 이후 평면을 옮기면 솔리드가 따라가고, 솔리드는 평면에서 떨어지도록 옮길 수 없다",
         args=HostArgs, since="0.32", examples=[{"plane": F.RP1, "ids": [F.SO1]}])
def refplane_host(ctx, a: HostArgs):
    _plane(ctx, a.plane, "/plane")
    if len(set(a.ids)) != len(a.ids):
        raise DobimError("CONSTRAINT", "ids 에 같은 id 가 두 번 있다", path="/ids")
    for i, sid in enumerate(a.ids):
        r = ctx.st.el.get(sid)
        if r is None:
            raise DobimError("NOT_FOUND", f"요소를 찾을 수 없다: {sid}", path=f"/ids/{i}")
        if r["kind"] != "solid":
            raise DobimError("CONSTRAINT", f"{r['kind']} 는 평면에 놓을 수 없다: {sid}", path=f"/ids/{i}", hint="일반 솔리드(solid)만 놓는다")
        ctx.authored(sid, "solid", what="평면에 놓기")
        lv = ctx.rels_out("on_level", sid)
        check_touch(ctx, a.plane, r["params"], lv[0] if lv else None, f"/ids/{i}", f"솔리드 {sid}")
        ctx.put_el(sid, dict(r, params=dict(r["params"], host_plane=a.plane)))
    return {"plane": a.plane, "hosted": list(a.ids)}


class UnhostArgs(A):
    ids: Annotated[list[Id], Field(min_length=1, max_length=200)] = Field(description="평면에서 뗄 솔리드들(그 자리에 그대로 둔다)")


@command("refplane.unhost", kind="mutation", risk="write", group="model.refplane",
         summary="평면에 놓인 솔리드를 평면에서 뗀다(그 자리에 그대로 둔다)", args=UnhostArgs, since="0.32", examples=[{"ids": [F.SO1]}])
def refplane_unhost(ctx, a: UnhostArgs):
    out = []
    for i, sid in enumerate(a.ids):
        r = ctx.st.el.get(sid)
        if r is None or r["kind"] != "solid":
            raise DobimError("NOT_FOUND", f"솔리드를 찾을 수 없다: {sid}", path=f"/ids/{i}")
        ctx.authored(sid, "solid", what="평면에서 떼기")
        if "host_plane" in r["params"]:
            ctx.put_el(sid, dict(r, params={k: v for k, v in r["params"].items() if k != "host_plane"}))
            out.append(sid)
    return {"unhosted": out}


# ---------------------------------------------------------------- 작업 평면
class WorkPlaneSet(A):
    view: Id = Field(description="작업 평면을 정할 뷰(평면·단면·입면). 종속 뷰는 부모 뷰에서 정한다")
    plane: Id | None = Field(None, description="작업 평면: 레벨 id 또는 참조 평면 id. 평면 뷰에서 자기 레벨은 기본 작업 평면이라 키를 두지 않는다")
    clear: bool = Field(False, description="true 면 작업 평면을 푼다(plane 은 주지 않는다)")

    @model_validator(mode="after")
    def _one(self):
        if (self.plane is None) == (not self.clear):
            raise ValueError("plane 또는 clear 중 하나만 준다")
        return self


def _plane_info(ctx, v: str):
    """뷰의 현재 작업 평면 {"id", "kind", "name", "implicit"} 또는 None."""
    p = ctx.st.el[v]["params"]
    wp = p.get("workplane")
    if wp is not None and wp in ctx.st.el:
        r = ctx.st.el[wp]
        return {"id": wp, "kind": r["kind"], "name": r["params"]["name"], "implicit": False}
    if p["type"] == "plan" and p.get("level") in ctx.st.el and ctx.st.el[p["level"]]["kind"] == "level":
        lv = p["level"]
        return {"id": lv, "kind": "level", "name": ctx.st.el[lv]["params"]["name"], "implicit": True}
    return None


@command("workplane.set", kind="mutation", risk="write", group="model.refplane",
         summary="뷰의 현재 작업 평면 정하기(레벨 또는 참조 평면). solid.create 의 work_view 로 그 평면에 솔리드를 놓는다",
         args=WorkPlaneSet, since="0.32", examples=[{"view": F.V1, "plane": F.RP1}])
def workplane_set(ctx, a: WorkPlaneSet):
    vr = ctx.row(a.view, "view")
    p = dict(vr["params"])
    if "workplane" not in K.VIEW_OPTIONAL[p["type"]]:
        raise DobimError("CONSTRAINT", f"{p['type']} 뷰에는 작업 평면이 없다", path="/view")
    if "dependent_of" in p:
        raise DobimError("CONSTRAINT", f"이 뷰는 부모 뷰를 따른다: 작업 평면은 부모 뷰 {p['dependent_of']} 에서 정한다", path="/view",
                         hint="부모 뷰에 같은 커맨드를 쓰거나 view.dependent.detach 로 독립 뷰로 굳힌다")
    if a.clear:
        p.pop("workplane", None)
    else:
        t = ctx.st.el.get(a.plane)
        if t is None or t["kind"] not in ("level", "refplane"):
            raise DobimError("NOT_FOUND", f"레벨 또는 참조 평면을 찾을 수 없다: {a.plane}", path="/plane")
        if t["kind"] == "level" and p["type"] == "plan" and p.get("level") == a.plane:
            p.pop("workplane", None)   # 평면 뷰의 자기 레벨은 기본 작업 평면이다
        else:
            p["workplane"] = a.plane
    if p != vr["params"]:
        _viewchecked(p)
        ctx.put_el(a.view, dict(vr, params=p))
        from dobim_core import viewdep as VDP   # 종속 뷰는 부모의 설정을 따른다: 있으면 같은 트랜잭션에서 복사본을 다시 맞춘다
        VDP.sync(ctx, a.view)
    return {"view": a.view, "plane": _plane_info(ctx, a.view)}


def _viewchecked(p: dict) -> None:
    why = K.row_params_error("view", p)
    if why:
        raise DobimError("CONSTRAINT", f"뷰가 올바르지 않게 된다: {why}", path="/view")


class WorkPlaneGet(A):
    view: Id | None = Field(None, description="이 뷰의 작업 평면. 없으면 작업 평면을 따로 정한 뷰를 모두 돌려준다")


@command("workplane.get", kind="query", risk="read", group="model.refplane",
         summary="뷰의 현재 작업 평면(레벨·참조 평면, 평면 뷰 기본은 자기 레벨). view 를 빼면 작업 평면을 따로 정한 뷰 목록",
         args=WorkPlaneGet, idempotent=True, since="0.32", examples=[{"view": F.V1}, {}])
def workplane_get(ctx, a: WorkPlaneGet):
    if a.view is not None:
        ctx.row(a.view, "view")
        return {"view": a.view, "plane": _plane_info(ctx, a.view)}
    items = [{"view": v, "plane": _plane_info(ctx, v)} for v in sorted(ctx.st.by_kind.get("view", ())) if "workplane" in ctx.st.el[v]["params"]]
    return {"items": items[:500], "count": len(items), "truncated": len(items) > 500}
