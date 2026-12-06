# SPDX-License-Identifier: MPL-2.0
"""W2 마흔여덟 번째 PR(104.9 후속: 외래 IFC 지리 좌표 읽기·채택).

1. 재현(이전 동작): 외래 IfcMapConversion 을 읽지 못해 공유 좌표가 기본이었다. 읽지 않은 프로젝트의 출력이 그대로임을 고정한다
2. 순수 규칙: 도·분·초(·백만분초) <-> 십진 도, 길이 단위 환산(SI 접두어·피트·인치·모르는 단위)
3. coords.georef: 외래 IfcMapConversion·IfcProjectedCRS·TrueNorth·IfcSite 위경도·RefElevation 을 mm·도로 읽는다(읽기만). 단위·Scale·진북 어긋남 알림
4. coords.adopt: 외래 값을 공유 좌표로 채택(한 번의 실행 취소, overwrite, dry_run, 거절 사유)
5. 채택 뒤 coords.transform·좌표 기호·DXF coords=shared·CAD 링크 shared 정렬이 외래 값대로 나온다
6. 소유 규칙: 채택해도 외래 IfcMapConversion 은 그대로 남고 내보낼 때 중복이 없다(IFC4·IFC2X3 검증 오류 0, 왕복 바이트 같음, 채택을 풀면 처음 바이트)
7. 정의·스키마·하위호환
합성 데이터만 쓴다(외래 IFC 는 시험 안에서 만든다)."""
import json
import math
import sys
import types

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import coords as PC
from dobim_core import drafting as DR
from dobim_core import fixture as F
from dobim_core import ifc_georef as GEO

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import scenarios as S  # noqa: E402

V = F.V1
FP = "f.dobim"
# 외래 지리 참조 기본값: 지도 좌표는 미터(MapUnit METRE), 모델은 밀리미터라 Scale 0.001, 동쪽 축 = 내부 +x 에서 30 도
ANG = 30.0
GEOV = dict(e=2600000.0, n=1200000.0, h=400.0, ang=ANG, scale=0.001, unit="m", name="EPSG:2056")


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def destructive(s, name, args, **kw):
    r = s.run(name, args, **kw)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"], **kw)


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _model_ctx(f):
    return next(c for c in f.by_type("IfcGeometricRepresentationContext") if not c.is_a("IfcGeometricRepresentationSubContext"))


def _defs(f, kind):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == kind}


def _export2x3(b, name, project=None):
    args = {"path": name, "schema": "IFC2X3"}
    kw = {} if project is None else {"project": project}
    return destructive(b, "ifc.export", args, **kw)


# ---------------------------------------------------------------- 외래 파일 만들기
def _unit(f, kind):
    """MapUnit 으로 쓸 길이 단위 엔티티. None = MapUnit 없음."""
    if kind is None:
        return None
    if kind == "m":
        return f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    if kind == "cm":
        return f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="CENTI", Name="METRE")
    if kind == "mm":
        return f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE")
    if kind in ("ft", "in"):
        fac, nm = (0.3048, "FOOT") if kind == "ft" else (0.0254, "INCH")
        mw = f.create_entity("IfcMeasureWithUnit", ValueComponent=f.create_entity("IfcLengthMeasure", fac), UnitComponent=f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE"))
        return f.create_entity("IfcConversionBasedUnit", Dimensions=f.create_entity("IfcDimensionalExponents", 1, 0, 0, 0, 0, 0, 0), UnitType="LENGTHUNIT", Name=nm, ConversionFactor=mw)
    if kind == "parcel":   # 환산 계수를 모르는 단위
        return f.create_entity("IfcContextDependentUnit", Dimensions=f.create_entity("IfcDimensionalExponents", 1, 0, 0, 0, 0, 0, 0), UnitType="LENGTHUNIT", Name="PARCEL")
    if kind == "area":   # 길이가 아닌 단위
        return f.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
    raise AssertionError(kind)


def _add_map(f, ctx, *, e, n, h, ang=None, ab=None, orr=None, scale=None, unit="m", name="EPSG:2056", desc=None):
    if ab is None and ang is not None:
        ab, orr = math.cos(math.radians(ang)), math.sin(math.radians(ang))
    crs = f.create_entity("IfcProjectedCRS", Name=name, Description=desc, MapUnit=_unit(f, unit))
    return f.create_entity("IfcMapConversion", SourceCRS=ctx, TargetCRS=crs, Eastings=e, Northings=n, OrthogonalHeight=h, XAxisAbscissa=ab, XAxisOrdinate=orr, Scale=scale)


def patch_foreign(path_in, path_out, *, mc=None, true_north=None, lat=None, lon=None, ref_elev=None, extra_mc=None):
    """DoBIM 이 내보낸 IFC 에 외부 도구가 쓴 지리 참조를 더해 외래 파일로 쓴다(mc = _add_map 인자, None 이면 IfcMapConversion 없음)."""
    import ifcopenshell
    f = ifcopenshell.open(str(path_in))
    ctx = _model_ctx(f)
    if mc is not None:
        _add_map(f, ctx, **mc)
    if extra_mc is not None:
        _add_map(f, ctx, **extra_mc)
    if true_north is not None:
        ctx.TrueNorth = f.create_entity("IfcDirection", DirectionRatios=true_north)
    site = f.by_type("IfcSite")[0]
    if lat is not None:
        site.RefLatitude = lat
    if lon is not None:
        site.RefLongitude = lon
    if ref_elev is not None:
        site.RefElevation = ref_elev
    f.write(str(path_out))


def tn_of(ang):
    return (math.sin(math.radians(ang)), math.cos(math.radians(ang)))


def mk_foreign(tmp_path, *, mc="default", with_view=True, **kw):
    """기준 프로젝트의 IFC 에 외래 지리 참조를 더해 가져온 프로젝트 f.dobim 을 만든다. mc = "default"(GEOV)·dict(인자)·None(IfcMapConversion 없음)."""
    b = S.Bench(tmp_path)
    S.build_authored(b)
    b.export("t0.ifc")
    patch_foreign(tmp_path / "t0.ifc", tmp_path / "foreign.ifc", mc=GEOV if mc == "default" else mc, **kw)
    r = b.import_ifc("foreign.ifc", FP)
    assert r["ok"] and not r["result"]["warnings"], r
    if with_view:
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project=FP))
    return b


def hs(b, project=FP):
    return {k: v for k, v in b.hashes(project).items() if k != "rev"}


def geo(b, **kw):
    return ok(b.run("coords.georef", kw, project=FP))


def adopt(b, **kw):
    return b.run("coords.adopt", kw, project=FP)


def expect_shared(x, y, v=GEOV):
    """외래 원본 값(미터 지도 좌표·Scale 0.001·모델 mm)으로 직접 계산한 내부 (x, y) mm 의 공유 좌표 (E, N) mm — coords.py 를 거치지 않는다."""
    c, s = math.cos(math.radians(v["ang"])), math.sin(math.radians(v["ang"]))
    return (v["e"] * 1000.0 + x * c - y * s, v["n"] * 1000.0 + x * s + y * c)


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_외래_IfcMapConversion_은_읽지_못해_공유_좌표가_기본이었다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        b.export("t0.ifc")
        patch_foreign(tmp_path / "t0.ifc", tmp_path / "foreign.ifc", mc=GEOV, true_north=tn_of(ANG))
        r = b.import_ifc("foreign.ifc", FP)
        assert r["ok"] and not r["result"]["warnings"], r
        g = ok(b.run("coords.get", {}, project=FP))
        assert g["external"] is True and g["default"] is True and g["east"] == 0.0 and g["north_angle"] == 0.0     # 채택 전에는 외래 값을 읽지 않는다(이전과 같다)
        assert ok(b.run("coords.transform", {"points": [[1000, 2000]]}, project=FP))["points"] == [[1000.0, 2000.0]]
        err(b.run("coords.set", {"east": 1.0}, project=FP))                                                          # 외래 값 위에 설정은 거절(이전과 같다)
    finally:
        b.close()


def test_1_재현_읽기_명령을_불러도_프로젝트와_IFC_는_그대로다(tmp_path):
    b = mk_foreign(tmp_path, true_north=tn_of(ANG), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0)
    try:
        h0, rev0 = hs(b), ok(b.run("project.info", {}, project=FP))["rev"]
        ifc0 = b.export("o0.ifc", FP).read_bytes()
        geo(b)
        geo(b)
        assert hs(b) == h0 and ok(b.run("project.info", {}, project=FP))["rev"] == rev0
        assert b.export("o1.ifc", FP).read_bytes() == ifc0
    finally:
        b.close()


# ---------------------------------------------------------------- 2. 순수 규칙
@pytest.mark.parametrize("parts,lim,deg", [
    ([37, 33, 59, 120000], 90, 37.566422222222),
    ([126, 58, 40], 180, 126.977777777778),
    ([-33, -51, -54, -500000], 90, -(33 + 51 / 60 + 54.5 / 3600)),
    ([0, 0, 0], 90, 0.0),
    ([0, -30, 0], 90, -0.5),
    ([90, 0, 0, 0], 90, 90.0),
    ([-180, 0, 0], 180, -180.0),
])
def test_2_도분초_목록은_십진_도로_바뀐다(parts, lim, deg):
    assert PC.dms_to_deg(parts, lim) == pytest.approx(deg, abs=1e-9)


@pytest.mark.parametrize("parts,lim", [
    ([37, 33], 90), ([1, 2, 3, 4, 5], 90), ([37.5, 0, 0], 90), ([37, 60, 0], 90), ([37, 0, 60], 90), ([37, 0, 0, 1_000_000], 90),
    ([37, -33, 0], 90), ([-37, 33, 0], 90), ([91, 0, 0], 90), ([90, 0, 1], 90), ([181, 0, 0], 180), ([True, 0, 0], 90), ([], 90),
])
def test_2_도분초_목록의_잘못된_값은_거절한다(parts, lim):
    with pytest.raises(ValueError):
        PC.dms_to_deg(parts, lim)


@pytest.mark.parametrize("deg", [0.0, 37.566422222222, -33.865143, 126.977777777778, 179.999999999, -0.000000278, 90.0, -90.0, 1e-9])
def test_2_십진_도와_도분초는_서로_역이다(deg):
    p = PC.deg_to_dms(deg)
    assert len(p) == 4 and all(type(v) is int for v in p)
    assert PC.dms_to_deg(p, 180) == pytest.approx(deg, abs=2.8e-10)                                                   # 백만분초(약 2.8e-10 도) 안에서 같다
    assert all(v <= 0 for v in p) or all(v >= 0 for v in p)                                                           # 성분의 부호가 같다
    assert PC.deg_to_dms(PC.dms_to_deg(p, 180)) == p                                                                  # 목록 -> 도 -> 목록은 그대로


def _mini(schema="IFC4", length="mm", **kw):
    """DoBIM 없이 ifcopenshell 만으로 만든 작은 IFC(단위·문맥·대지). describe 가 읽을 가짜 모델을 함께 돌려준다."""
    import ifcopenshell
    import ifcopenshell.api.aggregate
    import ifcopenshell.api.context
    import ifcopenshell.api.project
    import ifcopenshell.api.root
    import ifcopenshell.api.unit
    f = ifcopenshell.api.project.create_file(version=schema)
    proj = ifcopenshell.api.root.create_entity(f, ifc_class="IfcProject", name="P")
    if length == "mm":
        ifcopenshell.api.unit.assign_unit(f, length={"is_metric": True, "raw": "MILLIMETERS"})
    elif length == "m":
        ifcopenshell.api.unit.assign_unit(f, length={"is_metric": True, "raw": "METERS"})
    elif length == "ft":
        ifcopenshell.api.unit.assign_unit(f, length={"is_metric": False, "raw": "FEET"})
    ctx = ifcopenshell.api.context.add_context(f, context_type="Model")
    site = ifcopenshell.api.root.create_entity(f, ifc_class="IfcSite", name="S")
    ifcopenshell.api.aggregate.assign_object(f, products=[site], relating_object=proj)
    return f, ctx, site


def describe(f):
    return GEO.describe(types.SimpleNamespace(f=f, _geo=None, _geo_sig=None, site_root=None))


def codes(info, level=None):
    return [i["code"] for i in info["issues"] if level is None or i["level"] == level]


@pytest.mark.parametrize("unit,mm", [("m", 1000.0), ("cm", 10.0), ("mm", 1.0), ("ft", 304.8), ("in", 25.4)])
def test_2_길이_단위는_mm_로_환산한다(unit, mm):
    f, ctx, _ = _mini()
    assert GEO.unit_mm(_unit(f, unit)) == pytest.approx(mm, rel=1e-12)


@pytest.mark.parametrize("unit", ["parcel", "area"])
def test_2_길이가_아니거나_모르는_단위는_환산하지_않는다(unit):
    f, ctx, _ = _mini()
    assert GEO.unit_mm(_unit(f, unit)) is None and GEO.unit_mm(None) is None


@pytest.mark.parametrize("length,mm", [("mm", 1.0), ("m", 1000.0), ("ft", 304.8)])
def test_2_프로젝트_길이_단위(length, mm):
    f, _, _ = _mini(length=length)
    assert GEO.project_unit_mm(f) == pytest.approx(mm, rel=1e-12)


# ---------------------------------------------------------------- 3. coords.georef (읽기)
def test_3_미터_지도_좌표와_밀리미터_모델은_Scale_0_001_로_mm_로_환산한다():
    f, ctx, site = _mini(length="mm")
    _add_map(f, ctx, **GEOV)
    d = describe(f)
    mc = d["map_conversion"]
    assert mc["owner"] == "external" and mc["map_unit"] == "METRE" and mc["map_unit_mm"] == 1000.0 and mc["effective_scale"] == pytest.approx(1.0)
    assert (mc["east"], mc["north"], mc["elevation"]) == (2600000000.0, 1200000000.0, 400000.0)
    assert mc["north_angle"] == pytest.approx(30.0, abs=1e-9) and mc["raw"]["scale"] == 0.001 and mc["raw"]["eastings"] == 2600000.0
    assert d["crs"]["name"] == "EPSG:2056" and d["adoptable"] is True and d["length_unit_mm"] == 1.0
    assert d["adopt"] == {"east": 2600000000.0, "north": 1200000000.0, "elevation": 400000.0, "north_angle": mc["north_angle"], "crs": "EPSG:2056"}
    assert [(i["level"], i["code"]) for i in d["issues"]] == [("note", "scale")] and "유효 배율 1" in d["issues"][0]["message"]   # Scale≠1 알림(환산하면 1)


def test_3_MapUnit_이_없으면_프로젝트_길이_단위를_지도_단위로_본다():
    f, ctx, _ = _mini(length="mm")
    _add_map(f, ctx, e=5000.0, n=-3000.0, h=12.5, ang=0.0, unit=None, scale=None)
    d = describe(f)
    mc = d["map_conversion"]
    assert (mc["east"], mc["north"], mc["elevation"], mc["north_angle"]) == (5000.0, -3000.0, 12.5, 0.0) and mc["effective_scale"] == 1.0
    assert codes(d) == ["map_unit_missing"] and d["adoptable"] is True


def test_3_프로젝트_단위가_미터이면_지도_단위_미터와_Scale_1_이_맞다():
    f, ctx, _ = _mini(length="m")
    _add_map(f, ctx, e=2600000.0, n=1200000.0, h=400.0, ang=30.0, unit="m", scale=1.0)
    d = describe(f)
    assert d["length_unit_mm"] == 1000.0 and d["map_conversion"]["east"] == 2600000000.0 and d["adoptable"] is True and codes(d) == []


def test_3_지도_단위가_피트이면_피트_값을_mm_로_환산한다():
    f, ctx, _ = _mini(length="mm")
    _add_map(f, ctx, e=1000.0, n=2000.0, h=3.0, ang=0.0, unit="ft", scale=1.0 / 304.8)
    d = describe(f)
    assert (d["map_conversion"]["east"], d["map_conversion"]["north"], d["map_conversion"]["elevation"]) == (304800.0, 609600.0, 914.4)
    assert d["adoptable"] is True and d["map_conversion"]["effective_scale"] == pytest.approx(1.0)


def test_3_유효_배율이_1_이_아니면_채택할_수_없다():
    f, ctx, _ = _mini(length="mm")
    _add_map(f, ctx, e=1.0, n=1.0, h=0.0, ang=0.0, unit="m", scale=1.0)           # 미터 지도 값에 Scale 1: 모델 1 mm 가 지도 1 m(유효 배율 1000)
    d = describe(f)
    assert d["adoptable"] is False and d["adopt"] is None and "scale_effective" in codes(d, "error") and d["map_conversion"]["effective_scale"] == pytest.approx(1000.0)
    f, ctx, _ = _mini(length="mm")
    _add_map(f, ctx, e=1.0, n=1.0, h=0.0, ang=0.0, unit=None, scale=2.0)           # 같은 단위인데 Scale 2
    d = describe(f)
    assert d["adoptable"] is False and codes(d) == ["map_unit_missing", "scale", "scale_effective"]


@pytest.mark.parametrize("unit", ["parcel", "area"])
def test_3_모르는_지도_단위는_오류_항목으로_알리고_채택하지_못한다(unit):
    f, ctx, _ = _mini()
    _add_map(f, ctx, e=1.0, n=1.0, h=0.0, ang=0.0, unit=unit)
    d = describe(f)
    assert "map_unit" in codes(d, "error") and d["adoptable"] is False and "east" not in d["map_conversion"] and d["map_conversion"]["raw"]["eastings"] == 1.0


def test_3_프로젝트_길이_단위를_모르면_오류_항목이다():
    import ifcopenshell
    f, ctx, _ = _mini()
    for ua in f.by_type("IfcUnitAssignment"):
        ua.Units = ()                                                                                              # 단위 지정이 비었다
    _add_map(f, ctx, e=1.0, n=1.0, h=0.0, ang=0.0, unit="m")
    d = describe(f)
    assert d["length_unit_mm"] is None and "length_unit" in codes(d, "error") and d["adoptable"] is False and d["map_conversion"]["east"] == 1000.0
    assert isinstance(f, ifcopenshell.file)


def test_3_진북과_X_축_각이_어긋나면_경고하고_같으면_조용하다():
    f, ctx, _ = _mini()
    _add_map(f, ctx, e=1.0, n=1.0, h=0.0, ang=30.0, unit="mm")                                                     # 지도 단위 = 프로젝트 단위: 알림 없음
    ctx.TrueNorth = f.create_entity("IfcDirection", DirectionRatios=tn_of(30.0))
    assert codes(describe(f)) == [] and describe(f)["true_north"]["north_angle"] == pytest.approx(30.0, abs=1e-9)
    ctx.TrueNorth = f.create_entity("IfcDirection", DirectionRatios=tn_of(31.5))
    d = describe(f)
    assert codes(d, "warn") == ["true_north_mismatch"] and "1.5" in d["issues"][0]["message"] and d["adoptable"] is True      # 경고는 채택을 막지 않는다
    ctx.TrueNorth = f.create_entity("IfcDirection", DirectionRatios=tn_of(-179.0))                                   # 각 차이는 -180~180 으로 접어 비교한다
    assert describe(f)["issues"][0]["code"] == "true_north_mismatch"
    ctx.TrueNorth = f.create_entity("IfcDirection", DirectionRatios=tn_of(30.005))                                   # 0.01 도 이내는 같다고 본다
    assert codes(describe(f)) == []
    ctx.TrueNorth = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0))
    assert "true_north" in codes(describe(f), "error") and describe(f)["true_north"] is None


def test_3_X_축_방향이_영벡터이면_오류이고_빠지면_기본_0_도다():
    f, ctx, _ = _mini()
    _add_map(f, ctx, e=1.0, n=1.0, h=0.0, ab=0.0, orr=0.0, unit=None)
    d = describe(f)
    assert "axis_zero" in codes(d, "error") and d["adoptable"] is False and d["map_conversion"]["north_angle"] is None
    f, ctx, _ = _mini()
    _add_map(f, ctx, e=1.0, n=1.0, h=0.0, unit=None)                                                               # XAxisAbscissa·Ordinate 없음 = (1, 0)
    d = describe(f)
    assert d["map_conversion"]["north_angle"] == 0.0 and d["adoptable"] is True and d["map_conversion"]["raw"]["x_axis_abscissa"] is None


def test_3_IfcSite_위경도와_RefElevation_을_십진_도와_mm_로_보인다():
    f, ctx, site = _mini(length="m")
    site.RefLatitude, site.RefLongitude, site.RefElevation = [37, 33, 59, 120000], [-126, -58, -40], 38.5
    d = describe(f)
    s = d["site"]
    assert s["latitude"] == {"raw": [37, 33, 59, 120000], "deg": pytest.approx(37.566422222222, abs=1e-9)}
    assert s["longitude"]["deg"] == pytest.approx(-(126 + 58 / 60 + 40 / 3600), abs=1e-9) and s["ref_elevation"] == 38500.0                 # 프로젝트 단위 m -> mm
    # 쉰 번째 PR(109절): IfcMapConversion 이 없어도 올바른 위경도 한 쌍이면 위경도만 채택할 수 있다(이전에는 adoptable False)
    assert d["map_conversion"] is None and d["true_north"] is None and codes(d) == []
    assert d["adoptable"] is True and d["adopt"] == {"latitude": s["latitude"]["deg"], "longitude": s["longitude"]["deg"]}
    site.RefLatitude = [95, 0, 0]
    d = describe(f)
    assert "reflatitude" in codes(d, "error") and d["site"]["latitude"] == {"raw": [95, 0, 0]} and d["site"]["longitude"]["deg"] < 0   # 틀린 쪽만 오류이고 나머지는 그대로


def test_3_지리_참조가_하나도_없으면_모두_비어_있다():
    f, ctx, site = _mini()
    d = describe(f)
    assert d["map_conversion"] is None and d["crs"] is None and d["true_north"] is None and d["site"] is None and d["adoptable"] is False and d["issues"] == []


def test_3_IfcMapConversion_이_여러_개면_첫_것만_읽고_알린다():
    f, ctx, _ = _mini()
    _add_map(f, ctx, e=1.0, n=2.0, h=0.0, ang=0.0, unit=None)
    _add_map(f, ctx, e=9.0, n=9.0, h=0.0, ang=0.0, unit=None)
    d = describe(f)
    assert d["map_conversion"]["east"] == 1.0 and "many_map_conversion" in codes(d, "warn")


def test_3_DoBIM_이_쓴_IfcMapConversion_은_채택_대상이_아니다():
    f, ctx, _ = _mini()
    _add_map(f, ctx, e=1.0, n=2.0, h=0.0, ang=10.0, unit=None, desc=GEO.MARK)
    d = describe(f)
    assert d["map_conversion"]["owner"] == "dobim" and d["adoptable"] is False and "dobim_own" in codes(d)


def test_3_IFC4X3_의_축별_배율이_서로_다른_IfcMapConversionScaled_는_채택하지_않는다():
    # 113.6: 축별 배율이 모두 같고 유효 배율이 1 인 IfcMapConversionScaled 는 이제 채택한다(test_w2_georef_multi). 이 시험은 축별 배율이 서로 다른 값으로 바꿨다(처음은 1·1·1 이었다)
    import ifcopenshell
    f, ctx, _ = _mini(schema="IFC4X3_ADD2")
    crs = f.create_entity("IfcProjectedCRS", Name="X")
    f.create_entity("IfcMapConversionScaled", SourceCRS=ctx, TargetCRS=crs, Eastings=1.0, Northings=2.0, OrthogonalHeight=0.0, FactorX=1.0, FactorY=1.0, FactorZ=2.0)
    d = describe(f)
    assert d["schema"].startswith("IFC4X3") and "scaled" in codes(d, "error") and d["adoptable"] is False and isinstance(f, ifcopenshell.file)


def test_3_좌표계_이름이_규칙에_맞지_않으면_이름만_채택에서_뺀다():
    f, ctx, _ = _mini()
    _add_map(f, ctx, e=1.0, n=2.0, h=0.0, ang=0.0, unit=None, name="X" * 101)
    d = describe(f)
    assert d["adopt"]["crs"] is None and "crs_name" in codes(d, "warn") and d["adoptable"] is True


def test_3_georef_는_가져온_프로젝트의_값을_mm_도로_보고한다(tmp_path):
    b = mk_foreign(tmp_path, true_north=tn_of(ANG), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0)
    try:
        g = geo(b)
        mc = g["map_conversion"]
        assert g["has_base"] and g["present"] and g["schema"] == "IFC4" and g["length_unit_mm"] == 1.0
        assert (mc["east"], mc["north"], mc["elevation"], mc["owner"]) == (2600000000.0, 1200000000.0, 400000.0, "external")
        assert g["true_north"]["north_angle"] == pytest.approx(30.0, abs=1e-9) and g["site"]["latitude"]["deg"] == pytest.approx(37.566422222222, abs=1e-9)
        assert g["site"]["ref_elevation"] == 38000.0 and g["adoptable"] is True and g["adopted"] is False
        assert [i["code"] for i in g["issues"]] == ["scale"]
        assert len(json.dumps(ok(b.run("coords.georef", {}, project=FP)))) < 3000                               # 응답은 작다
    finally:
        b.close()


def test_3_IfcMapConversion_없이_TrueNorth_만_있으면_진북_각만_보이고_채택할_값은_없다(tmp_path):
    b = mk_foreign(tmp_path, mc=None, true_north=tn_of(12.5))
    try:
        g = geo(b)
        assert g["map_conversion"] is None and g["present"] and g["true_north"]["north_angle"] == pytest.approx(12.5, abs=1e-9) and g["adoptable"] is False
        e = err(adopt(b), "NOT_FOUND")
        assert "IfcMapConversion" in e["message"] and "north_angle" in e["hint"]
        ok(b.run("coords.set", {"north_angle": g["true_north"]["north_angle"]}, project=FP))                      # 알려 준 각을 직접 설정할 수 있다
        f = __import__("ifcopenshell").open(str(b.export("o.ifc", FP)))
        assert [round(v, 9) for v in _model_ctx(f).TrueNorth.DirectionRatios] == [round(v, 9) for v in tn_of(12.5)]
        g2 = geo(b)                                                                                              # DoBIM 이 덮어써도 처음 외래 진북 값을 보고한다
        assert g2["true_north"]["north_angle"] == pytest.approx(12.5, abs=1e-9)
    finally:
        b.close()


def test_3_외래_파일이_아닌_프로젝트는_읽을_값이_없다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        g = ok(b.run("coords.georef", {}))
        assert g == {"has_base": False, "present": False, "map_conversion": None, "crs": None, "true_north": None, "site": None, "issues": [], "adoptable": False, "adopt": None, "adopted": False}
        assert err(b.run("coords.adopt", {}), "NOT_FOUND")["hint"]
    finally:
        b.close()


# ---------------------------------------------------------------- 4. coords.adopt
def test_4_채택은_외래_값을_공유_좌표로_만들고_한_번에_되돌린다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        h0 = hs(b)
        r = ok(adopt(b))
        assert r["changed"] and r["adopted"] and (r["east"], r["north"], r["elevation"], r["crs"]) == (2600000000.0, 1200000000.0, 400000.0, "EPSG:2056")
        assert r["north_angle"] == pytest.approx(30.0, abs=1e-9) and r["default"] is False
        g = ok(b.run("coords.get", {}, project=FP))
        assert g["external"] is True and g["east"] == 2600000000.0                                                # 외래 값은 그대로이고 공유 좌표는 채택한 값이다
        assert geo(b)["adopted"] is True
        ok(b.run("history.undo", {}, project=FP))                                                                  # 한 번의 실행 취소
        assert hs(b) == h0 and ok(b.run("coords.get", {}, project=FP))["default"] is True and geo(b)["adopted"] is False
        ok(b.run("history.redo", {}, project=FP))
        assert ok(b.run("coords.get", {}, project=FP))["east"] == 2600000000.0
    finally:
        b.close()


def test_4_dry_run_은_쓰지_않고_같은_채택은_바뀐_것이_없다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        h0 = hs(b)
        r = b.run("coords.adopt", {}, project=FP, dry_run=True)
        assert r["ok"] and r["result"]["changed"] is True and hs(b) == h0 and ok(b.run("coords.get", {}, project=FP))["default"] is True
        ok(adopt(b))
        h1 = hs(b)
        r2 = ok(adopt(b))
        assert r2["changed"] is False and r2["adopted"] is True and hs(b) == h1                              # 같은 값을 다시 채택해도 아무것도 쓰지 않는다
        r3 = ok(adopt(b, overwrite=True))
        assert r3["changed"] is False and hs(b) == h1
    finally:
        b.close()


def test_4_이미_설정이_있고_다르면_overwrite_가_있어야_덮어쓴다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("coords.set", {"east": 111.0, "north": 222.0, "north_angle": 5.0, "crs": "OLD"}))
        b.export("t1.ifc")                                                                                         # 표식이 있는 DoBIM 의 IfcMapConversion
        import ifcopenshell
        f = ifcopenshell.open(str(tmp_path / "t1.ifc"))
        ext = f.by_type("IfcMapConversion")[0]
        ext.TargetCRS.Description = "외부 도구"                                                                      # 표식을 지워 외래 값으로 만든다
        ext.Eastings, ext.Northings, ext.OrthogonalHeight = 2600000.0, 1200000.0, 400.0
        ext.XAxisAbscissa, ext.XAxisOrdinate, ext.Scale = math.cos(math.radians(ANG)), math.sin(math.radians(ANG)), 1.0
        ext.TargetCRS.MapUnit = f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE")
        f.write(str(tmp_path / "foreign2.ifc"))
        r = b.import_ifc("foreign2.ifc", FP)
        assert r["ok"], r
        g = ok(b.run("coords.get", {}, project=FP))
        assert g["external"] is True and g["east"] == 111.0                                                        # 정의로 되살린 행 + 외래 IfcMapConversion
        e = err(adopt(b))
        assert e["path"] == "/overwrite" and "overwrite" in e["message"]
        assert ok(b.run("coords.get", {}, project=FP))["east"] == 111.0                                            # 거절하면 아무것도 쓰지 않는다
        r = ok(adopt(b, overwrite=True))
        assert r["changed"] and r["east"] == 2600000.0 and r["north"] == 1200000.0 and r["elevation"] == 400.0 and r["crs"] == "OLD"   # MapUnit 밀리미터: 값 그대로 mm
    finally:
        b.close()


@pytest.mark.parametrize("kw,why", [
    (dict(mc=dict(GEOV, scale=1.0)), "유효 배율"),
    (dict(mc=dict(GEOV, unit="parcel")), "MapUnit"),
    (dict(mc=dict(GEOV, unit="area")), "MapUnit"),
    (dict(mc=dict(GEOV, e=2e10)), "허용 범위"),
    (dict(mc=dict(GEOV, ang=None, ab=0.0, orr=0.0)), "XAxis"),
])
def test_4_채택할_수_없는_외래_값은_거절하고_아무것도_쓰지_않는다(tmp_path, kw, why):
    b = mk_foreign(tmp_path, **kw)
    try:
        h0 = hs(b)
        g = geo(b)
        assert g["adoptable"] is False and g["adopt"] is None and any(i["level"] == "error" for i in g["issues"])
        e = err(adopt(b))
        assert why in e["message"] and "issues" in e["hint"]
        assert hs(b) == h0 and ok(b.run("coords.get", {}, project=FP))["default"] is True
    finally:
        b.close()


def test_4_DoBIM_이_쓴_IfcMapConversion_은_채택하지_않는다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("coords.set", {"east": 10.0, "north_angle": 20.0}))
        b.export("t1.ifc")
        r = b.import_ifc("t1.ifc", FP)
        assert r["ok"], r
        g = geo(b)
        assert g["map_conversion"]["owner"] == "dobim" and g["adoptable"] is False and g["adopted"] is False
        assert ok(b.run("coords.get", {}, project=FP))["external"] is False
        assert "DoBIM" in err(adopt(b))["message"]
    finally:
        b.close()


def test_4_경고는_채택을_막지_않고_알려_준다(tmp_path):
    b = mk_foreign(tmp_path, true_north=tn_of(33.0))                                                                # 진북 33 도 vs X 축 30 도
    try:
        g = geo(b)
        assert [i["code"] for i in g["issues"] if i["level"] == "warn"] == ["true_north_mismatch"] and g["adoptable"] is True
        r = adopt(b)
        assert r["ok"] and any("TrueNorth" in w for w in r["warnings"]), r
        assert ok(b.run("coords.get", {}, project=FP))["north_angle"] == pytest.approx(30.0, abs=1e-9)             # 채택하는 각은 IfcMapConversion 의 X 축 각이다
    finally:
        b.close()


def test_4_값이_모두_기본이면_행을_만들지_않는다(tmp_path):
    b = mk_foreign(tmp_path, mc=dict(e=0.0, n=0.0, h=0.0, ang=0.0, unit=None, scale=None, name="X"))
    try:
        r = ok(adopt(b))
        assert r["changed"] is True and r["crs"] == "X"                                                             # 이름은 기본이 아니라 행이 생긴다
    finally:
        b.close()
    d = tmp_path / "d2"
    d.mkdir()
    b = mk_foreign(d, mc=dict(e=0.0, n=0.0, h=0.0, ang=0.0, unit=None, scale=None, name="UNSPECIFIED"))
    try:
        r = ok(adopt(b))
        assert r["changed"] is True and r["crs"] == "UNSPECIFIED"
    finally:
        b.close()


# ---------------------------------------------------------------- 5. 채택 뒤 공유 좌표를 쓰는 기능
def _items_text(b, eid):
    eng = b.env.engine(FP)
    eng.sync()
    return [it[7] for it in eng.g.q(DR.draft_items, eid) if it[0] == "text"]


def _fmt(v):
    return f"{int(round(v)):,}"


def test_5_채택한_값으로_좌표_변환은_외래_원본_값대로_나온다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        ok(adopt(b))
        pts = [[0, 0], [6000, 0], [1200, -3400], [-2500.5, 7000.25]]
        got = ok(b.run("coords.transform", {"points": pts}, project=FP))["points"]
        for p, q in zip(pts, got):
            assert q == pytest.approx(list(expect_shared(*p)), abs=1e-5)
        back = ok(b.run("coords.transform", {"points": got, "to": "internal"}, project=FP))["points"]
        assert [v for p in back for v in p] == pytest.approx([float(v) for p in pts for v in p], abs=1e-5)
        z = ok(b.run("coords.transform", {"points": [[0, 0, 3000]]}, project=FP))["points"][0]
        assert z[2] == 400000.0 + 3000.0                                                                           # 고도 = OrthogonalHeight(400 m) + z
    finally:
        b.close()


def test_5_채택한_값으로_좌표_기호가_나온다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        sid = ok(b.run("draft.create", {"view": V, "shape": "spot_coord", "pts": [[1200, -3400], [2000, -2000]]}, project=FP))["id"]
        assert _items_text(b, sid) == ["N -3,400", "E 1,200"]                                                        # 채택 전: 내부 좌표
        ok(adopt(b))
        E, N = expect_shared(1200, -3400)
        assert _items_text(b, sid) == [f"N {_fmt(N)}", f"E {_fmt(E)}"]
        eng = b.env.engine(FP)
        from dobim_core.engine import _Inputs
        from dobim_core.graph import RefGraph
        assert eng.g.q(DR.draft_items, sid) == RefGraph(_Inputs(eng)).q(DR.draft_items, sid)                          # 증분 == 전체
        ok(b.run("history.undo", {}, project=FP))
        assert _items_text(b, sid) == ["N -3,400", "E 1,200"]
    finally:
        b.close()


def _dxf_lines(text):
    p = text.splitlines()
    pairs = [(int(p[i]), p[i + 1].strip()) for i in range(0, len(p) - 1, 2)]
    out, cur = [], None
    for c, v in pairs:
        if c == 0:
            cur = {} if v == "LINE" else None
            if cur is not None:
                out.append(cur)
        elif cur is not None:
            cur.setdefault(c, []).append(float(v) if c in (10, 20, 11, 21) else v)
    return [(e[10][0], e[20][0], e[11][0], e[21][0]) for e in out]


def test_5_DXF_공유_좌표_옵션이_채택한_값을_따른다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        ok(b.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [6000, 0]]}, project=FP))

        def export(name, **kw):
            assert destructive(b, "view.export", {"id": V, "path": name, "overwrite": True, **kw}, project=FP)["ok"]
            return (tmp_path / name).read_text(encoding="utf-8")
        d0 = export("a.dxf")
        assert export("b.dxf", coords="shared") == d0                                                              # 채택 전: 옵션을 줘도 같다
        ok(adopt(b))
        assert export("c.dxf") == d0                                                                               # 옵션이 없으면 채택해도 같다
        a, s = _dxf_lines(d0), _dxf_lines(export("d.dxf", coords="shared"))
        assert len(a) == len(s) > 1
        for (x0, y0, x1, y1), (X0, Y0, X1, Y1) in zip(a, s):
            assert (X0, Y0) == pytest.approx(expect_shared(x0, y0), abs=1e-3) and (X1, Y1) == pytest.approx(expect_shared(x1, y1), abs=1e-3)
    finally:
        b.close()


def _cad_dxf(*lines):
    rec = []
    for a, bb in lines:
        rec += [(0, "LINE"), (8, "A"), (10, a[0]), (20, a[1]), (11, bb[0]), (21, bb[1])]
    g = [(0, "SECTION"), (2, "HEADER"), (9, "$INSUNITS"), (70, 4), (0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES"), *rec, (0, "ENDSEC"), (0, "EOF")]
    return "\n".join(f"{c}\n{v}" for c, v in g) + "\n"


def test_5_CAD_링크_shared_정렬이_채택한_값을_따른다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        # 측량 좌표(미터 지도 좌표를 mm 로) 두 점을 잇는 선: 채택 뒤에는 내부 좌표 (0,0)-(6000,0) 근처로 와야 한다
        A, B = expect_shared(0, 0), expect_shared(6000, 2000)
        (tmp_path / "a.dxf").write_text(_cad_dxf((A, B)), encoding="utf-8", newline="")
        e = err(b.run("cad.link", {"view": V, "path": "a.dxf", "align": "shared"}, project=FP))                      # 채택 전: 공유 좌표 = 내부 좌표라 뷰 좌표 상한을 넘는다
        assert e["path"] == "/align"
        ok(adopt(b))
        r = ok(b.run("cad.link", {"view": V, "path": "a.dxf", "align": "shared"}, project=FP))

        def items(eid):
            eng = b.env.engine(FP)
            eng.sync()
            return [it for it in eng.g.q(DR.cad_items, eid) if it[0] == "line"]
        after = items(r["id"])
        assert len(after) == 1 and after[0][5:] == pytest.approx((0.0, 0.0, 6000.0, 2000.0), abs=0.002)               # 채택하면 공유 좌표 도면이 내부 좌표로 정렬된다
        assert r["extents_mm"] == pytest.approx([0.0, 0.0, 6000.0, 2000.0], abs=0.002)
        ok(b.run("history.undo", {}, project=FP))
        assert items(r["id"]) == []                                                                                # 채택을 되돌리면 뷰 좌표 상한을 넘는 항목은 그리지 않는다
        ok(b.run("history.redo", {}, project=FP))
        assert items(r["id"]) == after
    finally:
        b.close()


# ---------------------------------------------------------------- 6. 소유 규칙·IFC
def _mc_state(f):
    ms = f.by_type("IfcMapConversion")
    return [(m.Eastings, m.Northings, m.OrthogonalHeight, m.XAxisAbscissa, m.XAxisOrdinate, m.Scale, m.TargetCRS.Name, m.TargetCRS.Description,
             None if m.TargetCRS.MapUnit is None else m.TargetCRS.MapUnit.Name) for m in ms]


def test_6_채택해도_외래_IfcMapConversion_은_그대로이고_내보낼_때_중복이_없다(tmp_path):
    import ifcopenshell
    b = mk_foreign(tmp_path, true_north=tn_of(ANG), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0)
    try:
        f0 = ifcopenshell.open(str(b.export("o0.ifc", FP)))
        want = _mc_state(f0)
        assert len(want) == 1 and want[0][5] == 0.001 and want[0][8] == "METRE"
        tn0 = list(_model_ctx(f0).TrueNorth.DirectionRatios)
        ok(adopt(b))
        out = b.export("o1.ifc", FP)
        f = ifcopenshell.open(str(out))
        assert _mc_state(f) == want and len(f.by_type("IfcProjectedCRS")) == 1                                       # 하나뿐이고 값 그대로(표식 없음)
        assert list(_model_ctx(f).TrueNorth.DirectionRatios) == tn0
        assert [s.RefElevation for s in f.by_type("IfcSite")] == [38000.0] and list(f.by_type("IfcSite")[0].RefLatitude) == [37, 33, 59, 120000]
        assert all(m.TargetCRS.Description != GEO.MARK for m in f.by_type("IfcMapConversion"))                       # DoBIM 표식을 쓰지 않았다
        assert _ifc_errors(f) == []                                                                                  # IFC4 검증 오류 0
        d = _defs(f, "pcoords")
        assert list(d) == [PC.ID] and d[PC.ID]["params"]["east"] == 2600000000.0                                    # 채택한 공유 좌표는 정의로만 실린다
        assert b.export("o2.ifc", FP).read_bytes() == out.read_bytes()                                               # 다시 내보내도 같다
    finally:
        b.close()


def test_6_IFC2X3_로_내보내도_검증_오류가_없고_IfcMapConversion_은_손실로_알린다(tmp_path):
    import ifcopenshell
    b = mk_foreign(tmp_path, true_north=tn_of(ANG))
    try:
        ok(adopt(b))
        r = _export2x3(b, "x3.ifc", FP)
        assert r["ok"] and any(x["class"] == "IfcMapConversion" for x in r["result"]["losses"]), r
        f = ifcopenshell.open(str(tmp_path / "x3.ifc"))
        assert f.schema == "IFC2X3" and b"IFCMAPCONVERSION" not in (tmp_path / "x3.ifc").read_bytes().upper() and _ifc_errors(f) == []
        assert list(_model_ctx(f).TrueNorth.DirectionRatios) == list(tn_of(ANG))                                    # 외래 TrueNorth 는 두 스키마에 같은 이름이라 남는다
        assert _defs(f, "pcoords")                                                                                   # 채택한 값은 정의로 왕복
    finally:
        b.close()


def test_6_채택한_프로젝트의_IFC_를_가져와도_이어지고_바이트가_같다(tmp_path):
    import ifcopenshell
    b = mk_foreign(tmp_path, true_north=tn_of(ANG), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0)
    try:
        ok(adopt(b))
        out = b.export("o1.ifc", FP)
        r = b.import_ifc("o1.ifc", "g.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        g = ok(b.run("coords.get", {}, project="g.dobim"))
        assert g["external"] is True and g["east"] == 2600000000.0 and g["crs"] == "EPSG:2056"                       # 정의로 되살아났고 외래 IfcMapConversion 도 그대로 있다
        gg = ok(b.run("coords.georef", {}, project="g.dobim"))
        assert gg["adopted"] is True and gg["map_conversion"]["owner"] == "external"
        assert hs(b, "g.dobim") == hs(b)                                                                  # 모델 해시 3종 같음
        out2 = b.export("o2.ifc", "g.dobim")
        assert out2.read_bytes() == out.read_bytes()                                                                 # 왕복 바이트 같음(중복·표식 없음)
        assert len(ifcopenshell.open(str(out2)).by_type("IfcMapConversion")) == 1
    finally:
        b.close()


def test_6_채택을_풀면_IFC_가_처음_바이트로_돌아간다(tmp_path):
    b = mk_foreign(tmp_path, true_north=tn_of(ANG))
    try:
        base = b.export("o0.ifc", FP).read_bytes()
        ok(adopt(b))
        assert b.export("o1.ifc", FP).read_bytes() != base                                                           # 채택하면 정의 하나가 더해진다
        ok(b.run("coords.set", {"reset": True}, project=FP))                                                       # reset = 채택 풀기(외래 값은 건드리지 않는다)
        assert b.export("o2.ifc", FP).read_bytes() == base
        assert ok(b.run("coords.get", {}, project=FP))["default"] is True and geo(b)["adopted"] is False
        ok(adopt(b))                                                                                               # 다시 채택할 수 있다
        assert ok(b.run("coords.get", {}, project=FP))["east"] == 2600000000.0
    finally:
        b.close()


def test_6_채택한_뒤에도_외래_값_위의_다른_설정은_거절한다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        ok(adopt(b))
        e = err(b.run("coords.set", {"east": 1.0}, project=FP))
        assert "외부" in e["message"]
        assert ok(b.run("coords.get", {}, project=FP))["east"] == 2600000000.0
        assert ok(b.run("coords.set", {"east": 2600000000.0}, project=FP))["changed"] is False                      # 같은 값은 그대로
    finally:
        b.close()


def test_6_채택하지_않은_프로젝트의_출력은_읽기_전후로_같다(tmp_path):
    b = mk_foreign(tmp_path, true_north=tn_of(ANG))
    try:
        ok(b.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [6000, 0]]}, project=FP))
        ok(b.run("draft.create", {"view": V, "shape": "spot_coord", "pts": [[1200, -3400], [2000, -2000]]}, project=FP))

        def snap():
            assert destructive(b, "view.export", {"id": V, "path": "s.svg", "overwrite": True}, project=FP)["ok"]
            assert destructive(b, "view.export", {"id": V, "path": "s.dxf", "overwrite": True}, project=FP)["ok"]
            return ((tmp_path / "s.svg").read_bytes(), (tmp_path / "s.dxf").read_bytes(), b.export("s.ifc", FP).read_bytes(), json.dumps(hs(b), sort_keys=True))
        s0 = snap()
        geo(b)
        assert snap() == s0
        ok(adopt(b))
        ok(b.run("history.undo", {}, project=FP))
        assert snap() == s0                                                                                          # 채택했다 되돌리면 모든 출력이 처음과 같다
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 정의·스키마·하위호환
def test_7_명령_스키마_예시와_동작_표(tmp_path):
    from dobim_core import registry
    reg = registry.load()
    for n, kind, risk in (("coords.georef", "query", "read"), ("coords.adopt", "mutation", "write")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "project.coords" and reg[n].since == "0.48"
    assert reg["coords.georef"].idempotent is True
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        for n in ("coords.georef", "coords.adopt"):
            for ex in reg[n].examples:
                assert b.run(n, ex)["ok"] is (n == "coords.georef")                                                  # 외래 파일이 아니면 읽기는 비어 있고 채택은 NOT_FOUND
        assert ok(b.run("commands.describe", {"name": "coords.adopt"}))["name"] == "coords.adopt"
        assert not b.run("coords.adopt", {"overwrite": "x"})["ok"] and not b.run("coords.georef", {"x": 1})["ok"]   # 스키마 오류
    finally:
        b.close()
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    assert any(a["id"] == "project.coords" and a["commands"] == ["coords.get", "coords.set", "coords.transform", "coords.georef", "coords.adopt"] for a in acts)


def test_7_저장하고_다시_열어도_채택이_이어진다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        ok(adopt(b))
        h = hs(b)
    finally:
        b.close()
    b2 = S.Bench(tmp_path)
    try:
        assert hs(b2) == h
        g = ok(b2.run("coords.georef", {}, project=FP))
        assert g["adopted"] is True and g["map_conversion"]["east"] == 2600000000.0
        assert ok(b2.run("coords.transform", {"points": [[0, 0]]}, project=FP))["points"] == [[2600000000.0, 1200000000.0]]
    finally:
        b2.close()
