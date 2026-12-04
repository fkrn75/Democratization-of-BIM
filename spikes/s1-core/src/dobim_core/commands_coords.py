# SPDX-License-Identifier: MPL-2.0
"""공유 좌표·기준점 커맨드 (W2 마흔다섯 번째 PR, COL-06). 저장 규약·좌표 변환은 coords.py, IFC 에 싣는 일은 ifc_georef.py, 설계는 baseline.md 104절.

- coords.get        지금 공유 좌표 설정(내부 원점의 동·북·고도, 진북 각, 좌표계 이름)과 진북 방향·좌표축 방향
- coords.set        설정을 바꾸거나(reset 이면 기본으로) 되돌린다. 요소의 내부 좌표와 모든 계산은 바뀌지 않는다
- coords.transform  내부 좌표 <-> 공유 좌표 변환 질의(점 목록)
설정은 비 IFC 의도 요소(pcoords, 프로젝트당 하나)로 저장하고 기본(모두 0)이면 행이 없다. IFC4 내보내기는 IfcMapConversion·IfcProjectedCRS·TrueNorth·IfcSite.RefElevation 에도 싣는다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import coords as PC
from dobim_core.commands import A, command, row
from dobim_core.errors import DobimError

Mm = Annotated[float, Field(allow_inf_nan=False, ge=-PC.LIMIT["east"], le=PC.LIMIT["east"])]
Angle = Annotated[float, Field(allow_inf_nan=False, ge=-PC.LIMIT["north_angle"], le=PC.LIMIT["north_angle"])]
POINTS_MAX = 1000


def _current(ctx) -> dict | None:
    r = ctx.st.el.get(PC.ID)
    return None if r is None else r["params"]


def _clean(v: float, nd: int = 6) -> float:
    return round(v, nd) + 0.0   # -0.0 을 0.0 으로


def _view(params, ctx=None) -> dict:
    """설정의 보기. true_north = 진북의 내부 좌표 방향(단위 벡터), east_axis = 공유 좌표 동 방향의 내부 좌표 방향."""
    e = PC.effective(params)
    c, s = PC.axes(e["north_angle"])
    tn = PC.true_north(e["north_angle"])
    return {"east": e["east"], "north": e["north"], "elevation": e["elevation"], "north_angle": e["north_angle"], "crs": e["crs"],
            "default": params is None, "id": PC.ID if params is not None else None,
            "true_north": [_clean(tn[0], 9), _clean(tn[1], 9)], "east_axis": [_clean(c, 9), _clean(-s, 9)]}


class CoordsGet(A):
    pass


@command("coords.get", kind="query", risk="read", group="project.coords",
         summary="공유 좌표 설정: 내부 원점(0,0,0)의 공유 좌표(동·북·고도 mm), 진북 각(도, 내부 +y 에서 시계방향), 좌표계 이름과 진북·동쪽 방향. 설정하지 않았으면 모두 0(내부 좌표 = 공유 좌표)",
         args=CoordsGet, idempotent=True, since="0.45", examples=[{}])
def coords_get(ctx, a: CoordsGet):
    # external = 가져온 파일에 외부 IfcMapConversion 이 있어 DoBIM 이 건드리지 않는다(coords.set 거절, 내보내기에서 그대로 남는다)
    return {**_view(_current(ctx)), "external": bool(ctx.eng.has_base and ctx.eng.ifc.georef_foreign())}


class CoordsSet(A):
    forbid_null = True
    east: Mm | None = Field(None, description="내부 원점의 공유 좌표 동쪽 값 E mm(IfcMapConversion.Eastings). 생략하면 그대로")
    north: Mm | None = Field(None, description="내부 원점의 공유 좌표 북쪽 값 N mm(IfcMapConversion.Northings). 생략하면 그대로")
    elevation: Mm | None = Field(None, description="내부 원점(z=0)의 공유 고도 mm(IfcMapConversion.OrthogonalHeight). 생략하면 그대로")
    north_angle: Angle | None = Field(None, description="진북이 내부 +y 에서 시계방향으로 몇 도 돌아 있는가(-360~360, 대지 site.north_angle 과 같은 규약. IfcGeometricRepresentationContext.TrueNorth 와 IfcMapConversion 의 X 축 방향이 된다). 생략하면 그대로")
    crs: Annotated[str, Field(min_length=0, max_length=PC.CRS_MAX)] | None = Field(None, description=f"좌표계 이름(IfcProjectedCRS.Name, 예: EPSG:5186, 1~{PC.CRS_MAX}자). 빈 글자는 이름을 지운다. 생략하면 그대로")
    reset: bool = Field(False, description="참이면 모든 값을 기본(0·이름 없음)으로 되돌린다. 다른 필드와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _check(self):
        change = any(v is not None for v in (self.east, self.north, self.elevation, self.north_angle, self.crs))
        if self.reset:
            if change:
                raise ValueError("reset 은 다른 필드와 함께 줄 수 없다")
            return self
        if not change:
            raise ValueError("바꿀 필드가 하나도 없다(east·north·elevation·north_angle·crs 중 하나, 또는 reset)")
        if self.crs and not PC.crs_ok(self.crs):
            raise ValueError("crs 는 앞뒤 공백·제어 문자가 없는 글이어야 한다")
        return self


@command("coords.set", kind="mutation", risk="write", group="project.coords",
         summary="공유 좌표를 바꾼다: 내부 원점의 공유 좌표(동·북·고도 mm)·진북 각·좌표계 이름(reset 이면 기본으로). 요소의 내부 좌표와 계산은 바뀌지 않고, 좌표 기호(대지에 측량점이 없을 때)와 IFC 내보내기가 이 값을 쓴다",
         args=CoordsSet, since="0.45",
         examples=[{"east": 210000000.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": 12.5, "crs": "EPSG:5186"}, {"reset": True}])
def coords_set(ctx, a: CoordsSet):
    old = _current(ctx)
    if a.reset:
        vals = dict(PC.DEFAULT)
    else:
        vals = PC.effective(old)
        for k in ("east", "north", "elevation", "north_angle"):
            if getattr(a, k) is not None:
                vals[k] = getattr(a, k)
        if a.crs is not None:
            vals["crs"] = a.crs or None
    new = PC.params_of(vals)
    if new == old:   # 같은 설정: 아무것도 쓰지 않는다
        return {"changed": False, **_view(new)}
    if new is not None:
        why = PC.params_error(new)
        if why:
            raise DobimError("CONSTRAINT", f"공유 좌표가 올바르지 않다: {why}", path="/east")
        if ctx.eng.has_base and ctx.eng.ifc.georef_foreign():
            raise DobimError("CONSTRAINT", "가져온 파일에 외부 IfcMapConversion(공유 좌표)이 있어 설정할 수 없다: 외부 값은 그대로 보존한다",
                             hint="외부 파일의 공유 좌표는 내보내기에서 그대로 남는다. 다른 값이 필요하면 그 파일을 만든 도구에서 고친다")
        if old is None and ctx.external_def(PC.ID):
            ctx.warn("가져온 파일에 공유 좌표 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
        ctx.put_el(PC.ID, row("pcoords", "", "project.coords", new))
    else:   # 모두 기본이면 행을 지운다(설정하지 않은 프로젝트와 저장 바이트가 같다)
        ctx.put_el(PC.ID, None)
    return {"changed": True, **_view(new)}


PtIn = Annotated[list[Mm], Field(min_length=2, max_length=3)]


class CoordsTransform(A):
    points: Annotated[list[PtIn], Field(min_length=1, max_length=POINTS_MAX, description=f"변환할 점 [x, y] 또는 [x, y, z] mm(1~{POINTS_MAX}개)")]
    to: Literal["shared", "internal"] = Field("shared", description="shared = 내부 좌표 -> 공유 좌표(E, N, H), internal = 공유 좌표 -> 내부 좌표")


@command("coords.transform", kind="query", risk="read", group="project.coords",
         summary="내부 좌표 <-> 공유 좌표 변환: 점 [x, y(, z)] mm 목록을 공유 좌표 [E, N(, H)] 로(또는 거꾸로) 바꿔 준다. 설정하지 않았으면 같은 값이다",
         args=CoordsTransform, idempotent=True, since="0.45",
         examples=[{"points": [[0, 0], [6000, 4000, 3000]]}, {"points": [[210000000, 450000000]], "to": "internal"}])
def coords_transform(ctx, a: CoordsTransform):
    eff = PC.effective(_current(ctx))
    fn = PC.to_shared if a.to == "shared" else PC.to_internal
    out = []
    for p in a.points:
        x, y, z = fn(eff, p[0], p[1], p[2] if len(p) == 3 else None)
        out.append([_clean(x), _clean(y)] + ([_clean(z)] if z is not None else []))
    return {"to": a.to, "points": out, "default": _current(ctx) is None}
