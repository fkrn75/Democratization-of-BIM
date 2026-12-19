# SPDX-License-Identifier: MPL-2.0
"""W2 아흔여섯 번째 PR(family.set_type 뒤 라이브 엔진과 새로 연 엔진의 IFC 불일치 수정, baseline.md 154.8 ③ -> 155절).

같은 프로젝트를 라이브 엔진(편집을 이어 받은 것)과 파일을 새로 연 엔진이 투영하면 IFC 의미 해시가 같아야 한다(저장 후 다시 열면 모델이 바뀌면 안 된다).
이전에는 인스턴스를 한 번 투영한 뒤 타입을 바꾸면(family.set_type) 라이브 IFC 에 IfcRelDefinesByType 가 하나 더 남았다(옛 타입의 관계에 인스턴스가
그대로 있고 새 타입의 관계에도 들어가 제품의 타입이 둘 = IFC4 `IsTypedBy [0:1]` 위반). 타입 이름만 바꾸면(family.type.rename) 타입의 표현 지도를 다시 만들고
인스턴스는 명세가 그대로라 다시 투영하지 않아 인스턴스의 매핑 항목이 지워진 지도를 가리켰다.
1. 최소 재현: 인스턴스 하나를 투영하고 타입을 바꾼 뒤 라이브 = 새로 열기(+ IFC4 express 위반 없음, 인스턴스의 타입 관계는 하나)
2. 같은 부류 명령 훑기: 타입 값·이름·복제·삭제(바꿔 끼우기)·인스턴스 타입 교체·실행 취소/다시 하기 시나리오마다 라이브 = 새로 열기
3. 무작위 편집 열(#170 의 열에 family.set_type 을 다시 넣고 family.type.* 도 섞는다): 증분 flush = 전체 순회 쌍둥이 = 새로 연 엔진
합성 데이터만 쓴다."""
import random

import ifcopenshell.validate as IV
import pytest

import kit
import test_w2_flush_spec_incremental as T
from test_w2_flush_spec_incremental import projlog  # noqa: F401  (픽스처 재사용: IfcModel.project 호출 기록)
from dobim_core import fixture as F
from dobim_core.engine import Engine

WIN, COL, WIN2, DOOR, DOOR2 = (kit.mkid("9", n) for n in (90, 91, 92, 93, 94))


def ok(r):
    assert r["ok"], r
    return r["result"]


def express_errors(eng) -> list:
    """IFC4 express 규칙 위반(제품의 타입은 하나 = IsTypedBy [0:1] 등). GlobalId 형식·표면 스타일 항목은 기존 시험과 같은 이유로 뺀다."""
    lg = IV.json_logger()
    IV.validate(eng.ifc.f, lg, express_rules=True)
    return [x["message"][:200] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]


def fresh_hash(s) -> str:
    ref = Engine(s.path, "ref")
    try:
        ref.flush_ifc()
        return ref.ifc_hash()
    finally:
        ref.close()


def check(s, label):
    """flush 한 뒤 라이브 IFC 의미 해시가 파일을 새로 연 엔진과 같고 IFC4 express 위반이 없다."""
    s.eng.flush_ifc()
    assert s.eng.ifc_hash() == fresh_hash(s), f"{label}: 라이브 IFC 가 새로 연 엔진과 다르다"
    assert express_errors(s.eng) == [], f"{label}: IFC4 express 위반"


def tid(s, inst) -> str:
    return s.eng.st.el[inst]["params"]["type"]


def type_named(s, name) -> str:
    return next(t for t in sorted(s.eng.st.by_kind["ftype"]) if s.eng.st.el[t]["params"]["name"] == name)


def light_session(tmp_path, name="a.dobim"):
    """기준 프로젝트에 패밀리 인스턴스 다섯 개(창 둘은 같은 타입, 기둥, 문 둘은 같은 타입)를 놓고 투영해 둔 세션."""
    s = T.new_sess(tmp_path, name)
    ok(s.run("family.place", {"id": WIN, "family": "window.fixed", "host": F.W3, "offset": 1500}))
    ok(s.run("family.place", {"id": WIN2, "family": "window.fixed", "host": F.W3, "offset": 2500}))
    ok(s.run("family.place", {"id": COL, "family": "column.section", "type_values": {"section": "round", "width": 500, "depth": 500},
                              "level": F.LV1, "position": [3000, 2000]}))
    ok(s.run("family.place", {"id": DOOR, "family": "door.single", "host": F.W2, "offset": 1200}))
    ok(s.run("family.place", {"id": DOOR2, "family": "door.single", "host": F.W2, "offset": 2600}))
    s.eng.flush_ifc()
    return s


def type_relations(eng, inst) -> list:
    """인스턴스가 들어 있는 IfcRelDefinesByType 들의 (관계 GlobalId, 타입 GlobalId)."""
    e = eng.ifc.ents[inst]
    return [(r.GlobalId, r.RelatingType.GlobalId) for r in (e.IsTypedBy or ())]


# ---------------------------------------------------------------- 1. 최소 재현
@pytest.mark.parametrize("inst,vals", [(WIN, {"width": 1000}), (COL, {"width": 600}), (DOOR, {"width": 1000})])
def test_1_재현_투영한_인스턴스의_타입을_바꾸면_라이브_IFC_가_새로_연_엔진과_같다(tmp_path, inst, vals):
    """main 에서는 라이브에 IfcRelDefinesByType 가 하나 더 있어(옛 타입 관계에 인스턴스가 남음) 해시가 갈라지고 IFC4 express 위반이 났다."""
    s = light_session(tmp_path)
    try:
        before = type_relations(s.eng, inst)
        assert len(before) == 1
        r = ok(s.run("family.set_type", {"id": inst, "type_values": vals}))
        assert r["type_created"] and r["type"] != r["from"]
        s.eng.flush_ifc()
        rels = type_relations(s.eng, inst)
        assert len(rels) == 1, rels                                       # 제품의 타입은 하나다
        assert rels[0][1] == s.eng.ifc.ents[r["type"]].GlobalId           # 새 타입의 관계다
        check(s, "set_type")
    finally:
        s.close()


def test_1_재현_타입_이름만_바꿔도_인스턴스의_매핑_항목이_살아_있다(tmp_path):
    """family.type.rename 은 타입의 이름만 바꿔 인스턴스 명세는 그대로다. main 은 타입의 표현 지도를 다시 만들어 인스턴스의 매핑 항목이 지워진 지도를 가리켰다."""
    s = light_session(tmp_path)
    try:
        t = tid(s, WIN)
        ok(s.run("family.type.rename", {"type": t, "name": "개정 창"}))
        s.eng.flush_ifc()
        f = s.eng.ifc.f
        maps = {m.id() for ty in f.by_type("IfcTypeObject") for m in (ty.RepresentationMaps or ())}
        for item in f.by_type("IfcMappedItem"):
            assert item.MappingSource.id() in maps, "매핑 항목이 어느 타입의 표현 지도도 아닌 것을 가리킨다"
        assert s.eng.ifc.ents[t].Name == "개정 창"
        check(s, "rename")
    finally:
        s.close()


def test_1_표현이_같으면_지도를_다시_만들지_않고_달라지면_만든다(tmp_path):
    """이름만 바꾼 타입은 표현 지도 엔티티가 그대로이고, 값(표현)이 바뀐 타입은 새 지도가 붙는다."""
    s = light_session(tmp_path)
    try:
        t = tid(s, DOOR)
        ids0 = sorted(m.id() for m in s.eng.ifc.ents[t].RepresentationMaps)
        ok(s.run("family.type.rename", {"type": t, "name": "D 개정"}))
        s.eng.flush_ifc()
        assert sorted(m.id() for m in s.eng.ifc.ents[t].RepresentationMaps) == ids0
        ok(s.run("family.type.set", {"type": t, "values": {"width": 1100}}))
        s.eng.flush_ifc()
        assert sorted(m.id() for m in s.eng.ifc.ents[t].RepresentationMaps) != ids0
        check(s, "값 편집")
    finally:
        s.close()


# ---------------------------------------------------------------- 2. 같은 부류 명령 훑기
def _by_name(s, name):
    return type_named(s, name)


HDR = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##,is_external##YESNO##"
CAT1 = HDR + "\nD900,900,2100,NONE,no\nD1000,1000,2100,EI30,yes\n"
CAT2 = HDR + "\nD900,900,2100,NONE,no\nD1000,1100,2100,EI30,yes\n"


SCENARIOS = {
    "set_type(type_values) 하나뿐인 인스턴스": lambda s: [("family.set_type", {"id": WIN, "type_values": {"width": 1000}})],
    "set_type(type_values) 타입을 같이 쓰는 인스턴스 중 하나": lambda s: [("family.set_type", {"id": WIN2, "type_values": {"width": 1300}})],
    "set_type(type_values) 기둥": lambda s: [("family.set_type", {"id": COL, "type_values": {"width": 700}})],
    "set_type(type_values) 문": lambda s: [("family.set_type", {"id": DOOR, "type_values": {"width": 1000}})],
    "set_type(type) 다른 인스턴스가 쓰는 타입으로": lambda s: [
        ("family.set_type", {"id": WIN, "type_values": {"width": 1000}}),
        lambda s: ("family.set_type", {"id": WIN2, "type": tid(s, WIN)})],
    "set_type 원래 타입으로 돌아가기": lambda s: [
        ("family.set_type", {"id": WIN, "type_values": {"width": 1000}}),
        ("family.set_type", {"id": WIN, "type": tid(s, WIN)}),
        ("family.set_type", {"id": WIN, "type_values": {"width": 1000}})],
    "set_type 세 번 연속(flush 없이 쌓임)": lambda s: [
        ("family.set_type", {"id": WIN, "type_values": {"width": 1000}}), ("family.set_type", {"id": WIN, "type_values": {"width": 1100}}),
        ("family.set_type", {"id": WIN, "type_values": {"width": 1200}}), "FLUSH"],
    "family.type.set 값 편집": lambda s: [("family.type.set", {"type": tid(s, DOOR), "values": {"width": 1100}})],
    "family.type.rename": lambda s: [("family.type.rename", {"type": tid(s, WIN), "name": "개정 창"}),
                                     ("family.type.rename", {"type": tid(s, DOOR), "name": "개정 문"})],
    "family.type.duplicate 하고 옮기기": lambda s: [
        ("family.type.duplicate", {"type": tid(s, DOOR), "name": "복제문", "values": {"width": 1000}}),
        lambda s: ("family.set_type", {"id": DOOR, "type": _by_name(s, "복제문")})],
    "family.type.delete replace_with": lambda s: [
        ("family.type.duplicate", {"type": tid(s, DOOR), "name": "복제문", "values": {"width": 1000}}),
        lambda s: ("family.type.delete", {"type": tid(s, DOOR), "replace_with": _by_name(s, "복제문")})],
    "set_type 뒤 옛 타입 삭제": lambda s: [
        lambda s: ("family.set_type", {"id": WIN, "type_values": {"width": 1000}}),
        lambda s: ("family.set_type", {"id": WIN2, "type_values": {"width": 1000}}),
        ("family.type.delete", {"type": tid(s, WIN)})],
    "family.set 인스턴스 값": lambda s: [("family.set", {"id": WIN, "offset": 1700}), ("family.set", {"id": DOOR, "values": {"swing": "L"}})],
    "set_type 뒤 인스턴스 삭제": lambda s: [("family.set_type", {"id": WIN, "type_values": {"width": 1000}}), ("element.delete", {"id": WIN})],
    "set_type 뒤 호스트 벽 삭제": lambda s: [("family.set_type", {"id": WIN, "type_values": {"width": 1000}}), ("element.delete", {"id": F.W3})],
    "family.place 가 같은 값의 기존 타입을 다시 씀": lambda s: [
        ("family.place", {"id": kit.mkid("9", 95), "family": "window.fixed", "host": F.W3, "offset": 800, "type_values": {"width": 1000}}),
        ("family.set_type", {"id": kit.mkid("9", 95), "type": tid(s, WIN)})],
    "family.register 로 타입만 만들고 옮김": lambda s: [
        ("family.register", {"family": "door.single", "type_values": {"width": 1200}, "name": "D1200"}),
        lambda s: ("family.set_type", {"id": DOOR2, "type": _by_name(s, "D1200")})],
    "family.catalog.load 로 만든 타입으로 옮기고 값을 덮어씀": lambda s: [
        ("family.catalog.load", {"text": CAT1, "family": "door.single", "types": ["D900", "D1000"]}),
        lambda s: ("family.set_type", {"id": DOOR, "type": _by_name(s, "D1000")}),
        ("family.catalog.load", {"text": CAT2, "family": "door.single", "types": ["D1000"], "on_exists": "overwrite"})],
    "family.place_corner 모서리 창호": lambda s: [("family.place_corner", {"family": "window.storefront", "walls": [F.W1, F.W2], "legs": [1500, 1500]})],
}


def _resolve(s, step):
    return step(s) if callable(step) else step


@pytest.mark.parametrize("label", list(SCENARIOS))
def test_2_같은_부류_명령마다_라이브가_새로_연_엔진과_같고_되돌려도_같다(tmp_path, label):
    """명령을 하나씩 넣고 flush 할 때마다, 이어서 실행 취소를 전부 하고 다시 하기를 전부 할 때마다 라이브 = 새로 열기(+ IFC4 express 위반 없음)."""
    s = light_session(tmp_path)
    try:
        steps = SCENARIOS[label](s)
        done = 0
        for k, st in enumerate(steps):
            if st == "FLUSH":
                check(s, f"{label} flush")
                continue
            name, args = _resolve(s, st)
            r = s.run(name, args)
            if not r["ok"]:
                continue
            done += 1
            check(s, f"{label} {k}:{name}")
        assert done >= 1, label
        for k in range(done):
            ok(s.run("history.undo", {}))
            check(s, f"{label} 되돌리기 {k}")
        for k in range(done):
            ok(s.run("history.redo", {}))
            check(s, f"{label} 다시 하기 {k}")
    finally:
        s.close()


# 지도로 투영하는 타입들(벽·지붕·난간·보·기초 유형, 커튼월 유형)은 flush 마다 지도를 다시 맞춘다: 같은 방식으로 확인한다
def test_2_지도_기반_유형_명령도_라이브가_새로_연_엔진과_같다(tmp_path):
    s = T.build_twin(tmp_path, "a.dobim")
    bt2 = kit.mkid("9", 38)
    try:
        steps = [
            ("wall.type.set", {"ids": [T.GRID[0]], "type": T.WT1}), ("wall.type.set", {"ids": [T.GRID[0]], "type": T.WT2}),
            ("walltype.set", {"id": T.WT1, "layers": [{"material": "벽돌", "thickness": 100}, {"material": "콘크리트", "thickness": 250}]}),
            ("walltype.duplicate", {"id": T.WT2, "name": "복제"}),
            ("rooftype.create", {"id": F.RT1, "name": "처마", "layers": [{"material": "방수", "thickness": 10}, {"material": "콘크리트", "thickness": 190}]}),
            ("roof.type.set", {"ids": [F.RF1], "type": F.RT1}), ("rooftype.set", {"id": F.RT1, "name": "처마2"}),
            ("railtype.create", {"id": F.RLT1, "name": "발루스터", "rails": [{"z": 300}], "baluster": {"spacing": 120, "w": 20, "bottom": 100}}),
            ("railing.type.set", {"ids": [F.RL1], "type": F.RLT1}), ("railtype.set", {"id": F.RLT1, "height": 1000}),
            ("beamtype.duplicate", {"id": T.BT1, "name": "G2", "new_id": bt2}), ("beam.type.set", {"ids": [kit.mkid("9", 37)], "type": bt2}),
            ("beamtype.set", {"id": bt2, "depth": 800}), ("fndtype.set", {"id": T.FT1, "thickness": 700}),
            ("curtain.type.set", {"id": kit.mkid("9", 22), "name": "굵은", "width": 100, "depth": 250}),
            ("railtype.delete", {"id": F.RLT1, "detach": True}), ("rooftype.delete", {"id": F.RT1, "detach": True}),
            ("beamtype.delete", {"id": bt2, "detach": True}), ("fndtype.delete", {"id": T.FT1, "detach": True}),
        ]
        accepted = 0
        for k, (name, args) in enumerate(steps):
            if s.run(name, args)["ok"]:
                accepted += 1
                check(s, f"{k}:{name}")
        assert accepted >= len(steps) - 1, accepted
        for k in range(accepted):
            s.run("history.undo", {})
        check(s, "전부 되돌림")
    finally:
        s.close()


# ---------------------------------------------------------------- 3. 무작위 편집 열
def _extra_ops(rng, sa) -> list:
    """타입을 건드리는 무작위 편집 1~2개(인자는 증분 세션의 지금 상태에서 만든다: 두 세션은 같은 상태다)."""
    fts = sorted(sa.eng.st.by_kind.get("ftype", ()))
    insts = [i for i in (WIN, COL, WIN2, DOOR, DOOR2) if i in sa.eng.st.el]
    out = []
    for _ in range(rng.choice([1, 1, 2])):
        k = rng.choice(["set_type", "set_type", "set_type_t", "rename", "tset", "dup", "delete", "place", "fset"])
        if not insts or not fts:
            break
        i = rng.choice(insts)
        fam = sa.eng.st.el[i]["family_id"]
        same = [t for t in fts if sa.eng.st.el[t]["family_id"] == fam]
        t = rng.choice(same) if same else fts[0]
        w = rng.choice([300, 600, 900, 1200, 1500])
        if k == "set_type":
            out.append(("family.set_type", {"id": i, "type_values": {"width": w}}))
        elif k == "set_type_t":
            out.append(("family.set_type", {"id": i, "type": rng.choice(same)}))
        elif k == "rename":
            out.append(("family.type.rename", {"type": t, "name": f"T{rng.randrange(10 ** 6)}"}))
        elif k == "tset":
            out.append(("family.type.set", {"type": t, "values": {"width": w}}))
        elif k == "dup":
            out.append(("family.type.duplicate", {"type": t, "name": f"D{rng.randrange(10 ** 6)}", "values": {"width": w}}))
        elif k == "delete":
            out.append(("family.type.delete", {"type": t, "replace_with": rng.choice(same)} if rng.random() < 0.7 else {"type": t}))
        elif k == "place":
            out.append(("family.place", {"id": kit.mkid("9", 300 + rng.randrange(40)), "family": "window.fixed", "host": rng.choice([F.W3, F.W2]),
                                         "offset": rng.choice([800, 1500, 2200]), "type_values": {"width": w}}))
        else:
            out.append(("family.set", {"id": i, "name": f"n{rng.randrange(99)}"}))
    return out


def _twin_with_family(tmp_path, name):
    s = T.build_twin(tmp_path, name)
    ok(s.run("family.place", {"id": WIN2, "family": "window.fixed", "host": F.W3, "offset": 2500}))
    ok(s.run("family.place", {"id": DOOR, "family": "door.single", "host": F.W2, "offset": 1200}))
    ok(s.run("family.place", {"id": DOOR2, "family": "door.single", "host": F.W2, "offset": 2600}))
    return s


@pytest.mark.parametrize("seed", [20261220, 7, 424242, 31337, 99, 12345, 777, 2468])
def test_3_무작위_편집_열에_타입_변경을_섞어도_증분이_전체_순회와_새로_연_엔진과_같다(tmp_path, projlog, seed):
    """#170 의 무작위 열(T.gen_ops: 벽·문·창·슬래브 ... 편집 70개)에 family.set_type·family.type.* 를 섞는다. 증분 flush = 전체 순회 쌍둥이 = 새로 연 엔진."""
    log = projlog
    rng = random.Random(seed)
    sa, sb = _twin_with_family(tmp_path, "a.dobim"), _twin_with_family(tmp_path, "b.dobim")
    try:
        T.step(sa, sb, log, "처음")
        ops = T.gen_ops(rng, 70, {})
        typed, accepted, i, fresh_n = 0, 0, 0, 0
        while i < len(ops):
            m = rng.choice([1, 1, 2, 3])
            batch = ops[i:i + m]
            batch = batch + _extra_ops(rng, sa)
            for name, args in batch:
                if T.run_both(sa, sb, name, args):
                    accepted += 1
                    typed += name in ("family.set_type", "family.type.rename", "family.type.set", "family.type.duplicate", "family.type.delete")
            i += m
            T.step(sa, sb, log, f"seed {seed} op {i}")
            if i % 13 < m:
                T.fresh_equal(sa, f"seed {seed} op {i}")
                fresh_n += 1
        assert accepted >= 30 and typed >= 6, (accepted, typed)   # 받아들여진 타입 변경이 여러 개다(거절만 되는 열이 아니다)
        assert fresh_n >= 1
        assert express_errors(sa.eng) == []
        T.fresh_equal(sa, f"seed {seed} 끝")
    finally:
        sa.close()
        sb.close()


# ---------------------------------------------------------------- 4. 가져온 프로젝트(기반 모드)
def test_4_가져온_프로젝트에서도_타입을_바꾸고_이름을_바꿔도_라이브가_새로_연_엔진과_같다(tmp_path):
    s = light_session(tmp_path, "src.dobim")
    try:
        r = s.run("ifc.export", {"path": "t.ifc"})
        if not r["ok"]:
            r = s.run("ifc.export", {"path": "t.ifc"}, confirm=r["error"]["details"]["confirm_token"])
        assert r["ok"], r
    finally:
        s.close()
    from dobim_core import dispatch
    env = dispatch.Env(tmp_path, "t")
    try:
        ok(dispatch.run(env, "ifc.import", {"source": "t.ifc", "path": "imp.dobim"}))
    finally:
        env.close()
    s = kit.Session(tmp_path / "imp.dobim", create=False)
    try:
        check(s, "가져온 직후")
        ok(s.run("family.set_type", {"id": WIN, "type_values": {"width": 1000}}))
        check(s, "가져온 뒤 set_type")
        ok(s.run("family.type.rename", {"type": tid(s, DOOR), "name": "개정 문"}))
        check(s, "가져온 뒤 rename")
        ok(s.run("family.type.set", {"type": tid(s, DOOR2), "values": {"width": 1100}}))
        check(s, "가져온 뒤 type.set")
        ok(s.run("history.undo", {}))
        ok(s.run("history.undo", {}))
        check(s, "가져온 뒤 되돌림")
    finally:
        s.close()


# ---------------------------------------------------------------- 5. 내보낸 IFC
def test_5_타입을_바꾼_뒤_내보낸_IFC4_IFC2x3_는_스키마_검증을_통과하고_왕복한다(tmp_path):
    import ifcopenshell
    s = light_session(tmp_path)
    try:
        ok(s.run("family.set_type", {"id": WIN, "type_values": {"width": 1000}}))
        ok(s.run("family.type.rename", {"type": tid(s, DOOR), "name": "개정 문"}))
        for schema, fn in (("IFC4", "m4.ifc"), ("IFC2X3", "m2.ifc")):
            args = {"path": fn} if schema == "IFC4" else {"path": fn, "schema": schema}
            r = s.run("ifc.export", args)
            if not r["ok"]:
                r = s.run("ifc.export", args, confirm=r["error"]["details"]["confirm_token"])
            assert r["ok"], r
            f = ifcopenshell.open(str(tmp_path / fn))
            lg = IV.json_logger()
            IV.validate(f, lg, express_rules=True)
            errs = [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
                    and "IfcSurfaceStyle" not in x["message"]]
            assert errs == [], (schema, errs)
        s.eng.flush_ifc()
        want = s.eng.ifc_hash()
        s.close()
        s = kit.Session(tmp_path / "a.dobim", create=False)   # 왕복: 저장된 프로젝트를 다시 열어도 같은 해시
        assert s.eng.ifc_hash() == want
    finally:
        s.close()
