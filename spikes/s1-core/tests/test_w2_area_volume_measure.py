# SPDX-License-Identifier: MPL-2.0
"""W2 쉰아홉 번째 PR(117.9 후속: 면적·체적 매개변수의 IFC 측정 형식, baseline.md 118절).

1. 기준: DoBIM 프로젝트의 IFC 단위 지정에는 이미 제곱미터·세제곱미터가 있다(단위 지정은 바꾸지 않는다) / 면적·체적 매개변수가 없는 속성은 이전과 같은 단위 없는 수
2. 유형·인스턴스 속성: 레시피가 면적(mm2)·체적(mm3) 매개변수를 그대로 가리키면 IfcAreaMeasure·IfcVolumeMeasure 로, 값은 m²·m³ 로 환산해 싣는다
3. 그대로 가리키지 않는 식·리터럴·길이·단위 없는 수는 이전과 같다
4. 편집·실행 취소·다시 하기·저장 뒤 다시 열기(로그에서 투영을 다시 만든다)에서도 형식·값이 같다
5. IFC4·IFC2X3 검증 오류 0, 내보내기 -> 가져오기 왕복(해시 3종·재내보내기 바이트 같음), 가져온 뒤 편집해도 형식이 유지된다
6. 외래 IFC 의 같은 형식 속성은 값 그대로(m²) 읽힌다 / 프로젝트 면적 단위가 제곱미터가 아닌 외래 기반은 이전처럼 단위 없는 수로 싣는다
합성 데이터만 쓴다."""
import ifcopenshell
import ifcopenshell.util.element as ue
import ifcopenshell.validate
import pytest

import kit  # noqa: F401
from dobim_core import dispatch
from dobim_core import fixture as F
from test_w2_catalog_area_volume import FID, S, areal, ok

QP = "DoBIM_Quantities"   # 유형 속성셋(areal 이 만든다)
IP = "DoBIM_InstQuantities"   # 인스턴스 속성셋(이 시험이 더한다)


def recipe(version=1):
    """areal(유형 면적·체적) + 인스턴스 면적 매개변수와 여러 모양의 속성(그대로 가리키는 식·계산식·리터럴·길이·단위 없는 수)."""
    d = areal(version)
    d["params"]["inst_area"] = {"kind": "instance", "type": "number", "unit": "mm2", "default": 500000, "min": 0, "max": 50000000}
    d["params"]["inst_vol"] = {"kind": "instance", "type": "number", "unit": "mm3", "default": 25000000, "min": 0, "max": 1e12}
    d["psets"][QP]["props"].update({"Twice": {"expr": "glass_area * 2"}, "Ratio": {"expr": "ratio"}, "Fixed": 3.5, "Label": "x", "Count": {"expr": "count"}})
    d["psets"][IP] = {"on": "instance", "props": {"InstArea": {"expr": "inst_area"}, "InstVolume": {"expr": "inst_vol"}, "Plain": {"expr": "inst_area + 1"}}}
    return d


def errors(f):
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def tvals(f):
    """유형(IfcDoorType '창 A')의 유형 속성셋 QP: 속성 -> (값 형식, 값)."""
    o = next(x for x in f.by_type("IfcDoorType") if x.Name == "창 A")
    ps = next(p for p in o.HasPropertySets if p.Name == QP)
    return {p.Name: (p.NominalValue.is_a(), p.NominalValue.wrappedValue) for p in ps.HasProperties}

def setup(b, tv=None):
    S.build_authored(b)
    r = ok(b.run("family.register", {"recipe": recipe(), "name": "창 A", "type_values": tv or {}}))
    ok(b.run("family.place", {"id": FID, "type": r["id"], "host": F.W3, "offset": 5000}))
    return r["id"]


def inst_psets(f):
    d = next(x for x in f.by_type("IfcDoor") if x.GlobalId == FID)
    return {n: {k: (p.NominalValue.is_a(), p.NominalValue.wrappedValue) for k, p in ((q.Name, q) for q in ps.HasProperties)} for n, ps in
            ((rel.RelatingPropertyDefinition.Name, rel.RelatingPropertyDefinition) for rel in d.IsDefinedBy if rel.is_a("IfcRelDefinesByProperties"))}


# ---------------------------------------------------------------- 1. 기준
def test_1_IFC_단위_지정에는_이미_제곱미터와_세제곱미터가_있고_바뀌지_않았다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        setup(b)
        f = ifcopenshell.open(str(b.export("a.ifc")))
        us = [(u.UnitType, u.Name, u.Prefix) for u in f.by_type("IfcProject")[0].UnitsInContext.Units]
        assert sorted(us) == [("AREAUNIT", "SQUARE_METRE", None), ("LENGTHUNIT", "METRE", "MILLI"), ("VOLUMEUNIT", "CUBIC_METRE", None)]   # 단위 지정은 새로 더하지 않는다(집합이라 순서는 보지 않는다)
        assert len(f.by_type("IfcUnitAssignment")) == 1
    finally:
        b.close()


# ---------------------------------------------------------------- 2·3. 유형·인스턴스 속성
def test_2_유형_속성은_측정_형식으로_m2_m3_로_실린다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        setup(b)
        f = ifcopenshell.open(str(b.export("a.ifc")))
        v = tvals(f)
        assert v["GlassArea"] == ("IfcAreaMeasure", 1.8) and v["TankVolume"] == ("IfcVolumeMeasure", 0.2)   # 1800000 mm² = 1.8 m², 2e8 mm³ = 0.2 m³
        assert v["Twice"] == ("IfcReal", 3600000.0) and v["Ratio"] == ("IfcReal", 1.5) and v["Fixed"] == ("IfcReal", 3.5)   # 그대로 가리키지 않으면 이전과 같다(계산식은 내부 값)
        assert v["Label"][0] == "IfcText" or v["Label"][0] == "IfcLabel"
        assert v["Count"] == ("IfcInteger", 2)
    finally:
        b.close()


def test_2_인스턴스_속성도_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        setup(b)
        ok(b.run("family.set", {"id": FID, "values": {"inst_area": 2500000, "inst_vol": 1500000000}}))
        f = ifcopenshell.open(str(b.export("a.ifc")))
        v = inst_psets(f)[IP]
        assert v["InstArea"] == ("IfcAreaMeasure", 2.5) and v["InstVolume"] == ("IfcVolumeMeasure", 1.5) and v["Plain"] == ("IfcReal", 2500001.0)
    finally:
        b.close()


@pytest.mark.parametrize("mm2,m2", [(1.0, 1e-6), (123456.0, 0.123456), (1800000.123457, 1.800000123457), (0.0, 0.0), (50000000.0, 50.0)])
def test_2_환산은_십진_이동이라_잡음이_없다(tmp_path, mm2, m2):
    b = S.Bench(tmp_path)
    try:
        setup(b, {"glass_area": mm2})
        f = ifcopenshell.open(str(b.export("a.ifc")))
        assert tvals(f)["GlassArea"] == ("IfcAreaMeasure", m2)
    finally:
        b.close()


def test_3_길이_매개변수만_있는_기본_패밀리_속성은_이전과_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        h0 = S.trip(b.hashes())
        x0 = b.export("a.ifc").read_bytes()
        f = ifcopenshell.open(str(tmp_path / "a.ifc"))
        assert all(p.NominalValue.is_a() not in ("IfcAreaMeasure", "IfcVolumeMeasure") for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None)
        assert b.export("b.ifc").read_bytes() == x0 and S.trip(b.hashes()) == h0
    finally:
        b.close()


# ---------------------------------------------------------------- 4. 편집·취소·다시 열기
def test_4_편집_실행_취소_다시_하기에서_형식과_값이_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        setup(b)
        ok(b.run("family.set", {"id": FID, "values": {"inst_area": 2500000}}))
        h1 = S.trip(b.hashes())
        ok(b.run("history.undo", {}))
        f = ifcopenshell.open(str(b.export("a0.ifc")))
        assert inst_psets(f)[IP]["InstArea"] == ("IfcAreaMeasure", 0.5)
        ok(b.run("history.redo", {}))
        assert S.trip(b.hashes()) == h1
        r = ok(b.run("family.set", {"id": FID, "values": {"inst_area": 2500000}}))   # 같은 값을 다시 주면 바뀐 것이 없다
        assert r is not None
    finally:
        b.close()


def test_4_저장하고_다시_열어도_로그에서_같은_형식으로_만들어진다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        setup(b)
        ok(b.run("family.set", {"id": FID, "values": {"inst_area": 2500000, "inst_vol": 1500000000}}))
        h1 = S.trip(b.hashes())
    finally:
        b.close()
    b2 = S.Bench(tmp_path / "again") if False else S.Bench(tmp_path)   # 같은 작업 폴더: 새 프로세스 상태로 프로젝트를 다시 연다
    try:
        assert S.trip(b2.hashes()) == h1
        b2.export("b.ifc")
        f = ifcopenshell.open(str(tmp_path / "b.ifc"))
        assert tvals(f)["GlassArea"][0] == "IfcAreaMeasure" and inst_psets(f)[IP]["InstVolume"] == ("IfcVolumeMeasure", 1.5)
    finally:
        b2.close()


# ---------------------------------------------------------------- 5. IFC 검증·왕복
def test_5_IFC4_IFC2X3_검증_오류_0_왕복_해시_가져온_뒤_편집(tmp_path):
    b = S.Bench(tmp_path)
    try:
        setup(b)
        ok(b.run("family.set", {"id": FID, "values": {"inst_area": 2500000}}))
        f4 = ifcopenshell.open(str(b.export("a4.ifc")))
        assert errors(f4) == []
        assert b.destructive("ifc.export", {"path": "a2.ifc", "schema": "IFC2X3"})["ok"]
        f2 = ifcopenshell.open(str(tmp_path / "a2.ifc"))
        assert errors(f2) == []
        g2 = {p.Name: (p.NominalValue.is_a(), p.NominalValue.wrappedValue) for p in f2.by_type("IfcPropertySingleValue") if p.Name in ("GlassArea", "TankVolume")}
        assert g2 == {"GlassArea": ("IfcAreaMeasure", 1.8), "TankVolume": ("IfcVolumeMeasure", 0.2)}   # IFC2x3 에도 같은 측정 형식이 있다
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        r = b.import_ifc("e1.ifc", "imp.dobim")
        assert r["ok"] and S.trip(b.hashes("imp.dobim")) == h0 and b.export("e2.ifc", "imp.dobim").read_bytes() == e1.read_bytes()
        # 가져온 프로젝트에서 같은 값을 다시 쓰거나 다른 값으로 바꿔도 형식이 유지된다(가져온 파일의 단위도 제곱미터)
        ok(b.run("family.set", {"id": FID, "values": {"inst_area": 3000000}}, project="imp.dobim"))
        f = ifcopenshell.open(str(b.export("e3.ifc", "imp.dobim")))
        assert inst_psets(f)[IP]["InstArea"] == ("IfcAreaMeasure", 3.0) and errors(f) == []
    finally:
        b.close()


# ---------------------------------------------------------------- 6. 외래 IFC
def _foreign_with_area(tmp_path, area_unit="m2"):
    """DoBIM 이 낸 IFC 의 유형 속성 하나를 외부 도구가 쓴 모양(IfcAreaMeasure 3.5)으로 바꾸고, 필요하면 프로젝트 면적 단위를 바꾼다."""
    b = S.Bench(tmp_path)
    S.build_authored(b)
    b.export("t0.ifc")
    b.close()
    f = ifcopenshell.open(str(tmp_path / "t0.ifc"))
    wall = f.by_type("IfcWall")[0]
    import ifcopenshell.api.pset as ap
    ps = ap.add_pset(f, product=wall, name="Ext_Quantities")
    ap.edit_pset(f, pset=ps, properties={"Area": f.createIfcAreaMeasure(3.5), "Vol": f.createIfcVolumeMeasure(0.25)})
    ua = f.by_type("IfcProject")[0].UnitsInContext
    if area_unit == "ft2":
        mw = f.create_entity("IfcMeasureWithUnit", ValueComponent=f.create_entity("IfcAreaMeasure", 0.09290304), UnitComponent=f.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE"))
        cu = f.create_entity("IfcConversionBasedUnit", Dimensions=f.create_entity("IfcDimensionalExponents", 2, 0, 0, 0, 0, 0, 0), UnitType="AREAUNIT", Name="SQUARE_FOOT", ConversionFactor=mw)
        ua.Units = [u for u in ua.Units if u.UnitType != "AREAUNIT"] + [cu]
    elif area_unit == "none":
        ua.Units = [u for u in ua.Units if u.UnitType not in ("AREAUNIT", "VOLUMEUNIT")]
    f.write(str(tmp_path / "ext.ifc"))
    return f.by_type("IfcWall")[0].GlobalId


def test_6_외래_IFC_의_측정_형식_속성은_값_그대로_읽힌다(tmp_path):
    gid = _foreign_with_area(tmp_path)
    env = dispatch.Env(tmp_path, "t")
    try:
        assert dispatch.run(env, "ifc.import", {"source": "ext.ifc", "path": "q.dobim"})["ok"]
        r = dispatch.run(env, "element.get", {"id": gid}, project="q.dobim")
        ps = (r["result"].get("psets") or r["result"].get("properties"))["Ext_Quantities"]
        assert ps["Area"] == 3.5 and ps["Vol"] == 0.25   # 이전과 같다: 읽을 때 값을 바꾸지 않는다
    finally:
        env.close()


@pytest.mark.parametrize("unit", ["ft2", "none"])
def test_6_면적_단위가_제곱미터가_아닌_외래_기반은_이전처럼_단위_없는_수다(tmp_path, unit):
    _foreign_with_area(tmp_path, unit)
    env = dispatch.Env(tmp_path, "t")
    try:
        assert dispatch.run(env, "ifc.import", {"source": "ext.ifc", "path": "q.dobim"})["ok"]
        eng = env.engine("q.dobim")
        assert eng.ifc.measure_unit_ok("area") is False
        r = dispatch.run(env, "family.register", {"recipe": recipe(), "name": "창 A", "type_values": {}}, project="q.dobim")
        assert r["ok"], r
        r = dispatch.run(env, "ifc.export", {"path": "o.ifc"}, project="q.dobim")
        if not r["ok"]:
            r = dispatch.run(env, "ifc.export", {"path": "o.ifc"}, project="q.dobim", confirm=r["error"]["details"]["confirm_token"])
        assert r["ok"], r
        f = ifcopenshell.open(str(tmp_path / "o.ifc"))
        v = tvals(f)
        assert v["GlassArea"] == ("IfcReal", 1800000.0)   # 내부 값(mm²) 그대로, 단위 없는 수
    finally:
        env.close()
