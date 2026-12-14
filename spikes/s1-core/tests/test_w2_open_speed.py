# SPDX-License-Identifier: MPL-2.0
"""W2 일흔아홉 번째 PR 기능 1·2(프로젝트 열기 시간 줄이기, baseline.md 138절).

5만 요소 합성 모델을 여는 시간(약 8.7s)의 대부분(약 90%)은 요소마다 IFC 신원을 `ifcopenshell.api.root.create_entity` 로 만드는 비용(호출당 약 170µs:
API 래퍼·소유자 기록 조회·기본값 판정)이었다. 이번에 ① 신원을 일괄로 만들어(IfcModel.create_identities: `f.create` + GlobalId 만 채우기, 같은 엔티티),
② 열기 동안 순환 쓰레기 수집을 멈추고, ③ 속성셋·재료 효과가 없는 로그 항목은 JSON 으로 풀지 않으며, ④ 커맨드 입력 모델의 스키마 만들기를 처음 쓸 때까지
미룬다(pydantic defer_build).
결과·해시·응답 바이트는 그대로여야 한다: 이 시험이 고정하는 것
1. 재현: 열기가 `api_root.create_entity` 를 요소 수만큼 부르던 것이 클래스마다 한 번(첫 요소)만 부르고, 로그 항목을 전부 풀던 것이 속성셋·재료가 든 항목만 푼다
2. 같은 값: 일괄 신원 == 요소마다 만든 신원(STEP 텍스트·엔티티 번호·순서·종류 표), 기본값을 더 채우는 클래스·소유자 기록이 만들어지는 파일·외래 기반은 예전 경로
3. 같은 출력: 열고 난 뒤의 해시 셋(state·derived·ifc)과 일람표 응답이 요소마다 만든 경로와 같다
4. gc: 열기 동안 멈추고 끝나면(예외로 끝나도) 원래 상태로 되돌린다
5. 미룬 스키마: 모든 커맨드의 입력 스키마·예시 검증이 그대로(미룬 모델도 처음 쓸 때 같은 값을 낸다)
합성 데이터만 쓴다."""
import gc
import json
import re

import ifcopenshell
import kit
import pytest

from dobim_core import engine as E
from dobim_core import fixture as F
from dobim_core import ifc_model as IM
from dobim_core import kinds as K
from dobim_core import registry

LV = F.LV1


def ok(r):
    assert r["ok"], r
    return r["result"]


def wid(n):
    return kit.mkid("1", 100 + n)


def did(n):
    return kit.mkid("2", 100 + n)


def build(path, nw=40, nd=40):
    """벽 nw 개·문 nd 개·속성·재료가 든 프로젝트."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    cmds = [{"command": "wall.create", "args": {"id": wid(i), "level": LV, "axis": [0, i * 3000, 6000, i * 3000], "thickness": 200, "height": 3000}}
            for i in range(nw)]
    assert s.batch(cmds)["ok"]
    cmds = [{"command": "door.place", "args": {"id": did(i), "host": wid(i % nw), "offset": 1500, "width": 900, "height": 2100}} for i in range(nd)]
    assert s.batch(cmds)["ok"]
    ok(s.run("pset.set", {"id": did(0), "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI30"}))
    ok(s.run("pset.set", {"id": wid(0), "pset": "Pset_WallCommon", "prop": "FireRating", "value": "REI90"}))
    ok(s.run("material.set", {"id": wid(0), "name": "Concrete"}))
    s.eng.sync()
    s.close()


def data_text(f) -> str:
    """STEP 의 DATA 구역. 열 때는 난수 GlobalId 인 관계·속성셋(내보낼 때 결정값으로 바뀐다)은 가린다."""
    t = f.to_string()
    t = t[t.index("DATA;"):]
    t = re.sub(r"(IFC(?:REL\w+|PROPERTYSET))\('[^']*'", r"\1('X'", t)
    # 엔티티 참조 목록의 순서(단위 지정·관계의 대상 목록)는 ifcopenshell 이 집합으로 모아 프로세스마다 달라서(신원 생성 방식과 무관) 정렬해 견준다
    return re.sub(r"\((#\d+(?:,#\d+)+)\)", lambda m: "(" + ",".join(sorted(m.group(1).split(","), key=lambda x: int(x[1:]))) + ")", t)


def old_create_identities(self, items):
    """main 의 방식: 요소마다 create_identity."""
    for eid, kind, ifc_class in items:
        self.create_identity(eid, kind, ifc_class)


def all_rows(n=3):
    """모든 IFC 종류(고정 클래스)·기본값을 더 채우는 타입 클래스·패밀리 클래스를 섞은 (요소 id, 종류, IFC 클래스) 목록."""
    rows, k = [], 0
    for kind in K.FIXED_IFC_CLASS:
        for _ in range(n):
            k += 1
            rows.append((kit.mkid("3", k), kind, None))
    for cls in ("IfcDoorType", "IfcWindowType", "IfcWallType", "IfcFurnitureType"):
        for _ in range(2):
            k += 1
            rows.append((kit.mkid("4", k), "ftype", cls))
    for cls in ("IfcFurniture", "IfcDoor", "IfcFurniture"):
        k += 1
        rows.append((kit.mkid("5", k), "finst", cls))
    return rows


# ---------------------------------------------------------------- 1. 재현: 호출 횟수
def test_1_재현_열기가_요소마다_api_create_entity_를_부르지_않는다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    calls = []
    real = IM.api_root.create_entity

    def spy(f, *a, **k):
        calls.append(k.get("ifc_class") or (a[0] if a else None))
        return real(f, *a, **k)
    monkeypatch.setattr(IM.api_root, "create_entity", spy)
    s = kit.Session(p, create=False)
    # main 은 요소 수(81)만큼 더 부른다. 일괄 경로는 뼈대(프로젝트·대지·건물) 셋과 클래스마다 첫 요소(벽·문), 층(항상 예전 경로)만 부른다
    assert len(s.eng.ifc.ents) == 81
    assert calls == ["IfcProject", "IfcSite", "IfcBuilding", "IfcWall", "IfcDoor", "IfcBuildingStorey"] or sorted(calls[3:]) == ["IfcBuildingStorey", "IfcDoor", "IfcWall"], calls
    assert len(calls) == 6, calls
    s.close()


def test_1_재현_열기가_속성셋_재료_효과가_없는_로그_항목은_풀지_않는다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)   # 로그 항목 85개 중 속성셋·재료가 든 것은 셋(속성 둘·재료 하나)
    n = {"n": 0}
    real = E.invert

    def spy(eff):
        n["n"] += 1
        return real(eff)
    monkeypatch.setattr(E, "invert", spy)
    s = kit.Session(p, create=False)
    assert n["n"] <= 4, n   # main 은 로그 항목마다(85번) 푼다
    # 풀지 않은 항목이 있어도 속성·재료는 그대로 복원된다
    assert s.eng.ifc.get_psets(did(0)) == {"Pset_DoorCommon": {"FireRating": "EI30"}}
    assert s.eng.ifc.get_psets(wid(0)) == {"Pset_WallCommon": {"FireRating": "REI90"}}
    assert s.eng.ifc.get_material(wid(0)) == "Concrete"
    s.close()


def test_1_클래스가_다르면_클래스마다_한_번씩만_예전_경로로_간다():
    m = IM.IfcModel(F.GUID)
    n = {"n": 0}
    real = IM.api_root.create_entity

    def spy(f, *a, **k):
        n["n"] += 1
        return real(f, *a, **k)
    IM.api_root.create_entity = spy
    try:
        rows = [(kit.mkid("3", i), "wall", None) for i in range(1, 30)] + [(kit.mkid("3", 100 + i), "door", None) for i in range(1, 30)]
        m.create_identities(rows)
    finally:
        IM.api_root.create_entity = real
    assert n["n"] == 2
    assert len(m.ents) == 58 and all(m.kinds[e] == k for e, k, _ in rows)


# ---------------------------------------------------------------- 2. 같은 값
def test_2_일괄_신원은_요소마다_만든_신원과_STEP_텍스트까지_같다():
    rows = all_rows()
    a, b = IM.IfcModel(F.GUID), IM.IfcModel(F.GUID)
    old_create_identities(a, rows)
    b.create_identities(rows)
    assert data_text(a.f) == data_text(b.f)
    assert list(a.ents) == list(b.ents)   # 사전 순서(= 열고 난 뒤 flush 의 순회 순서)
    assert a.kinds == b.kinds and a.container_of == b.container_of
    assert {e: x.id() for e, x in a.ents.items()} == {e: x.id() for e, x in b.ents.items()}   # STEP 번호
    assert {e: x.GlobalId for e, x in b.ents.items()} == {e: e for e in b.ents}


def test_2_기본값을_더_채우는_클래스는_예전_경로라_PredefinedType_이_같다():
    rows = [(kit.mkid("4", i), "ftype", c) for i, c in enumerate(["IfcDoorType"] * 3 + ["IfcWindowType"] * 3 + ["IfcFurnitureType"] * 2 + ["IfcWallType"] * 3)]
    m = IM.IfcModel(F.GUID)
    m.create_identities(rows)
    for eid, _, cls in rows:
        e = m.ents[eid]
        assert e.PredefinedType == "NOTDEFINED"   # api create_entity 의 기본값
        if cls == "IfcDoorType":
            assert e.OperationType == "NOTDEFINED"
        if cls == "IfcWindowType":
            assert e.PartitioningType == "NOTDEFINED"
        if cls == "IfcFurnitureType":
            assert e.AssemblyPlace == "NOTDEFINED"


def test_2_소유자_기록이_만들어지는_파일은_예전_경로라_소유자_기록도_같다():
    def mk():
        m = IM.IfcModel(F.GUID)
        m.f.create_entity("IfcPersonAndOrganization")
        m.f.create_entity("IfcApplication")
        return m
    rows = [(kit.mkid("3", i), "wall", None) for i in range(1, 8)]
    a, b = mk(), mk()
    assert not b._identity_bulk_ok()
    old_create_identities(a, rows)
    b.create_identities(rows)
    assert len(a.f.by_type("IfcOwnerHistory")) == len(b.f.by_type("IfcOwnerHistory")) == 7
    strip = lambda t: re.sub(r"IFCOWNERHISTORY\([^\n]*", "IFCOWNERHISTORY", t)   # 시각이 든 줄은 가린다
    assert strip(data_text(a.f)) == strip(data_text(b.f))
    assert all(b.ents[e].OwnerHistory is not None for e, _, _ in rows)


def test_2_외래_기반은_예전_경로로_이어받는다():
    src = IM.IfcModel(F.GUID)
    rows = [(kit.mkid("1", 1), "level", None)] + [(kit.mkid("3", i), "wall", None) for i in range(2, 9)]
    src.create_identities(rows)
    data = src.f.to_string().encode("utf-8")
    a, b = IM.IfcModel(F.GUID, data), IM.IfcModel(F.GUID, data)
    assert not b._identity_bulk_ok()
    old_create_identities(a, rows)
    b.create_identities(rows)
    assert {e: x.id() for e, x in a.ents.items()} == {e: x.id() for e, x in b.ents.items()}
    assert a.kinds == b.kinds and a.base_ents == b.base_ents and a.container_of == b.container_of
    assert data_text(a.f) == data_text(b.f)


def test_2_층은_일괄_경로가_아니라_예전_경로로_배치와_집합을_만든다():
    rows = [(kit.mkid("1", i), "level", None) for i in range(1, 5)] + [(kit.mkid("3", i), "wall", None) for i in range(5, 12)]
    a, b = IM.IfcModel(F.GUID), IM.IfcModel(F.GUID)
    old_create_identities(a, rows)
    b.create_identities(rows)
    for eid in (kit.mkid("1", i) for i in range(1, 5)):
        assert b.ents[eid].ObjectPlacement is not None and b.ents[eid].Decomposes
    assert data_text(a.f) == data_text(b.f)


def test_2_잘못된_클래스는_예전과_같은_오류로_실패한다():
    rows = [(kit.mkid("3", 1), "ftype", "IfcNoSuchThing")]
    errs = []
    for fn in (old_create_identities, IM.IfcModel.create_identities):
        m = IM.IfcModel(F.GUID)
        with pytest.raises(Exception) as e:
            fn(m, rows)
        errs.append(type(e.value))
        assert not m.ents   # 실패한 요소는 목록에 남지 않는다
    assert errs[0] is errs[1]


# ---------------------------------------------------------------- 3. 같은 출력
def open_with(path, monkeypatch, old: bool):
    if old:
        monkeypatch.setattr(IM.IfcModel, "create_identities", old_create_identities)
    s = kit.Session(path, create=False)
    out = {"hashes": s.eng.hashes(), "ents": list(s.eng.ifc.ents), "kinds": dict(s.eng.ifc.kinds),
           "wall": ok(s.run("schedule.rows", {"kind": "wall", "limit": 1000})), "door": ok(s.run("schedule.rows", {"kind": "door", "limit": 1000})),
           "sumw": ok(s.run("schedule.summary", {"kind": "wall"})), "sumd": ok(s.run("schedule.summary", {"kind": "door"})),
           "step": data_text(s.eng.ifc.f)}
    s.close()
    return out


def test_3_열고_난_뒤의_해시_일람표_STEP이_요소마다_만든_경로와_같다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    new = open_with(p, monkeypatch, old=False)
    with monkeypatch.context() as m:
        old = open_with(p, m, old=True)
    assert new["hashes"] == old["hashes"]
    assert new["step"] == old["step"]
    assert new["ents"] == old["ents"] and new["kinds"] == old["kinds"]
    assert json.dumps(new["wall"], sort_keys=True) == json.dumps(old["wall"], sort_keys=True)
    assert json.dumps([new["door"], new["sumw"], new["sumd"]], sort_keys=True) == json.dumps([old["door"], old["sumw"], old["sumd"]], sort_keys=True)
    assert new["hashes"]["state"] and new["step"].count("IFCWALL(") >= 40


def test_3_열고_첫_변경_명령_뒤에도_같다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    q = tmp_path / "b.dobim"
    q.write_bytes(p.read_bytes())

    def run(path, old):
        with monkeypatch.context() as m:
            if old:
                m.setattr(IM.IfcModel, "create_identities", old_create_identities)
            s = kit.Session(path, create=False)
            ok(s.run("level.set", {"id": LV, "name": "1F-x"}))
            ok(s.run("wall.move", {"id": wid(3), "dx": 100, "dy": 0}))
            out = (s.eng.hashes(), data_text(s.eng.ifc.f))
            s.close()
            return out
    assert run(p, old=False) == run(q, old=True)


# ---------------------------------------------------------------- 4. gc
def test_4_열기_동안_gc_가_멈추고_끝나면_되돌린다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p, 6, 6)
    seen = []
    real = IM.IfcModel.create_identities

    def spy(self, items):
        seen.append(gc.isenabled())
        return real(self, items)
    monkeypatch.setattr(IM.IfcModel, "create_identities", spy)
    assert gc.isenabled()
    s = kit.Session(p, create=False)
    assert seen == [False] and gc.isenabled()
    s.close()


def test_4_gc_를_꺼_둔_호출자의_상태를_그대로_둔다(tmp_path):
    p = tmp_path / "a.dobim"
    build(p, 6, 6)
    gc.disable()
    try:
        s = kit.Session(p, create=False)
        assert not gc.isenabled()
        s.close()
    finally:
        gc.enable()


def test_4_열기가_예외로_끝나도_gc_를_되돌린다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p, 6, 6)

    def boom(self):
        assert not gc.isenabled()
        raise RuntimeError("열기 실패")
    monkeypatch.setattr(E.Engine, "_load_state", boom)
    with pytest.raises(RuntimeError):
        kit.Session(p, create=False)
    assert gc.isenabled()


# ---------------------------------------------------------------- 5. 미룬 스키마
def test_5_커맨드_입력_모델은_스키마를_처음_쓸_때_만든다():
    from dobim_core import commands as C
    assert C.A.model_config.get("defer_build") is True and C.A.model_config.get("extra") == "forbid"
    assert len(registry.load()) == 448   # 명령 2개(spacesep.create·spacesep.set)를 더한 W2 여든한 번째 PR 이 446 -> 448 로 고쳤다


def test_5_모든_커맨드의_예시가_미룬_스키마로도_같이_검증되고_스키마를_낸다():
    from dobim_core import dispatch
    reg = registry.load()
    for name, cmd in sorted(reg.items()):
        for ex in cmd.examples:
            dispatch.parse_args(cmd, ex)   # 처음 쓰는 순간 스키마를 만들고 검증한다(예전에는 불러올 때 만들었다)
        sch = cmd.args_model.model_json_schema()
        assert isinstance(sch, dict) and sch.get("type") == "object", name
    # 닫힌 입력(extra=forbid)이 그대로다
    cmd = reg["level.set"]
    with pytest.raises(Exception):
        dispatch.parse_args(cmd, {"id": LV, "no_such_field": 1})
