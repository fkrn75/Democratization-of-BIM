# SPDX-License-Identifier: MPL-2.0
"""W2 백한 번째 PR(IFC 의미 해시 단축, baseline.md 160절, 159.2·159.10 이월).

IFC 의미 해시(`IfcModel.semantic_hash`, 명령 `model.hash` 의 `ifc`)는 GlobalId·STEP 번호·소유 이력을 뺀 내용 해시다. 5만 요소 모델에서 약 54초였고
시간의 대부분은 엔티티 하나를 훑는 파이썬 비용이었다(`get_info(recursive=False)` 는 ifcopenshell 에서 순수 파이썬 경로이고, 엔티티마다 `is_a` 두 번·`GlobalId`
속성 접근(`__getattr__`)이 더해졌다). 이번 조각은 **값을 한 글자도 바꾸지 않고** 엔티티 하나의 방문 비용만 줄였다(`make_norm`·`semantic_dump`).
1. 같음: 시험 안에 남긴 예전 구현(`_ref_*`, 이 PR 이전 main 의 코드 그대로)과 새 구현의 덤프·해시가 같다: 새 프로젝트(무작위 편집 열)·가져온 프로젝트(다른 도구가
   붙인 관계 12종)·합성 IFC4/IFC2X3/IFC4X3 파일(값 종류 전부)·깨진 참조가 있는 파일·클로저(`Closure`)
2. 변이: 해시를 바꿔야 하는 변화(속성 값·좌표·관계·순서)를 새 구현도 잡고, 바뀌면 안 되는 변화(집합 순서·반올림 아래 값)는 안 잡는다
3. 방문 수(시간 문턱이 아니다): 엔티티 방문 수가 요소 수에 선형이고, 같은 엔티티를 두 번 훑지 않으며, 순수 파이썬 `get_info`·`__getattr__` 경로를 타지 않는다
4. 상태 불변: 해시 앞뒤로 IFC 텍스트·엔티티 수가 같고 ifcopenshell 인스턴스 생성 순번을 쓰지 않는다(그래서 해시 뒤 편집·내보내기 바이트가 같다)
5. 하위호환(프로세스 쌍): 예전 구현으로 해시하는 프로세스와 새 구현으로 해시하는 프로세스에서 같은 일을 하고 단계마다 낸 해시·IFC 텍스트·내보낸 파일이 같다
   + main 에서 구한 골든
6. C++ 경로를 못 쓰는 빌드로의 물러섬
합성 데이터만 쓴다."""
import gc
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import textwrap
from collections import Counter
from pathlib import Path

import ifcopenshell
import ifcopenshell.guid
import pytest

import kit
import test_w2_flush_spec_incremental as T
import test_w2_undo_covers_fresh_parity as U
from test_w2_undo_covers_fresh_parity import VARIANTS, exported, imported_session  # noqa: F401  (픽스처·도구 재사용)
from dobim_core import ifc_model as IM

ok = T.ok


# ---------------------------------------------------------------- 예전 구현(이 PR 이전 main 의 make_norm·semantic_dump, 그대로)
def _ref_make_norm():
    memo: dict = {}

    def val(v):
        if isinstance(v, ifcopenshell.entity_instance):
            return ent(v)
        if isinstance(v, (tuple, list)):
            out = [val(x) for x in v]
            if out and all(isinstance(x, dict) and set(x) == {"ref"} for x in out):
                out.sort(key=lambda x: x["ref"])
            return out
        if isinstance(v, float):
            r = round(v, 6) + 0.0
            return r
        return v

    def ent(e):
        if e.is_a("IfcProduct") or e.is_a("IfcTypeObject"):
            return {"ref": e.GlobalId}
        k = e.id()
        if k and k in memo:
            return memo[k]
        info = e.get_info(include_identifier=False, recursive=False)
        out = {"t": info.pop("type")}
        for name, v in info.items():
            if name in ("GlobalId", "OwnerHistory"):
                continue
            out[name] = val(v)
        for setattr_ in ("HasProperties", "Units"):
            if setattr_ in out:
                out[setattr_].sort(key=lambda x: json.dumps(x, sort_keys=True))
        if k:
            memo[k] = out
        return out

    return val, ent


def _ref_dump(f) -> list:
    val, ent = _ref_make_norm()
    prods = []
    for e in list(f.by_type("IfcProduct")) + list(f.by_type("IfcTypeObject")):
        info = e.get_info(include_identifier=False, recursive=False)
        d = {"t": info.pop("type")}
        for name, v in info.items():
            if name == "OwnerHistory":
                continue
            d[name] = val(v)
        prods.append(d)
    prods.sort(key=lambda d: d["GlobalId"])
    rels = [json.dumps(ent(r), sort_keys=True, separators=(",", ":")) for r in f.by_type("IfcRelationship")]
    rels.sort()
    others = [json.dumps(ent(e), sort_keys=True, separators=(",", ":")) for t in ("IfcProject", "IfcMaterial") for e in f.by_type(t)]
    reached: set = set()
    for e in f.by_type("IfcProduct"):
        if e.Representation is None:
            continue
        for shape in e.Representation.Representations or ():
            for it in shape.Items or ():
                for st in it.StyledByItem or ():
                    reached.add(st.id())
                    others.append(json.dumps({"styled": e.GlobalId, "name": st.Name, "styles": val(st.Styles)}, sort_keys=True, separators=(",", ":")))
    for st in f.by_type("IfcStyledItem"):
        if st.id() not in reached:
            others.append(json.dumps({"styled_other": {"name": st.Name, "styles": val(st.Styles)}}, sort_keys=True, separators=(",", ":")))
    for t in ("IfcTypeObject", "IfcElementQuantity", "IfcMapConversion", "IfcProjectedCRS"):
        others.extend(json.dumps(ent(e), sort_keys=True, separators=(",", ":")) for e in f.by_type(t))
    others.sort()
    return [prods, rels, others]


def _ref_hash(f) -> str:
    blob = json.dumps(_ref_dump(f), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class _Holder:
    """semantic_dump·semantic_hash 가 쓰는 것은 `self.f` 뿐이라 파일만 있으면 어떤 IFC 파일에도 새 구현을 부를 수 있다."""
    semantic_dump = IM.IfcModel.semantic_dump
    semantic_hash = IM.IfcModel.semantic_hash

    def __init__(self, f):
        self.f = f


def _new_dump(f) -> list:
    return _Holder(f).semantic_dump()


def _new_hash(f) -> str:
    return _Holder(f).semantic_hash()


def same(f, label=""):
    """예전 구현과 새 구현의 덤프·해시가 같다(덤프는 값 동등, 해시는 글자 동등)."""
    ref, new = _ref_dump(f), _new_dump(f)
    assert new[0] == ref[0], f"{label}: 제품 덤프가 다르다"
    assert new[1] == ref[1], f"{label}: 관계 덤프가 다르다"
    assert new[2] == ref[2], f"{label}: 그 밖의 덤프가 다르다"
    h = _new_hash(f)
    assert h == _ref_hash(f), label
    return h


def _sess(tmp_path, name="a.dobim", n=8):
    s = T.new_sess(tmp_path, name)
    T.build_all(s)
    T.bulk(s, n)
    s.eng.flush_ifc()
    return s


# ---------------------------------------------------------------- 1. 같음: 새 프로젝트(무작위 편집 열)
@pytest.mark.parametrize("seed", [3, 20261222])
def test_1_새_프로젝트의_무작위_편집_열마다_새_구현의_덤프와_해시가_예전과_같다(tmp_path, seed):
    s = _sess(tmp_path, n=6)
    try:
        rng = random.Random(seed)
        ops = T.gen_ops(rng, 30, {})
        hs = [same(s.eng.ifc.f, "처음")]
        i = 0
        while i < len(ops):
            m = rng.choice([1, 2, 3])
            for name, args in ops[i:i + m]:
                s.run(name, args)
            i += m
            s.eng.flush_ifc()
            hs.append(same(s.eng.ifc.f, f"편집 {i}개 뒤"))
        assert len(set(hs)) > 5, "편집이 해시에 반영되지 않았다(시험 도구 오류)"
        assert s.run("model.hash", {})["result"]["ifc"] == hs[-1]   # 사용자 경로(명령)도 같다
    finally:
        s.close()


# ---------------------------------------------------------------- 1. 같음: 가져온 프로젝트(다른 도구가 붙인 관계)
@pytest.mark.parametrize("name", [None] + list(VARIANTS))
def test_1_가져온_프로젝트의_덤프와_해시가_예전과_같다(tmp_path, exported, name):
    """내보낸 IFC 를 (선택) 다른 도구가 타입·수량 세트·분류·그룹·덮개·실 경계·연결·문서·재료·스타일 따위를 붙인 것처럼 고쳐 가져온다."""
    mutate = VARIANTS[name][0] if name else None
    s = imported_session(tmp_path, exported, mutate)
    try:
        same(s.eng.ifc.f, str(name))
        assert s.run("model.hash", {})["result"]["ifc"] == _new_hash(s.eng.ifc.f)
        # 스타일 변형이 정말 스타일 항목을 만든다(시험 도구 확인)
        if name == "style":
            assert s.eng.ifc.f.by_type("IfcStyledItem")
    finally:
        s.close()


# ---------------------------------------------------------------- 1. 같음: 합성 IFC 파일(값 종류 전부, 스키마별)
def _guid():
    return ifcopenshell.guid.new()


def _rich_file(schema: str):
    """값 종류(문자열·정수·실수·불리언·논리·열거·유형 있는 값·목록·빈 목록·$·*·한글·따옴표·큰 값·-0.0·반올림 아래 값)와 클래스 종류(집합 관계·유형·재료·수량·스타일·좌표)를 모은 합성 파일."""
    f = ifcopenshell.file(schema=schema)
    new = f.create_entity
    proj = new("IfcProject", GlobalId=_guid(), Name="P \"따옴표\" \\ 한글")
    u1 = new("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE")
    u2 = new("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
    u3 = new("IfcSIUnit", UnitType="VOLUMEUNIT", Name="CUBIC_METRE")
    proj.UnitsInContext = new("IfcUnitAssignment", Units=[u3, u1, u2])   # Units 는 집합: 정렬한다
    origin = new("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    axis = new("IfcAxis2Placement3D", Location=origin, Axis=new("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
               RefDirection=new("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0)))
    ctx = new("IfcGeometricRepresentationContext", ContextType="Model", CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=axis)
    proj.RepresentationContexts = [ctx]
    site = new("IfcSite", GlobalId=_guid(), Name="S", ObjectPlacement=new("IfcLocalPlacement", RelativePlacement=axis))
    bld = new("IfcBuilding", GlobalId=_guid(), Name="B", ObjectPlacement=new("IfcLocalPlacement", PlacementRelTo=site.ObjectPlacement, RelativePlacement=axis))
    st = new("IfcBuildingStorey", GlobalId=_guid(), Name="1F", Elevation=0.0, ObjectPlacement=new("IfcLocalPlacement", PlacementRelTo=bld.ObjectPlacement, RelativePlacement=axis))
    new("IfcRelAggregates", GlobalId=_guid(), RelatingObject=proj, RelatedObjects=[site])
    new("IfcRelAggregates", GlobalId=_guid(), RelatingObject=site, RelatedObjects=[bld])
    new("IfcRelAggregates", GlobalId=_guid(), RelatingObject=bld, RelatedObjects=[st])
    mat = new("IfcMaterial", Name="콘크리트")
    layer = new("IfcMaterialLayer", Material=mat, LayerThickness=200.0)
    lset = new("IfcMaterialLayerSet", MaterialLayers=[layer], LayerSetName="LS")
    wtype = new("IfcWallType", GlobalId=_guid(), Name="WT", PredefinedType="STANDARD")
    colour = new("IfcColourRgb", Red=1.0, Green=0.5, Blue=0.0)
    rendering = new("IfcSurfaceStyleRendering", SurfaceColour=colour, ReflectanceMethod="FLAT")
    sstyle = new("IfcSurfaceStyle", Name="red", Side="BOTH", Styles=[rendering])
    walls = []
    for i in range(14):
        pts = [new("IfcCartesianPoint", Coordinates=(float(x), float(y))) for x, y in ((0, 0), (100 + i, 0), (100 + i, 30), (0, 30), (0, 0))]
        prof = new("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=new("IfcPolyline", Points=pts))
        solid = new("IfcExtrudedAreaSolid", SweptArea=prof, Position=axis, ExtrudedDirection=new("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)), Depth=3000.0 + i * 0.0000004)
        if i % 2 == 0:
            new("IfcStyledItem", Item=solid, Styles=[sstyle])
        rep = new("IfcShapeRepresentation", ContextOfItems=ctx, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[solid])
        w = new("IfcWall", GlobalId=_guid(), Name=f"W{i}", Description=None if i % 3 else "d", ObjectType="t" if i % 4 == 0 else None,
                ObjectPlacement=new("IfcLocalPlacement", PlacementRelTo=st.ObjectPlacement, RelativePlacement=new("IfcAxis2Placement3D", Location=new(
                    "IfcCartesianPoint", Coordinates=(1000.0 * i + 0.0000004, -0.0, 1e22)))),
                Representation=new("IfcProductDefinitionShape", Representations=[rep]), Tag=None)
        walls.append(w)
    # 속성 값 종류. HasProperties 는 집합이라 입력 순서와 무관하게 정렬된다
    props = []

    def prop(name, *a, **k):
        try:
            props.append(new("IfcPropertySingleValue", Name=name, NominalValue=a[0], **k))
        except Exception:   # noqa: BLE001  (스키마에 없는 값 종류)
            pass
    prop("label", f.createIfcLabel("값 \"x\" \\ \u00e9"))
    prop("int", f.createIfcInteger(5))
    prop("real", f.createIfcReal(0.1 + 0.2))
    prop("real0", f.createIfcReal(4e-7))
    prop("bool", f.createIfcBoolean(True))
    prop("len", f.createIfcLengthMeasure(1e22))
    prop("neg0", f.createIfcLengthMeasure(-0.0))
    prop("text", f.createIfcText("줄\n바꿈"))
    try:
        prop("logical", f.createIfcLogical("UNKNOWN"))
    except Exception:   # noqa: BLE001
        pass
    enum = new("IfcPropertyEnumeration", Name="E", EnumerationValues=[f.createIfcLabel("b"), f.createIfcLabel("a")])
    props.append(new("IfcPropertyEnumeratedValue", Name="enum", EnumerationValues=[f.createIfcLabel("b")], EnumerationReference=enum))
    props.append(new("IfcPropertyListValue", Name="list", ListValues=[f.createIfcReal(2.0), f.createIfcReal(1.0)]))
    props.append(new("IfcPropertyBoundedValue", Name="bounded", UpperBoundValue=f.createIfcReal(2.5), LowerBoundValue=f.createIfcReal(0.5)))
    random.Random(1).shuffle(props)
    pset = new("IfcPropertySet", GlobalId=_guid(), Name="Pset_X", HasProperties=props)
    qto = new("IfcElementQuantity", GlobalId=_guid(), Name="Qto_X", Quantities=[new("IfcQuantityLength", Name="L", LengthValue=12.0000004), new("IfcQuantityArea", Name="A", AreaValue=3.5)])
    for w in walls[:5]:
        new("IfcRelDefinesByProperties", GlobalId=_guid(), RelatedObjects=[w], RelatingPropertyDefinition=pset)
    new("IfcRelDefinesByProperties", GlobalId=_guid(), RelatedObjects=walls[5:9], RelatingPropertyDefinition=qto)
    new("IfcRelDefinesByType", GlobalId=_guid(), RelatedObjects=walls[2:7], RelatingType=wtype)
    new("IfcRelAssociatesMaterial", GlobalId=_guid(), RelatedObjects=walls[:3], RelatingMaterial=lset)
    new("IfcRelAssociatesMaterial", GlobalId=_guid(), RelatedObjects=[wtype], RelatingMaterial=mat)
    order = list(walls)
    random.Random(2).shuffle(order)
    new("IfcRelContainedInSpatialStructure", GlobalId=_guid(), RelatedElements=order, RelatingStructure=st)   # 대상 목록은 집합이라 순서와 무관하다
    new("IfcStyledItem", Item=None, Styles=[sstyle], Name="stray")   # 어느 요소에도 속하지 않은 스타일
    if schema != "IFC2X3":
        crs = new("IfcProjectedCRS", Name="EPSG:5186", GeodeticDatum="GRS80", MapUnit=u1)
        new("IfcMapConversion", SourceCRS=ctx, TargetCRS=crs, Eastings=200000.1234567, Northings=500000.0, OrthogonalHeight=12.0, XAxisAbscissa=1.0, XAxisOrdinate=0.0, Scale=1.0)
    return f


@pytest.mark.parametrize("schema", ["IFC4", "IFC4X3"])
def test_1_합성_IFC_파일의_덤프와_해시가_예전과_같다(schema):
    f = _rich_file(schema)
    h = same(f, schema)
    d = _new_dump(f)
    assert len(d[0]) >= 17 and len(d[1]) >= 10 and len(d[2]) >= 3, "합성 파일이 비었다(시험 도구 오류)"
    assert any('"styled":' in x for x in d[2]) and any('"styled_other"' in x for x in d[2]), "스타일 항목 경로가 재현되지 않았다"
    assert len(h) == 64


def test_1_IFC2X3_파일은_직접_덤프하면_예전과_같은_오류고_가져오면_IFC4로_올라가_덤프가_같다(tmp_path):
    """코어의 IFC 모델은 IFC4 다(IFC2X3 파일은 가져올 때 올라간다): 2X3 파일을 직접 덤프하면 예전 구현과 같은 오류(IfcMapConversion 없음)가 나고, 가져온 뒤에는 같은 덤프가 나온다."""
    f = _rich_file("IFC2X3")
    assert _outcome(_new_dump, f) == _outcome(_ref_dump, f)
    p = tmp_path / "x23.ifc"
    f.write(str(p))
    s = U.open_imported(U.import_project(tmp_path, p))
    try:
        assert s.eng.ifc.f.schema == "IFC4"
        d = _new_dump(s.eng.ifc.f)
        assert len(d[0]) >= 15 and len(d[1]) >= 5
        same(s.eng.ifc.f, "IFC2X3 가져옴")
    finally:
        s.close()


def test_1_스키마가_다른_파일이_둘이어도_같다_클래스_캐시는_파일마다다():
    """클래스 이름 -> GlobalId 인덱스 캐시는 make_norm 한 번(파일 하나)의 것이다: IFC4 와 IFC4X3 를 한 프로세스에서 번갈아 훑어도 각각 같다."""
    a, b = _rich_file("IFC4"), _rich_file("IFC4X3")
    for _ in range(2):
        same(a, "IFC4")
        same(b, "IFC4X3")


def test_1_값_정규화_함수가_여러_값에서_예전과_같다():
    f = _rich_file("IFC4")
    ref_val, _ = _ref_make_norm()
    val, _ = IM.make_norm(f)
    wall = f.by_type("IfcWall")[0]
    ws = f.by_type("IfcWall")

    class F(float):
        pass

    cases = [None, True, False, 0, -3, 2 ** 70, "", "x", 0.0, -0.0, 1e-7, -4e-7, 0.1 + 0.2, 123456.7890123456, float("inf"), F(1.00000049), (), [], (1, 2), [1.5, 2.5, 4e-7],
             ((1.0, 2.0), (3.0,)), [[]], ("a", None, 3.25), wall, ws, tuple(reversed(ws)), (wall, 1), (1, wall), [wall], list(ws[:3]) + ["x"], (ws[0], ws[0]),
             f.createIfcLabel("a"), (f.createIfcLabel("b"), f.createIfcLabel("a")), f.by_type("IfcCartesianPoint")[0], f.by_type("IfcCartesianPoint")[:3], f.by_type("IfcSIUnit"),
             tuple(f.by_type("IfcPropertySingleValue")), f.by_type("IfcProject")[0], f.by_type("IfcMaterial")[0]]
    for c in cases:
        got, want = val(c), ref_val(c)
        assert got == want, (c, got, want)
        assert type(got) is type(want)
        assert json.dumps(got, sort_keys=True) == json.dumps(want, sort_keys=True)
    # nan 은 자기와 같지 않아 글자로 견준다
    assert json.dumps(val(float("nan"))) == json.dumps(ref_val(float("nan")))


# ---------------------------------------------------------------- 1. 같음: 깨진 참조가 있는 파일
BROKEN = textwrap.dedent("""\
    ISO-10303-21;
    HEADER;
    FILE_DESCRIPTION(('ViewDefinition [ReferenceView]'),'2;1');
    FILE_NAME('x.ifc','2026-01-01T00:00:00',(''),(''),'','','');
    FILE_SCHEMA(('IFC4'));
    ENDSEC;
    DATA;
    #1=IFCPROJECT('0YvctVUKr0kugbFTf53O9L',$,'P',$,$,$,$,$,$);
    #2=IFCWALL('1YvctVUKr0kugbFTf53O9L',#99,'W',$,$,#98,#97,$,.SOLIDWALL.);
    #3=IFCWALL('1YvctVUKr0kugbFTf53O9M',$,'W2',$,$,$,$,$,$);
    #4=IFCRELCONTAINEDINSPATIALSTRUCTURE('2YvctVUKr0kugbFTf53O9L',$,$,$,(#2,#96,#3),#95);
    #5=IFCCARTESIANPOINT((0.,0.,#94));
    #6=IFCSTYLEDITEM(#5,(#93),$);
    #7=IFCPROPERTYSET('3YvctVUKr0kugbFTf53O9L',$,'Pset',$,(#92,#8));
    #8=IFCPROPERTYSINGLEVALUE('p',$,IFCLABEL('v'),$);
    #9=IFCRELDEFINESBYPROPERTIES('4YvctVUKr0kugbFTf53O9L',$,$,$,(#2,#3),#7);
    ENDSEC;
    END-ISO-10303-21;
    """)


def _outcome(fn, f):
    """결과 또는 예외 종류·메시지(깨진 파일에서 두 구현이 같은 일을 하는지)."""
    try:
        return ("ok", fn(f))
    except Exception as ex:   # noqa: BLE001
        return ("err", type(ex).__name__)


def test_1_깨진_참조가_있는_파일에서도_예전과_같은_결과_또는_같은_오류다():
    try:
        f = ifcopenshell.file.from_string(BROKEN)
    except Exception:   # noqa: BLE001  (ifcopenshell 이 파일 자체를 거부하면 비교할 대상이 없다)
        pytest.skip("이 ifcopenshell 은 깨진 참조 파일을 열지 않는다")
    ref = _outcome(_ref_dump, f)
    new = _outcome(_new_dump, f)
    assert new == ref
    if ref[0] == "ok":
        assert _new_hash(f) == _ref_hash(f)


# ---------------------------------------------------------------- 1. 같음: 클로저(make_norm 을 같이 쓴다)
def _closure_pair(f, infra):
    new = IM.Closure(f, infra)
    old = IM.Closure(f, infra)
    old.val, _ = _ref_make_norm()
    return new, old


def test_1_클로저가_예전_정규화와_같은_값을_낸다_새_프로젝트(tmp_path):
    s = _sess(tmp_path, n=4)
    try:
        f = s.eng.ifc.f
        infra = {x.GlobalId for x in list(f.by_type("IfcSite")) + list(f.by_type("IfcBuilding"))}
        new, old = _closure_pair(f, infra)
        n = 0
        for e in list(f.by_type("IfcProduct")) + list(f.by_type("IfcTypeObject")):
            if e.is_a("IfcSite") or e.is_a("IfcBuilding") or e.is_a("IfcProject"):
                continue
            hn, cn = new.digest(e, typed=True)
            ho, co = old.digest(e, typed=True)
            assert (hn, cn) == (ho, co), e
            n += 1
        assert n > 50
    finally:
        s.close()


def test_1_클로저가_예전_정규화와_같은_값을_낸다_가져온_프로젝트(tmp_path, exported):
    s = imported_session(tmp_path, exported, VARIANTS["style"][0])
    try:
        f = s.eng.ifc.f
        infra = {x.GlobalId for x in list(f.by_type("IfcSite")) + list(f.by_type("IfcBuilding"))}
        new, old = _closure_pair(f, infra)
        for e in list(f.by_type("IfcProduct")):
            if e.is_a("IfcSite") or e.is_a("IfcBuilding"):
                continue
            assert new.digest(e) == old.digest(e), e
    finally:
        s.close()


# ---------------------------------------------------------------- 2. 변이: 해시를 바꿔야 하는 변화를 새 구현도 잡는다
def _base_file(tmp_path):
    s = _sess(tmp_path, n=3)
    return s, s.eng.ifc.f


def _first_body_point(f):
    for w in f.by_type("IfcWall"):
        for rep in w.Representation.Representations:
            for it in rep.Items:
                if it.is_a("IfcExtrudedAreaSolid"):
                    return it
    raise AssertionError("몸체가 없다")


def _mut_name(f):
    w = f.by_type("IfcWall")[0]
    w.Name = (w.Name or "") + "x"


def _mut_coord(f):
    pt = f.by_type("IfcCartesianPoint")[5]
    c = list(pt.Coordinates)
    c[0] += 0.5
    pt.Coordinates = tuple(c)


def _mut_depth(f):
    it = _first_body_point(f)
    it.Depth = it.Depth + 1.0


def _mut_rel_drop(f):
    rel = f.by_type("IfcRelContainedInSpatialStructure")[0]
    rel.RelatedElements = tuple(rel.RelatedElements)[:-1]


def _mut_rel_target(f):
    rels = f.by_type("IfcRelContainedInSpatialStructure")
    sts = f.by_type("IfcBuildingStorey")
    rel = rels[0]
    other = [x for x in sts if x != rel.RelatingStructure][0]
    rel.RelatingStructure = other


def _mut_rel_delete(f):
    f.remove(f.by_type("IfcRelAggregates")[-1])


def _mut_pset_value(f):
    p = f.by_type("IfcPropertySingleValue")[0]
    p.NominalValue = f.createIfcLabel("바꾼 값")


def _mut_poly_order(f):
    poly = _ensure_poly(f)
    poly.Points = tuple(reversed(poly.Points))


def _ensure_poly(f):
    """몸체 표현 항목에 점 셋짜리 폴리라인을 붙인다(없으면). 순서가 의미인 목록(Points)을 시험한다."""
    for e in f.by_type("IfcPolyline"):
        if e.Points and len(e.Points) >= 3 and e.Points[0] != e.Points[-1]:
            return e
    w = f.by_type("IfcWall")[0]
    rep = w.Representation.Representations[0]
    pts = [f.createIfcCartesianPoint((float(i), float(i * i))) for i in range(3)]
    poly = f.createIfcPolyline(pts)
    rep.Items = tuple(rep.Items) + (poly,)
    return poly


MUTATIONS = {"이름": _mut_name, "좌표": _mut_coord, "깊이": _mut_depth, "관계 대상 하나 빼기": _mut_rel_drop, "관계 층 바꾸기": _mut_rel_target,
             "관계 지우기": _mut_rel_delete, "속성 값": _mut_pset_value}


@pytest.mark.parametrize("name", list(MUTATIONS))
def test_2_해시를_바꿔야_하는_변화를_새_구현도_잡는다(tmp_path, name):
    s, f = _base_file(tmp_path)
    try:
        h0 = same(f, "처음")
        MUTATIONS[name](f)
        h1 = same(f, name)   # 바뀐 파일에서도 새 구현 = 예전 구현
        assert h1 != h0, f"{name}: 해시가 그대로다(변이를 못 잡는다)"
        assert _new_hash(f) == h1   # 같은 파일을 두 번 해시해도 같다
    finally:
        s.close()


def test_2_순서가_의미인_목록의_순서_하나를_바꾸면_해시가_바뀐다(tmp_path):
    s, f = _base_file(tmp_path)
    try:
        _ensure_poly(f)
        h0 = same(f, "붙인 뒤")
        _mut_poly_order(f)
        h1 = same(f, "순서 뒤")
        assert h1 != h0
    finally:
        s.close()


def test_2_집합_순서와_반올림_아래_값은_해시를_바꾸지_않는다(tmp_path):
    """관계의 대상 목록(제품 참조만 든 목록)은 집합이라 순서가 해시에 새면 안 되고, 소수 여섯 자리 아래 값은 해시에 닿지 않는다(예전과 같은 규칙)."""
    s, f = _base_file(tmp_path)
    try:
        h0 = same(f, "처음")
        rel = max(f.by_type("IfcRelContainedInSpatialStructure"), key=lambda r: len(r.RelatedElements))
        assert len(rel.RelatedElements) >= 3
        rel.RelatedElements = tuple(reversed(rel.RelatedElements))
        assert same(f, "집합 순서") == h0
        pt = f.by_type("IfcCartesianPoint")[5]
        pt.Coordinates = tuple(c + 1e-9 for c in pt.Coordinates)
        assert same(f, "반올림 아래") == h0
    finally:
        s.close()


# ---------------------------------------------------------------- 3. 방문 수(시간 문턱이 아니라 방문 수로 증가율을 고정)
@pytest.fixture
def visits(monkeypatch):
    """엔티티를 훑는 호출(속성 사전 얻기)을 번호별로 센다. 번호 0 은 파일 번호가 없는 값 래퍼다."""
    calls: Counter = Counter()
    real = IM._info_fn

    def fake(f=None):
        fn = real(f)

        def w(e):
            calls[e.id()] += 1
            return fn(e)
        return w
    monkeypatch.setattr(IM, "_info_fn", fake)
    return calls


def _count(f, visits):
    visits.clear()
    _new_dump(f)
    c = Counter(visits)
    visits.clear()
    return c


def _plain_model(tmp_path, n):
    s = T.new_sess(tmp_path, f"v{n}.dobim")
    T.bulk(s, n)
    s.eng.flush_ifc()
    return s


def test_3_엔티티_방문_수가_요소_수에_선형이다(tmp_path, visits):
    tot, els = [], []
    for n in (10, 20, 40):
        s = _plain_model(tmp_path, n)
        try:
            f = s.eng.ifc.f
            c = _count(f, visits)
            tot.append(sum(c.values()))
            els.append(len(s.eng.st.el))
        finally:
            s.close()
    assert els[2] - els[1] == 2 * (els[1] - els[0])
    # 요소 10 개를 늘릴 때마다 방문이 더해지는 양이 일정하다(제곱 성분이 없다): 20->40 의 늘어남 = 2 x (10->20 의 늘어남)
    d1, d2 = tot[1] - tot[0], tot[2] - tot[1]
    assert d1 > 0 and abs(d2 - 2 * d1) <= max(4, 0.02 * d2), (tot, d1, d2)
    per = d1 / (els[1] - els[0])
    assert 5 <= per <= 80, f"요소 하나에 {per} 번 방문한다"


def test_3_같은_엔티티를_두_번_훑지_않는다_래퍼_값만_되풀이한다(tmp_path, visits):
    s = _plain_model(tmp_path, 20)
    try:
        c = _count(s.eng.ifc.f, visits)
        dup = {k: v for k, v in c.items() if k and v > 1}
        assert not dup, f"같은 번호를 두 번 이상 훑었다: {list(dup.items())[:5]}"
        assert sum(c.values()) > 500
    finally:
        s.close()


def test_3_순수_파이썬_get_info_와_속성_접근_getattr_경로를_타지_않는다(tmp_path, monkeypatch):
    """스타일이 없는 모델: 엔티티마다 `__getattr__`(GlobalId·Representation 속성 접근)·순수 파이썬 `get_info` 를 부르면 요소 수에 비례해 느려진다."""
    s = _plain_model(tmp_path, 20)
    try:
        f = s.eng.ifc.f
        assert not f.by_type("IfcStyledItem")
        if not IM._info_fn(f).fast:
            pytest.skip("이 ifcopenshell 은 C++ 속성 사전 경로를 쓰지 못한다(물러섬)")
        cls = ifcopenshell.entity_instance
        n = Counter()
        orig_ga, orig_gi = cls.__getattr__, cls.get_info

        def ga(self, name):
            n["getattr"] += 1
            return orig_ga(self, name)

        def gi(self, *a, **k):
            n["get_info"] += 1
            return orig_gi(self, *a, **k)
        monkeypatch.setattr(cls, "__getattr__", ga)
        monkeypatch.setattr(cls, "get_info", gi)
        _new_dump(f)
        assert n["get_info"] == 0 and n["getattr"] == 0, dict(n)
        # 재현: 예전 구현은 둘 다 엔티티 수만큼 부른다
        n.clear()
        _ref_dump(f)
        assert n["get_info"] > 300 and n["getattr"] > 100, dict(n)
    finally:
        s.close()


def test_3_스타일_항목이_없으면_제품의_표현_트리를_훑지_않는다(tmp_path, monkeypatch):
    s = _plain_model(tmp_path, 12)
    try:
        f = s.eng.ifc.f
        assert not f.by_type("IfcStyledItem")
        seen = {"n": 0}
        orig = ifcopenshell.entity_instance.__getattr__

        def ga(self, name):
            if name in ("Representation", "StyledByItem"):
                seen["n"] += 1
            return orig(self, name)
        monkeypatch.setattr(ifcopenshell.entity_instance, "__getattr__", ga)
        _new_dump(f)
        assert seen["n"] == 0
        _ref_dump(f)
        assert seen["n"] >= len(f.by_type("IfcProduct"))   # 재현: 예전 구현은 제품마다 훑었다
    finally:
        s.close()


def test_3_스타일이_있으면_예전처럼_훑고_같은_값이다(tmp_path, exported):
    s = imported_session(tmp_path, exported, VARIANTS["style"][0])
    try:
        f = s.eng.ifc.f
        assert f.by_type("IfcStyledItem")
        d = _new_dump(f)
        assert any('"styled":' in x for x in d[2])
        same(f, "style")
    finally:
        s.close()


def test_3_해시가_만든_사전은_수집기_없이_풀린다(tmp_path):
    """메모가 재귀 클로저의 순환에 붙어 남으면, gc 를 멈춘 동안 만든 사전 전부(요소 수에 비례)의 수집이 해시 직후의 작업에 몰린다.
    해시 뒤에 남는 순환 쓰레기는 모델 크기와 무관하게 몇 개뿐이어야 한다(시간이 아니라 객체 수)."""
    left = []
    for n in (10, 40):
        s = _plain_model(tmp_path, n)
        try:
            s.eng.ifc.semantic_hash()   # 첫 호출의 일회성(C++ 경로 확인 등)을 뺀다
            gc.collect()
            gc.disable()   # 도중의 자동 수집이 세는 값을 가리지 않게
            try:
                s.eng.ifc.semantic_hash()
                left.append(gc.collect())   # 꺼 둔 상태에서도 직접 부르면 수거하고 개수를 돌려준다
            finally:
                gc.enable()
        finally:
            s.close()
    assert max(left) < 100, left


# ---------------------------------------------------------------- 4. 상태 불변: 해시는 읽기뿐이다
def _text(f):
    return f.to_string()


def test_4_해시_앞뒤로_IFC_텍스트와_엔티티_수가_같고_인스턴스_생성_순번을_쓰지_않는다(tmp_path):
    """ifcopenshell 의 엔티티 해시는 프로세스 전체의 인스턴스 생성 순번에서 나온다(159.4). 해시가 인스턴스를 하나라도 만들면 그 뒤에 만드는 요소의 해시가 달라져
    관계 목록 순서(= 내보낸 파일 바이트)가 달라진다: 예전 구현은 0개를 쓰므로 새 구현도 0개여야 한다."""
    s = _sess(tmp_path, n=5)
    try:
        f = s.eng.ifc.f
        before_text, before_n = _text(f), sum(1 for _ in f)
        for fn, label in ((_ref_hash, "예전"), (_new_hash, "새")):
            a = f.createIfcLabel("a").identity()
            fn(f)
            b = f.createIfcLabel("b").identity()
            assert b - a == 1, f"{label} 구현이 인스턴스를 {b - a - 1}개 만들었다"
        assert _text(f) == before_text and sum(1 for _ in f) == before_n
        # 모델 해시 명령 앞뒤도 같다(flush 가 끝난 뒤)
        s.eng.flush_ifc()
        t0 = _text(f)
        s.run("model.hash", {})
        assert _text(f) == t0
    finally:
        s.close()


def test_4_첫_검증이_인스턴스를_만들지_않는다(tmp_path, monkeypatch):
    """C++ 경로 확인(`_verify_info_fast`)은 파일의 엔티티를 읽기만 한다(새로 만들면 그 뒤 요소의 관계 목록 순서가 main 과 달라진다)."""
    s = _sess(tmp_path, n=5)
    try:
        f = s.eng.ifc.f
        monkeypatch.setattr(IM, "_INFO_FAST", None)
        a = f.createIfcLabel("a").identity()
        assert IM._verify_info_fast(f) is True
        b = f.createIfcLabel("b").identity()
        assert b - a == 1
    finally:
        s.close()


# ---------------------------------------------------------------- 5. 하위호환(프로세스 쌍): 해시 뒤 편집·내보내기 바이트가 같다
def chain_run(mode, seed, tmp, extra=None, use_ref=False, n_ops=24):
    """같은 일(기준 프로젝트 + 벽·문 + 무작위 편집 열, 1~3개씩 flush)을 하며 단계마다 IFC 의미 해시와 IFC 텍스트(GlobalId·머리말 시각만 가림)를 적고,
    끝에 IFC 를 내보낸 파일의 가린 해시를 적는다. use_ref 면 의미 해시를 예전 구현으로 낸다(시험 안에 남긴 참조). 프로세스 쌍으로 불러 견준다."""
    import uuid
    rnd = random.Random(99)
    uuid.uuid4 = lambda: uuid.UUID(int=rnd.getrandbits(128), version=4)   # 프로젝트 GUID 를 프로세스마다 같게
    if use_ref:
        IM.IfcModel.semantic_dump = lambda self: _ref_dump(self.f)

    def mtext(eng):
        t = eng.ifc.f.to_string()
        t = "\n".join(ln for ln in t.split("\n") if not ln.startswith("FILE_NAME"))
        t = re.sub(r"'[0-9A-Za-z_$]{22}'", "'G'", t)
        return hashlib.sha256(t.encode()).hexdigest()[:16]

    tmp = Path(tmp)
    if mode == "new":
        s = T.new_sess(tmp, "a.dobim")
        T.build_all(s)
    else:
        src, gmp = extra
        gm = json.loads(Path(gmp).read_text(encoding="utf-8"))
        d2 = tmp / "imp"
        d2.mkdir()
        s = imported_session(d2, (Path(src), gm))
    T.bulk(s, 8)
    for i in range(0, 8, 2):
        r = s.run("family.place", {"id": kit.mkid("9", 600 + i), "family": "window.fixed", "host": kit.mkid("1", 500 + i), "offset": 800})
        assert r["ok"], r
    hashes, texts = [], []
    s.eng.flush_ifc()
    hashes.append(s.eng.ifc_hash())
    texts.append(mtext(s.eng))
    rng = random.Random(seed)
    ops = T.gen_ops(rng, n_ops, {})
    for k, (name, args) in enumerate(ops):
        if name == "opening.wall" and "id" not in args:
            ops[k] = (name, dict(args, id=kit.mkid("9", 700 + k)))
    i = 0
    while i < len(ops):
        m = rng.choice([1, 2, 3])
        for name, args in ops[i:i + m]:
            s.run(name, args)
        i += m
        s.eng.flush_ifc()
        hashes.append(s.eng.ifc_hash())   # 해시를 낸 뒤에 다음 편집이 이어진다
        texts.append(mtext(s.eng))
    s.run("model.hash", {})
    U.export_ifc(s, "out.ifc")
    data = (tmp / "out.ifc").read_bytes().decode("utf-8", "replace") if (tmp / "out.ifc").exists() else ""
    data = "\n".join(ln for ln in data.split("\n") if not ln.startswith("FILE_NAME"))
    data = re.sub(r"'[0-9A-Za-z_$]{22}'", "'G'", data)
    out = {"hashes": hashes, "texts": texts, "export": hashlib.sha256(data.encode()).hexdigest()[:16], "elements": len(s.eng.st.el)}
    s.close()
    return out


def _chain_proc(tmp_path, tag, mode, seed, use_ref, extra=None):
    here = Path(__file__).resolve().parent
    env = dict(os.environ, PYTHONHASHSEED="0", PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
               PYTHONPATH=os.pathsep.join([str(here.parent / "src"), str(here.parent / "tools"), str(here)]))
    d = tmp_path / tag
    d.mkdir()
    code = ("import json, sys; import test_w2_semantic_hash_speed as TS; "
            "ex = None if sys.argv[5] == '-' else (sys.argv[5], sys.argv[6]); "
            "print(json.dumps(TS.chain_run(sys.argv[1], int(sys.argv[2]), sys.argv[3], ex, sys.argv[4] == '1')))")
    args = [sys.executable, "-c", code, mode, str(seed), str(d), "1" if use_ref else "0", *(extra or ["-", "-"])]
    r = subprocess.run(args, capture_output=True, text=True, env=env, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


# main(이 PR 이전, 44367dc)에서 구한 골든: 같은 일을 main 코드로 돌려 단계별 의미 해시를 줄바꿈으로 이은 글의 sha256.
# 시험 안의 예전 구현 복사본이 main 에서 벗어나는 것을 막는다(의미 해시는 OS 와 무관하다). 가져온 프로젝트는 내보낸 파일의 GlobalId 가 실행마다 달라
# 골든이 없다(프로세스 쌍 비교만 한다). 내보낸 파일의 가린 해시는 OS 마다 집합 순서가 달라 골든으로 두지 않는다(프로세스 쌍 비교만 한다).
GOLDEN = {("new", 11): "39769ae17c6fcf71d2e380af38376d26068c518469ba2c9cd853e57ccb42a049",
          ("new", 20261222): "4a1fe6540793fb8dc090d5a9d7a4d3c9d69a66feef29077c713853161acf13ed"}


@pytest.mark.parametrize("mode,seed", [("new", 11), ("new", 20261222), ("imported", 5)])
def test_5_예전_구현으로_해시한_프로세스와_새_구현으로_해시한_프로세스의_단계별_결과가_같다(tmp_path, exported, mode, seed):
    extra = None
    if mode == "imported":
        src, gm = exported
        gm_path = tmp_path / "gm.json"
        gm_path.write_text(json.dumps(gm), encoding="utf-8")
        extra = [str(src), str(gm_path)]
    old = _chain_proc(tmp_path, "old", mode, seed, True, extra)
    new = _chain_proc(tmp_path, "new", mode, seed, False, extra)
    assert len(old["hashes"]) >= 8 and old["elements"] > 50
    assert len(set(old["hashes"])) >= 6, "편집이 해시에 반영되지 않았다(시험 도구 오류)"
    assert new["hashes"] == old["hashes"], "단계별 의미 해시가 다르다"
    assert new["texts"] == old["texts"], "해시 뒤 편집으로 만든 IFC 텍스트가 다르다(인스턴스 생성 순번이 달라졌다)"
    assert new["export"] == old["export"], "내보낸 IFC 가 다르다"
    gold = GOLDEN.get((mode, seed))
    if gold:
        assert hashlib.sha256("\n".join(new["hashes"]).encode()).hexdigest() == gold, "main 에서 구한 골든과 다르다(단계별 의미 해시)"


# ---------------------------------------------------------------- 6. C++ 경로를 못 쓰는 빌드로의 물러섬
def test_6_빠른_경로가_없거나_다르거나_깨져_있으면_예전_경로로_물러선다(tmp_path, monkeypatch):
    s = _sess(tmp_path, n=3)
    try:
        f = s.eng.ifc.f
        want = _ref_hash(f)
        W = ifcopenshell.ifcopenshell_wrapper

        def fake_swapped(e, a, b):   # 값이 다른 빌드
            d = W.get_info_cpp(e, a, b)
            d["Name"] = "다른 값"
            return d

        def fake_missing_key(e, a, b):
            d = W.get_info_cpp(e, a, b)
            d.pop(next(iter(d)))
            return d

        def fake_raises(e, a, b):
            raise RuntimeError("지원하지 않는다")
        for label, repl in (("값이 다름", fake_swapped), ("항목이 빠짐", fake_missing_key), ("예외", fake_raises)):
            monkeypatch.setattr(W, "get_info_cpp", repl)
            monkeypatch.setattr(IM, "_INFO_FAST", None)
            assert IM._info_fn(f).fast is False, label
            assert _new_hash(f) == want, label
        monkeypatch.delattr(W, "get_info_cpp")
        monkeypatch.setattr(IM, "_INFO_FAST", None)
        assert IM._info_fn(f).fast is False
        assert _new_hash(f) == want
        # 파일을 주지 않으면 확인할 수 없어 예전 경로이고, 결과를 기억하지 않는다
        monkeypatch.setattr(IM, "_INFO_FAST", None)
        assert IM._info_fn().fast is False and IM._INFO_FAST is None
    finally:
        s.close()


def test_6_이_환경에서는_빠른_경로를_쓴다(tmp_path):
    """이 저장소가 고정한 ifcopenshell 에서는 C++ 경로가 예전 경로와 같고 쓰인다(물러서면 속도 이득이 없다)."""
    s = _sess(tmp_path, n=2)
    try:
        assert type(s.eng.ifc.f.createIfcLabel("x")) is ifcopenshell.entity_instance
        assert IM._verify_info_fast(s.eng.ifc.f) is True
        IM._INFO_FAST = None
        assert IM._info_fn(s.eng.ifc.f).fast is True
    finally:
        s.close()


# ---------------------------------------------------------------- 사용자 경로: 명령 model.hash
def test_7_model_hash_명령의_세_해시가_예전_구현과_같다(tmp_path):
    s = _sess(tmp_path, n=4)
    try:
        r = ok(s.run("model.hash", {}))
        assert set(r) == {"rev", "state", "derived", "ifc"}
        assert r["ifc"] == _ref_hash(s.eng.ifc.f)
        assert ok(s.run("model.hash", {})) == r   # 읽기 명령: 두 번 불러도 같다
    finally:
        s.close()
