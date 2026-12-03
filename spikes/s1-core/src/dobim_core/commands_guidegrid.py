# SPDX-License-Identifier: MPL-2.0
"""시트 안내 격자(가이드 그리드)·뷰포트 맞춤 커맨드 (W2 마흔세 번째 PR, DOC-03). 저장 규약·순수 계산은 guidegrid.py, 설계는 baseline.md 102절.

격자(프로젝트 전역 정의)
- guidegrid.create / set / delete / list   이름 있는 격자(간격·범위). 격자는 시트 출력(SVG·PDF·DXF·PNG)에 나오지 않는다(미리보기 sheet.image 의 guide_grid 선택 인자만 보여 준다).
- guidegrid.assign / unassign              격자를 시트에 지정·해제한다(한 번에 여러 시트). 시트 하나는 격자 하나만 쓴다.
뷰포트(시트 위 뷰 자리)
- sheet.viewport.set 의 snap          뷰포트 위치(at)를 시트의 안내 격자선에 붙인다(기본 끔). 틀의 왼쪽 위(frame) 또는 뷰 좌표 원점(origin)을 붙인다.
- sheet.viewport.align                같은 격자를 쓰는 다른 시트의 뷰포트와 뷰 좌표 원점이 시트 위 같은 자리에 오게 맞춘다.
모든 변경은 커맨드 로그에 남아 되돌리기·다시하기·병합·IFC 왕복(DoBIM_Defs)을 그대로 탄다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import guidegrid as GG
from dobim_core.commands import A, Id, Name, _fresh_id, command, row
from dobim_core.errors import DobimError

GridRef = Annotated[str, Field(min_length=1, max_length=64, description="안내 격자의 id(22자) 또는 이름")]
Spacing = Annotated[float, Field(allow_inf_nan=False, ge=GG.SPACING_MIN, le=GG.SPACING_MAX, description="간격(용지 mm)")]
Extent = Annotated[list[C.PaperMm], Field(min_length=4, max_length=4, description="격자 범위 [x0, y0, x1, y1](용지 mm, 왼쪽 위 -> 오른쪽 아래). 격자선의 기준점은 왼쪽 위다")]


# ================================================================ 도움
def _grids(st) -> dict:
    return {i: st.el[i] for i in st.by_kind.get("guidegrid", ())}


def _resolve(ctx, ref: str, path="/grid") -> str:
    """격자 id 또는 이름 -> 격자 id."""
    r = ctx.st.el.get(ref)
    if r is not None and r["kind"] == "guidegrid":
        return ref
    named = sorted(i for i, x in _grids(ctx.st).items() if x["params"]["name"] == ref)
    if not named:
        raise DobimError("NOT_FOUND", f"안내 격자가 없다: {ref}", path=path, hint="guidegrid.list 로 확인하세요")
    return named[0]


def users(st, gid: str) -> list[str]:
    """격자를 지정한 시트 id(정렬)."""
    return sorted(s for s in st.by_kind.get("sheet", ()) if st.el[s]["params"].get("guide_grid") == gid)


def _check(p: dict) -> dict:
    from dobim_core import kinds as K
    if (why := K.row_params_error("guidegrid", p)) is not None:
        raise DobimError("CONSTRAINT", f"안내 격자가 올바르지 않다: {why}", path="/spacing")
    return p


def _name_free(ctx, name: str, except_id=None) -> None:
    for i, x in _grids(ctx.st).items():
        if i != except_id and x["params"]["name"] == name:
            raise DobimError("CONSTRAINT", f"같은 이름의 안내 격자가 있다: {name}", path="/name", hint="guidegrid.set 으로 고치세요")


def _item(ctx, gid: str) -> dict:
    p = ctx.st.el[gid]["params"]
    sx, sy = GG.steps(p)
    return {"id": gid, "name": p["name"], "spacing": sx, "spacing_y": sy, "extent": p.get("extent"), "origin": list(GG.origin(p)), "sheets": users(ctx.st, gid)}


# ================================================================ 격자
class GridCreate(A):
    id: Id | None = Field(None, description="격자 id. 생략하면 새로 만든다")
    name: Name = Field(description="격자 이름(프로젝트에서 유일)")
    spacing: Spacing = Field(description="가로 간격(용지 mm). 세로 간격(spacing_y)을 따로 주지 않으면 세로도 같다")
    spacing_y: Spacing | None = Field(None, description="세로 간격(용지 mm). 생략하면 가로와 같다")
    extent: Extent | None = Field(None, description="격자 범위(용지 mm). 생략하면 시트의 도면 영역 전체(기준점 = 도면 영역 왼쪽 위, 용지 크기와 무관)")

    @model_validator(mode="after")
    def _ext(self):
        if self.extent is not None and not GG.extent_ok(list(self.extent)):
            raise ValueError("extent 는 [x0, y0, x1, y1] 이고 x0<x1, y0<y1 여야 한다")
        return self


@command("guidegrid.create", kind="mutation", risk="write", group="sheet.guide",
         summary="시트 안내 격자(이름·간격·범위)를 만든다. 시트마다 지정해 뷰포트를 격자선에 붙이거나 다른 시트의 뷰포트와 같은 자리에 맞춘다. 격자는 출력에 나오지 않는다",
         args=GridCreate, since="0.43",
         examples=[{"id": F.GG1, "name": "A3 격자 10", "spacing": 10}, {"name": "상세 격자", "spacing": 5, "spacing_y": 2.5, "extent": [20, 20, 300, 200]}])
def guidegrid_create(ctx, a: GridCreate):
    _name_free(ctx, a.name)
    if len(_grids(ctx.st)) >= GG.GRIDS_MAX:
        raise DobimError("CONSTRAINT", f"안내 격자는 {GG.GRIDS_MAX}개까지다", path="/name")
    p = _check(GG.stored(a.name, a.spacing, a.spacing_y, a.extent))
    _fresh_id(ctx, a, "guidegrid")
    ctx.put_el(a.id, row("guidegrid", "", "guide.grid", p))
    return {"id": a.id, "name": a.name, "spacing": p["spacing"], "spacing_y": GG.steps(p)[1], "extent": p.get("extent")}


class GridSet(A):
    forbid_null = True
    grid: GridRef
    name: Name | None = Field(None, description="새 이름(프로젝트에서 유일)")
    spacing: Spacing | None = Field(None, description="새 가로 간격(용지 mm)")
    spacing_y: Spacing | None = Field(None, description="새 세로 간격(용지 mm)")
    clear_spacing_y: bool = Field(False, description="참이면 세로 간격을 가로와 같게 되돌린다")
    extent: Extent | None = Field(None, description="새 격자 범위(용지 mm)")
    clear_extent: bool = Field(False, description="참이면 범위를 떼고 시트의 도면 영역 전체로 되돌린다")

    @model_validator(mode="after")
    def _any(self):
        if len(self.model_fields_set - {"grid"}) == 0 or (self.spacing_y is not None and self.clear_spacing_y) or (self.extent is not None and self.clear_extent):
            raise ValueError("바꿀 필드가 없거나 값과 해제(clear_*)를 함께 줬다")
        if self.extent is not None and not GG.extent_ok(list(self.extent)):
            raise ValueError("extent 는 [x0, y0, x1, y1] 이고 x0<x1, y0<y1 여야 한다")
        return self


@command("guidegrid.set", kind="mutation", risk="write", group="sheet.guide",
         summary="안내 격자의 이름·간격·범위를 바꾼다(같은 값이면 쓰지 않는다). 이미 놓은 뷰포트 위치는 그대로다: 다시 붙이려면 sheet.viewport.set 의 snap 을 쓴다",
         args=GridSet, since="0.43", examples=[{"grid": "A3 격자 10", "spacing": 5}])
def guidegrid_set(ctx, a: GridSet):
    gid = _resolve(ctx, a.grid)
    old = ctx.st.el[gid]["params"]
    name = old["name"] if a.name is None else a.name
    if a.name is not None:
        _name_free(ctx, name, gid)
    sx = old["spacing"] if a.spacing is None else a.spacing
    sy = (None if a.clear_spacing_y else a.spacing_y) if (a.spacing_y is not None or a.clear_spacing_y) else old.get("spacing_y")
    ext = None if a.clear_extent else (a.extent if a.extent is not None else old.get("extent"))
    p = _check(GG.stored(name, sx, sy, ext))
    if p == old:   # 같은 값: 아무것도 쓰지 않는다
        return {"id": gid, "changed": False, **{k: v for k, v in _item(ctx, gid).items() if k != "id"}}
    ctx.put_el(gid, dict(ctx.st.el[gid], params=p))
    return {"id": gid, "changed": True, **{k: v for k, v in _item(ctx, gid).items() if k != "id"}}


class GridDelete(A):
    grid: GridRef
    release: bool = Field(False, description="참이면 이 격자를 쓰는 시트의 지정을 풀고 지운다. 거짓이면 쓰는 시트가 있을 때 거절한다")


@command("guidegrid.delete", kind="mutation", risk="write", group="sheet.guide",
         summary="안내 격자를 지운다. 쓰는 시트가 있으면 거절하고, release 를 주면 그 시트들의 지정을 풀고 지운다(뷰포트 위치는 그대로 남는다)",
         args=GridDelete, since="0.43", examples=[{"grid": "A3 격자 10"}, {"grid": "A3 격자 10", "release": True}])
def guidegrid_delete(ctx, a: GridDelete):
    gid = _resolve(ctx, a.grid)
    used = users(ctx.st, gid)
    if used and not a.release:
        raise DobimError("CONSTRAINT", f"이 격자를 쓰는 시트가 {len(used)}장 있다", path="/grid",
                         hint="guidegrid.unassign 으로 시트의 지정을 풀거나, release: true 로 지정을 풀고 지우세요(뷰포트 위치는 그대로 남는다)",
                         details={"sheets": used[:20], "count": len(used)})
    for s in used:
        r = ctx.st.el[s]
        ctx.put_el(s, dict(r, params={k: v for k, v in r["params"].items() if k != "guide_grid"}))
    ctx.put_el(gid, None)
    return {"deleted": [gid], **({"released": used} if used else {})}


class GridList(A):
    pass


@command("guidegrid.list", kind="query", risk="read", group="sheet.guide",
         summary="안내 격자 목록(이름·간격·범위·기준점·지정한 시트)",
         args=GridList, idempotent=True, since="0.43", examples=[{}])
def guidegrid_list(ctx, a: GridList):
    ids = sorted(_grids(ctx.st), key=lambda i: (ctx.st.el[i]["params"]["name"], i))
    return {"items": [_item(ctx, i) for i in ids], "count": len(ids)}


# ================================================================ 시트 지정
class GridAssign(A):
    grid: GridRef
    sheets: Annotated[list[Id], Field(min_length=1, max_length=GG.SHEETS_MAX, description="격자를 지정할 시트 id(저장된 시트 정의). 같은 id 를 두 번 줄 수 없다")]

    @model_validator(mode="after")
    def _uniq(self):
        if len(set(self.sheets)) != len(self.sheets):
            raise ValueError("같은 시트를 두 번 줄 수 없다")
        return self


@command("guidegrid.assign", kind="mutation", risk="write", group="sheet.guide",
         summary="안내 격자를 시트 여러 장에 한 번에 지정한다(시트는 격자 하나만 쓴다: 이미 다른 격자를 쓰면 바꾼다). 뷰포트 위치는 건드리지 않는다",
         args=GridAssign, since="0.43", examples=[{"grid": "A3 격자 10", "sheets": [F.SH1]}])
def guidegrid_assign(ctx, a: GridAssign):
    gid = _resolve(ctx, a.grid)
    rows = {s: ctx.row(s, "sheet") for s in a.sheets}   # 없는 시트가 하나라도 있으면 아무것도 쓰기 전에 거절한다
    changed = []
    for s in a.sheets:
        r = rows[s]
        if r["params"].get("guide_grid") != gid:
            ctx.put_el(s, dict(r, params=dict(r["params"], guide_grid=gid)))
            changed.append(s)
    return {"grid": gid, "sheets": list(a.sheets), "changed": changed}


class GridUnassign(A):
    sheets: Annotated[list[Id], Field(min_length=1, max_length=GG.SHEETS_MAX, description="격자를 풀 시트 id(격자를 쓰지 않는 시트는 그대로 둔다)")]

    @model_validator(mode="after")
    def _uniq(self):
        if len(set(self.sheets)) != len(self.sheets):
            raise ValueError("같은 시트를 두 번 줄 수 없다")
        return self


@command("guidegrid.unassign", kind="mutation", risk="write", group="sheet.guide",
         summary="시트의 안내 격자 지정을 푼다(뷰포트 위치는 그대로 남는다)",
         args=GridUnassign, since="0.43", examples=[{"sheets": [F.SH1]}])
def guidegrid_unassign(ctx, a: GridUnassign):
    rows = {s: ctx.row(s, "sheet") for s in a.sheets}
    changed = []
    for s in a.sheets:
        r = rows[s]
        if "guide_grid" in r["params"]:
            ctx.put_el(s, dict(r, params={k: v for k, v in r["params"].items() if k != "guide_grid"}))
            changed.append(s)
    return {"sheets": list(a.sheets), "changed": changed}


# ================================================================ 뷰포트 붙이기·맞추기 (sheet.viewport.set 의 snap, sheet.viewport.align)
def sheet_grid(ctx, sheet_params: dict) -> dict:
    """시트가 쓰는 격자 params. 지정이 없거나 격자가 없으면(병합으로 끊긴 지정) CONSTRAINT."""
    gid = sheet_params.get("guide_grid")
    if gid is None:
        raise DobimError("CONSTRAINT", "이 시트에는 안내 격자가 지정돼 있지 않다", path="/id", hint="guidegrid.assign 으로 먼저 지정하세요")
    g = ctx.st.el.get(gid)
    if g is None or g["kind"] != "guidegrid":
        raise DobimError("CONSTRAINT", f"시트가 지정한 안내 격자가 없다: {gid}", path="/id", hint="guidegrid.assign 으로 다시 지정하세요")
    return g["params"]


def view_offset(ctx, vid: str) -> tuple[float, float]:
    """뷰포트 틀의 왼쪽 위에서 뷰 좌표 원점까지의 용지 거리(저장된 시트 정의가 내는 그림 기준)."""
    return GG.origin_offset(C._render_view(ctx, vid))


def _paper_pt(at, path="/at") -> list[float]:
    if not all(0.0 <= x <= 1200.0 for x in at):
        raise DobimError("CONSTRAINT", f"맞춘 위치 [{at[0]:g}, {at[1]:g}] 가 용지 좌표 범위(0~1200mm)를 벗어난다", path=path,
                         hint="안내 격자·기준 뷰포트 위치를 확인하세요")
    return [float(at[0]), float(at[1])]


def snap_viewport(ctx, sheet_params: dict, view: str, at, anchor: str):
    """뷰포트 위치 at 을 시트의 안내 격자선에 붙인다. anchor frame = 틀 왼쪽 위, origin = 뷰 좌표 원점. 반환: (새 at, 응답에 실을 정보)."""
    gp = sheet_grid(ctx, sheet_params)
    if anchor == "origin":
        dx, dy = view_offset(ctx, view)
        pt = GG.snap_point(gp, [at[0] + dx, at[1] + dy])
        new = [round(pt[0] - dx, 6), round(pt[1] - dy, 6)]
        info = {"anchor": "origin", "origin": pt, "offset": [round(dx, 6), round(dy, 6)]}
    else:
        new = GG.snap_point(gp, at)
        info = {"anchor": "frame"}
    info.update(grid=sheet_params["guide_grid"], from_at=[float(at[0]), float(at[1])], moved=[round(new[0] - at[0], 6), round(new[1] - at[1], 6)])
    return _paper_pt(new), info


GUIDE_COLOR = "#4aa3df"   # 미리보기 격자선 색
GUIDE_W = 0.1             # 미리보기 격자선 굵기(용지 mm)
GUIDE_DASH = (1.0, 1.0)


def draw_preview(ctx, sh, sheet_params: dict) -> None:
    """미리보기(sheet.image)에만 안내 격자선을 시트 그림 요소 맨 뒤에 겹쳐 그린다. 격자가 없으면 CONSTRAINT."""
    from dobim_core import sheet as SH
    gp = sheet_grid(ctx, sheet_params)
    area = (SH.OUTER + SH.PAD, SH.OUTER + SH.PAD, sh.w - SH.OUTER - SH.TB_W - SH.PAD, sh.h - SH.OUTER - SH.PAD)
    xs, ys, (x0, y0, x1, y1) = GG.lines(gp, area)
    sh.begin("guide-grid", **{"data-spacing": f"{GG.steps(gp)[0]:g}"})
    for x in xs:
        sh.line(x, y0, x, y1, GUIDE_W, GUIDE_COLOR, GUIDE_DASH)
    for y in ys:
        sh.line(x0, y, x1, y, GUIDE_W, GUIDE_COLOR, GUIDE_DASH)
    sh.end()


class ViewportAlign(A):
    id: Id = Field(description="맞출 뷰포트가 있는 저장된 시트 정의 id")
    view: Id = Field(description="이 시트에서 옮길 뷰(시트에 올린 뷰)")
    to_sheet: Id = Field(description="기준 시트 id(다른 시트: 같은 안내 격자를 지정한 시트여야 한다)")
    to_view: Id | None = Field(None, description="기준 시트의 기준 뷰. 생략하면 view 와 같은 뷰")
    same_scale: bool = Field(False, description="참이면 두 뷰의 축척이 다를 때 거절한다. 거짓이면 원점만 같은 자리에 오고 경고한다(다른 점은 축척 차이만큼 어긋난다)")


@command("sheet.viewport.align", kind="mutation", risk="write", group="sheet.guide",
         summary="같은 안내 격자를 쓰는 다른 시트의 뷰포트와 뷰 좌표 원점이 시트 위 같은 자리에 오게 뷰포트 위치를 맞춘다(평면은 모델 원점, 단면·입면은 s=0·z=0). 번호·제목은 그대로",
         args=ViewportAlign, since="0.43", examples=[{"id": F.SH2, "view": F.V1, "to_sheet": F.SH1}])
def sheet_viewport_align(ctx, a: ViewportAlign):
    from dobim_core import commands_sheet as CS
    from dobim_core import sheet as SH
    r = ctx.row(a.id, "sheet")
    p = dict(r["params"])
    rr = ctx.row(a.to_sheet, "sheet")
    rp = rr["params"]
    to_view = a.to_view or a.view
    if a.view not in p["views"]:
        raise DobimError("CONSTRAINT", "이 뷰는 시트에 없다(sheet.define 으로 먼저 올린다)", path="/view")
    if to_view not in rp["views"]:
        raise DobimError("CONSTRAINT", "기준 뷰가 기준 시트에 없다", path="/to_view")
    if a.id == a.to_sheet:
        raise DobimError("CONSTRAINT", "기준 시트는 다른 시트여야 한다(같은 시트 안의 뷰끼리는 원점을 겹칠 수 없다)", path="/to_sheet")
    sheet_grid(ctx, p)   # 두 시트 모두 격자를 지정해야 하고 같은 격자여야 한다
    sheet_grid(ctx, rp)
    if p["guide_grid"] != rp["guide_grid"]:
        raise DobimError("CONSTRAINT", "두 시트가 같은 안내 격자를 쓰지 않는다", path="/to_sheet", hint="guidegrid.assign 으로 같은 격자를 지정하세요",
                         details={"grid": p["guide_grid"], "ref_grid": rp["guide_grid"]})
    vp, rv = ctx.st.el[a.view]["params"], ctx.st.el[to_view]["params"]
    if vp["type"] != rv["type"]:
        raise DobimError("CONSTRAINT", f"뷰 종류가 다르다({vp['type']} 와 {rv['type']}): 같은 종류의 뷰끼리만 맞춘다(뷰 좌표 원점의 뜻이 다르다)", path="/to_view")
    mismatch = vp["scale"] != rv["scale"]
    if mismatch and a.same_scale:
        raise DobimError("CONSTRAINT", f"두 뷰의 축척이 다르다(1:{vp['scale']} 와 1:{rv['scale']})", path="/to_view", hint="same_scale 을 빼면 원점만 맞춘다")
    ref_vp = next((x for x in rp.get("viewports") or () if x["view"] == to_view), None)
    ref_auto = not (ref_vp and ref_vp.get("at"))
    if ref_auto:   # 기준 뷰포트가 자동 배치면 시트를 만들어 놓인 자리를 읽는다(소수 둘째 자리로 반올림된 값이다)
        sh, _ = C.build_sheet_for(ctx, CS._export_args(ctx, CS.SheetRender(id=a.to_sheet, path="align.svg")), a.to_sheet)
        pl = next(q for q in sh.placed if q["view"] == to_view)
        ref_at = [pl["x"], pl["y"]]
        ctx.warn("기준 뷰포트가 자동 배치라 놓인 자리(소수 둘째 자리 반올림)를 기준으로 맞췄다: sheet.viewport.set 으로 기준 뷰포트의 위치를 정해 두면 정확하다")
    else:
        ref_at = list(ref_vp["at"])
    rdx, rdy = view_offset(ctx, to_view)
    dx, dy = view_offset(ctx, a.view)
    origin = [ref_at[0] + rdx, ref_at[1] + rdy]
    new = _paper_pt([round(origin[0] - dx, 6), round(origin[1] - dy, 6)])
    if mismatch:
        ctx.warn(f"축척이 달라(1:{vp['scale']} 와 1:{rv['scale']}) 뷰 좌표 원점만 같은 자리에 맞췄다: 다른 점은 축척 차이만큼 어긋난다")
    # 맞춘 자리가 도면 영역을 벗어나면 시트를 낼 수 없다: 알린다(맞춤은 한다)
    cw, ch, *_ = SH._natural(C._render_view(ctx, a.view))
    pw, ph = SH.PAPERS[p["paper"]]
    ax0, ay0, ax1, ay1 = SH.OUTER + SH.PAD, SH.OUTER + SH.PAD, pw - SH.OUTER - SH.TB_W - SH.PAD, ph - SH.OUTER - SH.PAD
    if new[0] < ax0 - 1e-6 or new[1] < ay0 - 1e-6 or new[0] + cw > ax1 + 1e-6 or new[1] + ch + SH.CAP_H > ay1 + 1e-6:
        ctx.warn(f"맞춘 자리 [{new[0]:g}, {new[1]:g}] 의 뷰({cw:.0f}x{ch:.0f}mm, 제목 포함)가 {p['paper']} 시트의 도면 영역을 벗어나 시트를 낼 수 없다: 용지를 키우거나 뷰의 축척·크기를 바꾸세요")
    old = next((x for x in p.get("viewports") or () if x["view"] == a.view), None)
    cur = None if old is None else old.get("at")
    out = {"id": a.id, "view": a.view, "at": new, "to_sheet": a.to_sheet, "to_view": to_view, "ref_at": [float(ref_at[0]), float(ref_at[1])],
           "origin": [round(origin[0], 6), round(origin[1], 6)], "scale_mismatch": mismatch, "ref_auto": ref_auto, "grid": p["guide_grid"]}
    if cur is not None and [float(x) for x in cur] == new:   # 이미 같은 자리: 아무것도 쓰지 않는다
        return {**out, "changed": False}
    vps = [dict(x) for x in p.get("viewports") or ()]
    entry = dict(old or {"view": a.view}, at=new)
    if old is None:
        vps.append(entry)
    else:
        vps[[x["view"] for x in vps].index(a.view)] = entry
    p["viewports"] = vps
    ctx.put_el(a.id, dict(r, params=CS.stored_params(p)))
    return {**out, "changed": True}
