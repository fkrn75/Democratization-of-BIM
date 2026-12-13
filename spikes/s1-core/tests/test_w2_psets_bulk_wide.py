# SPDX-License-Identifier: MPL-2.0
"""W2 일흔여덟 번째 PR 기능 2(일괄 읽기를 속성셋이 여럿이거나 값 모양이 다른 요소로 넓히기, baseline.md 137절).

136절의 일괄 읽기(`IfcModel.psets_bulk`)는 속성셋 하나·단일 값 속성(단위 없음)뿐인 요소만 바로 만들고 나머지는 요소마다 `get_psets` 로 읽었다.
Revit 이 내보낸 모델처럼 속성셋이 여럿이고 수량 집합(Qto)이 섞인 요소는 이득이 없었다. 이번에는 같은 값(키 순서까지)을 바로 만들 수 있는 모양을 넓힌다.
- 속성셋이 여럿: get_psets 가 `IsDefinedBy` 순서로 키를 쌓으므로 같은 순서(관계 집합이 같을 때만)
- 수량 집합(IfcElementQuantity): get_psets 가 속성셋만 읽을 때 건너뛰는 것이라 없는 것과 같다
- 단일 값의 단위·값 없음, 열거·목록 속성: get_properties 와 같은 값
- 그 밖(범위·표·복합 속성, 정의 속성셋, 이름 겹침, 'id' 속성, 속성이 없는 속성셋)은 지금처럼 get_psets 로 읽는다
이 시험이 고정하는 것: ① 호출 횟수(넓힌 모양은 get_psets 0회, 맡지 않는 모양은 요소 수만큼) ② 값·키 순서가 get_psets 와 같다(고정 + 무작위 대조) ③ 일람표 출력·무효화.
합성 데이터만 쓴다."""
import json
import random

import ifcopenshell
import ifcopenshell.api
import kit
import pytest

from dobim_core import fixture as F
from dobim_core import queries as Q
from dobim_core.engine import _Inputs
from dobim_core.graph import Graph

LV = F.LV1
API = ifcopenshell.api


def ok(r):
    assert r["ok"], r
    return r["result"]


def wid(n):
    return kit.mkid("1", 100 + n)


def did(n):
    return kit.mkid("2", 100 + n)


def build(path, nw=8, nd=8):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for i in range(nw):
        ok(s.run("wall.create", {"id": wid(i), "level": LV, "axis": [0, i * 3000, 6000, i * 3000], "thickness": 200, "height": 3000}))
    for i in range(nd):
        ok(s.run("door.place", {"id": did(i), "host": wid(i % nw), "offset": 1500, "width": 900, "height": 2100}))
    s.eng.sync()
    return s


@pytest.fixture
def warm_all(monkeypatch):
    monkeypatch.setattr(_Inputs, "ROW_WARM_MIN", 1, raising=False)


def count_calls(ifc, name="get_psets"):
    calls = [0]
    fn = getattr(ifc, name)

    def w(*a, **k):
        calls[0] += 1
        return fn(*a, **k)
    setattr(ifc, name, w)
    return calls


def newset(f, name, props):
    """이름과 {속성: 값}으로 속성셋(IfcPropertySet)만 만든다(관계는 따로 건다)."""
    hp = tuple(f.create_entity("IfcPropertySingleValue", Name=k, NominalValue=f.create_entity(
        "IfcLabel" if isinstance(v, str) else "IfcBoolean" if isinstance(v, bool) else "IfcReal" if isinstance(v, float) else "IfcInteger", v))
        for k, v in props.items())
    return f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name=name, HasProperties=hp)


def relate(f, objs, definition):
    return f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=tuple(objs), RelatingPropertyDefinition=definition)


def same(ifc, eids):
    """psets_bulk == get_psets(키 순서까지) 를 모든 eids 에서 확인하고 일괄 읽기 값을 돌려준다."""
    bulk = ifc.psets_bulk(eids)
    for e in eids:
        want = ifc.get_psets(e) if e in ifc.ents else {}
        assert bulk[e] == want, (e, bulk[e], want)
        assert json.dumps(bulk[e], ensure_ascii=False) == json.dumps(want, ensure_ascii=False), (e, "키 순서")
    return bulk


# ---------------------------------------------------------------- 1. 넓힌 모양: 같은 값·get_psets 호출 없음
def test_1_속성셋이_여럿이면_get_psets_와_같은_키_순서로_바로_만든다(tmp_path):
    s = build(tmp_path / "a.dobim")
    f, ents, ifc = s.eng.ifc.f, s.eng.ifc.ents, s.eng.ifc
    w = ents[wid(0)]
    for nm, pr in (("Pset_Z", {"a": 1}), ("Pset_A", {"b": "글"}), ("Pset_M", {"c": 2.5, "d": True})):   # 이름 순이 아니라 관계를 건 순서로 키가 쌓인다
        relate(f, [w], newset(f, nm, pr))
    calls = count_calls(ifc)
    bulk = same(ifc, sorted(ents))
    assert list(bulk[wid(0)]) == ["Pset_Z", "Pset_A", "Pset_M"]
    assert bulk[wid(0)]["Pset_M"] == {"c": 2.5, "d": True}
    # same() 안의 get_psets 비교 호출을 빼고 일괄 읽기만의 호출 횟수를 센다
    calls[0] = 0
    ifc.psets_bulk(sorted(ents))
    assert calls[0] == 0, calls   # main 은 속성셋이 둘 이상인 요소를 get_psets 로 읽는다(여기서 1회)


def test_1_수량_집합이_섞인_요소와_수량_집합뿐인_요소(tmp_path):
    s = build(tmp_path / "a.dobim")
    f, ents, ifc = s.eng.ifc.f, s.eng.ifc.ents, s.eng.ifc
    w0, w1, w2 = ents[wid(0)], ents[wid(1)], ents[wid(2)]
    q0 = API.run("pset.add_qto", f, product=w0, name="Qto_WallBaseQuantities")   # 수량 집합 + 속성셋(수량 집합이 앞)
    API.run("pset.edit_qto", f, qto=q0, properties={"Length": 1.5})
    relate(f, [w0], newset(f, "Pset_WallCommon", {"FireRating": "REI60"}))
    q1 = API.run("pset.add_qto", f, product=w1, name="Qto_Only")   # 수량 집합뿐
    API.run("pset.edit_qto", f, qto=q1, properties={"Length": 2.0})
    relate(f, [w2], newset(f, "Pset_WallCommon", {"FireRating": "REI30"}))   # 속성셋 + 수량 집합(속성셋이 앞)
    q2 = API.run("pset.add_qto", f, product=w2, name="Qto_Late")
    API.run("pset.edit_qto", f, qto=q2, properties={"Area": 3.0})
    calls = count_calls(ifc)
    bulk = same(ifc, sorted(ents))
    assert bulk[wid(0)] == {"Pset_WallCommon": {"FireRating": "REI60"}} and bulk[wid(1)] == {} and bulk[wid(2)] == {"Pset_WallCommon": {"FireRating": "REI30"}}
    calls[0] = 0
    ifc.psets_bulk(sorted(ents))
    assert calls[0] == 0, calls


def test_1_단위_값_없음_열거_목록_속성은_get_properties_와_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    f, ents, ifc = s.eng.ifc.f, s.eng.ifc.ents, s.eng.ifc
    w = ents[wid(0)]
    unit = f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE")
    sv_unit = f.create_entity("IfcPropertySingleValue", Name="U", NominalValue=f.createIfcLengthMeasure(12.5), Unit=unit)
    sv_none = f.create_entity("IfcPropertySingleValue", Name="N")
    en = f.create_entity("IfcPropertyEnumeratedValue", Name="E", EnumerationValues=(f.createIfcLabel("A"), f.createIfcLabel("B")))
    en_empty = f.create_entity("IfcPropertyEnumeratedValue", Name="E0")
    ls = f.create_entity("IfcPropertyListValue", Name="L", ListValues=(f.createIfcInteger(1), f.createIfcInteger(2)))
    kinds = {"Ident": f.createIfcIdentifier("A-1"), "Txt": f.createIfcText("긴 글\n둘째 줄"), "Pos": f.createIfcPositiveLengthMeasure(3.0),
             "Cnt": f.createIfcCountMeasure(4), "Th": f.createIfcThermalTransmittanceMeasure(0.25), "Bool": f.createIfcBoolean(True),
             "Log": f.createIfcLogical("UNKNOWN"), "Real": f.createIfcReal(1e-7), "Int": f.createIfcInteger(-3)}
    many = tuple(f.create_entity("IfcPropertySingleValue", Name=k, NominalValue=v) for k, v in kinds.items())
    relate(f, [w], f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_Shapes", HasProperties=(sv_unit, sv_none, en, en_empty, ls)))
    relate(f, [w], f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_Kinds", HasProperties=many))
    calls = count_calls(ifc)
    bulk = same(ifc, sorted(ents))
    assert {k: bulk[wid(0)]["Pset_Shapes"][k] for k in ("U", "N", "E", "E0", "L")} == {"U": 12.5, "N": None, "E": ["A", "B"], "E0": None, "L": [1, 2]}
    assert bulk[wid(0)]["Pset_Kinds"]["Ident"] == "A-1" and bulk[wid(0)]["Pset_Kinds"]["Cnt"] == 4
    calls[0] = 0
    ifc.psets_bulk(sorted(ents))
    assert calls[0] == 0, calls


def test_1_투영이_소유한_예약_속성셋은_건너뛰고_나머지는_바로_만든다(tmp_path):
    s = build(tmp_path / "a.dobim")
    f, ents, ifc = s.eng.ifc.f, s.eng.ifc.ents, s.eng.ifc
    w = ents[wid(0)]
    relate(f, [w], newset(f, "DoBIM_Intent", {"k": "v"}))
    relate(f, [w], newset(f, "Pset_Real", {"x": 1}))
    calls = count_calls(ifc)
    bulk = same(ifc, sorted(ents))
    assert bulk[wid(0)] == {"Pset_Real": {"x": 1}}
    calls[0] = 0
    ifc.psets_bulk(sorted(ents))
    assert calls[0] == 0, calls


# ---------------------------------------------------------------- 2. 맡지 않는 모양은 get_psets 로 읽는다(값은 같다)
def test_2_맡지_않는_모양은_요소마다_get_psets_로_읽고_값은_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    f, ents, ifc = s.eng.ifc.f, s.eng.ifc.ents, s.eng.ifc
    w = [ents[wid(i)] for i in range(8)]
    bounded = f.create_entity("IfcPropertyBoundedValue", Name="B", UpperBoundValue=f.createIfcReal(2.0), LowerBoundValue=f.createIfcReal(1.0))
    relate(f, [w[0]], f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_Bounded", HasProperties=(bounded,)))   # 범위 속성
    table = f.create_entity("IfcPropertyTableValue", Name="T", DefiningValues=(f.createIfcInteger(1),), DefinedValues=(f.createIfcLabel("x"),))
    relate(f, [w[1]], f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_Table", HasProperties=(table,)))   # 표 속성
    for _ in range(2):   # 같은 이름의 속성셋 둘
        relate(f, [w[2]], newset(f, "Pset_Dup", {"k": "v"}))
    relate(f, [w[3]], f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_Empty", HasProperties=()))   # 속성이 없는 속성셋
    relate(f, [w[4]], newset(f, "Pset_IdName", {"id": "x"}))   # 이름이 'id' 인 속성
    relate(f, [w[5]], f.create_entity("IfcDoorLiningProperties", GlobalId=ifcopenshell.guid.new(), Name="Lining"))   # 정의 속성셋
    relate(f, [w[6]], newset(f, "Pset_A", {"k": 1}))
    relate(f, [w[6]], f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_B", HasProperties=(bounded,)))   # 하나는 흔한 모양, 다른 하나는 아니다
    calls = count_calls(ifc)
    ids = [wid(i) for i in range(7)]
    bulk = ifc.psets_bulk(ids)
    assert calls[0] == 7, calls   # 일곱 요소 모두 get_psets 로 읽는다(맡지 않는다)
    for e in ids:
        calls[0] = 0
        want = ifc.get_psets(e)
        assert bulk[e] == want and json.dumps(bulk[e], ensure_ascii=False) == json.dumps(want, ensure_ascii=False), e


def test_2_공유_속성셋_타입_객체_없는_요소도_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    f, ents, ifc = s.eng.ifc.f, s.eng.ifc.ents, s.eng.ifc
    shared = newset(f, "Pset_Shared", {"Z": "공유"})
    relate(f, [ents[wid(0)], ents[wid(1)], ents[did(0)]], shared)
    relate(f, [ents[wid(1)]], newset(f, "Pset_Own", {"o": 7}))
    wt = f.create_entity("IfcWallType", GlobalId=ifcopenshell.guid.new(), Name="WT", PredefinedType="STANDARD")   # 타입 객체: 직접 가진 속성셋은 get_psets 에 맡긴다
    wt.HasPropertySets = (newset(f, "Pset_TypeOwn", {"t": 1}),)
    eids = sorted(ents) + ["없는요소"]
    ents["TYPE-1"] = wt
    eids.append("TYPE-1")
    bulk = same(ifc, eids)
    assert list(bulk[wid(1)]) == ["Pset_Shared", "Pset_Own"] or list(bulk[wid(1)]) == ["Pset_Own", "Pset_Shared"]   # 순서는 get_psets 와 같으면 된다(same 이 확인)
    assert bulk["없는요소"] == {} and bulk["TYPE-1"] == {"Pset_TypeOwn": {"t": 1}}


def test_2_관계_순서가_get_psets_의_IsDefinedBy_순서와_달라도_같다(tmp_path):
    """관계 개체가 만들어진 순서(by_type)와 요소의 IsDefinedBy 순서가 달라지는 경우: 먼저 만든 관계에 요소를 나중에 더한다."""
    s = build(tmp_path / "a.dobim")
    f, ents, ifc = s.eng.ifc.f, s.eng.ifc.ents, s.eng.ifc
    w = ents[wid(0)]
    other = ents[wid(1)]
    r1 = relate(f, [other], newset(f, "Pset_First", {"a": 1}))   # 관계 번호가 가장 앞
    relate(f, [w], newset(f, "Pset_Second", {"b": 2}))
    r1.RelatedObjects = (other, w)   # w 가 나중에 r1 에 더해진다
    got = [r.RelatingPropertyDefinition.Name for r in w.IsDefinedBy if r.is_a("IfcRelDefinesByProperties")]
    bulk = same(ifc, sorted(ents))
    assert list(bulk[wid(0)]) == got   # get_psets 와 같은 순서(IsDefinedBy 순서)


def test_2_무작위_모양을_섞어도_get_psets_와_같다(tmp_path):
    s = build(tmp_path / "a.dobim", nw=12, nd=12)
    f, ents, ifc = s.eng.ifc.f, s.eng.ifc.ents, s.eng.ifc
    rnd = random.Random(78)
    names = ["Pset_A", "Pset_B", "Pset_C", "Qto_D", "DoBIM_Intent", "Pset_E"]
    for e in sorted(ents):
        el = ents[e]
        if not el.is_a("IfcObject") or rnd.random() < 0.25:
            continue
        for nm in rnd.sample(names, rnd.randint(1, 4)):
            kind = rnd.random()
            if nm.startswith("Qto"):
                q = API.run("pset.add_qto", f, product=el, name=nm)
                API.run("pset.edit_qto", f, qto=q, properties={"Length": rnd.random()})
            elif kind < 0.75:
                relate(f, [el], newset(f, nm, {f"p{k}": rnd.choice(["s", 3, 2.5, True]) for k in range(rnd.randint(1, 3))}))
            elif kind < 0.9:
                en = f.create_entity("IfcPropertyEnumeratedValue", Name="E", EnumerationValues=(f.createIfcLabel("A"),))
                relate(f, [el], f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name=nm, HasProperties=(en,)))
            else:
                bd = f.create_entity("IfcPropertyBoundedValue", Name="B", UpperBoundValue=f.createIfcReal(2.0))
                relate(f, [el], f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name=nm, HasProperties=(bd,)))
    bulk = same(ifc, sorted(ents))
    assert sum(1 for v in bulk.values() if len(v) >= 2) >= 3   # 시험이 헛돌지 않게: 속성셋이 둘 이상인 요소가 실제로 있다


def test_2_관계가_하나도_없으면_모든_요소가_빈_값이고_get_psets_를_부르지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    ifc = s.eng.ifc
    assert not ifc.f.by_type("IfcRelDefinesByProperties")
    calls = count_calls(ifc)
    objs = [wid(i) for i in range(8)] + [did(i) for i in range(8)]
    assert ifc.psets_bulk(objs) == {e: {} for e in objs}
    assert calls[0] == 0
    assert ifc.materials_bulk(objs) == {e: None for e in objs}
    assert ifc.psets_bulk([]) == {} and ifc.materials_bulk([]) == {}


# ---------------------------------------------------------------- 3. 일람표 출력·무효화
def _outputs(s):
    r = {}
    for k in ("door", "wall"):
        r[k] = ok(s.run("schedule.rows", {"kind": k, "limit": 1000}))
        r[k + "_sum"] = ok(s.run("schedule.summary", {"kind": k}))
    r["hash"] = (s.eng.state_hash(), s.eng.derived_hash(), s.eng.ifc_hash())
    return json.dumps(r, ensure_ascii=False)


def multi(s):
    """명령으로 속성셋 여럿(+재료)을 단다."""
    for i in range(4):
        ok(s.run("pset.set", {"id": did(i), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": f"EI{30 * (i + 1)}"}))
        ok(s.run("pset.set", {"id": did(i), "pset": "Pset_Custom", "prop": "Weight", "value": 10.5 + i}))
        ok(s.run("pset.set", {"id": did(i), "pset": "Pset_More", "prop": "Note", "value": "메모"}))
        ok(s.run("pset.set", {"id": wid(i), "pset": "Pset_WallCommon", "prop": "IsExternal", "value": bool(i % 2)}))
        ok(s.run("pset.set", {"id": wid(i), "pset": "Pset_Other", "prop": "N", "value": i}))
    ok(s.run("material.set", {"id": wid(0), "name": "Concrete"}))


def test_3_속성셋이_여럿인_모델의_일람표_출력은_일괄_읽기를_끈_경로와_바이트까지_같다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    s = build(p)
    multi(s)
    s.close()
    outs = []
    for mn in (10 ** 9, 1):   # 일괄 읽기 끔 / 켬
        monkeypatch.setattr(_Inputs, "ROW_WARM_MIN", mn, raising=False)
        s = kit.Session(p, create=False)
        outs.append(_outputs(s))
        assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
        s.close()
    assert outs[0] == outs[1]
    assert "EI60" in outs[1] and "Concrete" in outs[1]


def test_3_속성셋이_여럿인_모델은_첫_일람표_읽기에서_get_psets_를_부르지_않는다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    s = build(p)
    multi(s)
    s.close()
    s = kit.Session(p, create=False)
    calls = count_calls(s.eng.ifc)
    ok(s.run("schedule.summary", {"kind": "door"}))
    ok(s.run("schedule.summary", {"kind": "wall"}))
    assert calls[0] == 0, calls   # main 은 속성셋이 여럿인 문·벽 여덟 개를 get_psets 로 읽는다


def test_3_속성_변경_삭제_실행취소_뒤에도_증분은_기준과_같다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    s = build(p)
    multi(s)
    s.close()
    s = kit.Session(p, create=False)
    ok(s.run("schedule.summary", {"kind": "door"}))   # 일괄 읽기(심기)가 일어난다

    def fire(i):
        return {r[0]: r[12] for r in ok(s.run("schedule.rows", {"kind": "door", "limit": 1000}))["items"]}[did(i)]

    def same_():
        assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    assert fire(1) == "EI60"
    ok(s.run("pset.set", {"id": did(1), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI99"}))
    assert fire(1) == "EI99"; same_()
    ok(s.run("pset.delete", {"id": did(1), "pset": "Pset_Custom", "prop": "Weight"}))   # 다른 속성셋을 지워도 이 값은 그대로
    assert fire(1) == "EI99"; same_()
    ok(s.run("history.undo", {}))
    ok(s.run("history.undo", {}))
    assert fire(1) == "EI60"; same_()
    ok(s.run("pset.set", {"id": did(1), "pset": "Pset_Custom", "prop": "Weight", "value": 1.0}))   # 일괄로 심은 요소의 속성셋을 늘린다
    ok(s.run("pset.set", {"id": did(6), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI45"}))   # 속성이 없던 요소
    assert fire(6) == "EI45"; same_()


def test_3_심은_노드_값은_로더가_준_값과_같다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    s = build(p)
    multi(s)
    s.close()
    s = kit.Session(p, create=False)
    ok(s.run("schedule.summary", {"kind": "door"}))
    ok(s.run("schedule.summary", {"kind": "wall"}))
    g, ifc = s.eng.g, s.eng.ifc
    for e in list(s.eng.st.by_kind["wall"]) + list(s.eng.st.by_kind["door"]):
        assert json.dumps(g.nodes[("pset", e)].value) == json.dumps(ifc.get_psets(e)), e
        assert g.nodes[("pset", e)].state == 0


def test_3_graph_seed_many_는_seed_와_같고_있는_노드는_건드리지_않는다():
    class In:
        def load(self, key):
            return key[1] * 2

    g, h = Graph(In()), Graph(In())
    g.input(("k", 5))
    items = [(("k", 1), 100), (("k", 2), 200), (("k", 5), 999)]
    assert g.seed_many(iter(items)) == 2   # 있는 노드(k 5)는 건드리지 않는다
    for k, v in items:
        h.seed(k, v)
    for k in (("k", 1), ("k", 2)):
        a, b = g.nodes[k], h.nodes[k]
        assert (a.value, a.state, a.changed, a.verified, a.deps, a.rdeps) == (b.value, b.state, b.changed, b.verified, b.deps, b.rdeps)
    assert g.input(("k", 5)) == 10 and g.input(("k", 1)) == 100
    assert g.seed_many([]) == 0
