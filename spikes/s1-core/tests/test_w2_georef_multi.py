# SPDX-License-Identifier: MPL-2.0
"""W2 쉰네 번째 PR(107.9·109.9 후속: IfcMapConversion 여러 개 보기, IfcMapConversionScaled 읽기, baseline.md 113절).

1. 재현(이전 동작): 번호가 가장 작은 하나만 읽고 나머지는 알리지 않았다 / ifcopenshell 은 IFC4 파일 안의 IfcMapConversionScaled 줄을 조용히 버린다
2. 순수 규칙(describe): 모두 목록으로, 고른 규칙(lowest_id·explicit), 값이 다르면 경고·같으면 알림, 목록 상한, IfcMapConversionScaled(축별 배율)
3. 문자열 수준 읽기(scan_scaled): IFC4 파일 안의 확장 줄
4. coords.georef / coords.adopt (conversion 인자) / ifc.import (georef_conversion)
5. 하위호환: 지리 참조가 하나뿐인 프로젝트의 채택 결과·해시·IFC 바이트는 그대로, 새 키만 더한다
6. IFC 소유 규칙·왕복
7. 명령 스키마·예시·동작 표
합성 데이터만 쓴다(외래 IFC 는 시험 안에서 만든다, 저장소에 .ifc 를 두지 않는다)."""
import json
import math
import re
import sys
import types

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import coords as PC
from dobim_core import fixture as F
from dobim_core import ifc_georef as GEO

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import scenarios as S  # noqa: E402
from test_w2_foreign_georef import (ANG, GEOV, FP, _add_map, _ifc_errors, _mini, _model_ctx, _unit, adopt, destructive, err, expect_shared, geo,  # noqa: E402
                                    hs, mk_foreign, ok, patch_foreign, tn_of)

V = F.V1
GEOV2 = dict(GEOV, e=2600100.0, n=1200100.0, ang=10.0, name="EPSG:2056-B")    # 첫째와 값이 다른 둘째 변환


def fake(f):
    return types.SimpleNamespace(f=f, _geo=None, _geo_sig=None, site_root=None)


def describe(f, extra=None, pick=None):
    return GEO.describe(fake(f), extra, pick)


def codes(info, level=None):
    return [i["code"] for i in info["issues"] if level is None or i["level"] == level]


def _add_scaled(f, ctx, *, e=1.0, n=2.0, h=0.0, ang=0.0, fx=1.0, fy=1.0, fz=1.0, scale=None, unit=None, name="X"):
    """IFC4X3 파일에 IfcMapConversionScaled(축별 배율 FactorX·Y·Z)를 더한다."""
    crs = f.create_entity("IfcProjectedCRS", Name=name, MapUnit=_unit(f, unit))
    return f.create_entity("IfcMapConversionScaled", SourceCRS=ctx, TargetCRS=crs, Eastings=e, Northings=n, OrthogonalHeight=h,
                           XAxisAbscissa=math.cos(math.radians(ang)), XAxisOrdinate=math.sin(math.radians(ang)), Scale=scale, FactorX=fx, FactorY=fy, FactorZ=fz)


def add_scaled_text(path_in, path_out, specs):
    """IFC4 파일(DoBIM 이 내보낸 것 + patch_foreign)에 IFC4 스키마가 모르는 `IFCMAPCONVERSIONSCALED` 줄을 문자열로 더한다(ifcopenshell 은 열 때 그 줄을 버린다).
    specs 의 각 항목: dict(e, n, h, ang, scale(None), fx, fy, fz, unit('m'|None), name). 반환 = 더한 줄의 번호 목록."""
    t = path_in.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in t else "\n"
    ids = [int(x) for x in re.findall(r"^#(\d+)\s*=", t, re.M)]
    nxt = max(ids) + 1
    ctx = int(re.search(r"^#(\d+)=IFCGEOMETRICREPRESENTATIONCONTEXT\(\$,'Model'", t, re.M).group(1))
    lines, got = [], []
    for s in specs:
        s = {"e": 1.0, "n": 2.0, "h": 0.0, "ang": 0.0, "scale": None, "fx": 1.0, "fy": 1.0, "fz": 1.0, "unit": None, "name": "X", **s}
        unit = "$"
        if s["unit"] == "m":
            lines.append(f"#{nxt}=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);")
            unit, nxt = f"#{nxt}", nxt + 1
        lines.append(f"#{nxt}=IFCPROJECTEDCRS('{s['name']}',$,$,$,$,$,{unit});")
        crs, nxt = nxt, nxt + 1
        ab, orr = math.cos(math.radians(s["ang"])), math.sin(math.radians(s["ang"]))
        sc = "$" if s["scale"] is None else repr(float(s["scale"]))
        lines.append(f"#{nxt}=IFCMAPCONVERSIONSCALED(#{ctx},#{crs},{s['e']!r},{s['n']!r},{s['h']!r},{ab!r},{orr!r},{sc},{s['fx']!r},{s['fy']!r},{s['fz']!r});")
        got.append(nxt)
        nxt += 1
    i = t.rfind("ENDSEC;")
    t = t[:i] + nl.join(lines) + nl + t[i:]
    path_out.write_bytes(t.encode("utf-8"))
    return got


def multi_ifc(b, tmp_path, *, mc="default", extra_mc=None, scaled=None, **kw):
    """b 의 기준 프로젝트 IFC 에 외래 지리 참조(둘 이상일 수 있다)를 더해 tmp_path/foreign.ifc 로 쓴다. scaled = add_scaled_text 의 specs(IFC4 파일 안의 확장 줄). 반환 = 확장 줄의 번호들."""
    b.export("t0.ifc")
    patch_foreign(tmp_path / "t0.ifc", tmp_path / "foreign0.ifc", mc=GEOV if mc == "default" else mc, **kw)
    if extra_mc is not None:   # IFC4 는 문맥 하나에 좌표 변환 하나만 허용한다(IfcCoordinateReferenceSystem.HasCoordinateOperation SET [0:1]): 변환마다 새 문맥을 만든다
        import ifcopenshell
        import ifcopenshell.api.context as api_context
        g = ifcopenshell.open(str(tmp_path / "foreign0.ifc"))
        for x in (extra_mc if isinstance(extra_mc, list) else [extra_mc]):
            _add_map(g, api_context.add_context(g, context_type="Plan"), **x)
        g.write(str(tmp_path / "foreign0.ifc"))
    if scaled:
        return add_scaled_text(tmp_path / "foreign0.ifc", tmp_path / "foreign.ifc", scaled)
    (tmp_path / "foreign.ifc").write_bytes((tmp_path / "foreign0.ifc").read_bytes())
    return []


def mk_multi(tmp_path, *, with_view=True, project=FP, **kw):
    """기준 프로젝트의 IFC 에 외래 지리 참조(둘 이상일 수 있다)를 더해 가져온 프로젝트를 만든다."""
    b = S.Bench(tmp_path)
    S.build_authored(b)
    ids = multi_ifc(b, tmp_path, **kw)
    r = b.import_ifc("foreign.ifc", project)
    assert r["ok"] and not r["result"]["warnings"], r
    if with_view:
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project=project))
    b.scaled_ids = ids
    return b


def conv_ids(g):
    return [e["id"] for e in g["map_conversions"]]


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_ifcopenshell_은_IFC4_파일_안의_IfcMapConversionScaled_줄을_조용히_버린다(tmp_path):
    import ifcopenshell
    f, ctx, _ = _mini()
    crs = f.create_entity("IfcProjectedCRS", Name="X")
    f.create_entity("IfcMapConversion", SourceCRS=ctx, TargetCRS=crs, Eastings=1.0, Northings=2.0, OrthogonalHeight=0.0)
    p = tmp_path / "a.ifc"
    f.write(str(p))
    ids = add_scaled_text(p, tmp_path / "b.ifc", [dict(e=10.0, n=20.0)])
    g = ifcopenshell.open(str(tmp_path / "b.ifc"))
    assert [m.is_a() for m in g.by_type("IfcMapConversion")] == ["IfcMapConversion"]       # 확장 줄은 엔티티 API 로 보이지 않는다(스키마 IFC4 가 모른다)
    with pytest.raises(RuntimeError):
        g.by_id(ids[0])
    assert b"IFCMAPCONVERSIONSCALED" in (tmp_path / "b.ifc").read_bytes()
    assert GEO.scan_scaled((tmp_path / "b.ifc").read_bytes())[0][0] == ids[0]              # 문자열 수준으로는 읽을 수 있다
    import ifcopenshell.ifcopenshell_wrapper as W
    with pytest.raises(RuntimeError):
        W.schema_by_name("IFC4").declaration_by_name("IfcMapConversionScaled")
    assert [a.name() for a in W.schema_by_name("IFC4X3_ADD2").declaration_by_name("IfcMapConversionScaled").all_attributes()][-3:] == ["FactorX", "FactorY", "FactorZ"]


def test_1_재현_여러_개면_번호가_가장_작은_하나를_정본으로_읽는다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=GEOV2)
    try:
        g = geo(b)
        assert g["map_conversion"]["east"] == 2600000000.0 and g["map_conversion"]["north"] == 1200000000.0     # 이전과 같은 정본(번호가 가장 작은 것)
        assert "many_map_conversion" in codes(g, "warn")                                                       # 이전 경고 코드 그대로
        r = ok(adopt(b))
        assert (r["east"], r["north"]) == (2600000000.0, 1200000000.0)
    finally:
        b.close()


# ---------------------------------------------------------------- 2. 순수 규칙(describe)
def test_2_여러_개는_모두_목록으로_싣고_번호가_가장_작은_것이_정본이다():
    f, ctx, _ = _mini()
    m1 = _add_map(f, ctx, **GEOV)
    m2 = _add_map(f, ctx, **GEOV2)
    d = describe(f)
    assert d["map_conversions_total"] == 2 and conv_ids(d) == [m1.id(), m2.id()] and d["selected_conversion"] == m1.id() and d["selection_rule"] == "lowest_id"
    a, b = d["map_conversions"]
    assert a["selected"] is True and b["selected"] is False and a["owner"] == "external" and a["class"] == "IfcMapConversion"
    assert (a["east"], a["north"], a["elevation"], a["north_angle"], a["crs"]) == (2600000000.0, 1200000000.0, 400000.0, ANG, "EPSG:2056")
    assert (b["east"], b["north"], b["north_angle"], b["crs"]) == (2600100000.0, 1200100000.0, pytest.approx(10.0), "EPSG:2056-B")
    assert a["source"] == {"id": ctx.id(), "type": "Model"} and a["effective_scale"] == pytest.approx(1.0) and a["adoptable"] is True
    assert d["map_conversion"]["east"] == a["east"] and d["adopt"]["east"] == a["east"]
    assert [i["level"] for i in d["issues"] if i["code"] == "many_map_conversion"] == ["warn"]


def test_2_값이_같은_중복은_경고하지_않고_알림만_한다():
    f, ctx, _ = _mini()
    m1 = _add_map(f, ctx, **GEOV)
    _add_map(f, ctx, **GEOV)
    d = describe(f)
    assert d["map_conversions_total"] == 2 and "many_map_conversion" not in codes(d) and codes(d, "warn") == []
    assert [(i["level"], i["code"]) for i in d["issues"] if "conversion" in i["code"]] == [("note", "map_conversion_duplicates")]
    assert d["selected_conversion"] == m1.id() and d["adoptable"] is True


@pytest.mark.parametrize("kw", [dict(e=GEOV["e"] + 0.5), dict(n=GEOV["n"] - 1.0), dict(h=GEOV["h"] + 0.001), dict(ang=ANG + 0.5), dict(name="EPSG:5186"), dict(scale=0.0011)])
def test_2_값이_하나라도_다르면_경고한다(kw):
    f, ctx, _ = _mini()
    _add_map(f, ctx, **GEOV)
    _add_map(f, ctx, **{**GEOV, **kw})
    d = describe(f)
    assert "many_map_conversion" in codes(d, "warn") and "map_conversion_duplicates" not in codes(d)


def test_2_mm_로_환산해_같으면_단위가_달라도_같은_값이다():
    f, ctx, _ = _mini()
    _add_map(f, ctx, e=2600000.0, n=1200000.0, h=400.0, ang=ANG, scale=0.001, unit="m", name="EPSG:2056")     # 미터 지도 + Scale 0.001
    _add_map(f, ctx, e=2600000000.0, n=1200000000.0, h=400000.0, ang=ANG, scale=None, unit="mm", name="EPSG:2056")   # 밀리미터 지도
    d = describe(f)
    assert "many_map_conversion" not in codes(d) and "map_conversion_duplicates" in codes(d)


def test_2_고른_번호가_정본이_되고_채택_값도_그것이다():
    f, ctx, _ = _mini()
    m1 = _add_map(f, ctx, **GEOV)
    m2 = _add_map(f, ctx, **GEOV2)
    d = describe(f, pick=m2.id())
    assert d["selected_conversion"] == m2.id() and d["selection_rule"] == "explicit" and d["adopt"]["east"] == 2600100000.0 and d["adoptable"] is True
    assert d["map_conversion"]["east"] == 2600100000.0 and d["crs"]["name"] == "EPSG:2056-B"
    assert [e["selected"] for e in d["map_conversions"]] == [False, True]
    assert "many_map_conversion" in codes(d, "warn")
    d1 = describe(f, pick=m1.id())                     # 가장 작은 번호를 명시해도 같은 값(규칙 이름만 explicit)
    assert d1["adopt"] == describe(f)["adopt"] and d1["selection_rule"] == "explicit"


def test_2_없는_번호를_고르면_오류이고_채택하지_않는다():
    f, ctx, _ = _mini()
    m1 = _add_map(f, ctx, **GEOV)
    d = describe(f, pick=m1.id() + 500)
    assert "conversion_not_found" in codes(d, "error") and d["adoptable"] is False and d["adopt"] is None and d["selected_conversion"] == m1.id()
    f2, _, _ = _mini()
    d2 = describe(f2, pick=7)
    assert "conversion_not_found" in codes(d2, "error") and d2["adoptable"] is False and d2["map_conversions"] == [] and d2["selected_conversion"] is None


def test_2_문맥_이름과_종류를_목록에_싣는다():
    import ifcopenshell.api.context as api_context
    f, ctx, _ = _mini()
    plan = api_context.add_context(f, context_type="Plan")
    sub = api_context.add_context(f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)
    _add_map(f, ctx, **GEOV)
    _add_map(f, plan, **GEOV)
    _add_map(f, sub, **GEOV)
    d = describe(f)
    assert [e["source"] for e in d["map_conversions"]] == [{"id": ctx.id(), "type": "Model"}, {"id": plan.id(), "type": "Plan"},
                                                           {"id": sub.id(), "type": "Model", "identifier": "Body", "sub": True}]


def test_2_목록은_상한이_있고_고른_것은_항상_싣는다():
    f, ctx, _ = _mini()
    ms = [_add_map(f, ctx, **{**GEOV, "e": GEOV["e"] + i}) for i in range(15)]
    d = describe(f)
    assert d["map_conversions_total"] == 15 and len(d["map_conversions"]) == GEO.MAX_CONV_LIST == 10 and d["selected_conversion"] == ms[0].id()
    assert conv_ids(d) == [m.id() for m in ms[:10]]
    last = describe(f, pick=ms[14].id())
    assert len(last["map_conversions"]) == 10 and ms[14].id() in conv_ids(last) and [e["id"] for e in last["map_conversions"] if e["selected"]] == [ms[14].id()]
    assert conv_ids(last) == sorted(conv_ids(last))
    assert len(json.dumps(d)) < 5000                                                                           # 응답 상한 6,000B 안


def test_2_하나뿐이면_기존_키_그대로_새_키만_더한다():
    f, ctx, _ = _mini()
    _add_map(f, ctx, **GEOV)
    d = describe(f)
    assert {"schema", "length_unit_mm", "map_conversion", "crs", "true_north", "site", "issues", "adoptable", "adopt"} <= set(d)
    assert set(d) - {"schema", "length_unit_mm", "map_conversion", "crs", "true_north", "site", "issues", "adoptable", "adopt"} == \
        {"map_conversions", "map_conversions_total", "selected_conversion", "selection_rule"}
    assert d["map_conversions_total"] == 1 and [i["code"] for i in d["issues"]] == ["scale"]                    # 중복 알림·경고 없음
    assert set(d["map_conversion"]) == {"owner", "raw", "map_unit", "map_unit_mm", "effective_scale", "north_angle", "east", "north", "elevation"}
    f2, _, _ = _mini()
    d2 = describe(f2)                                                                                           # 지리 참조가 없으면 목록은 비어 있다
    assert d2["map_conversions"] == [] and d2["map_conversions_total"] == 0 and d2["selected_conversion"] is None and d2["selection_rule"] is None and d2["adoptable"] is False


# ---------------------------------------------------------------- 2b. IfcMapConversionScaled (IFC4.3 선언으로 엔티티 API 가 읽는 경우)
def test_2_축별_배율이_모두_같고_유효_배율이_1_이면_IfcMapConversion_과_같게_채택할_수_있다():
    f, ctx, _ = _mini(schema="IFC4X3_ADD2")
    s = _add_scaled(f, ctx, e=5.0, n=6.0, h=7.0, ang=20.0)
    d = describe(f)
    assert d["schema"].startswith("IFC4X3") and d["adoptable"] is True and codes(d, "error") == [] and "scaled_uniform" in codes(d, "note")
    assert d["adopt"] == {"east": 5.0, "north": 6.0, "elevation": 7.0, "north_angle": pytest.approx(20.0), "crs": "X"}
    mc = d["map_conversion"]
    assert mc["class"] == "IfcMapConversionScaled" and mc["raw"]["factor_x"] == mc["raw"]["factor_y"] == mc["raw"]["factor_z"] == 1.0 and mc["effective_scale"] == 1.0
    e = d["map_conversions"][0]
    assert e["id"] == s.id() and e["class"] == "IfcMapConversionScaled" and e["factors"] == [1.0, 1.0, 1.0] and e["adoptable"] is True
    f2, ctx2, _ = _mini(schema="IFC4X3_ADD2")                                                                   # 같은 값의 일반 IfcMapConversion 과 채택 값이 같다
    _add_map(f2, ctx2, e=5.0, n=6.0, h=7.0, ang=20.0, unit=None, name="X")
    assert describe(f2)["adopt"] == d["adopt"]


def test_2_축별_배율이_같아도_단위_환산_뒤_유효_배율이_1_이어야_한다():
    f, ctx, _ = _mini(schema="IFC4X3_ADD2")                                                                     # 모델 mm·지도 m: 배율 0.001 이면 유효 배율 1
    _add_scaled(f, ctx, e=2600000.0, n=1200000.0, h=400.0, fx=0.001, fy=0.001, fz=0.001, unit="m")
    d = describe(f)
    assert d["adoptable"] is True and d["map_conversion"]["effective_scale"] == pytest.approx(1.0) and d["adopt"]["east"] == 2600000000.0
    assert any("0.001" in i["message"] and "1" in i["message"] for i in d["issues"] if i["code"] == "scaled_uniform")
    f2, ctx2, _ = _mini(schema="IFC4X3_ADD2")                                                                   # 배율 1 + 지도 m 이면 유효 배율 1000: 거절
    _add_scaled(f2, ctx2, fx=1.0, fy=1.0, fz=1.0, unit="m")
    d2 = describe(f2)
    assert d2["adoptable"] is False and "scale_effective" in codes(d2, "error") and d2["adopt"] is None
    f3, ctx3, _ = _mini(schema="IFC4X3_ADD2")                                                                   # 같은 배율 2: 유효 배율 2: 거절
    _add_scaled(f3, ctx3, fx=2.0, fy=2.0, fz=2.0)
    d3 = describe(f3)
    assert d3["adoptable"] is False and "scale_effective" in codes(d3, "error") and d3["map_conversion"]["effective_scale"] == 2.0


@pytest.mark.parametrize("fx,fy,fz", [(1.0, 1.0, 2.0), (1.0, 1.01, 1.0), (0.5, 1.0, 1.0), (1.0, 1.0, 1.0000001)])
def test_2_축별_배율이_서로_다르면_조회만_하고_채택은_거절한다(fx, fy, fz):
    f, ctx, _ = _mini(schema="IFC4X3_ADD2")
    _add_scaled(f, ctx, fx=fx, fy=fy, fz=fz)
    d = describe(f)
    assert d["adoptable"] is False and d["adopt"] is None and "scaled" in codes(d, "error")
    assert d["map_conversion"]["class"] == "IfcMapConversionScaled" and d["map_conversion"]["raw"]["factor_z"] == fz and d["map_conversion"]["east"] == 1.0   # 값은 읽어 보여 준다
    assert d["map_conversions"][0]["adoptable"] is False and d["map_conversions"][0]["problems"] == ["scaled"] and d["map_conversions"][0]["effective_scale"] is None


def test_2_Scale_과_축별_배율이_함께_있으면_모호해서_거절한다():
    f, ctx, _ = _mini(schema="IFC4X3_ADD2")
    _add_scaled(f, ctx, scale=0.5, fx=1.0, fy=1.0, fz=1.0)
    d = describe(f)
    assert d["adoptable"] is False and "scaled_scale" in codes(d, "error")
    f2, ctx2, _ = _mini(schema="IFC4X3_ADD2")                                                                   # Scale 이 1 이면 모호하지 않다
    _add_scaled(f2, ctx2, scale=1.0, fx=1.0, fy=1.0, fz=1.0)
    assert describe(f2)["adoptable"] is True


def test_2_IfcMapConversion_과_Scaled_가_섞여_있으면_값을_비교한다():
    f, ctx, _ = _mini(schema="IFC4X3_ADD2")
    m = _add_map(f, ctx, e=5.0, n=6.0, h=7.0, ang=20.0, unit=None, name="X")
    s = _add_scaled(f, ctx, e=5.0, n=6.0, h=7.0, ang=20.0)
    d = describe(f)
    assert conv_ids(d) == [m.id(), s.id()] and "many_map_conversion" not in codes(d) and "map_conversion_duplicates" in codes(d)     # 배율 1 인 Scaled 는 같은 값
    f2, ctx2, _ = _mini(schema="IFC4X3_ADD2")
    _add_map(f2, ctx2, e=5.0, n=6.0, h=7.0, ang=20.0, unit=None, name="X")
    s2 = _add_scaled(f2, ctx2, e=5.0, n=6.0, h=7.0, ang=20.0, fz=3.0)
    d2 = describe(f2, pick=s2.id())
    assert "many_map_conversion" in codes(d2, "warn") and d2["adoptable"] is False and d2["selection_rule"] == "explicit"
    assert describe(f2)["adoptable"] is True                                                                    # 기본(번호가 가장 작은 것)은 채택할 수 있다


# ---------------------------------------------------------------- 3. 문자열 수준 읽기(IFC4 파일 안의 확장 줄)
def test_3_scan_scaled_는_줄을_찾고_없으면_빈_목록이다():
    data = (b"ISO-10303-21;\nDATA;\n#1=IFCPROJECT($);\n#12=IFCMAPCONVERSIONSCALED(#10,#11,1.,2.,3.,1.,0.,$,1.,1.,1.);\n"
            b"#13 = IFCMAPCONVERSIONSCALED ( #10 , #11 , 1.E+2 , -2. , .5 , 1. , 0. , 1. , 2. , 2. , 2. ) ;\nENDSEC;\n")
    got = GEO.scan_scaled(data)
    assert [g[0] for g in got] == [12, 13] and got[0][1] == ["#10", "#11", "1.", "2.", "3.", "1.", "0.", "$", "1.", "1.", "1."] and len(got[1][1]) == 11
    assert GEO.scan_scaled(b"#1=IFCPROJECT($);") == [] and GEO.scan_scaled(b"") == [] and GEO.scan_scaled(None) == []
    assert GEO.scan_scaled(b"#1=IFCLABEL('#2=IFCMAPCONVERSIONSCALED(#1,#2,1.,2.,3.,$,$,$,1.,1.,1.);');") == []      # 문자열 안의 글자는 줄이 아니다


def test_3_scan_scaled_는_상한이_있다():
    data = b"".join(b"#%d=IFCMAPCONVERSIONSCALED(#1,#2,1.,2.,3.,$,$,$,1.,1.,1.);\n" % (100 + i) for i in range(200))
    assert len(GEO.scan_scaled(data)) == GEO.SCALED_SCAN_MAX == 64


def test_3_엔티티_API_가_모르는_줄은_문자열_수준으로_읽어_후보에_더한다(tmp_path):
    f, ctx, _ = _mini()
    m = _add_map(f, ctx, **GEOV)
    p = tmp_path / "a.ifc"
    f.write(str(p))
    ids = add_scaled_text(p, tmp_path / "b.ifc", [dict(e=2600000.0, n=1200000.0, h=400.0, ang=ANG, fx=0.001, fy=0.001, fz=0.001, unit="m", name="EPSG:2056")])
    import ifcopenshell
    g = ifcopenshell.open(str(tmp_path / "b.ifc"))
    d = describe(g, GEO.scan_scaled((tmp_path / "b.ifc").read_bytes()))
    assert conv_ids(d) == [m.id(), ids[0]] and d["map_conversions"][1]["class"] == "IfcMapConversionScaled" and d["map_conversions"][1]["east"] == 2600000000.0
    assert d["map_conversions"][1]["effective_scale"] == pytest.approx(1.0) and d["map_conversions"][1]["factors"] == [0.001, 0.001, 0.001]
    assert "map_conversion_duplicates" in codes(d) and d["adoptable"] is True                                    # 값이 같아 경고 없음
    assert describe(g)["map_conversions_total"] == 1                                                            # extra 를 주지 않으면 보이지 않는다(이전과 같다)


@pytest.mark.parametrize("toks", [
    ["#1", "#2", "1.", "2.", "3.", "$", "$", "$", "1.", "1."],                                  # 속성 10개
    ["#1", "#99999", "1.", "2.", "3.", "$", "$", "$", "1.", "1.", "1."],                         # 없는 TargetCRS
    ["#1", "#2", "x", "2.", "3.", "$", "$", "$", "1.", "1.", "1."],                              # 실수가 아님
    ["#1", "#2", "$", "2.", "3.", "$", "$", "$", "1.", "1.", "1."],                              # 필수 값이 비어 있다
    ["#1", "#2", "1.", "2.", "3.", "$", "$", "$", "$", "1.", "1."],                              # 필수 배율이 비어 있다
    ["#1", "#2", "1.", "2.", "3.", "$", "$", "$", "1.", "1.", "nan"],                            # 유한하지 않다
    ["1", "#2", "1.", "2.", "3.", "$", "$", "$", "1.", "1.", "1."],                              # 참조가 아님
])
def test_3_읽을_수_없는_줄은_후보로_싣되_채택할_수_없다(toks):
    f, ctx, _ = _mini()
    crs = f.create_entity("IfcProjectedCRS", Name="X")
    toks = [t.replace("#1", f"#{ctx.id()}", 1) if t == "#1" else (f"#{crs.id()}" if t == "#2" else t) for t in toks]
    d = describe(f, [(900, toks)])
    assert conv_ids(d) == [900] and d["adoptable"] is False and "scaled_unreadable" in codes(d, "error")
    assert d["map_conversion"]["unreadable"] is True and d["map_conversions"][0]["adoptable"] is False and d["adopt"] is None


def test_3_버려진_줄의_번호를_DoBIM_이_쓴_변환이_이어받았으면_파일의_외래_줄이_정본이다():
    f, ctx, _ = _mini()
    crs = f.create_entity("IfcProjectedCRS", Name="X", Description=GEO.MARK)
    mine = f.create_entity("IfcMapConversion", SourceCRS=ctx, TargetCRS=crs, Eastings=1.0, Northings=2.0, OrthogonalHeight=0.0)
    toks = [f"#{ctx.id()}", f"#{crs.id()}", "7.", "8.", "9.", "1.", "0.", "$", "1.", "1.", "1."]
    d = describe(f, [(mine.id(), toks)])
    assert conv_ids(d) == [mine.id()] and d["map_conversions"][0]["class"] == "IfcMapConversionScaled" and d["map_conversion"]["east"] == 7.0 and d["map_conversion"]["owner"] == "dobim"


def test_3_API_가_이미_아는_번호는_문자열_줄로_다시_더하지_않는다():
    f, ctx, _ = _mini(schema="IFC4X3_ADD2")
    s = _add_scaled(f, ctx)
    d = describe(f, [(s.id(), ["#1", "#2", "9.", "9.", "9.", "$", "$", "$", "1.", "1.", "1."])])
    assert d["map_conversions_total"] == 1 and d["map_conversion"]["east"] == 1.0


# ---------------------------------------------------------------- 4. 명령: coords.georef · coords.adopt · ifc.import
def test_4_georef_는_가져온_프로젝트의_모든_IfcMapConversion_을_싣는다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=GEOV2)
    try:
        g = geo(b)
        assert g["map_conversions_total"] == 2 and len(g["map_conversions"]) == 2 and g["selected_conversion"] == g["map_conversions"][0]["id"] and g["selection_rule"] == "lowest_id"
        assert [e["east"] for e in g["map_conversions"]] == [2600000000.0, 2600100000.0] and [e["crs"] for e in g["map_conversions"]] == ["EPSG:2056", "EPSG:2056-B"]
        assert [e["source"]["type"] for e in g["map_conversions"]] == ["Model", "Plan"] and g["adoptable"] is True and g["adopted"] is False
        w = [i for i in g["issues"] if i["code"] == "many_map_conversion"]
        assert len(w) == 1 and w[0]["level"] == "warn" and str(g["map_conversions"][1]["id"]) in w[0]["message"]
        assert len(json.dumps(g)) < 4000
    finally:
        b.close()


def test_4_값이_같은_중복은_경고_없이_알림이고_채택_응답에_경고가_없다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=GEOV)
    try:
        g = geo(b)
        assert g["map_conversions_total"] == 2 and "many_map_conversion" not in codes(g) and "map_conversion_duplicates" in codes(g, "note")
        r = adopt(b)
        assert r["ok"] and r["warnings"] == [] and r["result"]["east"] == 2600000000.0
    finally:
        b.close()


def test_4_채택은_기본이_번호가_가장_작은_것이고_conversion_으로_다른_것을_고른다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=GEOV2)
    try:
        ids = conv_ids(geo(b))
        h0 = hs(b)
        r = ok(adopt(b))
        assert r["conversion"] == ids[0] and r["east"] == 2600000000.0 and r["north_angle"] == pytest.approx(ANG, abs=1e-9)
        g = geo(b)
        assert g["adopted"] is True
        ok(b.run("history.undo", {}, project=FP))
        assert hs(b) == h0
        r2 = ok(adopt(b, conversion=ids[1]))                                                                     # 둘째를 고른다
        assert r2["conversion"] == ids[1] and (r2["east"], r2["north"], r2["crs"]) == (2600100000.0, 1200100000.0, "EPSG:2056-B") and r2["north_angle"] == pytest.approx(10.0, abs=1e-9)
        assert ok(b.run("coords.get", {}, project=FP))["east"] == 2600100000.0
        g2 = geo(b)
        assert g2["adopted"] is False and g2["selected_conversion"] == ids[0]                                    # 지금 공유 좌표는 정본(첫째)과 다르다
        assert geo(b, conversion=ids[1])["adopted"] is True                                                      # 둘째를 정본으로 보면 채택한 상태
        ok(b.run("history.undo", {}, project=FP))
        assert hs(b) == h0
        ok(b.run("history.redo", {}, project=FP))
        assert ok(b.run("coords.get", {}, project=FP))["east"] == 2600100000.0
    finally:
        b.close()


def test_4_georef_conversion_은_읽기만_하고_프로젝트와_IFC_는_그대로다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=GEOV2)
    try:
        ids = conv_ids(geo(b))
        h0, ifc0 = hs(b), b.export("o0.ifc", FP).read_bytes()
        rev0 = ok(b.run("project.info", {}, project=FP))["rev"]
        g = geo(b, conversion=ids[1])
        assert g["selected_conversion"] == ids[1] and g["selection_rule"] == "explicit" and g["adopt"]["east"] == 2600100000.0 and g["map_conversion"]["east"] == 2600100000.0
        assert g["crs"]["name"] == "EPSG:2056-B" and [e["selected"] for e in g["map_conversions"]] == [False, True]
        assert hs(b) == h0 and ok(b.run("project.info", {}, project=FP))["rev"] == rev0 and b.export("o1.ifc", FP).read_bytes() == ifc0
    finally:
        b.close()


def test_4_없는_번호는_NOT_FOUND_이고_아무것도_쓰지_않는다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=GEOV2)
    try:
        ids = conv_ids(geo(b))
        h0 = hs(b)
        for call in (lambda: b.run("coords.georef", {"conversion": 31337}, project=FP), lambda: adopt(b, conversion=31337)):
            e = err(call(), "NOT_FOUND")
            assert e["path"] == "/conversion" and e["details"]["available"] == ids and e["details"]["total"] == 2 and "map_conversions" in e["hint"]
        assert hs(b) == h0 and ok(b.run("coords.get", {}, project=FP))["default"] is True
        for bad in (0, -1, 2**31):
            assert not b.run("coords.adopt", {"conversion": bad}, project=FP)["ok"] and not b.run("coords.georef", {"conversion": bad}, project=FP)["ok"]    # 스키마 오류
        assert not b.run("coords.adopt", {"conversion": None}, project=FP)["ok"]                                  # 명시적 null 거부
    finally:
        b.close()


def test_4_지리_참조가_없는_파일에서_번호를_주면_NOT_FOUND(tmp_path):
    b = mk_multi(tmp_path, mc=None)
    try:
        e = err(adopt(b, conversion=5), "NOT_FOUND")
        assert e["path"] == "/conversion" and e["details"]["available"] == [] and e["hint"]
        e2 = err(b.run("coords.georef", {"conversion": 5}, project=FP), "NOT_FOUND")
        assert e2["details"]["total"] == 0
    finally:
        b.close()


def test_4_가져온_파일이_아니면_번호를_줘도_이전과_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        g = ok(b.run("coords.georef", {"conversion": 3}))
        assert g == {"has_base": False, "present": False, "map_conversion": None, "crs": None, "true_north": None, "site": None, "issues": [], "adoptable": False, "adopt": None, "adopted": False}
        assert err(b.run("coords.adopt", {"conversion": 3}), "NOT_FOUND")
    finally:
        b.close()


def test_4_고른_것이_채택할_수_없으면_거절하고_이유를_알린다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=dict(GEOV2, scale=1.0))                                                        # 둘째는 유효 배율 1000
    try:
        g = geo(b)
        ids = conv_ids(g)
        assert g["map_conversions"][1]["adoptable"] is False and g["map_conversions"][1]["problems"] == ["scale_effective"] and g["adoptable"] is True
        h0 = hs(b)
        e = err(adopt(b, conversion=ids[1]))
        assert "유효 배율" in e["message"] and "issues" in e["hint"]
        assert hs(b) == h0
        assert ok(adopt(b))["conversion"] == ids[0]                                                                # 기본(첫째)은 채택된다
    finally:
        b.close()


@pytest.mark.parametrize("kw,code", [
    (dict(mc=dict(GEOV, scale=1.0)), "scale_effective"),
    (dict(mc=dict(GEOV, unit="parcel")), "map_unit"),
    (dict(mc=dict(GEOV, e=2e10)), "range"),
    (dict(mc=dict(GEOV, ang=None, ab=0.0, orr=0.0)), "axis_zero"),
])
def test_4_채택할_수_없는_이유에는_사람이_읽을_문장과_고치는_방법이_따라온다(tmp_path, kw, code):
    b = mk_foreign(tmp_path, **kw)
    try:
        g = geo(b)
        errs = [i for i in g["issues"] if i["level"] == "error"]
        assert [i["code"] for i in errs] == [code] and errs[0]["fix"] == GEO.FIX[code] and errs[0]["message"] and errs[0]["fix"] != errs[0]["message"]
        assert all("fix" not in i for i in g["issues"] if i["level"] != "error")                                 # 알림·경고에는 fix 가 없다(이전과 같다)
        e = err(adopt(b))
        assert "issues" in e["hint"] and "고치는 방법" in e["hint"] and GEO.FIX[code][:12] in e["hint"] and errs[0]["message"][:20] in e["message"]
    finally:
        b.close()


def test_4_고치는_방법은_오류_코드마다_있고_채택_가능한_파일의_항목에는_없다(tmp_path):
    f, ctx, _ = _mini(schema="IFC4X3_ADD2")
    _add_scaled(f, ctx, fx=1.0, fy=1.0, fz=2.0)
    d = describe(f)
    assert [(i["code"], i["fix"]) for i in d["issues"] if i["level"] == "error"] == [("scaled", GEO.FIX["scaled"])]
    assert all(v and not v.isspace() for v in GEO.FIX.values()) and {"scaled_scale", "scaled_unreadable", "conversion_not_found", "scale_effective", "map_unit", "range"} <= set(GEO.FIX)
    b = mk_foreign(tmp_path)
    try:
        assert all("fix" not in i for i in geo(b)["issues"])
    finally:
        b.close()


def test_4_ifc_import_georef_conversion_으로_가져오며_고른_것을_채택한다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        multi_ifc(b, tmp_path, extra_mc=GEOV2)
        b.import_ifc("foreign.ifc", "p0.dobim")
        ids = conv_ids(ok(b.run("coords.georef", {}, project="p0.dobim")))
        r = b.run("ifc.import", {"source": "foreign.ifc", "path": "p1.dobim", "guid": "5d0b1a50-0000-4a00-8000-0d0b1a5000f5", "adopt_georef": True, "georef_conversion": ids[1]})
        assert r["ok"], r
        res = r["result"]
        assert res["georef"]["adopted"] is True and res["georef"]["conversion"] == ids[1] and res["georef"]["east"] == 2600100000.0 and res["rev"] == 1
        r0 = b.run("ifc.import", {"source": "foreign.ifc", "path": "p2.dobim", "guid": "5d0b1a50-0000-4a00-8000-0d0b1a5000f5", "adopt_georef": True})
        assert r0["ok"] and r0["result"]["georef"]["conversion"] == ids[0] and r0["result"]["georef"]["east"] == 2600000000.0                    # 생략하면 번호가 가장 작은 것
        c0 = ok(b.run("coords.get", {}, project="p2.dobim"))
        c1 = ok(b.run("coords.get", {}, project="p1.dobim"))
        assert c0["east"] == 2600000000.0 and c1["east"] == 2600100000.0
        # 가져온 뒤 coords.adopt conversion 을 따로 부른 것과 같은 결과(모델 해시)
        b.import_ifc("foreign.ifc", "p3.dobim")
        ok(b.run("coords.adopt", {"conversion": ids[1]}, project="p3.dobim"))
        assert hs(b, "p3.dobim") == hs(b, "p1.dobim")
    finally:
        b.close()


def test_4_ifc_import_georef_conversion_은_adopt_georef_없이_줄_수_없고_없는_번호는_경고만_한다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        multi_ifc(b, tmp_path, extra_mc=GEOV2)
        r = b.run("ifc.import", {"source": "foreign.ifc", "path": "p1.dobim", "georef_conversion": 5})
        assert not r["ok"] and r["error"]["code"] == "SCHEMA_INVALID" and not (tmp_path / "p1.dobim").exists()
        r = b.run("ifc.import", {"source": "foreign.ifc", "path": "p1.dobim", "adopt_georef": True, "georef_conversion": 31337})
        assert r["ok"] and r["result"]["georef"]["adopted"] is False and r["result"]["georef"]["code"] == "NOT_FOUND" and r["result"]["rev"] == 0       # 가져오기는 끝난다
        assert any("채택하지 않았다" in w for w in r["result"]["warnings"])
        assert ok(b.run("coords.get", {}, project="p1.dobim"))["default"] is True
    finally:
        b.close()


# ---------------------------------------------------------------- 4b. IFC4 파일 안의 IfcMapConversionScaled (문자열 수준)
def test_4_IFC4_파일_안의_Scaled_줄을_가져온_프로젝트에서_읽는다(tmp_path):
    b = mk_multi(tmp_path, mc=None, scaled=[dict(e=2600000.0, n=1200000.0, h=400.0, ang=ANG, fx=0.001, fy=0.001, fz=0.001, unit="m", name="EPSG:2056")])
    try:
        g = geo(b)
        sid = b.scaled_ids[0]
        assert g["present"] is True and g["map_conversions_total"] == 1 and g["selected_conversion"] == sid
        mc = g["map_conversion"]
        assert mc["class"] == "IfcMapConversionScaled" and (mc["east"], mc["north"], mc["elevation"]) == (2600000000.0, 1200000000.0, 400000.0) and mc["effective_scale"] == pytest.approx(1.0)
        assert g["crs"]["name"] == "EPSG:2056" and g["adoptable"] is True and "scaled_uniform" in codes(g, "note") and g["map_conversions"][0]["class"] == "IfcMapConversionScaled"
        r = ok(adopt(b))
        assert r["conversion"] == sid and (r["east"], r["north"], r["elevation"], r["crs"]) == (2600000000.0, 1200000000.0, 400000.0, "EPSG:2056") and r["north_angle"] == pytest.approx(ANG, abs=1e-9)
        pts = [[0, 0], [6000, 0], [1200, -3400]]                                                                   # 채택한 값이 변환에 쓰인다(외래 원본 값으로 직접 계산)
        got = ok(b.run("coords.transform", {"points": pts}, project=FP))["points"]
        for p, q in zip(pts, got):
            assert q == pytest.approx(list(expect_shared(*p)), abs=1e-5)
    finally:
        b.close()


def test_4_IFC4_파일_안의_Scaled_와_일반_변환이_함께_있으면_둘을_모두_본다(tmp_path):
    b = mk_multi(tmp_path, scaled=[dict(e=2600100.0, n=1200100.0, h=400.0, ang=10.0, fx=0.001, fy=0.001, fz=0.001, unit="m", name="EPSG:2056-B"),
                                   dict(fx=1.0, fy=1.0, fz=3.0)])
    try:
        g = geo(b)
        ids = conv_ids(g)
        assert g["map_conversions_total"] == 3 and ids[0] < ids[1] < ids[2] and [e["class"] for e in g["map_conversions"]] == ["IfcMapConversion", "IfcMapConversionScaled", "IfcMapConversionScaled"]
        assert g["selected_conversion"] == ids[0] and "many_map_conversion" in codes(g, "warn")
        assert g["map_conversions"][2]["adoptable"] is False and g["map_conversions"][2]["problems"] == ["scaled"] and g["map_conversions"][1]["adoptable"] is True
        assert ok(adopt(b, conversion=ids[1]))["east"] == 2600100000.0
        e = err(adopt(b, conversion=ids[2], overwrite=True))
        assert "축별 배율" in e["message"] and ok(b.run("coords.get", {}, project=FP))["east"] == 2600100000.0       # 거절하면 그대로
    finally:
        b.close()


def test_4_축별_배율이_다른_Scaled_는_조회만_하고_채택은_거절한다(tmp_path):
    b = mk_multi(tmp_path, mc=None, scaled=[dict(e=1.0, n=2.0, fx=1.0, fy=1.0, fz=2.0)])
    try:
        h0 = hs(b)
        g = geo(b)
        assert g["adoptable"] is False and g["adopt"] is None and "scaled" in codes(g, "error") and g["map_conversion"]["raw"]["factor_z"] == 2.0
        e = err(adopt(b))
        assert "축별 배율" in e["message"] and "issues" in e["hint"] and hs(b) == h0
        r = b.run("ifc.import", {"source": "foreign.ifc", "path": "p2.dobim", "adopt_georef": True})
        assert r["ok"] and r["result"]["georef"]["adopted"] is False and r["result"]["georef"]["code"] == "CONSTRAINT"
    finally:
        b.close()


def test_4_Scaled_줄이_읽을_수_없으면_후보로_싣고_채택하지_않는다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        b.export("t0.ifc")
        patch_foreign(tmp_path / "t0.ifc", tmp_path / "foreign0.ifc", mc=None)
        t = (tmp_path / "foreign0.ifc").read_bytes()
        i = t.rfind(b"ENDSEC;")
        (tmp_path / "foreign.ifc").write_bytes(t[:i] + b"#9000=IFCMAPCONVERSIONSCALED(#1,#2,1.,2.);\n" + t[i:])
        assert b.import_ifc("foreign.ifc", FP)["ok"]
        g = geo(b)
        assert conv_ids(g) == [9000] and g["adoptable"] is False and "scaled_unreadable" in codes(g, "error") and g["map_conversion"]["unreadable"] is True
        assert err(adopt(b))["hint"]
    finally:
        b.close()


def test_4_Scaled_가_없는_파일은_원본_바이트를_훑어도_결과가_같다(tmp_path):
    b = mk_foreign(tmp_path)
    try:
        eng = b.env.engine(FP)
        assert eng.georef_scaled() == [] and eng.georef_scaled() is eng.georef_scaled()                           # 한 번만 만든다
        g = geo(b)
        assert g["map_conversions_total"] == 1 and "many_map_conversion" not in codes(g)
    finally:
        b.close()


# ---------------------------------------------------------------- 5. 하위호환
OLD_KEYS = {"has_base", "present", "schema", "length_unit_mm", "map_conversion", "crs", "true_north", "site", "issues", "adoptable", "adopt", "adopted"}
NEW_KEYS = {"map_conversions", "map_conversions_total", "selected_conversion", "selection_rule"}


def test_5_하나뿐인_프로젝트는_기존_키가_그대로이고_새_키만_더한다(tmp_path):
    b = mk_foreign(tmp_path, true_north=tn_of(ANG), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0)
    try:
        g = geo(b)
        assert set(g) == OLD_KEYS | NEW_KEYS
        assert [i["code"] for i in g["issues"]] == ["scale"] and g["map_conversions_total"] == 1 and g["map_conversions"][0]["selected"] is True
        assert set(g["map_conversion"]) == {"owner", "raw", "map_unit", "map_unit_mm", "effective_scale", "north_angle", "east", "north", "elevation"}
        assert g["adopt"] == {"east": 2600000000.0, "north": 1200000000.0, "elevation": 400000.0, "north_angle": pytest.approx(ANG, abs=1e-9), "crs": "EPSG:2056",
                              "latitude": pytest.approx(37.566422222222, abs=1e-9), "longitude": pytest.approx(126.977777777778, abs=1e-9)}
        assert len(json.dumps(g)) < 3600
        r = ok(adopt(b))
        assert set(r) == {"changed", "adopted", "conversion", "east", "north", "elevation", "north_angle", "crs", "latitude", "longitude", "default", "id", "true_north", "east_axis"}
        assert r["conversion"] == g["selected_conversion"]
    finally:
        b.close()


def test_5_지리_참조가_없는_가져온_프로젝트는_빈_목록이다(tmp_path):
    b = mk_foreign(tmp_path, mc=None)
    try:
        g = geo(b)
        assert g["map_conversions"] == [] and g["map_conversions_total"] == 0 and g["selected_conversion"] is None and g["selection_rule"] is None
        assert g["present"] is False and g["adoptable"] is False and set(g) == OLD_KEYS | NEW_KEYS
        e = err(adopt(b), "NOT_FOUND")
        assert "IfcMapConversion" in e["message"]
    finally:
        b.close()


def test_5_위경도만_채택하는_파일의_응답에는_conversion_이_없다(tmp_path):
    b = mk_foreign(tmp_path, mc=None, lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0])
    try:
        r = ok(adopt(b))
        assert "conversion" not in r and r["latitude"] == pytest.approx(37.566422222222, abs=1e-9)
        r2 = b.run("ifc.import", {"source": "foreign.ifc", "path": "p9.dobim", "adopt_georef": True})
        assert r2["ok"] and r2["result"]["georef"]["adopted"] is True and "conversion" not in r2["result"]["georef"]
    finally:
        b.close()


def test_5_읽기_명령을_불러도_외래_파일의_내보내기_바이트는_그대로다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=GEOV2, true_north=tn_of(ANG))
    try:
        h0, ifc0 = hs(b), b.export("o0.ifc", FP).read_bytes()
        ids = conv_ids(geo(b))
        geo(b, conversion=ids[1])
        assert hs(b) == h0 and b.export("o1.ifc", FP).read_bytes() == ifc0
    finally:
        b.close()


# ---------------------------------------------------------------- 6. IFC 소유 규칙·왕복
def test_6_여러_변환을_채택해도_외래_IfcMapConversion_들은_그대로이고_정의만_더해진다(tmp_path):
    import ifcopenshell
    b = mk_multi(tmp_path, extra_mc=GEOV2, true_north=tn_of(ANG))
    try:
        f0 = ifcopenshell.open(str(b.export("o0.ifc", FP)))
        before = [(m.id(), m.Eastings, m.Northings, m.XAxisAbscissa, m.TargetCRS.Name) for m in f0.by_type("IfcMapConversion")]
        ids = conv_ids(geo(b))
        assert len(before) == 2
        ok(adopt(b, conversion=ids[1]))
        out = b.export("o1.ifc", FP)
        f = ifcopenshell.open(str(out))
        assert [(m.id(), m.Eastings, m.Northings, m.XAxisAbscissa, m.TargetCRS.Name) for m in f.by_type("IfcMapConversion")] == before    # 두 개 그대로(중복 없음)
        assert all(m.TargetCRS.Description != GEO.MARK for m in f.by_type("IfcMapConversion")) and _ifc_errors(f) == []
        assert b.export("o2.ifc", FP).read_bytes() == out.read_bytes()
        r = b.import_ifc("o1.ifc", "g.dobim")                                                                      # 왕복: 정의로 되살고 외래 변환은 그대로
        assert r["ok"] and not r["result"]["warnings"], r
        gg = ok(b.run("coords.georef", {}, project="g.dobim"))
        assert gg["map_conversions_total"] == 2 and geo(b, conversion=ids[1])["adopted"] is True and hs(b, "g.dobim") == hs(b)
        assert b.export("o3.ifc", "g.dobim").read_bytes() == out.read_bytes()
    finally:
        b.close()


def test_6_채택을_풀면_IFC_가_처음_바이트로_돌아간다(tmp_path):
    b = mk_multi(tmp_path, extra_mc=GEOV2)
    try:
        base = b.export("o0.ifc", FP).read_bytes()
        ids = conv_ids(geo(b))
        ok(adopt(b, conversion=ids[1]))
        assert b.export("o1.ifc", FP).read_bytes() != base
        ok(b.run("coords.set", {"reset": True}, project=FP))
        assert b.export("o2.ifc", FP).read_bytes() == base
    finally:
        b.close()


def test_6_IFC2X3_로_내보내도_검증_오류가_없다(tmp_path):
    import ifcopenshell
    b = mk_multi(tmp_path, extra_mc=GEOV2, true_north=tn_of(ANG))
    try:
        ok(adopt(b))
        r = destructive(b, "ifc.export", {"path": "x3.ifc", "schema": "IFC2X3"}, project=FP)
        assert r["ok"] and any(x["class"] == "IfcMapConversion" for x in r["result"]["losses"]), r
        f = ifcopenshell.open(str(tmp_path / "x3.ifc"))
        assert f.schema == "IFC2X3" and b"IFCMAPCONVERSION" not in (tmp_path / "x3.ifc").read_bytes().upper() and _ifc_errors(f) == []
    finally:
        b.close()


def test_6_IFC4_파일_안의_Scaled_채택은_내보낸_IFC4_가_검증_오류_없이_공유_좌표를_담는다(tmp_path):
    import ifcopenshell
    b = mk_multi(tmp_path, mc=None, scaled=[dict(e=2600000.0, n=1200000.0, h=400.0, ang=ANG, fx=0.001, fy=0.001, fz=0.001, unit="m", name="EPSG:2056")])
    try:
        ok(adopt(b))
        out = b.export("o1.ifc", FP)
        f = ifcopenshell.open(str(out))
        ms = f.by_type("IfcMapConversion")
        assert b"IFCMAPCONVERSIONSCALED" not in out.read_bytes().upper()                                            # 스키마가 모르는 줄은 내보낼 때 남지 않는다(열 때 버려졌다)
        assert len(ms) == 1 and ms[0].TargetCRS.Description == GEO.MARK and ms[0].Eastings == 2600000000.0 and ms[0].TargetCRS.Name == "EPSG:2056"   # 채택한 값을 DoBIM 이 쓴다
        assert _ifc_errors(f) == []
        assert ok(b.run("coords.get", {}, project=FP))["external"] is False                                        # 외래 IfcMapConversion 이 남지 않았으니 외래가 아니다
        assert b.export("o2.ifc", FP).read_bytes() == out.read_bytes()
        g = geo(b)                                                                                                  # 내보낸 뒤에도 같은 세션에서 읽을 수 있다(DoBIM 이 쓴 변환이 더해져도 정본은 외래 줄)
        assert g["adopted"] is True and g["selected_conversion"] == b.scaled_ids[0] and g["map_conversion"]["class"] == "IfcMapConversionScaled"
        r = b.import_ifc("o1.ifc", "g.dobim")
        assert r["ok"] and hs(b, "g.dobim") == hs(b)                                                               # 왕복 해시 같음
    finally:
        b.close()


def test_6_번호가_가장_작은_변환이_DoBIM_이_쓴_것이면_채택하지_않고_외래_변환은_고를_수_있다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("coords.set", {"east": 10.0, "north_angle": 20.0, "crs": "MINE"}))
        b.export("t1.ifc")
        f = ifcopenshell.open(str(tmp_path / "t1.ifc"))
        _add_map(f, _model_ctx(f), **GEOV)                                                                          # 번호가 더 큰 외래 변환
        f.write(str(tmp_path / "foreign.ifc"))
        assert b.import_ifc("foreign.ifc", FP)["ok"]
        g = geo(b)
        ids = conv_ids(g)
        assert g["map_conversions_total"] == 2 and g["map_conversions"][0]["owner"] == "dobim" and g["map_conversions"][1]["owner"] == "external" and g["adoptable"] is False
        assert "DoBIM" in err(adopt(b))["message"]
        assert ok(b.run("coords.get", {}, project=FP))["external"] is False                                          # 번호가 가장 작은 것이 DoBIM 이 쓴 것이라 외래로 보지 않는 기존 규칙 그대로
        g1 = geo(b, conversion=ids[1])
        assert g1["adoptable"] is True and g1["adopt"]["east"] == 2600000000.0
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 스키마·예시·동작 표
def test_7_명령_스키마_예시와_동작_표(tmp_path):
    from dobim_core import registry
    reg = registry.load()
    for n, kind, risk in (("coords.georef", "query", "read"), ("coords.adopt", "mutation", "write")):
        assert n in reg and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "project.coords" and reg[n].since == "0.48"
        assert {"conversion": 12} in reg[n].examples and {} in reg[n].examples
    assert "conversion" in reg["coords.georef"].args_model.model_fields and "conversion" in reg["coords.adopt"].args_model.model_fields and "georef_conversion" in reg["ifc.import"].args_model.model_fields
    assert len(registry.load()) == len(reg) == 448                                                              # 명령 9개를 더한 W2 예순 번째 PR 이 기대 개수를 417 -> 426 으로 고쳤고, 명령 12개를 더한 W2 예순두 번째 PR 이 426 -> 438 로, 명령 1개(dopt.work.set)를 더한 W2 예순세 번째 PR 이 438 -> 439 로 고쳤다, 명령 1개(dopt.copy)를 더한 W2 예순네 번째 PR 이 439 -> 440 으로 고쳤다, 명령 1개(schedule.compare)를 더한 W2 예순다섯 번째 PR 이 440 -> 441 로 고쳤다, 명령 1개(phase.follow_host)를 더한 W2 일흔 번째 PR 이 441 -> 442 로 고쳤다, 명령 2개(phase.filter.set·phase.graphic.set)를 더한 W2 일흔두 번째 PR 이 442 -> 444 로 고쳤다, 명령 1개(space.rebound)를 더한 W2 일흔네 번째 PR 이 444 -> 445 로 고쳤다, 명령 1개(phase.move)를 더한 W2 일흔여섯 번째 PR 이 445 -> 446 으로 고쳤다, 명령 2개(spacesep.create·spacesep.set)를 더한 W2 여든한 번째 PR 이 446 -> 448 로 고쳤다
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    assert any(a["id"] == "project.coords" and a["commands"] == ["coords.get", "coords.set", "coords.transform", "coords.georef", "coords.adopt"] for a in acts)
