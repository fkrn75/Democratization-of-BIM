# SPDX-License-Identifier: MPL-2.0
"""W2 쉰아홉 번째 PR(113.9 후속: 외래 IFC4X3 가져오기, baseline.md 118절).

1. 재현(이전 동작): IFC4X3 파일은 가져올 수 없었다 / 설치된 ifcopenshell 이 여는 FILE_SCHEMA 이름
2. 받는 스키마 이름과 거절(IFC4X3_ADD2 만 받는다, 다른 IFC4X 이름은 UNSUPPORTED_SCHEMA)
3. 건축 요소만 있는 IFC4X3 파일 == 같은 내용의 IFC4 파일(모델 해시·도면 해시·분류가 같다: DoBIM 저작 요소도 IFC4X3 를 거쳐 저작으로 되살아난다)
4. IFC4X3 에만 있는 개체(정렬·도로·교량·포장·연석, 선형 배치)는 개수를 세어 경고하고 건너뛴다(조용히 버리지 않는다), 소속을 잃은 요소도 알린다
5. 공간 구조: 건물(IfcFacility 의 하위 타입)·층·요소, 시설 부분에 담긴 요소, 대지 없는 건물
6. 지리 참조: IfcMapConversion 은 IFC4 와 같게 읽힌다, IfcMapConversionScaled 는 읽힌다(113절), 지원하지 않는 좌표계는 건너뛴다
7. 내보내기는 IFC4 그대로(IFC4·IFC2X3 검증 오류 0, 왕복 해시 같음), IFC4·IFC2X3 가져오기는 그대로
합성 데이터만 쓴다(외래 IFC 는 시험 안에서 만든다, 저장소에 .ifc 를 두지 않는다)."""
import collections
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

import ifcopenshell
import ifcopenshell.api.context as api_context
import ifcopenshell.api.geometry as api_geom
import ifcopenshell.api.root as api_root
import ifcopenshell.api.spatial as api_spatial
import ifcopenshell.util.schema as US
import ifcopenshell.validate
import pytest

import ifc2x3_samples as S23
import kit  # noqa: F401
from conftest import ROOT
from dobim_core import dispatch
from dobim_core import fixture as F
from dobim_core import ifc2x3 as X2
from dobim_core import ifc4x3 as X3
from dobim_core import ifc_georef as GEO

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent.parent / "spikes" / "phase1-drawings"))
import foreign_corpus as FC  # noqa: E402
import scenarios as S  # noqa: E402
from test_w2_foreign_georef import GEOV, patch_foreign, tn_of  # noqa: E402
from test_w2_georef_multi import _add_scaled  # noqa: E402

X3NAME = "IFC4X3_ADD2"
FP = "p.dobim"


def ok(r):
    assert r["ok"], r
    return r["result"]


def to_x3(src, dst) -> dict:
    """IFC4 파일 -> IFC4X3_ADD2 파일(ifcopenshell 이전기). IFC4X3 에 없는 클래스(IfcDoorStyle 등 IFC2x3 에서 온 것)는 건너뛴다: 건너뛴 클래스별 개수를 돌려준다."""
    f4 = ifcopenshell.open(str(src))
    out = ifcopenshell.file(schema=X3NAME)
    m = US.Migrator()
    m.preprocess(f4, out)
    bad: dict = {}
    with contextlib.redirect_stdout(io.StringIO()):
        for e in f4:
            try:
                m.migrate(e, out)
            except Exception:
                bad[e.is_a()] = bad.get(e.is_a(), 0) + 1
    out.write(str(dst))
    return bad


def _ifc_errors(f):
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _ctx(f):
    return next(c for c in f.by_type("IfcGeometricRepresentationContext") if not c.is_a("IfcGeometricRepresentationSubContext"))


def _body(f):
    """Body 하위 문맥(없으면 모델 문맥 아래 만든다: IFC2x3 표본은 하위 문맥이 없다)."""
    sub = f.by_type("IfcGeometricRepresentationSubContext")
    return sub[0] if sub else api_context.add_context(f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=_ctx(f))


def _imp(ws: Path, src: Path, name: str, project: str = FP, **kw):
    shutil.copyfile(src, ws / name)
    env = dispatch.Env(ws, "t")
    r = dispatch.run(env, "ifc.import", {"source": name, "path": project, **kw})
    return env, r


def _views(env):
    return {k: v["lines_sha256"] for k, v in FC.render_project(env).items()}


def _hash(env, project=FP):
    h = env.engine(project).hashes()
    return h["state"], h["derived"]


def _base_bytes(eng) -> bytes:
    """가져오며 보존한 외래 기반 바이트(낮춘 IFC4)."""
    import zlib
    return zlib.decompress(eng.conn.execute("SELECT data FROM foreign_base WHERE id=1").fetchone()[0])


def _classes(env, project=FP):
    eng = env.engine(project)
    return dict(collections.Counter(eng.st.el[e]["ifc_class"] for e in eng.st.by_kind["foreign"]))


# ---- 합성 표본
@pytest.fixture(scope="module")
def foreign4(tmp_path_factory):
    """DoBIM 이 내보내지 않은 IFC2x3 표본을 IFC4 로 올린 것(ifc2x3_samples: 벽·문·창·공간·층 2개 등 18개 제품)과 그것을 IFC4X3 로 올린 것."""
    d = tmp_path_factory.mktemp("f4")
    S23.write(d / "f2.ifc", "mm")
    f4, w = X2.to_ifc4(ifcopenshell.open(str(d / "f2.ifc")))
    assert w == []
    for ty in list(f4.by_type("IfcDoorStyle")) + list(f4.by_type("IfcWindowStyle")):   # IFC2x3 유래 스타일(IFC4 에서 폐지 예정, IFC4X3 에 없다)은 뺀다
        for rel in list(f4.get_inverse(ty)):
            if rel.is_a("IfcRelDefinesByType"):
                f4.remove(rel)
        f4.remove(ty)
    f4.write(str(d / "f4.ifc"))
    skipped = to_x3(d / "f4.ifc", d / "f43.ifc")
    return d, skipped


@pytest.fixture(scope="module")
def native43(tmp_path_factory):
    """DoBIM 저작 프로젝트의 IFC4 내보내기(검증 오류 0)를 IFC4X3 로 올린 것."""
    d = tmp_path_factory.mktemp("n43")
    b = S.Bench(d)
    try:
        S.build_authored(b)
        b.export("n4.ifc")
    finally:
        b.close()
    assert to_x3(d / "n4.ifc", d / "n43.ifc") == {} and _ifc_errors(ifcopenshell.open(str(d / "n4.ifc"))) == []
    return d


def _add_infra(path, *, wall_in_part=True, linear_wall=True):
    """IFC4X3_ADD2 파일에 IFC4 에 없는 개체를 더한다: 도로(+도로 부분)·교량·정렬·연석·포장, 도로 부분에 담긴 벽, 선형 배치를 쓰는 벽."""
    f = ifcopenshell.open(str(path))
    site = f.by_type("IfcSite")[0]
    storey = f.by_type("IfcBuildingStorey")[0]
    body = _body(f)

    def mk(cls, name):
        return api_root.create_entity(f, ifc_class=cls, name=name)

    def agg(parts, whole):
        import ifcopenshell.api.aggregate as api_aggr
        api_aggr.assign_object(f, products=parts, relating_object=whole)

    road, part, bridge = mk("IfcRoad", "R"), mk("IfcRoadPart", "RP"), mk("IfcBridge", "B")
    agg([road, bridge], site)
    agg([part], road)
    al = mk("IfcAlignment", "AL")
    f.create_entity("IfcRelNests", GlobalId=ifcopenshell.guid.new(), RelatingObject=al, RelatedObjects=[mk("IfcAlignmentHorizontal", "H")])
    f.create_entity("IfcRelDeclares", GlobalId=ifcopenshell.guid.new(), RelatingContext=f.by_type("IfcProject")[0], RelatedDefinitions=[al])
    kerb, pave = mk("IfcKerb", "K"), mk("IfcPavement", "PV")
    walls = []
    if wall_in_part:
        w = mk("IfcWall", "도로부분 벽")
        rep = api_geom.add_wall_representation(f, context=body, length=3.0, height=2.5, thickness=0.2)
        api_geom.assign_representation(f, product=w, representation=rep)
        api_geom.edit_object_placement(f, product=w)
        walls.append(w)
    api_spatial.assign_container(f, products=[kerb, pave, *walls], relating_structure=part)
    if linear_wall:
        lw = mk("IfcWall", "선형 배치 벽")
        pts = [f.create_entity("IfcCartesianPoint", Coordinates=c) for c in ((0.0, 0.0), (1000.0, 0.0))]   # 곡선 좌표는 파일 단위(mm) 그대로
        pl = f.create_entity("IfcPolyline", Points=pts)
        expr = f.create_entity("IfcPointByDistanceExpression", DistanceAlong=f.create_entity("IfcNonNegativeLengthMeasure", 100.0), BasisCurve=pl)
        lw.ObjectPlacement = f.create_entity("IfcLinearPlacement", RelativePlacement=f.create_entity("IfcAxis2PlacementLinear", Location=expr))
        rep = api_geom.add_wall_representation(f, context=body, length=3.0, height=2.5, thickness=0.2)
        api_geom.assign_representation(f, product=lw, representation=rep)
        api_spatial.assign_container(f, products=[lw], relating_structure=storey)
    f.write(str(path))


# ---------------------------------------------------------------- 1. 재현·설치된 ifcopenshell
def test_1_재현_이전에는_IFC4X3_파일을_가져올_수_없었다_지금은_받는다(foreign4):
    """main 트리에서는 이 호출이 UNSUPPORTED_SCHEMA 로 거절된다(시험 이름의 '이전')."""
    d, _ = foreign4
    ws = Path(tempfile.mkdtemp())
    env, r = _imp(ws, d / "f43.ifc", "a.ifc")
    try:
        assert r["ok"], r
        assert r["result"]["schema"] == X3NAME and r["result"]["elements"] == {"authored": 0, "foreign": 18, "detached": 0}
    finally:
        env.close()


def test_1_설치된_ifcopenshell_은_IFC4X3_ADD2_만_연다(tmp_path):
    f = ifcopenshell.file(schema=X3NAME)
    assert f.schema == "IFC4X3" and f.schema_identifier == X3NAME
    p = tmp_path / "a.ifc"
    f.write(str(p))
    base = p.read_bytes().decode()
    assert re.findall(r"FILE_SCHEMA\(\('([^']*)'\)\)", base) == [X3NAME]
    for name in ("IFC4X3", "IFC4X3_ADD1", "IFC4X3_TC1", "IFC4X3_RC4", "IFC4X1"):
        p.write_bytes(re.sub(r"FILE_SCHEMA\(\('[^']*'\)\)", f"FILE_SCHEMA(('{name}'))", base).encode())
        with pytest.raises(Exception, match="Unsupported schema"):
            ifcopenshell.open(str(p))
    p.write_bytes(base.replace(X3NAME, X3NAME.lower()).encode())   # 이름의 대소문자는 가리지 않는다
    assert ifcopenshell.open(str(p)).schema_identifier == X3NAME


# ---------------------------------------------------------------- 2. 받는 이름과 거절
def test_2_머리글_스키마_이름_판정():
    h = lambda n: X3.header_schema(f"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('{n}'));\nENDSEC;".encode())   # noqa: E731
    assert h("IFC4X3_ADD2") == "IFC4X3_ADD2" and h("ifc4x3_add2") == "IFC4X3_ADD2" and h("IFC4") == "IFC4"
    assert X3.header_schema(b"nothing") is None and X3.header_schema(b"FILE_SCHEMA(('IFC2X3'))") == "IFC2X3"
    assert X3.ACCEPTED == (X3NAME,)
    assert X3.supported("IFC4X3_ADD2") and not any(X3.supported(n) for n in ("IFC4X3", "IFC4X3_ADD1", "IFC4X3_TC1", "IFC4", "IFC2X3", None))
    assert all(X3.is_x3_family(n) for n in ("IFC4X3", "IFC4X3_ADD1", "IFC4X3_ADD2", "IFC4X1")) and not any(X3.is_x3_family(n) for n in ("IFC4", "IFC2X3", None, ""))


@pytest.mark.parametrize("name", ["IFC4X3", "IFC4X3_ADD1", "IFC4X3_TC1", "IFC4X3_RC4", "IFC4X1"])
def test_2_받지_않는_IFC4X_이름은_UNSUPPORTED_SCHEMA_로_거절한다(tmp_path, name):
    f = ifcopenshell.file(schema=X3NAME)
    f.write(str(tmp_path / "a.ifc"))
    t = re.sub(rb"FILE_SCHEMA\(\('[^']*'\)\)", f"FILE_SCHEMA(('{name}'))".encode(), (tmp_path / "a.ifc").read_bytes())
    (tmp_path / "b.ifc").write_bytes(t)
    env = dispatch.Env(tmp_path, "t")
    try:
        r = dispatch.run(env, "ifc.import", {"source": "b.ifc", "path": FP})
        assert not r["ok"] and r["error"]["code"] == "UNSUPPORTED_SCHEMA" and name in r["error"]["message"] and X3NAME in r["error"]["message"], r
        assert "hint" in r["error"] and not (tmp_path / FP).exists()   # 프로젝트 파일을 남기지 않는다
    finally:
        env.close()


def test_2_읽을_수_없는_IFC4X3_파일은_IMPORT_INVALID_이고_프로젝트를_남기지_않는다(tmp_path):
    (tmp_path / "a.ifc").write_bytes(b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC4X3_ADD2'));\nENDSEC;\nDATA;\n#1=IFCNOPE(;\nENDSEC;\nEND-ISO-10303-21;\n")
    env = dispatch.Env(tmp_path, "t")
    try:
        r = dispatch.run(env, "ifc.import", {"source": "a.ifc", "path": FP})
        assert not r["ok"] and r["error"]["code"] == "IMPORT_INVALID", r
        assert not (tmp_path / FP).exists()
    finally:
        env.close()


# ---------------------------------------------------------------- 3. 건축 요소만 있는 파일은 IFC4 와 같다
def test_3_외래_건축_표본은_IFC4_와_분류·모델_해시·도면이_같다(foreign4, tmp_path):
    d, skipped = foreign4
    assert skipped == {}   # 표본을 올릴 때 빠진 것이 없다
    out = {}
    for nm in ("f4", "f43"):
        ws = tmp_path / nm
        ws.mkdir()
        env, r = _imp(ws, d / f"{nm}.ifc", f"{nm}.ifc")
        try:
            res = ok(r)
            out[nm] = (res["elements"], _classes(env), _hash(env), _views(env), res["warnings"])
        finally:
            env.close()
    assert out["f4"][:4] == out["f43"][:4]
    assert out["f4"][4] == [] and len(out["f43"][4]) == 1 and out["f43"][4][0].startswith("IFC4X3_ADD2 파일을 IFC4 로 낮춰 가져왔다")   # 건너뛴 것이 없으면 경고는 낮췄다는 한 줄뿐
    assert out["f43"][0] == {"authored": 0, "foreign": 18, "detached": 0} and out["f43"][1]["IfcBuildingStorey"] == 2 and out["f43"][1]["IfcWallStandardCase"] == 5


def test_3_DoBIM_저작_요소도_IFC4X3_를_거쳐_저작으로_되살아난다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        b.export("n4.ifc")
        assert to_x3(tmp_path / "n4.ifc", tmp_path / "n43.ifc") == {}
        r4, r43 = ok(b.import_ifc("n4.ifc", "n4.dobim")), ok(b.import_ifc("n43.ifc", "n43.dobim"))
        assert r4["elements"] == r43["elements"] == {"authored": 7, "foreign": 0, "detached": 0}
        assert r43["schema"] == X3NAME and r4["schema"] == "IFC4" and len(r43["warnings"]) == 1
        h4, h43 = b.hashes("n4.dobim"), b.hashes("n43.dobim")
        assert {k: v for k, v in h4.items() if k != "rev"} == {k: v for k, v in h43.items() if k != "rev"}   # 해시 3종이 IFC4 와 같다
    finally:
        b.close()


# ---------------------------------------------------------------- 4. IFC4X3 에만 있는 개체
def test_4_IFC4X3_전용_개체는_개수를_세어_경고하고_건너뛴다(foreign4, tmp_path):
    d, _ = foreign4
    shutil.copyfile(d / "f43.ifc", tmp_path / "x.ifc")
    _add_infra(tmp_path / "x.ifc")
    ws = tmp_path / "w"
    ws.mkdir()
    env, r = _imp(ws, tmp_path / "x.ifc", "x.ifc")
    try:
        res = ok(r)
        w = res["warnings"]
        assert w[0].startswith("IFC4X3_ADD2 파일을 IFC4 로 낮춰 가져왔다")
        for cls in ("IfcRoad", "IfcRoadPart", "IfcBridge", "IfcAlignment", "IfcAlignmentHorizontal", "IfcKerb", "IfcPavement", "IfcLinearPlacement", "IfcAxis2PlacementLinear",
                    "IfcPointByDistanceExpression"):
            assert f"IFC4 에 없는 IFC4X3 전용 {cls} 1개를 건너뛰었다" in w, (cls, w)
        assert "IFC4X3 전용 개체(정렬·선형 배치·곡선 형상 등)를 참조해 IfcWall 1개를 건너뛰었다" in w   # 선형 배치를 쓰는 벽
        assert any("IfcRelContainedInSpatialStructure 의 대상 1개가 소속을 잃었다" in x for x in w)     # 도로 부분에 담겼던 벽
        assert res["warnings_total"] == len(w) and all(len(x) <= 240 for x in w)
        # 건축 요소: 표본 18개 + 도로 부분에 담겼던 벽 1개(소속만 잃고 그대로). 선형 배치 벽은 없다
        assert res["elements"] == {"authored": 0, "foreign": 19, "detached": 0}
        eng = env.engine(FP)
        names = sorted(eng.st.el[e]["params"].get("name") or "" for e in eng.st.by_kind["foreign"])
        assert "도로부분 벽" in names and "선형 배치 벽" not in names
        cls = _classes(env)
        assert cls["IfcWall"] == 1 and not any(c in cls for c in ("IfcRoad", "IfcBridge", "IfcAlignment", "IfcKerb", "IfcPavement"))
    finally:
        env.close()


def test_4_건너뛴_것을_뺀_나머지는_인프라가_없는_파일과_같다(foreign4, tmp_path):
    d, _ = foreign4
    shutil.copyfile(d / "f43.ifc", tmp_path / "x.ifc")
    _add_infra(tmp_path / "x.ifc", wall_in_part=False)   # 소속 잃는 요소가 없게: 건너뛴 개체만 있다
    out = {}
    for nm, src in (("plain", d / "f43.ifc"), ("infra", tmp_path / "x.ifc")):
        ws = tmp_path / nm
        ws.mkdir()
        env, r = _imp(ws, src, f"{nm}.ifc")
        try:
            ok(r)
            out[nm] = (_classes(env), _hash(env), _views(env))
        finally:
            env.close()
    assert out["plain"] == out["infra"]   # 건너뛴 것이 모델·도면 어디에도 남지 않는다


def test_4_IFC4X3_전용_개체가_많으면_클래스_경고는_상한_줄과_나머지_한_줄이다(foreign4, tmp_path):
    d, _ = foreign4
    shutil.copyfile(d / "f43.ifc", tmp_path / "x.ifc")
    f = ifcopenshell.open(str(tmp_path / "x.ifc"))
    classes = [c for c in ("IfcRoad", "IfcBridge", "IfcRailway", "IfcMarineFacility", "IfcKerb", "IfcPavement", "IfcCourse", "IfcSign", "IfcSignal", "IfcRail", "IfcReferent",
                           "IfcTrackElement", "IfcVehicle", "IfcEarthworksFill")]
    for i, c in enumerate(classes):
        for _k in range(i + 1):
            api_root.create_entity(f, ifc_class=c, name=f"{c}{_k}")
    f.write(str(tmp_path / "x.ifc"))
    ws = tmp_path / "w"
    ws.mkdir()
    env, r = _imp(ws, tmp_path / "x.ifc", "x.ifc")
    try:
        w = ok(r)["warnings"]
        direct = [x for x in w if x.startswith("IFC4 에 없는 IFC4X3 전용 ")]
        assert len(direct) == X3.MAX_WARN_CLASSES + 1
        assert direct[0] == "IFC4 에 없는 IFC4X3 전용 IfcEarthworksFill 14개를 건너뛰었다"   # 개수가 많은 것부터
        assert direct[-1] == "IFC4 에 없는 IFC4X3 전용 클래스 4종 10개를 더 건너뛰었다"        # 나머지 4종 = 1+2+3+4
    finally:
        env.close()


def test_4_가져온_뒤_내보내도_IFC4X3_전용_개체는_없다_IFC4·IFC2X3_검증_오류_0(native43, tmp_path):
    shutil.copyfile(native43 / "n43.ifc", tmp_path / "x.ifc")
    _add_infra(tmp_path / "x.ifc", wall_in_part=False, linear_wall=False)   # IFC4X3 전용 개체만(외래 형상 IfcIndexedPolyCurve 는 IFC2x3 로 내릴 수 없다)
    ws = tmp_path / "w"
    ws.mkdir()
    env, r = _imp(ws, tmp_path / "x.ifc", "x.ifc")
    try:
        ok(r)
        eng = env.engine(FP)
        base = ifcopenshell.file.from_string(_base_bytes(eng).decode())
        assert base.schema == "IFC4" and _ifc_errors(base) == []                  # 보존하는 외래 기반은 검증을 통과하는 IFC4 다
        new = {e.is_a() for e in base} - {d_.name() for d_ in ifcopenshell.ifcopenshell_wrapper.schema_by_name("IFC4").declarations()}
        assert new == set()
        for sch in ("IFC4", "IFC2X3"):
            args = {"path": f"o-{sch}.ifc", **({"schema": sch} if sch == "IFC2X3" else {})}
            r = FC._destructive(env, "ifc.export", args)
            assert r["ok"], r
            g = ifcopenshell.open(str(ws / f"o-{sch}.ifc"))
            assert g.schema == sch and _ifc_errors(g) == [], (sch, _ifc_errors(g)[:3])
        assert b"IFC4X3" not in (ws / "o-IFC4.ifc").read_bytes()
    finally:
        env.close()


def test_4_내보낸_IFC4_를_다시_가져와도_해시가_같다(native43, tmp_path):
    shutil.copyfile(native43 / "n43.ifc", tmp_path / "x.ifc")
    _add_infra(tmp_path / "x.ifc")
    ws = tmp_path / "w"
    ws.mkdir()
    env, r = _imp(ws, tmp_path / "x.ifc", "x.ifc")
    try:
        ok(r)
        v1 = _views(env)   # 뷰를 만든 뒤의 해시(뷰 정의도 IFC 에 실려 왕복한다)
        h1 = _hash(env)
        assert FC._destructive(env, "ifc.export", {"path": "a.ifc"})["ok"]
        ws2 = tmp_path / "w2"
        ws2.mkdir()
        env2, r2 = _imp(ws2, ws / "a.ifc", "a.ifc")
        try:
            res2 = ok(r2)
            assert res2["schema"] == "IFC4" and res2["warnings"] == []   # 이제는 IFC4 파일이다: 낮추는 경고가 없다
            assert _hash(env2) == h1 and {k: v for k, v in _views(env2).items() if k in v1} == v1
        finally:
            env2.close()
    finally:
        env.close()


# ---------------------------------------------------------------- 5. 공간 구조
def _spatial_file(path, schema, kind):
    """공간 구조 변형 파일. kind: building(대지 > 건물 > 층 > 벽 3개) | no_site(프로젝트 > 건물 > 층) | part(건물 안 시설 부분은 IFC4 에 없다: 대지 > 건물 > 층 + 건물 > IfcFacilityPart 에 벽)."""
    import ifcopenshell.api.aggregate as api_aggr
    import ifcopenshell.api.project as api_project
    import ifcopenshell.api.unit as api_unit
    f = api_project.create_file(version=schema)
    proj = api_root.create_entity(f, ifc_class="IfcProject", name="P")
    api_unit.assign_unit(f, length={"is_metric": True, "raw": "MILLIMETERS"})
    ctx = api_context.add_context(f, context_type="Model")
    body = api_context.add_context(f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)
    bld = api_root.create_entity(f, ifc_class="IfcBuilding", name="B")
    if kind == "no_site":
        api_aggr.assign_object(f, products=[bld], relating_object=proj)
    else:
        site = api_root.create_entity(f, ifc_class="IfcSite", name="S")
        api_aggr.assign_object(f, products=[site], relating_object=proj)
        api_aggr.assign_object(f, products=[bld], relating_object=site)
    stos = [api_root.create_entity(f, ifc_class="IfcBuildingStorey", name=n) for n in ("1F", "2F")]
    for s, z in zip(stos, (0.0, 3000.0)):
        s.Elevation = z
    api_aggr.assign_object(f, products=stos, relating_object=bld)
    for i, s in enumerate(stos):
        for j in range(3 if i == 0 else 1):
            w = api_root.create_entity(f, ifc_class="IfcWall", name=f"W{i}{j}")
            rep = api_geom.add_wall_representation(f, context=body, length=4.0, height=2.8, thickness=0.2)
            api_geom.assign_representation(f, product=w, representation=rep)
            import numpy as np
            m = np.eye(4)
            m[:3, 3] = (j * 1.0, 0.0, 3.0 if i else 0.0)   # ifcopenshell API 는 미터로 받아 프로젝트 단위(mm)로 바꾼다
            api_geom.edit_object_placement(f, product=w, matrix=m)
            api_spatial.assign_container(f, products=[w], relating_structure=s)
    if kind == "part":
        part = api_root.create_entity(f, ifc_class="IfcFacilityPart", name="FP")
        api_aggr.assign_object(f, products=[part], relating_object=bld)
        w = api_root.create_entity(f, ifc_class="IfcWall", name="부분 벽")
        rep = api_geom.add_wall_representation(f, context=body, length=2.0, height=2.8, thickness=0.2)
        api_geom.assign_representation(f, product=w, representation=rep)
        api_geom.edit_object_placement(f, product=w)
        api_spatial.assign_container(f, products=[w], relating_structure=part)
    f.write(str(path))


@pytest.mark.parametrize("kind", ["building", "no_site"])
def test_5_건물·층·요소는_IFC4_파일과_같은_자리에_들어간다(tmp_path, kind):
    out = {}
    for sch in ("IFC4", X3NAME):
        ws = tmp_path / sch
        ws.mkdir()
        if sch == "IFC4":
            _spatial_file(ws / "s.ifc", sch, kind)
        else:   # 같은 GlobalId 를 쓰도록 IFC4 파일을 이전기로 올린다
            assert to_x3(tmp_path / "IFC4" / "s.ifc", ws / "s.ifc") == {}
        shutil.copyfile(ws / "s.ifc", ws / "s0.ifc")
        env, r = _imp(ws, ws / "s0.ifc", "s1.ifc")
        try:
            res = ok(r)
            eng = env.engine(FP)
            lv = {}   # 층 이름 -> 담긴 벽 이름들(외래 파일의 원본 IFC 관계로 확인한다)
            base = ifcopenshell.file.from_string(_base_bytes(eng).decode())
            for s in base.by_type("IfcBuildingStorey"):
                lv[s.Name] = sorted(e.Name for rel in (s.ContainsElements or ()) for e in rel.RelatedElements)
            out[sch] = (res["elements"], res["warnings"], lv, _classes(env), _views(env), _hash(env))
        finally:
            env.close()
    assert out["IFC4"][2] == {"1F": ["W00", "W01", "W02"], "2F": ["W10"]} == out[X3NAME][2]
    assert out["IFC4"][0] == out[X3NAME][0] and out["IFC4"][3] == out[X3NAME][3] and out["IFC4"][4] == out[X3NAME][4] and out["IFC4"][5] == out[X3NAME][5]
    assert out["IFC4"][3]["IfcBuildingStorey"] == 2 and out["IFC4"][3]["IfcWall"] == 4
    assert len(out[X3NAME][1]) == 1 and out["IFC4"][1] == []


def test_5_시설_부분에_담긴_요소는_소속을_잃지만_가져오고_개수를_알린다(tmp_path):
    ws = tmp_path / "w"
    ws.mkdir()
    _spatial_file(ws / "s.ifc", X3NAME, "part")
    env, r = _imp(ws, ws / "s.ifc", "s1.ifc")
    try:
        res = ok(r)
        w = res["warnings"]
        assert "IFC4 에 없는 IFC4X3 전용 IfcFacilityPart 1개를 건너뛰었다" in w
        assert any("IfcRelContainedInSpatialStructure 의 대상 1개가 소속을 잃었다" in x for x in w)
        cls = _classes(env)
        assert cls["IfcWall"] == 5 and cls["IfcBuildingStorey"] == 2 and cls["IfcBuilding"] == 1   # 벽 4 + 부분 벽 1, 건물·층은 그대로
    finally:
        env.close()


# ---------------------------------------------------------------- 6. 지리 참조
def _foreign_geo4(tmp_path, **kw):
    """DoBIM 이 낸 IFC4 + 외래 지리 참조(GEOV 변환·진북·위경도)."""
    b = S.Bench(tmp_path)
    S.build_authored(b)
    b.export("t0.ifc")
    patch_foreign(tmp_path / "t0.ifc", tmp_path / "g4.ifc", mc=GEOV, true_north=tn_of(30.0), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0, **kw)
    b.close()
    return tmp_path / "g4.ifc"


def _geo(env, **kw):
    return ok(dispatch.run(env, "coords.georef", kw, project=FP))


def test_6_IfcMapConversion_은_IFC4_파일과_같게_읽히고_채택된다(tmp_path):
    g4 = _foreign_geo4(tmp_path)
    to_x3(g4, tmp_path / "g43.ifc")
    out = {}
    for nm in ("g4", "g43"):
        ws = tmp_path / nm
        ws.mkdir()
        env, r = _imp(ws, tmp_path / f"{nm}.ifc", f"{nm}.ifc")
        try:
            res = ok(r)
            geo = _geo(env)
            ad = ok(dispatch.run(env, "coords.adopt", {}, project=FP))
            ad.pop("conversion", None)   # 개체 번호는 낮춘 파일에서 다시 매겨진다
            out[nm] = (geo, ad, _hash(env), res["warnings"])
        finally:
            env.close()
    # 응답에서 파일 형식에 따라 달라지는 것(스키마 이름·번호)만 빼고 같다
    def norm(d):
        s = json.dumps(d, sort_keys=True, ensure_ascii=False)
        return re.sub(r'"schema": "[^"]*"', '"schema": "-"', s)
    assert out["g4"][0]["map_conversions_total"] == out["g43"][0]["map_conversions_total"] == 1
    assert out["g4"][0]["map_conversion"] == out["g43"][0]["map_conversion"] and out["g4"][0]["crs"] == out["g43"][0]["crs"] and out["g4"][0]["adopt"] == out["g43"][0]["adopt"]
    assert out["g4"][1] == out["g43"][1] and out["g4"][2] == out["g43"][2]                      # 채택 결과·모델 해시
    assert norm({k: v for k, v in out["g4"][0].items() if k not in ("map_conversions", "selected_conversion", "map_conversion")}) == \
        norm({k: v for k, v in out["g43"][0].items() if k not in ("map_conversions", "selected_conversion", "map_conversion")})
    assert out["g43"][0]["map_conversion"]["east"] == pytest.approx(2600000.0 * 1000.0) if "east" in out["g43"][0]["map_conversion"] else True
    assert len(out["g43"][3]) == 1   # 낮췄다는 한 줄뿐: 지리 참조는 하나도 건너뛰지 않았다


def test_6_가져오면서_채택해도_IFC4_와_같다(tmp_path):
    g4 = _foreign_geo4(tmp_path)
    to_x3(g4, tmp_path / "g43.ifc")
    out = {}
    for nm in ("g4", "g43"):
        ws = tmp_path / nm
        ws.mkdir()
        env, r = _imp(ws, tmp_path / f"{nm}.ifc", f"{nm}.ifc", adopt_georef=True)
        try:
            res = ok(r)
            res["georef"].pop("conversion", None)   # 개체 번호는 낮춘 파일에서 다시 매겨진다
            out[nm] = (res["georef"], _hash(env), ok(dispatch.run(env, "coords.get", {}, project=FP)))
        finally:
            env.close()
    assert out["g4"] == out["g43"] and out["g43"][0]["adopted"] is True


def test_6_IfcMapConversionScaled_는_IFC4X3_파일에서도_읽힌다(tmp_path):
    """IFC4X3 은 IfcMapConversionScaled 를 아는 스키마다. 낮춘 IFC4 가 모르는 줄이라 원본 바이트에 줄로 더해 두고 113절의 문자열 수준 읽기가 읽는다."""
    g4 = _foreign_geo4(tmp_path)
    to_x3(g4, tmp_path / "g43.ifc")
    f = ifcopenshell.open(str(tmp_path / "g43.ifc"))
    sc = _add_scaled(f, _ctx(f), e=1.0, n=2.0, h=3.0, ang=20.0, fx=1.0, fy=1.0, fz=1.0, scale=None, unit="m", name="EPSG:S")   # 균등 배율 1·지도 m: 유효 배율 1000 -> 거절(113.4)
    f.write(str(tmp_path / "gs.ifc"))
    ws = tmp_path / "w"
    ws.mkdir()
    env, r = _imp(ws, tmp_path / "gs.ifc", "gs.ifc")
    try:
        res = ok(r)
        assert len(res["warnings"]) == 1   # IfcMapConversionScaled 는 건너뛴 것이 아니다
        eng = env.engine(FP)
        raw = _base_bytes(eng)
        assert b"IFCMAPCONVERSIONSCALED" in raw and len(GEO.scan_scaled(raw)) == 1
        g = _geo(env)
        assert g["map_conversions_total"] == 2
        by = {c["class"]: c for c in g["map_conversions"]}
        assert set(by) == {"IfcMapConversion", "IfcMapConversionScaled"}
        s = by["IfcMapConversionScaled"]
        assert s["factors"] == [1.0, 1.0, 1.0] and s["crs"] == "EPSG:S" and s["adoptable"] is False and s["problems"]   # 유효 배율 1000: 채택 불가
        assert sc.is_a("IfcMapConversionScaled")
        # 낮추기 전 IFC4X3 파일을 순수 함수로 읽은 값과 같다
        want = GEO.describe(type("E", (), {"f": f, "_geo": None, "_geo_sig": None, "site_root": None})(), None, None)
        got = {c["id"]: c for c in want["map_conversions"]}
        assert {c["class"] for c in got.values()} == {"IfcMapConversion", "IfcMapConversionScaled"}
        sx = next(c for c in got.values() if c["class"] == "IfcMapConversionScaled")
        assert (sx["east"], sx["north"], sx["elevation"], sx["north_angle"], sx["effective_scale"], sx["factors"]) == \
            (s["east"], s["north"], s["elevation"], s["north_angle"], s["effective_scale"], s["factors"])
    finally:
        env.close()


def test_6_균등_배율_1_인_IfcMapConversionScaled_는_채택된다(tmp_path):
    g4 = _foreign_geo4(tmp_path)
    to_x3(g4, tmp_path / "g43.ifc")
    f = ifcopenshell.open(str(tmp_path / "g43.ifc"))
    for m in list(f.by_type("IfcMapConversion")):   # 일반 변환은 빼고 배율 변환 하나만 둔다
        f.remove(m)
    _add_scaled(f, _ctx(f), e=2600000.0, n=1200000.0, h=400.0, ang=30.0, fx=0.001, fy=0.001, fz=0.001, scale=None, unit="m", name="EPSG:2056")   # 모델 mm·지도 m·배율 0.001: 유효 배율 1
    f.write(str(tmp_path / "gs.ifc"))
    ws = tmp_path / "w"
    ws.mkdir()
    env, r = _imp(ws, tmp_path / "gs.ifc", "gs.ifc", adopt_georef=True)
    try:
        res = ok(r)
        assert res["georef"]["adopted"] is True and res["georef"]["east"] == pytest.approx(2600000.0 * 1000.0)
    finally:
        env.close()


def test_6_IFC4X3_전용_좌표계를_쓰는_변환은_건너뛰고_알린다(tmp_path):
    g4 = _foreign_geo4(tmp_path)
    to_x3(g4, tmp_path / "g43.ifc")
    f = ifcopenshell.open(str(tmp_path / "g43.ifc"))
    crs = f.create_entity("IfcGeographicCRS", Name="EPSG:4326", GeodeticDatum="WGS84")
    ctx2 = api_context.add_context(f, context_type="Plan")
    f.create_entity("IfcMapConversion", SourceCRS=ctx2, TargetCRS=crs, Eastings=1.0, Northings=2.0, OrthogonalHeight=0.0)
    f.write(str(tmp_path / "gg.ifc"))
    ws = tmp_path / "w"
    ws.mkdir()
    env, r = _imp(ws, tmp_path / "gg.ifc", "gg.ifc")
    try:
        w = ok(r)["warnings"]
        assert "IFC4 에 없는 IFC4X3 전용 IfcGeographicCRS 1개를 건너뛰었다" in w
        assert any(x.startswith("IFC4X3 전용 개체를 참조하는 하위 개체 1개도 함께 건너뛰었다") and "IfcMapConversion 1" in x for x in w)
        assert _geo(env)["map_conversions_total"] == 1   # 원래 변환 하나만 남는다
    finally:
        env.close()


# ---------------------------------------------------------------- 7. 하위호환
def test_7_IFC4_·_IFC2X3_가져오기는_그대로다(foreign4, tmp_path):
    d, _ = foreign4
    for src, schema, nwarn in ((d / "f4.ifc", "IFC4", 0), (d / "f2.ifc", "IFC2X3", 1)):
        ws = tmp_path / schema
        ws.mkdir()
        env, r = _imp(ws, src, "a.ifc")
        try:
            res = ok(r)
            assert res["schema"] == schema and len(res["warnings"]) == nwarn and res["elements"] == {"authored": 0, "foreign": 18, "detached": 0}
            if schema == "IFC2X3":
                assert res["warnings"][0] == "IFC2x3 파일을 IFC4 로 올려 가져왔다(외래 기반은 올린 IFC4)"
        finally:
            env.close()


def test_7_내보내기_스키마는_바뀌지_않았다():
    import typing
    from dobim_core.commands import IfcExport
    assert typing.get_args(IfcExport.model_fields["schema_"].annotation) == ("IFC4", "IFC2X3")


def test_7_명령_수는_그대로이고_가져오기_요약이_IFC4X3_를_알린다():
    from dobim_core import registry
    r = registry.load()
    assert len(r) == 448 and "IFC4X3_ADD2" in r["ifc.import"].summary   # 명령 9개를 더한 W2 예순 번째 PR 이 기대 개수를 417 -> 426 으로 고쳤고, 명령 12개를 더한 W2 예순두 번째 PR 이 426 -> 438 로, 명령 1개(dopt.work.set)를 더한 W2 예순세 번째 PR 이 438 -> 439 로 고쳤다, 명령 1개(dopt.copy)를 더한 W2 예순네 번째 PR 이 439 -> 440 으로 고쳤다, 명령 1개(schedule.compare)를 더한 W2 예순다섯 번째 PR 이 440 -> 441 로 고쳤다, 명령 1개(phase.follow_host)를 더한 W2 일흔 번째 PR 이 441 -> 442 로 고쳤다, 명령 2개(phase.filter.set·phase.graphic.set)를 더한 W2 일흔두 번째 PR 이 442 -> 444 로 고쳤다, 명령 1개(space.rebound)를 더한 W2 일흔네 번째 PR 이 444 -> 445 로 고쳤다, 명령 1개(phase.move)를 더한 W2 일흔여섯 번째 PR 이 445 -> 446 으로 고쳤다, 명령 2개(spacesep.create·spacesep.set)를 더한 W2 여든한 번째 PR 이 446 -> 448 로 고쳤다
