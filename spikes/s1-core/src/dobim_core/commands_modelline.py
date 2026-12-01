# SPDX-License-Identifier: MPL-2.0
"""모델 선·모델 문자 커맨드 (W2 서른세 번째 PR, ARC-45).

modelline.create / set / move / delete / list : 3D 모델에 속한 선(선분·3점 원호·꺾은선). 작업 평면(레벨의 수평 평면, 참조 평면의 수직 평면, 뷰의 현재 작업 평면)
                                                  위에 그리고, 선 스타일(굵기 등급·선종류)을 가진다. 모든 뷰에 보인다(뷰 하나에만 속한 상세 선 draft.* 와 다르다).
modeltext.create / set / move / delete / list : 작업 평면 위의 3D 글자(글·글자 높이·깊이(두께)·정렬·재료). 3D 몸체는 외곽 상자다(baseline.md 92.4).
복사·회전·대칭은 element.copy·rotate·mirror 가 한다(EDIT_KINDS). 평면(참조 평면)에 놓인 요소는 평면을 바꾸는 커맨드가 같은 트랜잭션에서 같은 강체 변환으로 옮긴다
(commands_refplane.follow: 솔리드와 같은 규약, baseline.md 91.4), 평면에서 1mm 넘게 떨어지게 옮기는 것은 거절한다.
좌표: 입력은 평면 좌표다 — 레벨 평면은 [x, y](높이는 offset), 참조 평면은 [평면 선분 시작점에서 잰 길이 u, 레벨 위 높이 z]. 저장은 세계 좌표 [x, y, z(레벨 기준)]다.
저장: kind "modelline"·"modeltext" 비 IFC 의도 요소(DoBIM_Defs 로 왕복). 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from math import atan2, degrees
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from dobim_core import commands as C
from dobim_core import commands_refplane as CRP
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import modelgeom as MG
from dobim_core import refplanes as RFP
from dobim_core.commands import A, GridCoord, Id, Name, command, row
from dobim_core.errors import DobimError

MODEL_MAX = 5000        # 종류별 요소 수 상한
Pt2 = Annotated[list[GridCoord], Field(min_length=2, max_length=2, description="평면 좌표 [a, b]: 레벨 평면이면 [x, y] mm, 참조 평면이면 [평면 시작점에서 잰 길이, 레벨 위 높이] mm")]
Weight = Literal["thin", "fine", "medium"]
Linetype = Literal["continuous", "dashed", "hidden", "center", "dashdot", "dotted"]
TText = Annotated[str, Field(min_length=1, max_length=MG.TEXT_MAX), AfterValidator(C._text_ok)]
Align = Literal["left", "center", "right"]
_STYLE = {"weight": "굵기 등급: thin 0.09·fine 0.18·medium 0.25mm(용지). 더 굵거나 색이 필요하면 view.vg.set category=modelline 재정의",
          "linetype": "선종류(마디는 용지 mm: draft 와 같다)"}
_LABEL = {"modelline": "모델 선", "modeltext": "모델 문자"}


# ---------------------------------------------------------------- 도우미
def _checked(kind: str, p: dict, path: str = "/pts") -> dict:
    why = K.row_params_error(kind, p)
    if why:
        raise DobimError("CONSTRAINT", f"{_LABEL[kind]}이 올바르지 않다: {why}", path=path)
    return p


def _frame(ctx, host):
    """놓인 참조 평면의 좌표계 (시작 x, 시작 y, 단위 방향 ux, uy) 또는 None(레벨 수평 평면·평면이 사라진 고아)."""
    r = ctx.st.el.get(host) if host is not None else None
    if r is None or r["kind"] != "refplane":
        return None
    ln = r["params"]["line"]
    ux, uy = RFP.unit(ln)
    return (float(ln[0]), float(ln[1]), ux, uy)


def _world(frame, u: float, v: float, z: float) -> list:
    if frame is None:
        return [float(u), float(v), float(z)]
    x0, y0, ux, uy = frame
    return [round(x0 + u * ux, 6) + 0.0, round(y0 + u * uy, 6) + 0.0, float(v)]


def _plane_pt(frame, q) -> list:
    """세계 점 -> 평면 좌표(_world 의 반대)."""
    if frame is None:
        return [float(q[0]), float(q[1])]
    x0, y0, ux, uy = frame
    return [round((q[0] - x0) * ux + (q[1] - y0) * uy, 6) + 0.0, float(q[2])]


def _plane_deg(frame) -> float:
    return round(degrees(atan2(frame[3], frame[2])) % 360.0, 6) % 360.0


def _level_ok(ctx, lv: str, what: str) -> None:
    ctx.authored(lv, "level", what=what)


def _host_of(ctx, a_host, a_view, level):
    """만들 때의 놓일 참조 평면 id(레벨 평면이면 None). 둘 다 없으면 레벨 평면이다."""
    if a_host is None and a_view is None:
        return None
    return CRP.resolve_host(ctx, a_host, a_view, level)


def _cap(ctx, kind: str) -> None:
    if len(ctx.st.by_kind.get(kind, ())) >= MODEL_MAX:
        raise DobimError("CONSTRAINT", f"{_LABEL[kind]}은 {MODEL_MAX}개까지다", path="/id")


def _page_of(ctx, items: list, a):
    after = C._dec_cursor(a.cursor, "name")
    start = 0 if after is None else next((k for k, b in enumerate(items) if b["id"] > after), len(items))
    page = items[start:start + a.limit]
    out, cut = C._fit(page, cursor_of=lambda k: C._enc_cursor(page[k]["id"]))
    more = start + len(out) < len(items)
    return {"items": out, "page": C._page(C._enc_cursor(items[start + len(out) - 1]["id"]) if more and out else None, len(items), cut)}


def _round_pts(pts) -> list:
    return [[round(x, 6) + 0.0, round(y, 6) + 0.0, round(z, 6) + 0.0] for x, y, z in pts]


# ================================================================ 모델 선
class ModelLineCreate(A):
    id: Id | None = None
    name: Name | None = Field(None, description="이름(유일하지 않아도 된다). 없으면 ML-<id 끝 6자>")
    level: Id = Field(description="소속 레벨: 높이의 기준(z 는 레벨 위 높이)이고 소속이다. 레벨 평면이면 선이 놓인 평면이기도 하다")
    host_plane: Id | None = Field(None, description="놓을 참조 평면(refplane.create): 선이 그 수직 평면 위에 놓이고 평면을 옮기면 따라간다")
    work_view: Id | None = Field(None, description="이 뷰의 현재 작업 평면(workplane.set)에 놓는다(host_plane 과 함께 줄 수 없다). 작업 평면이 레벨이면 level 과 같아야 한다")
    shape: Literal["line", "arc", "polyline"] = Field("line", description="line 선분(점 2), arc 호(시작·호 위의 한 점·끝, 점 3), polyline 꺾은선(점 2~256, closed 로 닫기)")
    pts: Annotated[list[Pt2], Field(min_length=2, max_length=MG.PTS_MAX)]
    closed: bool = Field(False, description="polyline 만: 닫는다(3점 이상)")
    offset: GridCoord = Field(0.0, description="레벨 평면의 높이(레벨 위 mm). 참조 평면에는 쓰지 않는다(평면 좌표의 두 번째 값이 높이다)")
    weight: Weight = Field("fine", description=_STYLE["weight"])
    linetype: Linetype = Field("continuous", description=_STYLE["linetype"])


@command("modelline.create", kind="mutation", risk="write", group="model.modelline",
         summary="모델 선 만들기: 작업 평면(레벨·참조 평면·뷰의 작업 평면) 위의 선분·호·꺾은선. 모든 뷰에 보이고 선 스타일(굵기·선종류)을 가진다",
         args=ModelLineCreate, since="0.33",
         examples=[{"id": F.ML1, "level": F.LV1, "shape": "polyline", "pts": [[500, 500], [2500, 500], [2500, 1500]], "weight": "medium", "linetype": "dashed"}])
def modelline_create(ctx, a: ModelLineCreate):
    _cap(ctx, "modelline")
    C._fresh_id(ctx, a, "modelline")
    _level_ok(ctx, a.level, "모델 선")
    host = _host_of(ctx, a.host_plane, a.work_view, a.level)
    if host is not None and a.offset != 0.0:
        raise DobimError("CONSTRAINT", "offset 은 레벨 평면에만 쓴다(참조 평면은 좌표의 두 번째 값이 높이다)", path="/offset")
    frame = _frame(ctx, host)
    p = {"name": a.name or f"ML-{a.id[-6:]}", "shape": a.shape, "pts": _round_pts([_world(frame, q[0], q[1], a.offset) for q in a.pts]),
         "level": a.level, "weight": a.weight, "linetype": a.linetype}
    if a.closed:
        p["closed"] = True
    if host is not None:
        p["host_plane"] = host
    _checked("modelline", p)
    if host is not None:
        CRP.check_touch(ctx, host, p, a.level, "/host_plane", "모델 선")
    ctx.put_el(a.id, row("modelline", "", "model.line", p))
    ctx.rel("on_level", a.id, a.level, True)
    return {"id": a.id, **({"host_plane": host} if host is not None else {})}


class ModelLineSet(A):
    forbid_null = True
    id: Id
    name: Name | None = None
    shape: Literal["line", "arc", "polyline"] | None = Field(None, description="모양을 바꾸면 pts 도 함께 준다")
    pts: Annotated[list[Pt2], Field(min_length=2, max_length=MG.PTS_MAX)] | None = Field(None, description="새 점(지금 놓인 평면의 평면 좌표). 평면은 바꾸지 않는다(다른 평면에 그리려면 새로 만든다)")
    closed: bool | None = None
    offset: GridCoord | None = Field(None, description="레벨 평면의 높이를 바꾼다(참조 평면에 놓인 선에는 쓰지 않는다)")
    weight: Weight | None = None
    linetype: Linetype | None = None

    @model_validator(mode="after")
    def _any(self):
        if len(self.model_fields_set - {"id"}) == 0:
            raise ValueError("바꿀 필드가 하나도 없다")
        if self.shape is not None and self.pts is None:
            raise ValueError("shape 를 바꾸면 pts 도 함께 준다")
        return self


@command("modelline.set", kind="mutation", risk="write", group="model.modelline",
         summary="모델 선의 이름·점·모양·높이·선 스타일 고치기(놓인 평면은 그대로)", args=ModelLineSet, since="0.33",
         examples=[{"id": F.ML1, "weight": "thin", "linetype": "continuous"}])
def modelline_set(ctx, a: ModelLineSet):
    r = ctx.authored(a.id, "modelline", what="모델 선")
    old = r["params"]
    p = dict(old)
    host = old.get("host_plane")
    frame = _frame(ctx, host)
    if a.offset is not None and frame is not None:
        raise DobimError("CONSTRAINT", "offset 은 레벨 평면에 놓인 선에만 쓴다", path="/offset")
    if a.pts is not None:
        z = a.offset if a.offset is not None else float(old["pts"][0][2])
        p["pts"] = _round_pts([_world(frame, q[0], q[1], z) for q in a.pts])
    elif a.offset is not None:
        p["pts"] = [[q[0], q[1], float(a.offset)] for q in old["pts"]]
    if a.shape is not None:
        p["shape"] = a.shape
    if a.closed is not None:
        if a.closed:
            p["closed"] = True
        else:
            p.pop("closed", None)
    elif p["shape"] != "polyline":
        p.pop("closed", None)
    for k in ("name", "weight", "linetype"):
        if getattr(a, k) is not None:
            p[k] = getattr(a, k)
    if p == old:
        return {"id": a.id, "changed": False}
    _checked("modelline", p, "/" + sorted(a.model_fields_set - {"id"})[0])
    if host is not None and host in ctx.st.el and "pts" in p and p["pts"] != old["pts"]:
        CRP.check_touch(ctx, host, p, ctx.rels_out("on_level", a.id)[0], "/pts", "모델 선")
    ctx.put_el(a.id, dict(r, params=p))
    return {"id": a.id, "changed": True}


class ModelMove(A):
    ids: Annotated[list[Id], Field(min_length=1, max_length=200)]
    dx: Annotated[float, Field(allow_inf_nan=False, ge=-1e7, le=1e7)] = 0.0
    dy: Annotated[float, Field(allow_inf_nan=False, ge=-1e7, le=1e7)] = 0.0
    dz: Annotated[float, Field(allow_inf_nan=False, ge=-1e7, le=1e7)] = 0.0

    @model_validator(mode="after")
    def _nonzero(self):
        if self.dx == 0.0 and self.dy == 0.0 and self.dz == 0.0:
            raise ValueError("dx·dy·dz 가 모두 0 이다")
        return self


def _move_all(ctx, a: ModelMove, kind: str) -> dict:
    if len(set(a.ids)) != len(a.ids):
        raise DobimError("CONSTRAINT", "ids 에 같은 id 가 두 번 있다", path="/ids")
    plan = []
    for i, eid in enumerate(a.ids):
        r = ctx.st.el.get(eid)
        if r is None or r["kind"] != kind:
            raise DobimError("NOT_FOUND", f"{_LABEL[kind]}을 찾을 수 없다: {eid}", path=f"/ids/{i}")
        ctx.authored(eid, kind, what=f"{_LABEL[kind]} 이동")
        p = r["params"]
        if kind == "modelline":
            q = dict(p, pts=[[round(x + a.dx, 6) + 0.0, round(y + a.dy, 6) + 0.0, round(z + a.dz, 6) + 0.0] for x, y, z in p["pts"]])
        else:
            q = dict(p, pos=[round(p["pos"][0] + a.dx, 6) + 0.0, round(p["pos"][1] + a.dy, 6) + 0.0, round(p["pos"][2] + a.dz, 6) + 0.0])
        _checked(kind, q, f"/ids/{i}")
        if q.get("host_plane") is not None:   # 평면에 놓인 요소는 평면을 따라 미끄러질 수는 있어도 평면에서 떨어지게 옮길 수 없다
            CRP.check_hosted_row(ctx, eid, q)
        plan.append((eid, r, q))
    for eid, r, q in plan:
        ctx.put_el(eid, dict(r, params=q))
    return {"ids": list(a.ids)}


@command("modelline.move", kind="mutation", risk="write", group="model.modelline",
         summary="모델 선을 평행 이동한다(dx, dy, dz). 참조 평면에 놓인 선은 평면을 따라서만 미끄러진다(평면에서 떨어지게 옮기면 거절)",
         args=ModelMove, since="0.33", examples=[{"ids": [F.ML1], "dx": 300, "dy": 200}])
def modelline_move(ctx, a: ModelMove):
    return _move_all(ctx, a, "modelline")


def _delete_model(ctx, eid: str, kind: str) -> dict:
    r = ctx.st.el.get(eid)
    if r is None or r["kind"] != kind:
        raise DobimError("NOT_FOUND", f"{_LABEL[kind]}을 찾을 수 없다: {eid}", path="/id")
    ctx.authored(eid, kind, what=f"{_LABEL[kind]} 삭제")
    C._delete_one(ctx, eid)
    return {"deleted": [eid]}


@command("modelline.delete", kind="mutation", risk="write", group="model.modelline", summary="모델 선 지우기", args=C.IdArg, since="0.33", examples=[{"id": F.ML1}])
def modelline_delete(ctx, a: C.IdArg):
    return _delete_model(ctx, a.id, "modelline")


class ModelList(A):
    level: Id | None = Field(None, description="이 레벨의 요소만")
    host_plane: Id | None = Field(None, description="이 참조 평면에 놓인 요소만")
    limit: int = Field(200, ge=1, le=5000, description="최대 개수")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


def _length(p: dict) -> float:
    return round(MG.path_length(p), 3)


@command("modelline.list", kind="query", risk="read", group="model.modelline",
         summary="모델 선 목록(이름·모양·소속 레벨·놓인 평면·평면 좌표 점·길이·선 스타일). level·host_plane 으로 거른다",
         args=ModelList, idempotent=True, since="0.33", examples=[{}, {"limit": 5}])
def modelline_list(ctx, a: ModelList):
    items = []
    for eid in sorted(ctx.st.by_kind.get("modelline", ())):
        p = ctx.st.el[eid]["params"]
        if (a.level is not None and p["level"] != a.level) or (a.host_plane is not None and p.get("host_plane") != a.host_plane):
            continue
        frame = _frame(ctx, p.get("host_plane"))
        e = {"id": eid, "name": p["name"], "shape": p["shape"], "level": p["level"], "plane": p.get("host_plane", "level"),
             "pts": [_plane_pt(frame, q) for q in p["pts"]], "length": _length(p), "weight": p["weight"], "linetype": p["linetype"]}
        if frame is None:
            e["z"] = p["pts"][0][2]
        if p.get("closed"):
            e["closed"] = True
        items.append(e)
    return _page_of(ctx, items, a)


# ================================================================ 모델 문자
class ModelTextCreate(A):
    id: Id | None = None
    name: Name | None = Field(None, description="이름(유일하지 않아도 된다). 없으면 MT-<id 끝 6자>")
    level: Id = Field(description="소속 레벨: 높이의 기준이고 소속이다. 레벨 평면이면 글자가 누워 놓이는 평면이기도 하다")
    host_plane: Id | None = Field(None, description="놓을 참조 평면: 글자가 그 수직 평면에 서고(평면 방향으로 읽는다) 평면을 옮기면 따라간다")
    work_view: Id | None = Field(None, description="이 뷰의 현재 작업 평면(workplane.set)에 놓는다(host_plane 과 함께 줄 수 없다)")
    text: TText = Field(description="글(한 줄, 제어 문자 없음, 최대 255자)")
    at: Pt2 = Field(description="글줄 기준점(정렬 align 이 가리키는 밑선의 점)의 평면 좌표")
    offset: GridCoord = Field(0.0, description="레벨 평면의 높이(레벨 위 mm). 참조 평면에는 쓰지 않는다")
    angle: Annotated[float, Field(allow_inf_nan=False, ge=-360, le=360)] | None = Field(None, description="레벨 평면의 읽는 방향(도, 반시계, 0 = +x). 참조 평면에서는 쓰지 않는다(평면 방향으로 읽는다)")
    reverse: bool = Field(False, description="참조 평면에서 평면 진행 방향의 반대로 읽는다(정면이 반대쪽이 된다)")
    height: Annotated[float, Field(allow_inf_nan=False, ge=MG.HEIGHT_MIN, le=MG.HEIGHT_MAX)] = Field(250.0, description="글자 높이(mm)")
    depth: Annotated[float, Field(allow_inf_nan=False, ge=MG.DEPTH_MIN, le=MG.DEPTH_MAX)] = Field(20.0, description="깊이(두께, mm): 작업 평면에서 정면 쪽으로 쌓인다")
    align: Align = Field("left", description="글줄 정렬: 기준점이 글줄의 왼쪽 끝·가운데·오른쪽 끝")
    material: Name | None = Field(None, description="재료 이름 표기(외관은 material.define 이 같은 이름으로 입힌다)")


def _text_params(a, level: str, host, frame, name: str) -> dict:
    if host is not None:
        if a.angle is not None:
            raise DobimError("CONSTRAINT", "참조 평면의 글자는 평면 방향으로 읽는다: angle 대신 reverse 를 쓴다", path="/angle")
        if a.offset != 0.0:
            raise DobimError("CONSTRAINT", "offset 은 레벨 평면에만 쓴다(참조 평면은 at 의 두 번째 값이 높이다)", path="/offset")
        angle = (_plane_deg(frame) + (180.0 if a.reverse else 0.0)) % 360.0
    else:
        if a.reverse:
            raise DobimError("CONSTRAINT", "reverse 는 참조 평면의 글자에만 쓴다", path="/reverse")
        angle = (a.angle or 0.0) % 360.0
    p = {"name": name, "text": a.text, "pos": _world(frame, a.at[0], a.at[1], a.offset), "angle": round(angle, 6) % 360.0, "height": float(a.height),
         "depth": float(a.depth), "align": a.align, "level": level}
    if host is not None:
        p["vertical"] = True
        p["host_plane"] = host
    if a.material is not None:
        p["material"] = a.material
    return p


@command("modeltext.create", kind="mutation", risk="write", group="model.modelline",
         summary="모델 문자 만들기: 작업 평면(레벨·참조 평면·뷰의 작업 평면) 위의 3D 글자(글·글자 높이·깊이·정렬·재료). 3D 몸체는 외곽 상자, 도면은 상자 외곽선과 읽히는 글",
         args=ModelTextCreate, since="0.33",
         examples=[{"id": F.MT1, "level": F.LV1, "text": "기계실", "at": [1500, 1500], "height": 300, "depth": 30, "align": "center", "material": "스테인리스"}])
def modeltext_create(ctx, a: ModelTextCreate):
    _cap(ctx, "modeltext")
    C._fresh_id(ctx, a, "modeltext")
    _level_ok(ctx, a.level, "모델 문자")
    host = _host_of(ctx, a.host_plane, a.work_view, a.level)
    frame = _frame(ctx, host)
    p = _text_params(a, a.level, host, frame, a.name or f"MT-{a.id[-6:]}")
    _checked("modeltext", p, "/text")
    if host is not None:
        CRP.check_touch(ctx, host, p, a.level, "/host_plane", "모델 문자")
    ctx.put_el(a.id, row("modeltext", "", "model.text", p))
    ctx.rel("on_level", a.id, a.level, True)
    return {"id": a.id, "width": round(MG.text_width(a.text, a.height), 3), **({"host_plane": host} if host is not None else {})}


class ModelTextSet(A):
    forbid_null = True
    id: Id
    name: Name | None = None
    text: TText | None = None
    at: Pt2 | None = Field(None, description="새 글줄 기준점(지금 놓인 평면의 평면 좌표)")
    offset: GridCoord | None = Field(None, description="레벨 평면의 높이를 바꾼다(참조 평면의 글자에는 쓰지 않는다)")
    angle: Annotated[float, Field(allow_inf_nan=False, ge=-360, le=360)] | None = Field(None, description="레벨 평면의 읽는 방향(도). 참조 평면의 글자에는 쓰지 않는다")
    reverse: bool | None = Field(None, description="참조 평면의 글자: 평면 진행 방향의 반대로 읽는다/되돌린다")
    height: Annotated[float, Field(allow_inf_nan=False, ge=MG.HEIGHT_MIN, le=MG.HEIGHT_MAX)] | None = None
    depth: Annotated[float, Field(allow_inf_nan=False, ge=MG.DEPTH_MIN, le=MG.DEPTH_MAX)] | None = None
    align: Align | None = None
    material: Name | None = None
    clear_material: bool = Field(False, description="true 면 재료 표기를 뗀다")

    @model_validator(mode="after")
    def _any(self):
        if len(self.model_fields_set - {"id"}) == 0:
            raise ValueError("바꿀 필드가 하나도 없다")
        if self.material is not None and self.clear_material:
            raise ValueError("material 과 clear_material 는 함께 줄 수 없다")
        return self


@command("modeltext.set", kind="mutation", risk="write", group="model.modelline",
         summary="모델 문자의 이름·글·기준점·읽는 방향·글자 높이·깊이·정렬·재료 고치기(놓인 평면은 그대로)", args=ModelTextSet, since="0.33",
         examples=[{"id": F.MT1, "text": "기계실 B", "height": 350}])
def modeltext_set(ctx, a: ModelTextSet):
    r = ctx.authored(a.id, "modeltext", what="모델 문자")
    old = r["params"]
    p = dict(old)
    host = old.get("host_plane")
    frame = _frame(ctx, host)
    vertical = bool(old.get("vertical"))
    if vertical and (a.angle is not None or a.offset is not None):
        raise DobimError("CONSTRAINT", "수직 평면 글자에는 angle·offset 을 쓰지 않는다(읽는 방향은 평면 방향, 높이는 at 의 두 번째 값)", path="/angle" if a.angle is not None else "/offset")
    if not vertical and a.reverse is not None:
        raise DobimError("CONSTRAINT", "reverse 는 참조 평면의 글자에만 쓴다", path="/reverse")
    if a.at is not None:
        if vertical and frame is None:
            raise DobimError("CONSTRAINT", "놓인 평면이 없는 수직 글자는 at 대신 modeltext.move 로 옮긴다", path="/at")
        z = a.offset if a.offset is not None else float(old["pos"][2])
        p["pos"] = _world(frame, a.at[0], a.at[1], z)
    elif a.offset is not None:
        p["pos"] = [old["pos"][0], old["pos"][1], float(a.offset)]
    if a.angle is not None:
        p["angle"] = round(a.angle % 360.0, 6) % 360.0
    if a.reverse is not None and frame is not None:
        p["angle"] = round((_plane_deg(frame) + (180.0 if a.reverse else 0.0)) % 360.0, 6) % 360.0
    for k in ("name", "text", "height", "depth", "align", "material"):
        if getattr(a, k) is not None:
            p[k] = float(getattr(a, k)) if k in ("height", "depth") else getattr(a, k)
    if a.clear_material:
        p.pop("material", None)
    if p == old:
        return {"id": a.id, "changed": False}
    _checked("modeltext", p, "/" + sorted(a.model_fields_set - {"id"})[0])
    if host is not None and host in ctx.st.el:   # 평면에 놓인 글자는 바뀐 뒤에도 평면에 놓여 있어야 한다(기준점·크기·깊이가 바뀌면 상자가 달라진다)
        CRP.check_touch(ctx, host, p, ctx.rels_out("on_level", a.id)[0], "/at", "모델 문자")
    ctx.put_el(a.id, dict(r, params=p))
    return {"id": a.id, "changed": True, "width": round(MG.text_width(p["text"], p["height"]), 3)}


@command("modeltext.move", kind="mutation", risk="write", group="model.modelline",
         summary="모델 문자를 평행 이동한다(dx, dy, dz). 참조 평면에 놓인 글자는 평면을 따라서만 미끄러진다(평면에서 떨어지게 옮기면 거절)",
         args=ModelMove, since="0.33", examples=[{"ids": [F.MT1], "dx": 400}])
def modeltext_move(ctx, a: ModelMove):
    return _move_all(ctx, a, "modeltext")


@command("modeltext.delete", kind="mutation", risk="write", group="model.modelline", summary="모델 문자 지우기", args=C.IdArg, since="0.33", examples=[{"id": F.MT1}])
def modeltext_delete(ctx, a: C.IdArg):
    return _delete_model(ctx, a.id, "modeltext")


@command("modeltext.list", kind="query", risk="read", group="model.modelline",
         summary="모델 문자 목록(글·소속 레벨·놓인 평면·평면 좌표 기준점·읽는 방향·글자 높이·깊이·정렬·재료·글 너비와 외곽 상자 꼭짓점). level·host_plane 으로 거른다",
         args=ModelList, idempotent=True, since="0.33", examples=[{}, {"limit": 5}])
def modeltext_list(ctx, a: ModelList):
    items = []
    for eid in sorted(ctx.st.by_kind.get("modeltext", ())):
        p = ctx.st.el[eid]["params"]
        if (a.level is not None and p["level"] != a.level) or (a.host_plane is not None and p.get("host_plane") != a.host_plane):
            continue
        frame = _frame(ctx, p.get("host_plane"))
        lv = ctx.st.el.get(p["level"])
        elev = float(lv["params"]["elevation"]) if lv is not None and lv["kind"] == "level" else 0.0
        e = {"id": eid, "name": p["name"], "text": p["text"], "level": p["level"], "plane": p.get("host_plane", "level"),
             "at": _plane_pt(frame, p["pos"]), "angle": p["angle"],
             "height": p["height"], "depth": p["depth"], "align": p["align"], "vertical": bool(p.get("vertical")),
             "width": round(MG.text_width(p["text"], p["height"]), 3), "box": [[q[0], q[1], round(q[2] + elev, 6)] for q in MG.text_box(p)]}
        if "material" in p:
            e["material"] = p["material"]
        if frame is None:
            e["z"] = p["pos"][2]
        items.append(e)
    return _page_of(ctx, items, a)
