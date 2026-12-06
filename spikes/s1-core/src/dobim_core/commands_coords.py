# SPDX-License-Identifier: MPL-2.0
"""공유 좌표·기준점 커맨드 (W2 마흔다섯 번째 PR, COL-06). 저장 규약·좌표 변환은 coords.py, IFC 에 싣는 일은 ifc_georef.py, 설계는 baseline.md 104절.

- coords.get        지금 공유 좌표 설정(내부 원점의 동·북·고도, 진북 각, 좌표계 이름)과 진북 방향·좌표축 방향. dms=true 면 위경도를 도·분·초 글로도 돌려준다(W2 쉰여덟 번째 PR)
- coords.set        설정을 바꾸거나(reset 이면 기본으로) 되돌린다. 요소의 내부 좌표와 모든 계산은 바뀌지 않는다. 프로젝트 위치(위도·경도, W2 쉰 번째 PR)도 여기서 정한다
                   (십진 도 숫자 외에 도·분·초 글 `37°33'59.4"N` 도 받는다: W2 쉰일곱 번째 PR, 규칙은 coords.parse_dms)
- coords.transform  내부 좌표 <-> 공유 좌표 변환 질의(점 목록)
- coords.georef     가져온 외래 IFC 의 지리 참조(IfcMapConversion·TrueNorth·IfcSite 위경도)를 mm·도로 환산해 읽는다(W2 마흔여덟 번째 PR, 읽기만)
- coords.adopt      외래 IfcMapConversion·IfcSite 위경도를 이 프로젝트의 공유 좌표·위치로 채택한다(외래 값은 파일에 그대로 남는다)
설정은 비 IFC 의도 요소(pcoords, 프로젝트당 하나)로 저장하고 기본(모두 0)이면 행이 없다. IFC4 내보내기는 IfcMapConversion·IfcProjectedCRS·TrueNorth·IfcSite.RefElevation·
RefLatitude·RefLongitude 에도 싣는다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, WithJsonSchema, model_validator

from dobim_core import coords as PC
from dobim_core.commands import A, command, row
from dobim_core.errors import DobimError

Mm = Annotated[float, Field(allow_inf_nan=False, ge=-PC.LIMIT["east"], le=PC.LIMIT["east"])]
Angle = Annotated[float, Field(allow_inf_nan=False, ge=-PC.LIMIT["north_angle"], le=PC.LIMIT["north_angle"])]
def _angle_type(kind: str):
    """위·경도 인자 형식: 십진 도 숫자(기존) 또는 도·분·초 글(W2 쉰일곱 번째 PR, 37°33'59.4"N). 글은 BeforeValidator 가 십진 도로 바꾼 뒤 기존 숫자 검증(범위·NaN)을 그대로 받는다."""
    lim = PC.LATLON_LIMIT[kind]
    return Annotated[float, Field(allow_inf_nan=False, ge=-lim, le=lim), BeforeValidator(PC.deg_input(kind)),
                     WithJsonSchema({"anyOf": [{"type": "number", "minimum": -lim, "maximum": lim},
                                               {"type": "string", "maxLength": PC.DMS_TEXT_MAX, "description": "도·분·초 글(예: 37°33'59.4\"N)"}]})]


Lat = _angle_type("latitude")
Lon = _angle_type("longitude")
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
            "latitude": e.get("latitude"), "longitude": e.get("longitude"),
            "default": params is None, "id": PC.ID if params is not None else None,
            "true_north": [_clean(tn[0], 9), _clean(tn[1], 9)], "east_axis": [_clean(c, 9), _clean(-s, 9)]}


class CoordsGet(A):
    dms: bool = Field(False, description="참이면 프로젝트 위치(위도·경도)를 도·분·초 글로도 돌려준다(latitude_dms·longitude_dms: 예 37°33'59.4\"N, 위치가 없으면 null). 십진 도 latitude·longitude 는 그대로다. 글은 coords.set 이 그대로 읽는다(초는 소수 10자리까지, 끝의 0 은 뗀다)")


@command("coords.get", kind="query", risk="read", group="project.coords",
         summary="공유 좌표 설정: 내부 원점(0,0,0)의 공유 좌표(동·북·고도 mm), 진북 각(도, 내부 +y 에서 시계방향), 좌표계 이름과 진북·동쪽 방향. 설정하지 않았으면 모두 0(내부 좌표 = 공유 좌표). dms=true 면 위경도를 도·분·초 글로도 돌려준다",
         args=CoordsGet, idempotent=True, since="0.45", examples=[{}, {"dms": True}])
def coords_get(ctx, a: CoordsGet):
    # external = 가져온 파일에 외부 IfcMapConversion 이 있어 DoBIM 이 건드리지 않는다(coords.set 거절, 내보내기에서 그대로 남는다)
    out = {**_view(_current(ctx)), "external": bool(ctx.eng.has_base and ctx.eng.ifc.georef_foreign())}
    if a.dms:   # 선택 인자를 줄 때만 키를 더한다(기본 응답은 이전과 같다). 도·분·초 글은 십진 도에서 만든다(저장은 십진 도 하나)
        for k in PC.LATLON:
            out[f"{k}_dms"] = None if out[k] is None else PC.format_dms(out[k], k)
    return out


class CoordsSet(A):
    forbid_null = True
    east: Mm | None = Field(None, description="내부 원점의 공유 좌표 동쪽 값 E mm(IfcMapConversion.Eastings). 생략하면 그대로")
    north: Mm | None = Field(None, description="내부 원점의 공유 좌표 북쪽 값 N mm(IfcMapConversion.Northings). 생략하면 그대로")
    elevation: Mm | None = Field(None, description="내부 원점(z=0)의 공유 고도 mm(IfcMapConversion.OrthogonalHeight). 생략하면 그대로")
    north_angle: Angle | None = Field(None, description="진북이 내부 +y 에서 시계방향으로 몇 도 돌아 있는가(-360~360, 대지 site.north_angle 과 같은 규약. IfcGeometricRepresentationContext.TrueNorth 와 IfcMapConversion 의 X 축 방향이 된다). 생략하면 그대로")
    crs: Annotated[str, Field(min_length=0, max_length=PC.CRS_MAX)] | None = Field(None, description=f"좌표계 이름(IfcProjectedCRS.Name, 예: EPSG:5186, 1~{PC.CRS_MAX}자). 빈 글자는 이름을 지운다. 생략하면 그대로")
    latitude: Lat | None = Field(None, description="프로젝트 위치의 위도(십진 도 숫자, 북위 +, -90~90, 또는 도·분·초 글: 37°33'59.4\"N · 37 33 59.4 N · -37°33'59.4\" · 37°33.99'N). 글의 규칙: 반구 N·S 는 앞이나 뒤에 한 번, 부호는 맨 앞(반구와 함께 쓰지 않는다), 분·초는 0 이상 60 미만, 소수는 마지막 성분에만. 저장·출력은 십진 도(소수 12자리). IFC 내보내기가 IfcSite.RefLatitude 에 싣는다. 경도와 함께 정해야 한다(이미 위치가 있으면 하나만 바꿀 수 있다). 생략하면 그대로")
    longitude: Lon | None = Field(None, description="프로젝트 위치의 경도(십진 도 숫자, 동경 +, -180~180, 또는 도·분·초 글: 126°58'40.6\"E · 126 58 40.6 E, 반구는 E·W). IFC 내보내기가 IfcSite.RefLongitude 에 싣는다. 생략하면 그대로")
    clear_location: bool = Field(False, description="참이면 프로젝트 위치(위도·경도)만 지운다(나머지 공유 좌표는 그대로). latitude·longitude 와 함께 줄 수 없다")
    reset: bool = Field(False, description="참이면 모든 값(위치 포함)을 기본(0·이름 없음·위치 없음)으로 되돌린다. 다른 필드와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _check(self):
        change = any(v is not None for v in (self.east, self.north, self.elevation, self.north_angle, self.crs, self.latitude, self.longitude)) or self.clear_location
        if self.reset:
            if change:
                raise ValueError("reset 은 다른 필드와 함께 줄 수 없다")
            return self
        if not change:
            raise ValueError("바꿀 필드가 하나도 없다(east·north·elevation·north_angle·crs·latitude·longitude 중 하나, clear_location, 또는 reset)")
        if self.clear_location and (self.latitude is not None or self.longitude is not None):
            raise ValueError("clear_location 은 latitude·longitude 와 함께 줄 수 없다")
        if self.crs and not PC.crs_ok(self.crs):
            raise ValueError("crs 는 앞뒤 공백·제어 문자가 없는 글이어야 한다")
        return self


@command("coords.set", kind="mutation", risk="write", group="project.coords",
         summary="공유 좌표를 바꾼다: 내부 원점의 공유 좌표(동·북·고도 mm)·진북 각·좌표계 이름과 프로젝트 위치(위도·경도 십진 도)(reset 이면 기본으로). 요소의 내부 좌표와 계산은 바뀌지 않고, 좌표 기호(대지에 측량점이 없을 때)와 IFC 내보내기가 이 값을 쓴다. "
                 "위도·경도는 IFC 대지(IfcSite.RefLatitude·RefLongitude)에 실린다(한국 납품 규칙 KR-IDS-11). 위도·경도는 십진 도 숫자 또는 도·분·초 글(37°33'59.4\"N)로 줄 수 있고 저장·출력은 십진 도다",
         args=CoordsSet, since="0.45",
         examples=[{"east": 210000000.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": 12.5, "crs": "EPSG:5186"},
                   {"latitude": 37.5665, "longitude": 126.978}, {"latitude": "37°33'59.4\"N", "longitude": "126°58'40.6\"E"}, {"clear_location": True}, {"reset": True}])
def coords_set(ctx, a: CoordsSet):
    old = _current(ctx)
    if a.reset:
        vals = dict(PC.DEFAULT)
    else:
        vals = PC.effective(old)
        for k in ("east", "north", "elevation", "north_angle", "latitude", "longitude"):
            if getattr(a, k) is not None:
                vals[k] = getattr(a, k)
        if a.crs is not None:
            vals["crs"] = a.crs or None
        if a.clear_location:
            vals["latitude"] = vals["longitude"] = None
        if (vals.get("latitude") is None) != (vals.get("longitude") is None):
            raise DobimError("CONSTRAINT", "위도와 경도는 함께 정한다(하나만 있는 위치는 IFC 대지에 의미가 없다)", path="/longitude" if vals.get("latitude") is not None else "/latitude",
                             hint="latitude 와 longitude 를 함께 주거나, 이미 위치가 있으면 하나만 바꾼다. 지우려면 clear_location")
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
        if "latitude" in new and ctx.eng.has_base and ctx.eng.ifc.site_root is None:
            raise DobimError("CONSTRAINT", "가져온 파일에 뼈대 대지(IfcSite)가 없어 위치(위도·경도)를 실을 곳이 없다", path="/latitude",
                             hint="대지가 있는 파일에서만 프로젝트 위치를 정할 수 있다")
        if old is None and ctx.external_def(PC.ID):
            ctx.warn("가져온 파일에 공유 좌표 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
        ctx.put_el(PC.ID, row("pcoords", "", "project.coords", new))
    else:   # 모두 기본이면 행을 지운다(설정하지 않은 프로젝트와 저장 바이트가 같다)
        ctx.put_el(PC.ID, None)
    return {"changed": True, **_view(new)}


# ================================================================ 외래 지리 참조 읽기·채택 (W2 마흔여덟 번째 PR, 104.9 후속, 설계는 baseline.md 107절)
CONV_DESC = ("여러 IfcMapConversion 중 읽을(채택할) 것의 번호(STEP 개체 번호, coords.georef 의 map_conversions[].id). 생략하면 번호가 가장 작은 것(selection_rule=lowest_id). "
             "없는 번호는 NOT_FOUND")
Conv = Annotated[int, Field(ge=1, le=2**31 - 1)]


def _info(ctx, conversion: int | None = None) -> dict:
    """외래 지리 참조 보고(읽기만). 스키마가 모르는 IfcMapConversionScaled 줄은 원본 바이트에서 따로 찾아 더한다(Engine.georef_scaled)."""
    return ctx.eng.ifc.georef_info(ctx.eng.georef_scaled(), conversion)


def _no_conversion(info: dict, conversion: int) -> DobimError:
    ids = [e["id"] for e in info["map_conversions"]]
    return DobimError("NOT_FOUND", f"번호 {conversion} 인 IfcMapConversion 이 없다", path="/conversion",
                      hint="coords.georef 의 map_conversions 에서 번호(id)를 고른다" if ids else "이 파일에는 IfcMapConversion 이 없다",
                      details={"available": ids, "total": info["map_conversions_total"]})


class CoordsGeoref(A):
    conversion: Conv | None = Field(None, description=CONV_DESC + ". 주면 그 번호를 정본으로 보고 adopt·issues·adopted 를 계산한다(프로젝트는 바꾸지 않는다)")


@command("coords.georef", kind="query", risk="read", group="project.coords",
         summary="가져온 외래 IFC 의 지리 참조를 mm·도로 환산해 보여 준다(읽기만): IfcMapConversion(동·북·고도·X 축 각·Scale·지도 단위)·IfcProjectedCRS·문맥 TrueNorth·IfcSite 위경도(도·분·초 목록과 십진 도)·RefElevation. "
                 "IfcMapConversion 이 여럿이면 모두 map_conversions 로 보여 주고(문맥·번호·값·좌표계) 정본으로 읽은 것(selected_conversion, 기본 번호가 가장 작은 것)과 규칙을 알리며 값이 다르면 경고한다. "
                 "IFC4.3 의 IfcMapConversionScaled(축별 배율)도 읽는다(축별 배율이 같고 유효 배율이 1 이면 채택 가능). "
                 "알 수 없는 단위·유효 배율이 1 이 아님·진북과 X 축 각의 어긋남을 issues 로 알리고, 채택하면 공유 좌표가 되는 값(adopt)을 준다. 프로젝트는 바꾸지 않는다",
         args=CoordsGeoref, idempotent=True, since="0.48", examples=[{}, {"conversion": 12}])
def coords_georef(ctx, a: CoordsGeoref):
    if not ctx.eng.has_base:   # 외래 IFC 를 가져온 프로젝트가 아니다: 읽을 외래 값이 없다
        return {"has_base": False, "present": False, "map_conversion": None, "crs": None, "true_north": None, "site": None,
                "issues": [], "adoptable": False, "adopt": None, "adopted": False}   # 가져온 파일이 아니면 새 키(map_conversions 등)도 없다: 응답이 이전과 같다
    info = _info(ctx, a.conversion)
    if a.conversion is not None and info["selected_conversion"] != a.conversion:
        raise _no_conversion(info, a.conversion)
    adopted = info["adopt"] is not None and PC.params_of(info["adopt"]) == _current(ctx)
    return {"has_base": True, "present": any(info[k] is not None for k in ("map_conversion", "true_north", "site")), **info, "adopted": adopted}


class CoordsAdopt(A):
    overwrite: bool = Field(False, description="참이면 이미 공유 좌표가 있어도 외래 값으로 덮어쓴다(기본은 거절)")
    conversion: Conv | None = Field(None, description=CONV_DESC)


@command("coords.adopt", kind="mutation", risk="write", group="project.coords",
         summary="외래 IFC 의 IfcMapConversion 을 이 프로젝트의 공유 좌표(coords.get)로 채택한다: 동·북·고도(mm 로 환산)·X 축에서 구한 진북 각·좌표계 이름, IfcSite 위경도가 올바른 한 쌍이면 프로젝트 위치(위도·경도)도. "
                 "IfcMapConversion 이 없는 파일(IFC2x3 등)은 위경도만 채택한다. 한 번의 실행 취소 단위. 이미 설정이 있으면 overwrite 가 필요하다. "
                 "IfcMapConversion 이 여럿이면 번호가 가장 작은 것을 채택하고(conversion 으로 다른 번호를 고른다), IfcMapConversionScaled 는 축별 배율이 같고 유효 배율이 1 일 때만 채택한다. "
                 "외래 IfcMapConversion·TrueNorth·IfcSite 는 파일에 그대로 남고(내보내기에서 중복해서 쓰지 않는다) 좌표 변환·좌표 기호·DXF·CAD 링크의 공유 좌표 정렬이 이 값을 따른다. 단위를 알 수 없거나 유효 배율이 1 이 아니면 거절",
         args=CoordsAdopt, since="0.48", examples=[{}, {"conversion": 12}])
def coords_adopt(ctx, a: CoordsAdopt):
    if not ctx.eng.has_base:
        raise DobimError("NOT_FOUND", "채택할 외래 IFC 가 없다: 이 프로젝트는 IFC 를 가져온 것이 아니다", hint="ifc.import 로 외래 IFC 를 가져온 프로젝트에서 쓴다")
    info = _info(ctx, a.conversion)
    if a.conversion is not None and info["selected_conversion"] != a.conversion:
        raise _no_conversion(info, a.conversion)
    mc = info["map_conversion"]
    if mc is None and info["adopt"] is None:   # IfcMapConversion 이 없고 위경도(IfcSite 의 올바른 한 쌍)도 채택할 수 없다
        raise DobimError("NOT_FOUND", "가져온 파일에 IfcMapConversion 이 없고 채택할 IfcSite 위경도도 없어 채택할 값이 없다",
                         hint="문맥 TrueNorth 만 있으면 coords.georef 의 true_north.north_angle 값을 coords.set 의 north_angle 로 직접 준다")
    if mc is not None and mc["owner"] == "dobim":
        raise DobimError("CONSTRAINT", "DoBIM 이 쓴 IfcMapConversion 이라 채택할 필요가 없다(공유 좌표 행이 정본이다)", hint="coords.get 으로 본다")
    if not info["adoptable"]:
        why = "; ".join(i["message"] for i in info["issues"] if i["level"] == "error")
        fixes = list(dict.fromkeys(i["fix"] for i in info["issues"] if i["level"] == "error" and i.get("fix")))
        raise DobimError("CONSTRAINT", f"외래 지리 참조를 채택할 수 없다: {why}",
                         hint="coords.georef 의 issues 를 본다" + (f". 고치는 방법: {' / '.join(fixes[:2])}" if fixes else ""))
    new, old = PC.params_of(info["adopt"]), _current(ctx)
    which = {} if info["selected_conversion"] is None else {"conversion": info["selected_conversion"]}   # 어느 IfcMapConversion 에서 채택했는가(있을 때만)
    if new == old:   # 이미 같은 값을 채택했다: 아무것도 쓰지 않는다
        return {"changed": False, "adopted": True, **which, **_view(new)}
    if old is not None and not a.overwrite:
        raise DobimError("CONSTRAINT", "이미 공유 좌표가 설정돼 있다: 외래 값으로 덮어쓰려면 overwrite 를 준다", path="/overwrite",
                         hint="coords.get 으로 지금 값을 보고, coords.set reset 으로 기본으로 돌린 뒤 채택해도 된다")
    if new is not None:
        why = PC.params_error(new)
        if why:
            raise DobimError("CONSTRAINT", f"외래 값이 공유 좌표 규칙에 맞지 않는다: {why}")
        if old is None and ctx.external_def(PC.ID):
            ctx.warn("가져온 파일에 공유 좌표 정의가 되살려지지 않은 채 남아 있다: 채택한 값이 그 속성을 덮어쓴다")
        ctx.put_el(PC.ID, row("pcoords", "", "project.coords", new))
    else:   # 외래 값이 모두 기본(0)이다: 행이 없는 상태가 채택한 상태와 같다
        ctx.put_el(PC.ID, None)
    for i in info["issues"]:
        if i["level"] == "warn":
            ctx.warn(i["message"])
    return {"changed": True, "adopted": True, **which, **_view(new)}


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
