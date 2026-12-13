# SPDX-License-Identifier: MPL-2.0
"""W2 일흔일곱 번째 PR 기능 1(첫 변경 명령 T0 비용 줄이기, baseline.md 136절).

5만 요소 합성 모델의 첫 변경 명령(7.9s)은 모델 전체의 T0 상태(일람표 행·요약·개수)를 한 번 계산하는 비용이고, 그 약 절반이 일람표 행(door_row·wall_row)이
요소마다 속성셋(get_psets)·재료(get_material)를 읽는 것이었다. 이번에 ① 일람표 행을 처음 읽을 때 속성 관계·재료 관계를 한 번 훑어 모든 행의 입력을 한꺼번에 읽어
(IfcModel.psets_bulk·materials_bulk, 그래프 노드로 심기: Graph.seed) 요소마다 읽는 일을 없애고, ② T0 상태를 처음 만드는 동안 순환 쓰레기 수집을 멈춘다.
결과·해시·응답 바이트는 그대로여야 한다: 이 시험이 고정하는 것
1. 재현: 첫 일람표 읽기에서 get_psets 가 요소 수만큼 불리던 것이 속성이 없는 요소에는 한 번도 불리지 않는다(호출 횟수 감소)
2. 같은 값: 일괄로 읽은 값 == 요소마다 읽은 값(속성 종류·모양이 섞인 IFC, 키 순서까지), 심은 노드 값 == 로더 값
3. 같은 출력: 일람표 응답·해시가 일괄 읽기를 끈 경로와 바이트까지 같다(위상 속성 포함)
4. 무효화: 속성 변경·삭제·실행 취소·새 요소·요소 삭제·다시 열기 뒤에도 증분 == 기준 그래프(캐시가 남지 않는다)
5. gc 상태 복원
합성 데이터만 쓴다."""
import gc
import json

import ifcopenshell
import ifcopenshell.api
import kit
import pytest

from dobim_core import fixture as F
from dobim_core import queries as Q
from dobim_core.engine import _Inputs
from dobim_core.graph import Graph

LV = F.LV1


def ok(r):
    assert r["ok"], r
    return r["result"]


def wid(n):
    return kit.mkid("1", 100 + n)


def did(n):
    return kit.mkid("2", 100 + n)


def build(path, nw=6, nd=6, *, psets=True, phases=False):
    """벽 nw 개·문 nd 개 프로젝트(속성·재료를 섞어 단다). 속성 없는 요소도 남긴다."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for i in range(nw):
        ok(s.run("wall.create", {"id": wid(i), "level": LV, "axis": [0, i * 3000, 6000, i * 3000], "thickness": 200, "height": 3000}))
    for i in range(nd):
        ok(s.run("door.place", {"id": did(i), "host": wid(i % nw), "offset": 1500, "width": 900, "height": 2100}))
    if phases:
        ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(s.run("phase.add", {"name": "신설"}))
        ok(s.run("phase.set", {"ids": [wid(0), did(0)], "created": "신설"}))
    if psets:
        ok(s.run("pset.set", {"id": did(0), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI30"}))
        ok(s.run("pset.set", {"id": did(0), "pset": "Pset_DoorCommon", "prop": "IsExternal", "value": True}))
        ok(s.run("pset.set", {"id": did(1), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI60"}))
        ok(s.run("pset.set", {"id": did(1), "pset": "Pset_Custom", "prop": "Weight", "value": 12.5}))   # 속성셋 둘: 일괄 읽기가 맡지 않고 get_psets 로 읽는다
        ok(s.run("pset.set", {"id": wid(0), "pset": "Pset_WallCommon", "prop": "FireRating", "value": "REI90"}))
        ok(s.run("pset.set", {"id": wid(1), "pset": "Pset_WallCommon", "prop": "IsExternal", "value": False}))
        ok(s.run("pset.set", {"id": wid(2), "pset": "Pset_Mix", "prop": "P", "value": 5}))
        ok(s.run("material.set", {"id": wid(0), "name": "Concrete"}))
        ok(s.run("material.set", {"id": wid(3), "name": "Gypsum"}))
    s.eng.sync()
    return s


def reopen(s, path):
    s.close()
    return kit.Session(path, create=False)


@pytest.fixture
def warm_all(monkeypatch):
    """작은 시험 프로젝트에서도 일괄 읽기가 돌게 최소 요소 수를 1 로 낮춘다(main 에는 없는 속성이라 raising=False)."""
    monkeypatch.setattr(_Inputs, "ROW_WARM_MIN", 1, raising=False)


def count_calls(eng, names=("get_psets", "get_material")):
    calls = {n: 0 for n in names}
    for n in names:
        fn = getattr(eng.ifc, n)

        def w(*a, _fn=fn, _n=n, **k):
            calls[_n] += 1
            return _fn(*a, **k)
        setattr(eng.ifc, n, w)
    return calls


def rows_of(s, kind):
    return ok(s.run("schedule.rows", {"kind": kind, "limit": 1000}))


# ---------------------------------------------------------------- 1. 재현: 호출 횟수
def test_1_재현_첫_일람표_읽기가_요소마다_속성셋을_읽지_않는다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    build(p, psets=False).close()
    s = kit.Session(p, create=False)   # 그래프가 차가운 새 엔진
    calls = count_calls(s.eng)
    n = len(s.eng.st.by_kind["wall"]) + len(s.eng.st.by_kind["door"])
    assert n == 12
    ok(s.run("schedule.summary", {"kind": "wall"}))
    ok(s.run("schedule.summary", {"kind": "door"}))
    assert calls["get_psets"] == 0, calls   # main 은 요소 수(12)만큼 부른다
    assert calls["get_material"] == 0, calls


def test_1_속성이_있는_요소만_get_psets_로_읽고_흔한_모양은_부르지_않는다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    build(p).close()
    s = kit.Session(p, create=False)
    calls = count_calls(s.eng)
    ok(s.run("schedule.summary", {"kind": "wall"}))
    ok(s.run("schedule.summary", {"kind": "door"}))
    # 속성셋이 둘인 문(did(1))도 일괄 읽기가 맡는다(W2 일흔여덟 번째 PR, baseline.md 137절: 이전에는 이 문 하나만 get_psets 로 읽었다)
    assert calls["get_psets"] == 0, calls
    assert calls["get_material"] == 2, calls   # 재료가 걸린 벽 둘만


def test_1_기본_최소_요소_수_아래의_작은_프로젝트는_요소마다_읽는다(tmp_path):
    p = tmp_path / "a.dobim"
    build(p, psets=False).close()
    s = kit.Session(p, create=False)
    assert _Inputs.ROW_WARM_MIN >= 2
    calls = count_calls(s.eng)
    ok(s.run("schedule.summary", {"kind": "wall"}))
    assert calls["get_psets"] == 6   # 벽 6개: 최소 요소 수 미만이라 이전 경로 그대로


def test_1_기본_최소_요소_수_이상이면_일괄로_읽는다(tmp_path):
    p = tmp_path / "a.dobim"
    s = kit.Session(p)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    n = _Inputs.ROW_WARM_MIN + 6
    cmds = [{"command": "wall.create", "args": {"id": wid(i), "level": LV, "axis": [0, i * 1000, 6000, i * 1000], "thickness": 200, "height": 3000}} for i in range(n)]
    assert s.batch(cmds)["ok"]
    s.close()
    s = kit.Session(p, create=False)
    calls = count_calls(s.eng)
    ok(s.run("schedule.summary", {"kind": "wall"}))
    assert calls["get_psets"] == 0 and calls["get_material"] == 0, calls


# ---------------------------------------------------------------- 2. 같은 값
def _mixed_ifc(s):
    """엔진의 IFC 에 모양이 섞인 속성을 직접 단다(수량 집합·열거·목록·값 없음·단위·이름 겹침·속성셋 중복·공유 속성셋)."""
    f = s.eng.ifc.f
    ents = s.eng.ifc.ents
    api = ifcopenshell.api
    w = [ents[wid(i)] for i in range(6)]
    # 0: 단일 값 속성셋 하나(흔한 모양, 값 종류 여럿)
    ps = api.run("pset.add_pset", f, product=w[0], name="Pset_Simple")
    api.run("pset.edit_pset", f, pset=ps, properties={"s": "글", "i": 3, "r": 2.5, "b": True})
    # 1: 수량 집합만(속성셋이 아니다)
    q = api.run("pset.add_qto", f, product=w[1], name="Qto_X")
    api.run("pset.edit_qto", f, qto=q, properties={"Length": 1.5})
    # 2: 열거·목록 속성이 든 속성셋(일괄 읽기가 맡지 않는다)
    en = f.create_entity("IfcPropertyEnumeratedValue", Name="E", EnumerationValues=(f.createIfcLabel("A"), f.createIfcLabel("B")))
    ls = f.create_entity("IfcPropertyListValue", Name="L", ListValues=(f.createIfcLabel("x"), f.createIfcLabel("y")))
    pset = f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_Complex", HasProperties=(en, ls))
    f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=(w[2],), RelatingPropertyDefinition=pset)
    # 3: 값 없는 단일 값·단위 있는 단일 값
    nov = f.create_entity("IfcPropertySingleValue", Name="N")
    pset2 = f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_NoValue", HasProperties=(nov,))
    f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=(w[3],), RelatingPropertyDefinition=pset2)
    # 4: 속성셋 둘(이름 다름) + 같은 이름의 속성셋 둘
    for nm in ("Pset_A", "Pset_B", "Pset_A"):
        pa = api.run("pset.add_pset", f, product=w[4], name=nm)
        api.run("pset.edit_pset", f, pset=pa, properties={"k": nm})
    # 5: 여러 요소가 공유하는 속성셋 하나
    shared = f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_Shared",
                             HasProperties=(f.create_entity("IfcPropertySingleValue", Name="Z", NominalValue=f.createIfcLabel("공유")),))
    f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=(w[5], ents[did(5)], ents[did(4)]), RelatingPropertyDefinition=shared)
    # 문: 이름이 'id' 인 속성·예약 속성셋 이름
    d = ents[did(3)]
    pi = f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name="Pset_IdName",
                         HasProperties=(f.create_entity("IfcPropertySingleValue", Name="id", NominalValue=f.createIfcLabel("v")),))
    f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=(d,), RelatingPropertyDefinition=pi)
    # 재료: 재료 이름 하나·층 집합(구성)
    m = api.run("material.add_material", f, name="Wood")
    api.run("material.assign_material", f, products=[w[4]], material=m)


def test_2_일괄로_읽은_속성셋은_요소마다_읽은_값과_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    _mixed_ifc(s)
    ifc = s.eng.ifc
    eids = sorted(ifc.ents) + ["없는요소"]
    bulk = ifc.psets_bulk(eids)
    for e in eids:
        want = ifc.get_psets(e) if e in ifc.ents else {}
        assert bulk[e] == want, (e, bulk[e], want)
        assert json.dumps(bulk[e], ensure_ascii=False) == json.dumps(want, ensure_ascii=False), e   # 키 순서까지
    # 섞은 모양이 실제로 일괄 읽기와 get_psets 두 경로를 다 탔는지(시험이 헛돌지 않게)
    assert any(bulk[e] for e in eids) and any(not bulk[e] for e in eids)
    assert ifc.psets_bulk([]) == {}


def test_2_일괄로_읽은_재료는_요소마다_읽은_값과_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    _mixed_ifc(s)
    ifc = s.eng.ifc
    eids = sorted(ifc.ents) + ["없는요소"]
    bulk = ifc.materials_bulk(eids)
    for e in eids:
        assert bulk[e] == (ifc.get_material(e) if e in ifc.ents else None), e
    assert {bulk[wid(0)], bulk[wid(3)], bulk[wid(4)]} == {"Concrete", "Gypsum", "Wood"}
    assert ifc.materials_bulk([]) == {}


def test_2_심은_노드_값은_로더가_준_값과_같고_의존이_이어진다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    build(p).close()
    s = kit.Session(p, create=False)
    ok(s.run("schedule.summary", {"kind": "wall"}))
    ok(s.run("schedule.summary", {"kind": "door"}))
    g, ifc = s.eng.g, s.eng.ifc
    for e in list(s.eng.st.by_kind["wall"]) + list(s.eng.st.by_kind["door"]):
        assert g.nodes[("pset", e)].value == ifc.get_psets(e)
        assert g.nodes[("mat", e)].value == ifc.get_material(e)
        assert g.nodes[("pset", e)].state == 0   # CLEAN
    # 행 노드가 심은 입력 노드에 의존한다(속성이 바뀌면 그 행이 다시 계산된다)
    row = g.nodes[(Q.door_row, did(0))]
    assert g.nodes[("pset", did(0))] in row.deps


def test_2_graph_seed_는_없는_노드만_만든다():
    class In:
        def load(self, key):
            return key[1] * 2
    g = Graph(In())
    assert g.seed(("k", 1), 100) is True
    assert g.input(("k", 1)) == 100   # 심은 값
    assert g.seed(("k", 1), 7) is False
    assert g.input(("k", 1)) == 100   # 있는 노드는 건드리지 않는다
    assert g.input(("k", 2)) == 4
    n = g.nodes[("k", 1)]
    assert n.state == 0 and n.changed == n.verified


# ---------------------------------------------------------------- 3. 같은 출력
def _outputs(s):
    r = {}
    for k in ("door", "wall"):
        r[k + "_rows"] = rows_of(s, k)
        r[k + "_sum"] = ok(s.run("schedule.summary", {"kind": k}))
    r["stats"] = ok(s.run("model.stats", {}))
    r["hash"] = (s.eng.state_hash(), s.eng.derived_hash(), s.eng.ifc_hash())
    return json.dumps(r, ensure_ascii=False, sort_keys=False)


@pytest.mark.parametrize("phases", [False, True])
def test_3_일람표_응답과_해시는_일괄_읽기를_끈_경로와_바이트까지_같다(tmp_path, monkeypatch, phases):
    p = tmp_path / "a.dobim"
    build(p, phases=phases).close()
    monkeypatch.setattr(_Inputs, "ROW_WARM_MIN", 10 ** 9, raising=False)   # 일괄 읽기 끔(이전 경로)
    s = kit.Session(p, create=False)
    off = _outputs(s)
    s.close()
    monkeypatch.setattr(_Inputs, "ROW_WARM_MIN", 1, raising=False)   # 일괄 읽기 켬
    s = kit.Session(p, create=False)
    on = _outputs(s)
    assert on == off
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    # 시험이 헛돌지 않게: 속성 값이 응답에 실제로 들어 있다
    assert "EI30" in on and "REI90" in on and "Concrete" in on


def test_3_첫_변경_명령_뒤의_일람표도_같다(tmp_path, monkeypatch):
    """T0 가 처음 계산되는 변경 명령 경로(Engine._t0)에서도 응답·해시가 같다."""
    p = tmp_path / "a.dobim"
    build(p).close()
    outs = []
    for mn in (10 ** 9, 1):
        monkeypatch.setattr(_Inputs, "ROW_WARM_MIN", mn, raising=False)
        s = kit.Session(p, create=False)
        ok(s.run("level.set", {"id": LV, "name": "1F-x"}))
        outs.append(_outputs(s))
        ok(s.run("level.set", {"id": LV, "name": "1F"}))
        s.close()
    assert outs[0] == outs[1]


# ---------------------------------------------------------------- 4. 무효화
def test_4_속성_변경_삭제_실행취소_뒤에도_증분은_기준과_같다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    build(p).close()
    s = kit.Session(p, create=False)
    ok(s.run("schedule.summary", {"kind": "door"}))   # 일괄 읽기(심기)가 일어난다

    def fire(i):
        return {r[0]: r[12] for r in rows_of(s, "door")["items"]}[did(i)]

    def same():
        assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    assert fire(0) == "EI30"
    ok(s.run("pset.set", {"id": did(0), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI90"}))
    assert fire(0) == "EI90"; same()
    ok(s.run("pset.delete", {"id": did(0), "pset": "Pset_DoorCommon", "prop": "FireRating"}))
    assert fire(0) is None; same()
    ok(s.run("history.undo", {}))
    assert fire(0) == "EI90"; same()
    ok(s.run("history.undo", {}))
    assert fire(0) == "EI30"; same()
    ok(s.run("pset.set", {"id": did(2), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI120"}))   # 속성이 없던 요소에 새로 단다
    assert fire(2) == "EI120"; same()
    ok(s.run("material.set", {"id": did(2), "name": "Steel"}))
    assert {r[0]: r[14] for r in rows_of(s, "door")["items"]}[did(2)] == "Steel"; same()
    ok(s.run("history.undo", {}))
    ok(s.run("history.undo", {}))
    assert fire(2) is None; same()


def test_4_심은_뒤_새로_만든_요소와_지운_요소도_기준과_같다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    build(p).close()
    s = kit.Session(p, create=False)
    ok(s.run("schedule.summary", {"kind": "door"}))
    ok(s.run("door.place", {"id": did(9), "host": wid(0), "offset": 4000, "width": 900, "height": 2100}))
    ok(s.run("pset.set", {"id": did(9), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI45"}))
    assert {r[0]: r[12] for r in rows_of(s, "door")["items"]}[did(9)] == "EI45"
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    ok(s.run("element.delete", {"id": did(0)}))
    assert did(0) not in {r[0] for r in rows_of(s, "door")["items"]}
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    ok(s.run("history.undo", {}))
    assert {r[0]: r[12] for r in rows_of(s, "door")["items"]}[did(0)] == "EI30"
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)


def test_4_다시_열면_같은_값이고_캐시가_남지_않는다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    s = build(p)
    ok(s.run("schedule.summary", {"kind": "door"}))
    before = _outputs(s)
    s = reopen(s, p)
    assert _outputs(s) == before
    # 일괄 읽기가 남기는 것은 그래프 노드뿐이다: 엔진을 다시 만들면 노드가 처음부터다
    s2 = kit.Session(p, create=False)
    assert ("pset", did(0)) not in s2.eng.g.nodes


def test_4_기준_그래프는_일괄_읽기를_타지_않는다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    build(p).close()
    s = kit.Session(p, create=False)
    calls = count_calls(s.eng)
    ref = s.eng.derived_hash(reference=True)   # 캐시 없는 기준 그래프: 요소마다 읽는다
    assert calls["get_psets"] >= 12
    assert ref == s.eng.derived_hash()


def test_4_드라이런_뒤에도_같다(tmp_path, warm_all):
    p = tmp_path / "a.dobim"
    build(p).close()
    s = kit.Session(p, create=False)
    before = _outputs(s)
    r = s.run("pset.set", {"id": did(2), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI99"}, dry_run=True)
    assert r["ok"], r
    assert _outputs(s) == before
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)


# ---------------------------------------------------------------- 5. gc 상태
def test_5_변경_명령_뒤_gc_는_원래_상태로_돌아온다(tmp_path):
    s = build(tmp_path / "a.dobim", psets=False)
    was = gc.isenabled()
    try:
        gc.enable()
        ok(s.run("level.set", {"id": LV, "name": "x"}))
        assert gc.isenabled()
        gc.disable()
        ok(s.run("level.set", {"id": LV, "name": "y"}))
        assert not gc.isenabled()   # 원래 꺼져 있었으면 켜지 않는다
    finally:
        gc.enable() if was else gc.disable()


def test_5_재현_T0_계산_동안에는_gc_가_멈춰_있다(tmp_path, monkeypatch):
    s = build(tmp_path / "a.dobim", psets=False)
    seen = []
    orig = Q.t0_state

    def spy(g):
        seen.append(gc.isenabled())
        return orig(g)
    monkeypatch.setattr(Q, "t0_state", spy)
    was = gc.isenabled()
    try:
        gc.enable()
        ok(s.run("level.set", {"id": LV, "name": "z"}))
        assert seen == [False]   # main 은 켜져 있다
        assert gc.isenabled()
    finally:
        gc.enable() if was else gc.disable()


def test_5_T0_계산_도중_예외가_나도_gc_가_돌아온다(tmp_path, monkeypatch):
    s = build(tmp_path / "a.dobim", psets=False)
    gc.enable()

    def boom(g, *a):
        raise RuntimeError("t0 실패")
    monkeypatch.setattr(Q, "t0_state", boom)
    with pytest.raises(Exception):
        s.eng._t0()
    assert gc.isenabled()
