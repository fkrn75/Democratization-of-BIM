# SPDX-License-Identifier: MPL-2.0
"""상세 구성요소·반복 상세 커맨드(W2 마흔 번째 PR, ANN-14). 순수 규칙과 기하는 detailcomp.py, 설계는 baseline.md 99절.

유형(부품 모양을 한 번 정의)
- dcomp.type.create / from_draft / set / delete / list   이름 붙은 부품 유형. from_draft 는 뷰의 2D 작도 요소를 부품으로 거둔다. 유형을 고치면 놓인 곳이 모두 따라 바뀐다.
배치(2D 작도 행 dcomp·drep)
- dcomp.place    뷰의 한 점에 부품을 놓는다(회전·거울). 이동·복사·회전·대칭·삭제는 draft.* 가 그대로 한다.
- dcomp.repeat   경로(꺾은선)를 따라 부품을 되풀이해 놓는다(간격 고정·개수 고정·최대 간격·피치로 채우기).
- dcomp.set / list / explode   배치 값 바꾸기·목록·보통 2D 작도 요소로 풀기.
모든 변경은 커맨드 로그에 남아 되돌리기·다시하기·병합·IFC 왕복(DoBIM_Defs)을 그대로 탄다. 이 모듈은 ifcopenshell 을 import 하지 않는다."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import detailcomp as DCP
from dobim_core import drafting as DR
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core.commands import (A, Id, Name, _dec_cursor, _delete_one, _det_id, _enc_cursor, _fit, _fresh_id, _page, command, row)
from dobim_core.commands_draft import Angle, Color, DText, LayerName, Linetype, Pt, Pts, Weight, _bylayer, _check, _pts
from dobim_core.errors import DobimError

DCTYPES_MAX = 500          # 상세 구성요소 유형 수 상한
EXPLODE_MAX = 2000         # 한 번에 푸는 보통 2D 요소 수 상한
LIST_FIELDS_SHOWN = 100    # 목록 한 줄이 보여 주는 경로 점 수(전체는 pts 개수를 따로)
TypeRef = Annotated[str, Field(min_length=1, max_length=64, description="상세 구성요소 유형의 id(22자) 또는 이름")]
Spacing = Annotated[float, Field(allow_inf_nan=False, ge=K.DRAFT_SPACING_MIN, le=K.DRAFT_COORD_MAX, description="간격(뷰 mm)")]
Pitch = Annotated[float, Field(allow_inf_nan=False, gt=0, le=K.DRAFT_COORD_MAX, description="fill_available 로 이어 붙일 때의 피치(뷰 mm). 생략하면 부품의 x 폭")]


# ================================================================ 도움
def _types(st) -> dict:
    """{id: 행} (유형 요소)."""
    return {i: st.el[i] for i in st.by_kind.get("dctype", ())}


def _resolve(ctx, ref: str, path="/type") -> str:
    """유형 id 또는 이름 -> 유형 id."""
    r = ctx.st.el.get(ref)
    if r is not None and r["kind"] == "dctype":
        return ref
    named = sorted(i for i in ctx.st.by_kind.get("dctype", ()) if ctx.st.el[i]["params"]["name"] == ref)
    if not named:
        raise DobimError("NOT_FOUND", f"상세 구성요소 유형이 없다: {ref}", path=path, hint="dcomp.type.list 로 확인하세요")
    return named[0]


def _users(ctx, tid: str) -> list:
    """유형을 쓰는 배치 행 id(정렬)."""
    return sorted(i for i in ctx.st.by_kind.get("draft", ()) if ctx.st.el[i]["params"].get("dtype") == tid)


def _check_type(p: dict) -> dict:
    why = K.row_params_error("dctype", p)
    if why:
        raise DobimError("CONSTRAINT", f"상세 구성요소 유형이 올바르지 않다: {why}", path="/items")
    return p


def _check_repeat(p: dict, items, pitch, path="/path") -> int:
    """반복 상세 행 p 가 이 부품(items·pitch)으로 놓는 부품 수. 피치가 0 이거나 부품·그림 항목이 상한을 넘으면 거절한다."""
    pc = DCP.pitch_of(items, pitch)
    if p["layout"] == "fill_available" and pc <= DCP.EPS:
        raise DobimError("CONSTRAINT", "부품의 x 폭이 0 이라 fill_available 로 채울 수 없다", path=path, hint="유형에 pitch 를 정하세요(dcomp.type.set)")
    n = DCP.repeat_count(DCP.path_len(p["pts"]), p["layout"], p.get("spacing"), p.get("count"), pc)
    if n > DCP.REPEAT_MAX or n * len(items) > DCP.EXPANDED_MAX:
        raise DobimError("CONSTRAINT", f"반복 상세가 놓는 부품이 너무 많다({n}개 x 항목 {len(items)}개: 부품 {DCP.REPEAT_MAX}개·그림 항목 {DCP.EXPANDED_MAX}개 상한)",
                         path=path, hint="간격을 키우거나 경로를 줄이세요")
    return n


def _new_type_id(ctx, name: str) -> str:
    """이름에서 결정적으로 얻는 유형 id. 이름을 바꿔 id 가 이미 쓰이고 있으면 다음 후보를 쓴다."""
    for k in range(1, 50):
        tid = _det_id("dctype", name) if k == 1 else _det_id("dctype", name, str(k))
        if tid not in ctx.st.el:
            return tid
    raise DobimError("CONSTRAINT", "이 이름으로 쓸 수 있는 id 가 없다", path="/name")


# ================================================================ 유형 항목
class PartItem(A):
    shape: Literal["line", "polyline", "arc", "circle", "region", "text"] = Field(description="부품 항목의 모양(2D 작도 요소와 같은 규칙): line 선분, polyline 꺾은선, arc 호(중심·r·a0->a1 반시계), circle 원, region 채움 영역, text 문자")
    pts: Pts = Field(description="부품 좌표 점 목록([x,y] 삽입점 기준 뷰 mm). line 2개, polyline 2개 이상, region 3개 이상, arc·circle 중심 1개, text 기준점 1개")
    closed: bool = Field(False, description="polyline 만: 닫힌 꺾은선")
    r: Annotated[float, Field(allow_inf_nan=False, ge=0, le=K.DRAFT_COORD_MAX)] = Field(0.0, description="arc·circle 반지름")
    a0: Angle = Field(0.0, description="arc 시작각, text 회전각(도, 반시계)")
    a1: Angle = Field(0.0, description="arc 끝각(도, 반시계)")
    text: DText = Field("", description="text 의 글")
    size: Annotated[float, Field(allow_inf_nan=False, ge=0.5, le=100)] = Field(2.5, description="text 글 높이(용지 mm)")
    fill: Literal["none", "solid", "hatch", "cross"] = Field("none", description="region 채움")
    align: Literal["start", "middle", "end"] = Field("start", description="text 정렬")
    weight: Weight | None = Field(None, description="선굵기. 생략·bylayer = 배치 행·층 스타일을 따른다")
    linetype: Linetype | None = Field(None, description="선종류. 생략·bylayer = 배치 행·층 스타일을 따른다")
    color: Color | None = Field(None, description='색 "#rrggbb". 생략·bylayer = 배치 행·층 스타일을 따른다')


def _store_item(i: PartItem) -> dict:
    pts = _pts(i.pts)
    if i.shape == "region" and K.polygon_area2(pts) < 0:   # 경계는 반시계로 저장한다(2D 작도 영역과 같은 규칙)
        pts = pts[::-1]
    return {"shape": i.shape, "pts": pts, "closed": i.closed, "r": float(i.r), "a0": float(i.a0), "a1": float(i.a1), "text": i.text, "size": float(i.size),
            "fill": i.fill, "align": i.align, "weight": _bylayer(i.weight), "linetype": _bylayer(i.linetype), "color": _bylayer(i.color)}


Items = Annotated[list[PartItem], Field(min_length=1, max_length=DCP.ITEMS_MAX, description="부품 항목 목록(그리는 순서)")]
_BRICK = [{"shape": "polyline", "pts": [[0, 0], [215, 0], [215, 65], [0, 65]], "closed": True},
          {"shape": "line", "pts": [[0, 32.5], [215, 32.5]], "linetype": "dashed"}]


# ================================================================ 유형
class TypeCreate(A):
    name: Name = Field(description="유형 이름(프로젝트에서 유일)")
    items: Items
    pitch: Pitch | None = None


@command("dcomp.type.create", kind="mutation", risk="write", group="detail",
         summary="상세 구성요소 유형을 만든다(부품 모양을 한 번 정의: 선·폴리선·호·원·영역·문자). 놓은 곳은 유형을 고치면 모두 따라 바뀐다",
         args=TypeCreate, since="0.40",
         examples=[{"name": "벽돌", "items": _BRICK, "pitch": 225}, {"name": "기호", "items": [{"shape": "circle", "pts": [[0, 0]], "r": 50}]}])
def dcomp_type_create(ctx, a: TypeCreate):
    types = _types(ctx.st)
    if any(r["params"]["name"] == a.name for r in types.values()):
        raise DobimError("CONSTRAINT", f"같은 이름의 상세 구성요소 유형이 있다: {a.name}", path="/name", hint="dcomp.type.set 으로 고치세요")
    if len(types) >= DCTYPES_MAX:
        raise DobimError("CONSTRAINT", f"상세 구성요소 유형은 {DCTYPES_MAX}개까지다", path="/name")
    p = {"name": a.name, "items": [_store_item(i) for i in a.items], **({"pitch": float(a.pitch)} if a.pitch is not None else {})}
    _check_type(p)
    tid = _new_type_id(ctx, a.name)
    if ctx.external_def(tid):
        ctx.warn("가져온 파일에 이 id 의 상세 구성요소 유형 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
    ctx.put_el(tid, row("dctype", "", "detail.component", p))
    return {"id": tid, "name": a.name, "items": len(p["items"])}


class TypeFromDraft(A):
    name: Name = Field(description="새 유형 이름")
    ids: Annotated[list[Id], Field(min_length=1, max_length=DCP.ITEMS_MAX, description="부품으로 거둘 2D 작도 요소 id(한 뷰 안, 선·폴리선·호·원·영역·문자만)")]
    origin: Pt = Field(description="부품의 삽입점(뷰 좌표). 요소 좌표에서 이 점을 빼 부품 좌표로 둔다")
    pitch: Pitch | None = None


@command("dcomp.type.from_draft", kind="mutation", risk="write", group="detail",
         summary="뷰의 2D 작도 요소를 부품으로 거두어 상세 구성요소 유형을 만든다(원본 요소는 그대로 둔다)",
         args=TypeFromDraft, since="0.40", examples=[{"name": "표시선", "ids": [F.DR1], "origin": [0, -1500]}])
def dcomp_type_from_draft(ctx, a: TypeFromDraft):
    if len(set(a.ids)) != len(a.ids):
        raise DobimError("CONSTRAINT", "같은 id 가 두 번 있다", path="/ids")
    views = set()
    items = []
    for i in sorted(a.ids):
        r = ctx.st.el.get(i)
        if r is None or r["kind"] != "draft":
            raise DobimError("NOT_FOUND", f"2D 작도 요소를 찾을 수 없다: {i}", path="/ids")
        p = r["params"]
        if p["shape"] not in DCP.ITEM_SHAPES:
            raise DobimError("CONSTRAINT", f"{p['shape']} 는 부품이 될 수 없다(선·폴리선·호·원·영역·문자만)", path="/ids")
        views.add(p["view"])
        items.append({k: p[k] for k in DCP.ITEM_KEYS if k != "pts"} | {"pts": [[round(x - a.origin[0], 6), round(y - a.origin[1], 6)] for x, y in p["pts"]]})
    if len(views) > 1:
        raise DobimError("CONSTRAINT", "한 뷰 안의 요소만 거둘 수 있다", path="/ids")
    types = _types(ctx.st)
    if any(r["params"]["name"] == a.name for r in types.values()):
        raise DobimError("CONSTRAINT", f"같은 이름의 상세 구성요소 유형이 있다: {a.name}", path="/name")
    if len(types) >= DCTYPES_MAX:
        raise DobimError("CONSTRAINT", f"상세 구성요소 유형은 {DCTYPES_MAX}개까지다", path="/name")
    p = {"name": a.name, "items": items, **({"pitch": float(a.pitch)} if a.pitch is not None else {})}
    _check_type(p)
    tid = _new_type_id(ctx, a.name)
    ctx.put_el(tid, row("dctype", "", "detail.component", p))
    return {"id": tid, "name": a.name, "items": len(items)}


class TypeSet(A):
    forbid_null = True
    type: TypeRef
    name: Name | None = Field(None, description="새 이름(프로젝트에서 유일)")
    items: Items | None = Field(None, description="새 부품 항목 목록(통째로 바꾼다)")
    pitch: Pitch | None = None
    clear_pitch: bool = Field(False, description="참이면 pitch 를 떼고 부품의 x 폭을 쓴다")

    @model_validator(mode="after")
    def _any(self):
        if len(self.model_fields_set - {"type"}) == 0 or (self.pitch is not None and self.clear_pitch):
            raise ValueError("바꿀 필드가 없거나 pitch 와 clear_pitch 를 함께 줬다")
        return self


@command("dcomp.type.set", kind="mutation", risk="write", group="detail",
         summary="상세 구성요소 유형의 이름·부품 항목·피치를 바꾼다. 이 유형을 놓은 배치(dcomp)와 반복 상세(drep)가 모두 따라 바뀐다",
         args=TypeSet, since="0.40", examples=[{"type": "벽돌", "pitch": 230}])
def dcomp_type_set(ctx, a: TypeSet):
    tid = _resolve(ctx, a.type)
    r = ctx.st.el[tid]
    p = dict(r["params"])
    if a.name is not None:
        if any(i != tid and x["params"]["name"] == a.name for i, x in _types(ctx.st).items()):
            raise DobimError("CONSTRAINT", f"같은 이름의 상세 구성요소 유형이 있다: {a.name}", path="/name")
        p["name"] = a.name
    if a.items is not None:
        p["items"] = [_store_item(i) for i in a.items]
    if a.pitch is not None:
        p["pitch"] = float(a.pitch)
    if a.clear_pitch:
        p.pop("pitch", None)
    _check_type(p)
    touched = _users(ctx, tid)
    for u in touched:   # 이 유형을 쓰는 반복 상세는 바뀐 부품으로도 상한 안이어야 한다(하나라도 어기면 전체 거절)
        up = ctx.st.el[u]["params"]
        if up["shape"] == "drep":
            _check_repeat(up, p["items"], p.get("pitch"), path="/items")
    ctx.put_el(tid, dict(r, params=p))
    return {"id": tid, "name": p["name"], "items": len(p["items"]), "placements": len(touched)}


class TypeDelete(A):
    type: TypeRef


@command("dcomp.type.delete", kind="mutation", risk="write", group="detail",
         summary="상세 구성요소 유형을 지운다(놓은 배치가 없을 때만)",
         args=TypeDelete, since="0.40", examples=[{"type": "기호"}])
def dcomp_type_delete(ctx, a: TypeDelete):
    tid = _resolve(ctx, a.type)
    users = _users(ctx, tid)
    if users:
        raise DobimError("CONSTRAINT", f"이 유형을 놓은 배치가 {len(users)}개 있다", path="/type",
                         hint="배치를 draft.delete 로 지우거나 dcomp.explode 로 보통 2D 요소로 푼 뒤 지우세요", details={"placements": users[:10], "count": len(users)})
    ctx.put_el(tid, None)
    return {"deleted": [tid]}


class TypeList(A):
    limit: int = Field(100, ge=1, le=500, description="최대 개수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


def _type_item(ctx, tid, uses):
    p = ctx.st.el[tid]["params"]
    n = uses.get(tid, {"dcomp": 0, "drep": 0})
    pc = DCP.pitch_of(p["items"], p.get("pitch"))
    return {"id": tid, "name": p["name"], "items": len(p["items"]), "bbox": [round(v, 3) for v in DCP.bbox(p["items"])],
            "pitch": p.get("pitch"), "pitch_effective": round(pc, 3), "placements": n["dcomp"], "repeats": n["drep"]}


@command("dcomp.type.list", kind="query", risk="read", group="detail",
         summary="상세 구성요소 유형 목록(항목 수·부품 범위·피치·쓰이는 배치 수)",
         args=TypeList, idempotent=True, examples=[{}, {"limit": 5}])
def dcomp_type_list(ctx, a: TypeList):
    uses: dict = {}
    for i in ctx.st.by_kind.get("draft", ()):
        up = ctx.st.el[i]["params"]
        if "dtype" in up:
            uses.setdefault(up["dtype"], {"dcomp": 0, "drep": 0})[up["shape"]] += 1
    ids = sorted(_types(ctx.st), key=lambda t: (ctx.st.el[t]["params"]["name"], t))
    after = _dec_cursor(a.cursor, "id")
    start = 0 if after is None else next((k for k, e in enumerate(ids) if e == after), -1) + 1
    window = [_type_item(ctx, t, uses) for t in ids[start:start + a.limit]]
    items, cut = _fit(window, cursor_of=lambda k: _enc_cursor(window[k]["id"]))
    nxt = _enc_cursor(items[-1]["id"]) if items and start + len(items) < len(ids) else None
    return {"items": items, "page": _page(nxt, len(ids), cut)}


# ================================================================ 배치
class Style(A):
    layer: LayerName = Field(DR.DEFAULT_LAYER, description="2D 작도 층(층 스타일이 부품 항목의 기본 선굵기·선종류·색을 정한다)")
    weight: Weight | None = Field(None, description="부품 항목에 선굵기가 없을 때 쓸 선굵기. 생략·bylayer = 층 스타일")
    linetype: Linetype | None = Field(None, description="부품 항목에 선종류가 없을 때 쓸 선종류")
    color: Color | None = Field(None, description='부품 항목에 색이 없을 때 쓸 색 "#rrggbb"')
    group: Name | None = Field(None, description="상세 그룹 이름(draft.group 과 같다)")
    name: Name | None = None


def _base_row(a, view: str, shape: str, pts, ang: float, mirror: bool, tid: str, nid: str) -> dict:
    return {"name": a.name or f"DR-{nid[-6:]}", "view": view, "shape": shape, "pts": pts, "closed": False, "r": 0.0, "a0": float(ang), "a1": 0.0, "text": "",
            "size": 2.5, "off": 0.0, "fill": "none", "align": "start", "layer": a.layer, "weight": _bylayer(a.weight), "linetype": _bylayer(a.linetype),
            "color": _bylayer(a.color), "group": a.group, "dtype": tid, "mirror": bool(mirror)}


class Place(Style):
    id: Id | None = None
    type: TypeRef
    view: Id = Field(description="놓을 뷰(평면·단면·입면·배치도·제도 뷰). 상세 구성요소는 이 뷰에만 보인다")
    at: Pt = Field(description="삽입점(뷰 좌표 mm). 부품 좌표 (0,0) 이 놓인다")
    angle: Angle = Field(0.0, description="회전각(도, 반시계)")
    mirror: bool = Field(False, description="참이면 부품의 x 를 뒤집어(거울) 놓는다. 문자는 뒤집히지 않는다")


@command("dcomp.place", kind="mutation", risk="write", group="detail",
         summary="뷰의 한 점에 상세 구성요소를 놓는다(회전·거울). 유형을 고치면 따라 바뀌고, 이동·복사·회전·대칭·삭제는 draft.* 가 한다",
         args=Place, since="0.40",
         examples=[{"type": "기호", "view": F.V1, "at": [1000, 500], "angle": 45}, {"type": "벽돌", "view": F.V1, "at": [0, 0], "mirror": True, "layer": "A-DETAIL"}])
def dcomp_place(ctx, a: Place):
    tid = _resolve(ctx, a.type)
    _fresh_id(ctx, a, "draft")
    ctx.row(a.view, "view")
    p = _base_row(a, a.view, "dcomp", _pts([a.at]), a.angle, a.mirror, tid, a.id)
    _check(ctx, p, "/at")
    ctx.put_el(a.id, row("draft", "", "draft.basic", p))
    ctx.rel("annot_of", a.id, a.view, True)
    return {"id": a.id, "type": tid, "view": a.view, "items": len(ctx.st.el[tid]["params"]["items"])}


class Repeat(Style):
    id: Id | None = None
    type: TypeRef
    view: Id = Field(description="놓을 뷰")
    path: Pts = Field(min_length=2, description="경로 꺾은선([x,y] 뷰 mm, 2개 이상). 부품은 진행 방향으로 돌려 놓는다(꺾임점에서는 들어오는 선분 방향)")
    layout: Literal["fixed_distance", "fixed_number", "maximum_spacing", "fill_available"] = Field(
        description="fixed_distance 시작점에서 spacing 마다, fixed_number 양 끝을 포함해 count 개를 같은 간격으로, maximum_spacing 양 끝을 포함해 간격이 spacing 을 넘지 않게 같은 간격으로, "
                    "fill_available 부품 피치(유형 pitch, 없으면 부품 x 폭)로 이어 붙여 완전히 드는 만큼")
    spacing: Spacing | None = Field(None, description="fixed_distance·maximum_spacing 의 간격(뷰 mm)")
    count: Annotated[int, Field(ge=2, le=DCP.REPEAT_MAX, description="fixed_number 의 개수")] | None = None
    angle: Angle = Field(0.0, description="경로 방향에 더하는 회전각(도, 반시계)")
    mirror: bool = Field(False, description="참이면 부품의 x 를 뒤집는다")

    @model_validator(mode="after")
    def _by_layout(self):
        need_sp = self.layout in ("fixed_distance", "maximum_spacing")
        if need_sp != (self.spacing is not None):
            raise ValueError("spacing 은 fixed_distance·maximum_spacing 배치에만, 그리고 그 배치에는 반드시 준다")
        if (self.layout == "fixed_number") != (self.count is not None):
            raise ValueError("count 는 fixed_number 배치에만, 그리고 그 배치에는 반드시 준다")
        return self


def _layout_keys(layout, spacing, count) -> dict:
    return {"layout": layout, **({"spacing": float(spacing)} if spacing is not None else {}), **({"count": int(count)} if count is not None else {})}


@command("dcomp.repeat", kind="mutation", risk="write", group="detail",
         summary="경로를 따라 상세 구성요소를 되풀이해 놓는다(반복 상세: 간격 고정·개수 고정·최대 간격·피치로 채우기). 부품은 경로 방향으로 돌아간다",
         args=Repeat, since="0.40",
         examples=[{"type": "벽돌", "view": F.V1, "path": [[0, 0], [2250, 0]], "layout": "fill_available"},
                   {"type": "기호", "view": F.V1, "path": [[0, 0], [1000, 0], [1000, 1000]], "layout": "fixed_distance", "spacing": 250}])
def dcomp_repeat(ctx, a: Repeat):
    tid = _resolve(ctx, a.type)
    _fresh_id(ctx, a, "draft")
    ctx.row(a.view, "view")
    p = {**_base_row(a, a.view, "drep", _pts(a.path), a.angle, a.mirror, tid, a.id), **_layout_keys(a.layout, a.spacing, a.count)}
    _check(ctx, p, "/path")
    ty = ctx.st.el[tid]["params"]
    n = _check_repeat(p, ty["items"], ty.get("pitch"))
    if n == 0:
        ctx.warn("경로가 부품 피치보다 짧아 놓이는 부품이 없다")
    ctx.put_el(a.id, row("draft", "", "draft.basic", p))
    ctx.rel("annot_of", a.id, a.view, True)
    return {"id": a.id, "type": tid, "view": a.view, "placements": n}


class DSet(A):
    forbid_null = True
    id: Id
    type: TypeRef | None = Field(None, description="다른 유형으로 바꾼다")
    at: Pt | None = Field(None, description="dcomp 만: 삽입점")
    path: Pts | None = Field(None, min_length=2, description="drep 만: 경로")
    angle: Angle | None = None
    mirror: bool | None = None
    layout: Literal["fixed_distance", "fixed_number", "maximum_spacing", "fill_available"] | None = Field(None, description="drep 만: 배치 방식(바꾸면 spacing·count 를 그 방식에 맞게 함께 준다)")
    spacing: Spacing | None = None
    count: Annotated[int, Field(ge=2, le=DCP.REPEAT_MAX)] | None = None
    layer: LayerName | None = None
    weight: Weight | None = None
    linetype: Linetype | None = None
    color: Color | None = None
    group: Annotated[str, Field(max_length=64)] | None = Field(None, description="상세 그룹 이름. 빈 문자열이면 뗀다")
    name: Name | None = None

    @model_validator(mode="after")
    def _any(self):
        if len(self.model_fields_set - {"id"}) == 0:
            raise ValueError("바꿀 필드가 하나도 없다")
        return self


@command("dcomp.set", kind="mutation", risk="write", group="detail",
         summary="상세 구성요소 배치(dcomp)·반복 상세(drep)의 유형·위치·경로·회전·거울·배치 방식·층·스타일·이름을 바꾼다",
         args=DSet, since="0.40", examples=[{"id": F.DR1, "angle": 90}])
def dcomp_set(ctx, a: DSet):
    r = ctx.st.el.get(a.id)
    if r is None or r["kind"] != "draft" or r["params"]["shape"] not in ("dcomp", "drep"):
        raise DobimError("NOT_FOUND", f"상세 구성요소 배치를 찾을 수 없다: {a.id}", path="/id", hint="dcomp.list 로 확인하세요")
    p = dict(r["params"])
    shape = p["shape"]
    if a.type is not None:
        p["dtype"] = _resolve(ctx, a.type)
    if a.at is not None:
        if shape != "dcomp":
            raise DobimError("CONSTRAINT", "at 는 dcomp 만 바꾼다(반복 상세는 path)", path="/at")
        p["pts"] = _pts([a.at])
    if a.path is not None:
        if shape != "drep":
            raise DobimError("CONSTRAINT", "path 는 drep 만 바꾼다(배치는 at)", path="/path")
        p["pts"] = _pts(a.path)
    if shape == "dcomp" and any(v is not None for v in (a.layout, a.spacing, a.count)):
        raise DobimError("CONSTRAINT", "layout·spacing·count 는 반복 상세(drep)만 쓴다", path="/layout")
    if shape == "drep" and any(v is not None for v in (a.layout, a.spacing, a.count)):
        lay = a.layout or p["layout"]
        if a.layout is not None:   # 방식이 바뀌면 옛 간격·개수는 버리고 새로 준 것만 둔다
            p = {k: v for k, v in p.items() if k not in ("spacing", "count")}
            p.update(_layout_keys(lay, a.spacing, a.count))
        else:
            p.update({k: v for k, v in (("spacing", a.spacing), ("count", a.count)) if v is not None})
            p["layout"] = lay
    if a.angle is not None:
        p["a0"] = float(a.angle)
    if a.mirror is not None:
        p["mirror"] = a.mirror
    for k in ("layer", "name"):
        if getattr(a, k) is not None:
            p[k] = getattr(a, k)
    for k in ("weight", "linetype", "color"):
        if getattr(a, k) is not None:
            p[k] = _bylayer(getattr(a, k))
    if a.group is not None:
        p["group"] = a.group or None
    _check(ctx, p, "/" + sorted(a.model_fields_set - {"id"})[0])
    ty = ctx.st.el[p["dtype"]]["params"]
    n = _check_repeat(p, ty["items"], ty.get("pitch")) if shape == "drep" else 1
    ctx.put_el(a.id, dict(r, params=p))
    return {"id": a.id, "placements": n}


class DList(A):
    view: Id | None = None
    type: TypeRef | None = None
    limit: int = Field(100, ge=1, le=1000, description="최대 개수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


def _list_item(ctx, i):
    p = ctx.st.el[i]["params"]
    ty = ctx.st.el.get(p["dtype"])
    tp = ty["params"] if ty is not None else None
    out = {"id": i, "name": p["name"], "shape": p["shape"], "view": p["view"], "type": p["dtype"], "type_name": tp["name"] if tp else None,
           "angle": p["a0"], "mirror": p["mirror"], "layer": p["layer"]}
    if p["shape"] == "dcomp":
        out["at"] = p["pts"][0]
        out["placements"] = 1 if tp else 0
    else:
        out["path"] = p["pts"][:LIST_FIELDS_SHOWN]
        out["path_points"] = len(p["pts"])
        out.update({k: p[k] for k in ("layout", "spacing", "count") if k in p})
        out["placements"] = DCP.repeat_n(p, tp["items"], tp.get("pitch")) if tp else 0
    for k in ("group", "weight", "linetype", "color"):
        if p[k] is not None:
            out[k] = p[k]
    return out


@command("dcomp.list", kind="query", risk="read", group="detail",
         summary="상세 구성요소 배치(dcomp)·반복 상세(drep) 목록(뷰·유형으로 거르기, 놓이는 부품 수)",
         args=DList, idempotent=True, examples=[{}, {"view": F.V1, "limit": 5}])
def dcomp_list(ctx, a: DList):
    tid = _resolve(ctx, a.type) if a.type is not None else None
    after = _dec_cursor(a.cursor, "id")
    ids = sorted(i for i in ctx.st.by_kind.get("draft", ())
                 if ctx.st.el[i]["params"]["shape"] in ("dcomp", "drep") and (a.view is None or ctx.st.el[i]["params"]["view"] == a.view)
                 and (tid is None or ctx.st.el[i]["params"]["dtype"] == tid))
    start = 0 if after is None else next((k for k, e in enumerate(ids) if e > after), len(ids))
    window = [_list_item(ctx, i) for i in ids[start:start + a.limit]]
    items, cut = _fit(window, cursor_of=lambda k: _enc_cursor(window[k]["id"]))
    nxt = _enc_cursor(items[-1]["id"]) if items and start + len(items) < len(ids) else None
    return {"items": items, "page": _page(nxt, len(ids), cut)}


class Explode(A):
    ids: Annotated[list[Id], Field(min_length=1, max_length=50, description="풀 배치(dcomp·drep) id")]


@command("dcomp.explode", kind="mutation", risk="write", group="detail",
         summary="상세 구성요소 배치·반복 상세를 보통 2D 작도 요소로 푼다(유형과의 연결을 끊는다: 그 자리 모양만 남는다)",
         args=Explode, since="0.40", examples=[{"ids": [F.DR1]}])
def dcomp_explode(ctx, a: Explode):
    if len(set(a.ids)) != len(a.ids):
        raise DobimError("CONSTRAINT", "같은 id 가 두 번 있다", path="/ids")
    plan = []
    total = 0
    for i in sorted(a.ids):
        r = ctx.st.el.get(i)
        if r is None or r["kind"] != "draft" or r["params"]["shape"] not in ("dcomp", "drep"):
            raise DobimError("NOT_FOUND", f"상세 구성요소 배치를 찾을 수 없다: {i}", path="/ids")
        ty = ctx.st.el.get(r["params"]["dtype"])
        if ty is None:
            raise DobimError("CONSTRAINT", f"유형이 없는 배치는 풀 수 없다: {i}", path="/ids")
        rows = DCP.expand(r["params"], ty["params"]["items"], ty["params"].get("pitch"))
        total += len(rows)
        plan.append((i, r, rows))
    if total > EXPLODE_MAX:
        raise DobimError("CONSTRAINT", f"풀면 2D 요소가 {total}개가 된다(한 번에 {EXPLODE_MAX}개까지)", path="/ids", hint="배치를 나눠 푸세요")
    made = []
    for i, r, rows in plan:
        grp = r["params"]["group"]
        _delete_one(ctx, i)
        for q in rows:
            nid = ctx.new_id("draft")
            q = {**q, "group": grp, "name": f"DR-{nid[-6:]}"}
            _check(ctx, q, "/ids")
            ctx.put_el(nid, row("draft", "", "draft.basic", q))
            ctx.rel("annot_of", nid, q["view"], True)
            made.append(nid)
    return {"exploded": sorted(a.ids), "ids": made}
