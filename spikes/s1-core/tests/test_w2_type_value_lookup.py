# SPDX-License-Identifier: MPL-2.0
"""W2 쉰두 번째 PR(110.8 후속: 값으로 유형 찾기 정합 + 같은 값 유형 진단).

1. 재현: 값 편집(family.type.set·카탈로그 overwrite)은 유형 id 를 그대로 둬서 id 와 내용 주소가 어긋난다. 이전에는 이 상태에서
   family.place(type_values=지금 값) 이 파생 id 만 보고 같은 값의 유형을 하나 더 만들었다. 이제는 저장된 지금 값으로 같은 유형을 찾는다
2. 같은 값 찾기가 쓰이는 모든 길: family.place·family.register·family.set_type·카탈로그 load(reused·overwrite 의 duplicate_values)·
   family.type.duplicate·family.type.set 의 같은 값 거절
3. 왕복: 편집 -> 배치 -> 실행 취소 -> 다시 배치, 저장·다시 열기, IFC 내보내기·가져오기 뒤에도 같다
4. 같은 값의 유형이 둘 이상인 프로젝트: 고르는 규칙(내용 주소 id 가 있으면 그것, 없으면 가장 작은 id)·경고·다시 열어도 같다
5. family.type.list(duplicates)·합치기는 family.type.delete replace_with(한 번의 실행 취소 단위, 처음부터 합친 상태와 같다)
6. 값 색인(State.ftypes_by_value)이 모든 변경 경로(실행 취소·다시 하기 포함)에서 전수 조사와 같다
7. 값 편집을 하지 않은 프로젝트는 main(6a1e106) 과 해시가 같다(기준값 고정)
8. 레지스트리·스키마·예시·동작 표
합성 데이터만 쓴다."""
import json
import random
import sys
import uuid

import ifcopenshell.guid
import pytest

import kit
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import registry
from dobim_core.family import evaluate as FE

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

HDR = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##,is_external##YESNO##"
DOORS = HDR + "\nD900,900,2100,NONE,no\nD1000,1000,2100,EI30,yes\nD1200,1200,2400,EI60,no\n"
FID = "0" * 21 + "7"        # 문 인스턴스 id(IFC GlobalId 첫 글자는 0~3 만 유효하다)
FID2 = "0" * 21 + "8"
FID3 = "0" * 21 + "9"
E1 = "0" * 21 + "3"         # family.register 의 명시 id(값이 같은 유형을 일부러 만드는 길)
E2 = "0" * 21 + "4"
V1100 = {"width": 1100.0}    # D900 의 값 편집 뒤 값(나머지 값은 레시피 기본값 = D900 과 같다)


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def hashes(b, project="p.dobim"):
    return {k: v for k, v in b.hashes(project).items() if k != "rev"}


def load(b, types=("D900", "D1000", "D1200"), text=DOORS, family="door.single", project="p.dobim", **kw):
    r = ok(b.run("family.catalog.load", {"text": text, "family": family, "types": list(types), **kw}, project=project))
    return {x["name"]: x["type"] for x in r["loaded"]}


def place(b, tid, id_=FID, offset=5000, host=F.W3, **kw):
    return ok(b.run("family.place", {"id": id_, "type": tid, "host": host, "offset": offset, **kw}))


def place_v(b, tv, id_=FID, offset=5000, host=F.W3, project="p.dobim", **kw):
    """값으로 배치한다(family 로 유형을 만들거나 찾는다). id_ 가 None 이면 자동 id."""
    a = {"family": "door.single", "type_values": tv, "host": host, "offset": offset, **kw}
    if id_ is not None:
        a["id"] = id_
    return b.run("family.place", a, project=project)


def tset(b, tid, values, **kw):
    return b.run("family.type.set", {"type": tid, "values": values}, **kw)


def dup(b, tid, name, values=None, **kw):
    a = {"type": tid, "name": name}
    if values is not None:
        a["values"] = values
    return b.run("family.type.duplicate", a, **kw)


def ftypes(b, project="p.dobim"):
    eng = b.env.engine(project)
    return sorted(eng.st.by_kind.get("ftype", ()))


def brute(eng) -> dict:
    """전수 조사: {(레시피 해시, 값 표준형): {저작 유형 id}}."""
    out: dict = {}
    for t in eng.st.by_kind.get("ftype", ()):
        row = eng.st.el[t]
        if row.get("origin") == "authored":
            p = row["params"]
            out.setdefault((p["recipe_hash"], FE.canon(p["type_values"])), set()).add(t)
    return out


def index_ok(b, project="p.dobim"):
    """값 색인이 전수 조사와 같다(처음 부르면 색인을 만들고, 그 뒤로는 변경을 따라간 것을 본다)."""
    eng = b.env.engine(project)
    eng.st.ftypes_by_value("x", "y")   # 색인이 아직 없으면 만든다
    assert eng.st._ftv == brute(eng)


def derived_id(b, rhash, tv, project="p.dobim"):
    """레시피 해시·값으로 파생한 내용 주소 id(유형 값 편집 전에는 유형 id 와 같다)."""
    eng = b.env.engine(project)
    return ifcopenshell.guid.compress(uuid.uuid5(uuid.UUID(eng.project_guid_uuid), f"ftype:{rhash}:{FE.canon(tv)}").hex)


@pytest.fixture
def bench(tmp_path):
    b = S.Bench(tmp_path)
    S.build_authored(b)
    yield b
    b.close()


def edited(b):
    """D900 을 폭 1100 으로 편집한 프로젝트(id 는 폭 900 의 내용 주소 그대로)."""
    ids = load(b)
    ok(tset(b, ids["D900"], {"width": 1100.0}))
    return ids


# ---------------------------------------------------------------- 1. 재현(이전 동작의 전제)과 고친 동작
def test_1_재현_값_편집_뒤_유형_id_는_옛_값의_내용_주소로_남고_지금_값의_내용_주소는_비어_있다(bench):
    ids = edited(bench)
    eng = bench.env.engine("p.dobim")
    p = eng.st.el[ids["D900"]]["params"]
    assert derived_id(bench, p["recipe_hash"], {**p["type_values"], "width": 900.0}) == ids["D900"]      # id 는 편집 전 값(폭 900)의 내용 주소
    assert derived_id(bench, p["recipe_hash"], p["type_values"]) not in eng.st.el                         # 지금 값(폭 1100)의 내용 주소로는 유형을 못 찾는다: 이전에는 여기서 새 유형을 만들었다


def test_1_값으로_배치하면_편집한_유형을_찾는다_새_유형이_늘지_않는다(bench):
    ids = edited(bench)
    n = len(ftypes(bench))
    r = ok(place_v(bench, V1100))
    assert r["type"] == ids["D900"] and r["type_created"] is False and len(ftypes(bench)) == n
    assert bench.env.engine("p.dobim").st.el[FID]["params"]["width"] == 1100.0
    r = ok(place_v(bench, {"width": 1100.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}, FID2, 2500))   # 값을 모두 적어도 같다
    assert r["type"] == ids["D900"] and len(ftypes(bench)) == n
    index_ok(bench)


def test_1_옛_값은_이제_비어_있어_새_유형이_되고_다시_찾는다(bench):
    ids = edited(bench)
    r = ok(place_v(bench, {"width": 900.0}))                                                              # D900 의 옛 값: 이제 같은 값의 유형이 없다
    assert r["type_created"] is True and r["type"] != ids["D900"]
    old = r["type"]
    r2 = ok(place_v(bench, {"width": 900.0}, FID2, 2500))                                                 # 다시 부르면 방금 만든 유형이다
    assert r2["type"] == old and r2["type_created"] is False
    index_ok(bench)


def test_1_family_register_도_같은_값이면_created_false(bench):
    ids = edited(bench)
    r = ok(bench.run("family.register", {"family": "door.single", "type_values": V1100}))
    assert r == {"id": ids["D900"], "family": "door.single", "created": False}
    r = ok(bench.run("family.register", {"family": "door.single", "type_values": {"width": 900.0}, "name": "옛 폭"}))
    assert r["created"] is True and r["id"] != ids["D900"]


def test_1_family_set_type_도_지금_값으로_유형을_찾는다(bench):
    ids = edited(bench)
    place(bench, ids["D1000"], FID, 5000)
    r = ok(bench.run("family.set_type", {"id": FID, "type_values": {"width": 1100.0, "fire_rating": "NONE", "is_external": False}}))
    assert r["type"] == ids["D900"] and r["type_created"] is False
    place(bench, ids["D900"], FID2, 2500)
    e = err(bench.run("family.set_type", {"id": FID2, "type_values": {}}))                               # 지금 유형과 값이 같다: 이전에는 같은 값의 유형을 하나 더 만들었다
    assert e["message"] == "지금과 같은 타입이다"


# ---------------------------------------------------------------- 2. 카탈로그·복제·값 편집의 같은 값 판정
def test_2_카탈로그_load_는_지금_값이_같은_유형을_reused_unchanged_로_알린다(bench):
    ids = edited(bench)
    n = len(ftypes(bench))
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\n새 이름,1100,2100,NONE,no\nD900,1100,2100,NONE,no\n", "family": "door.single", "types": ["새 이름", "D900"]}))
    by = {x["name"]: x for x in r["loaded"]}
    assert by["새 이름"]["status"] == "reused" and by["새 이름"]["type"] == ids["D900"] and by["새 이름"]["as"] == "D900"
    assert by["D900"]["status"] == "unchanged" and r["counts"]["created"] == 0 and len(ftypes(bench)) == n


def test_2_카탈로그_overwrite_는_지금_다른_유형과_값이_같아지면_거절한다(bench):
    ids = edited(bench)
    h = hashes(bench)
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\nD1000,1100,2100,NONE,no\n", "family": "door.single", "types": ["D1000"], "on_exists": "overwrite"}))
    assert r["rejected"][0]["code"] == "duplicate_values" and "D900" in r["rejected"][0]["reason"] and r["counts"]["overwritten"] == 0
    assert hashes(bench) == h                                                                              # 이전에는 거절하지 않아 같은 값의 유형이 둘이 됐다
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\nD1000,1300,2100,NONE,no\n", "family": "door.single", "types": ["D1000"], "on_exists": "overwrite"}))
    assert r["loaded"][0]["status"] == "overwritten" and r["loaded"][0]["type"] == ids["D1000"]            # 다른 값으로는 덮어쓴다
    index_ok(bench)


def test_2_복제와_값_편집은_지금_값이_같은_유형이면_거절한다_옛_값은_허용한다(bench):
    ids = edited(bench)
    e = err(dup(bench, ids["D1200"], "복제", {"width": 1100.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}))
    assert e["path"] == "/values" and e["details"] == {"type": ids["D900"]}
    e = err(tset(bench, ids["D1000"], {"width": 1100.0, "fire_rating": "NONE", "is_external": False}))
    assert e["path"] == "/values" and e["details"] == {"type": ids["D900"]}
    r = ok(dup(bench, ids["D1000"], "옛 폭", {"width": 900.0, "fire_rating": "NONE", "is_external": False}))   # D900 의 옛 값: 지금은 같은 값의 유형이 없다
    assert r["type"] != ids["D900"]                                                                        # 그 내용 주소 id 는 D900 이 쓰고 있어 다음 파생 id 를 쓴다
    assert ok(place_v(bench, {"width": 900.0}))["type"] == r["type"]                                       # 값으로 배치하면 이 유형이다
    index_ok(bench)


# ---------------------------------------------------------------- 3. 왕복
def test_3_편집_배치_실행_취소_다시_배치는_같은_결과다(bench):
    ids = load(bench)
    h0 = hashes(bench)
    ok(tset(bench, ids["D900"], {"width": 1100.0}))
    ok(place_v(bench, V1100))
    h1 = hashes(bench)
    ok(bench.run("history.undo", {}))                                                                      # 인스턴스 배치만 되돌린다
    assert len(ftypes(bench)) == 3
    ok(place_v(bench, V1100))
    assert hashes(bench) == h1
    ok(bench.run("history.undo", {}))
    ok(bench.run("history.undo", {}))                                                                      # 값 편집까지 되돌리면 처음이다
    assert hashes(bench) == h0 and len(ftypes(bench)) == 3
    r = ok(place_v(bench, V1100))                                                                          # 편집이 없으니 폭 1100 의 유형이 없다: 새로 만든다
    assert r["type_created"] is True and r["type"] != ids["D900"]
    index_ok(bench)


def test_3_실행_취소_다시_하기_뒤에도_값으로_찾는다(bench):
    ids = load(bench)
    ok(tset(bench, ids["D900"], {"width": 1100.0}))
    ok(bench.run("history.undo", {}))
    ok(bench.run("history.redo", {}))
    r = ok(place_v(bench, V1100))
    assert r["type"] == ids["D900"] and r["type_created"] is False
    index_ok(bench)


def test_3_저장하고_다시_열어도_같은_유형을_찾는다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ids = {x["name"]: x["type"] for x in ok(s.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D900", "D1000", "D1200"]}))["loaded"]}
        ok(s.run("family.type.set", {"type": ids["D900"], "values": {"width": 1100.0}}))
        ok(s.run("family.place", {"id": FID, "family": "door.single", "type_values": V1100, "host": F.W3, "offset": 5000}))
        h = {k: v for k, v in s.eng.hashes().items() if k != "rev"}
        n_types = len(s.eng.st.by_kind["ftype"])
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert {k: v for k, v in s.eng.hashes().items() if k != "rev"} == h
        r = ok(s.run("family.place", {"id": FID2, "family": "door.single", "type_values": V1100, "host": F.W3, "offset": 2500}))
        assert r["type"] == ids["D900"] and r["type_created"] is False and len(s.eng.st.by_kind["ftype"]) == n_types
        assert s.eng.st.el[FID]["params"]["type"] == ids["D900"] and ok(s.run("model.validate", {}))["errors"] == 0
        s.eng.st.ftypes_by_value("x", "y")
        assert s.eng.st._ftv == brute(s.eng)
    finally:
        s.close()


def test_3_IFC_왕복_뒤_가져온_프로젝트에서도_같은_유형을_찾는다(tmp_path):
    import ifcopenshell
    import ifcopenshell.validate

    def errors(f):
        lg = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(f, lg, express_rules=True)
        return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        ok(tset(b, ids["D900"], {"width": 1100.0}))
        ok(place_v(b, V1100))
        ok(place_v(b, {"width": 1300.0}, FID2, 2500))                                                        # 새 값: 유형이 하나 는다(자동 이름)
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        f = ifcopenshell.open(str(e1))
        names = sorted(e.Name for e in f.by_type("IfcDoorType"))
        assert len(names) == 4 and {"D900", "D1000", "D1200"} <= set(names) and errors(f) == []
        assert b.destructive("ifc.export", {"path": "d2.ifc", "schema": "IFC2X3"})["ok"] and errors(ifcopenshell.open(str(tmp_path / "d2.ifc"))) == []
        imp = b.import_ifc("e1.ifc", "imp.dobim")
        assert imp["ok"] and imp["result"]["elements"]["foreign"] == 0 and imp["result"]["elements"]["detached"] == 0, imp
        assert S.trip(b.hashes("imp.dobim")) == h0
        n = len(ftypes(b, "imp.dobim"))
        r = ok(place_v(b, V1100, FID3, 3500, project="imp.dobim"))                                           # 가져온 프로젝트: 파생 id 가 아니라 값으로 찾는다
        assert r["type"] == ids["D900"] and r["type_created"] is False and len(ftypes(b, "imp.dobim")) == n
        index_ok(b, "imp.dobim")
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


# ---------------------------------------------------------------- 4. 같은 값의 유형이 둘 이상
def _twin_values(ids):
    return {"width": 1000.0, "height": 2100.0, "fire_rating": "EI30", "is_external": True}   # D1000 과 같은 값


def _register(b, tid, name, tv):
    return ok(b.run("family.register", {"id": tid, "family": "door.single", "type_values": tv, "name": name}))


def test_4_내용_주소_id_의_유형이_있으면_그것을_고르고_경고한다(bench):
    ids = load(bench)
    _register(bench, E1, "D1000 별도", _twin_values(ids))                                                  # 명시 id 로 같은 값의 유형을 만든다(E1 은 D1000 의 id 보다 작다)
    assert E1 < ids["D1000"]
    r = place_v(bench, _twin_values(ids))
    assert r["ok"] and r["result"]["type"] == ids["D1000"] and r["result"]["type_created"] is False         # 가장 작은 id(E1)가 아니라 내용 주소 id
    assert any("같은 값의 유형이 2개 있다" in w and ids["D1000"] in w for w in r["warnings"]), r
    assert len(ftypes(bench)) == 4


def test_4_내용_주소_id_가_없으면_가장_작은_id_를_고른다(bench):
    load(bench)
    tv = {"width": 1500.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}
    _register(bench, E2, "H", tv)
    _register(bench, E1, "G", tv)                                                                          # 만든 순서와 무관하게 id 순이다
    r = place_v(bench, tv)
    assert r["ok"] and r["result"]["type"] == E1 and r["result"]["type_created"] is False and any("같은 값의 유형이 2개 있다" in w for w in r["warnings"])
    assert len(ftypes(bench)) == 5
    ok(bench.run("family.catalog.load", {"text": HDR + "\n새 이름,1500,2100,NONE,no\n", "family": "door.single", "types": ["새 이름"]}))   # 카탈로그 reused 도 같은 유형을 고른다
    assert ok(bench.run("family.catalog.load", {"text": HDR + "\n새 이름,1500,2100,NONE,no\n", "family": "door.single", "types": ["새 이름"]}))["loaded"][0]["type"] == E1
    index_ok(bench)


def test_4_저장하고_다시_열어도_같은_유형을_고른다(tmp_path):
    tv = {"width": 1500.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("family.register", {"id": E2, "family": "door.single", "type_values": tv, "name": "H"}))
        ok(s.run("family.register", {"id": E1, "family": "door.single", "type_values": tv, "name": "G"}))
        first = ok(s.run("family.place", {"id": FID, "family": "door.single", "type_values": tv, "host": F.W3, "offset": 5000}))["type"]
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        again = ok(s.run("family.place", {"id": FID2, "family": "door.single", "type_values": tv, "host": F.W3, "offset": 2500}))["type"]
        assert first == again == E1
    finally:
        s.close()


def test_4_정상_프로젝트는_경고가_없다(bench):
    edited(bench)
    r = place_v(bench, V1100)
    assert r["ok"] and not r.get("warnings")


# ---------------------------------------------------------------- 5. family.type.list · 합치기
def test_5_목록은_패밀리_id_순이고_쓰는_인스턴스_수를_보인다(bench):
    ids = load(bench)
    ok(bench.run("family.register", {"family": "door.double", "name": "쌍문"}))
    place(bench, ids["D900"], FID, 5000)
    place(bench, ids["D900"], FID2, 2500)
    env = bench.run("family.type.list", {})
    r = ok(env)
    assert r["groups"] == [] and r["groups_total"] == 0 and env["page"]["total"] == 4
    keys = [(i["family"], i["id"]) for i in r["items"]]
    assert keys == sorted(keys)
    by = {i["name"]: i for i in r["items"]}
    assert by["D900"]["instances"] == 2 and by["D1000"]["instances"] == 0 and by["D900"]["origin"] == "authored" and "same_values" not in by["D900"]
    assert by["D900"]["family"] == "door.single" and isinstance(by["D900"]["version"], int)
    env = bench.run("family.type.list", {"family": "door.double"})
    assert [i["name"] for i in ok(env)["items"]] == ["쌍문"] and env["page"]["total"] == 1
    assert ok(bench.run("family.type.list", {"duplicates": True}))["items"] == []


def test_5_목록은_쪽으로_나뉘고_이어받아_전부_나온다(bench):
    load(bench)
    ok(bench.run("family.register", {"family": "door.double", "name": "쌍문"}))
    seen, cursor = [], None
    for _ in range(10):
        env = bench.run("family.type.list", {"limit": 1, **({"cursor": cursor} if cursor else {})})
        seen += [i["id"] for i in ok(env)["items"]]
        cursor = env["page"]["next_cursor"]
        if not cursor:
            break
    assert seen == [i["id"] for i in ok(bench.run("family.type.list", {}))["items"]] and len(seen) == 4
    err(bench.run("family.type.list", {"cursor": "엉터리"}), "SCHEMA_INVALID")


def test_5_값이_같은_유형_묶음과_합치는_인자를_알린다(bench):
    ids = load(bench)
    _register(bench, E1, "D1000 별도", _twin_values(ids))
    r = ok(bench.run("family.type.list", {"duplicates": True}))
    assert r["groups_total"] == 1
    g = r["groups"][0]
    assert g["family"] == "door.single" and g["types"] == sorted([E1, ids["D1000"]]) and g["total"] == 2 and g["keep"] == ids["D1000"]
    assert g["merge"] == [{"type": E1, "replace_with": ids["D1000"]}]
    assert sorted(i["id"] for i in r["items"]) == sorted([E1, ids["D1000"]])
    assert all(i["same_values"] == [x for x in g["types"] if x != i["id"]] for i in r["items"])


def test_5_값_편집으로_id_가_어긋난_유형도_지금_값으로_묶는다(bench):
    ids = edited(bench)                                                                                    # D900 = 폭 1100(id 는 폭 900 의 내용 주소)
    _register(bench, E1, "폭 1100 별도", {"width": 1100.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False})   # 지금 D900 과 같은 값(이전 버그가 만들던 상태)
    r = ok(bench.run("family.type.list", {"duplicates": True}))
    g = r["groups"][0]
    assert g["types"] == sorted([E1, ids["D900"]]) and g["keep"] == E1                                   # 내용 주소 id 인 유형이 없어 가장 작은 id
    assert ok(place_v(bench, V1100))["type"] == E1                                                        # 값으로 배치하면 list 가 알린 keep
    merge = g["merge"][0]
    assert merge == {"type": ids["D900"], "replace_with": E1}
    place(bench, ids["D900"], FID2, 2500)
    ok(bench.run("family.type.delete", merge))                                                             # 편집한 유형을 keep 으로 합친다
    assert ids["D900"] not in ftypes(bench) and bench.env.engine("p.dobim").st.el[FID2]["params"]["type"] == E1
    assert ok(bench.run("family.type.list", {}))["groups_total"] == 0
    index_ok(bench)


def test_5_합치기는_delete_replace_with_로_한다_한_번의_실행_취소_처음부터_합친_상태와_같다(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        for b in (a, c):
            S.build_authored(b)
        tv = {"width": 1500.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}
        for b in (a, c):
            _register(b, E1, "U", tv)
        _register(a, E2, "U 별도", tv)
        place(a, E2, FID, 5000)                                                                            # 합칠 유형을 쓰는 인스턴스
        place(a, E1, FID2, 2500)
        place(c, E1, FID, 5000)
        place(c, E1, FID2, 2500)
        g = ok(a.run("family.type.list", {"duplicates": True}))["groups"][0]
        assert g["keep"] == E1 and g["merge"] == [{"type": E2, "replace_with": E1}]
        before = hashes(a)
        rev = a.hashes()["rev"]
        r = a.run("family.type.delete", g["merge"][0])
        assert r["ok"] and r["rev"] == rev + 1 and r["result"]["deleted"] == [E2] and r["result"]["replaced"]["count"] == 1
        assert a.env.engine("p.dobim").st.el[FID]["params"]["type"] == E1 and ftypes(a) == [E1]
        assert hashes(a) == hashes(c)                                                                      # 처음부터 한 유형이던 프로젝트와 같다
        assert ok(a.run("family.type.list", {}))["groups_total"] == 0 and ok(a.run("model.validate", {}))["errors"] == 0
        ok(a.run("history.undo", {}))                                                                      # 한 번에 되돌아온다
        assert {k: v for k, v in hashes(a).items() if k != "ifc"} == {k: v for k, v in before.items() if k != "ifc"} and ftypes(a) == sorted([E1, E2])   # (IFC 해시는 되돌린 뒤 개체 번호가 달라질 수 있다: main 의 delete 되돌리기도 같다)
        index_ok(a)
    finally:
        a.close()
        c.close()


def test_5_합친_프로젝트의_IFC4_IFC2X3_검증_오류_0(tmp_path):
    import ifcopenshell
    import ifcopenshell.validate

    def errors(f):
        lg = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(f, lg, express_rules=True)
        return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        tv = {"width": 1500.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}
        _register(b, E1, "U", tv)
        _register(b, E2, "U 별도", tv)
        place(b, E2, FID, 5000)
        f = ifcopenshell.open(str(b.export("m0.ifc")))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["U", "U 별도"] and errors(f) == []
        ok(b.run("family.type.delete", {"type": E2, "replace_with": E1}))
        h0 = S.trip(b.hashes())
        e1 = b.export("m1.ifc")
        f = ifcopenshell.open(str(e1))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["U"] and errors(f) == []
        assert b.destructive("ifc.export", {"path": "m2.ifc", "schema": "IFC2X3"})["ok"] and errors(ifcopenshell.open(str(tmp_path / "m2.ifc"))) == []
        imp = b.import_ifc("m1.ifc", "imp.dobim")
        assert imp["ok"] and S.trip(b.hashes("imp.dobim")) == h0 and b.export("m3.ifc", "imp.dobim").read_bytes().count(b"IFCDOORTYPE") == 1
    finally:
        b.close()


def test_5_분리된_유형은_값_비교에서_빠지고_목록에는_origin_으로_보인다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        place(b, ids["D900"])
        b.export("src.ifc")
        f = ifcopenshell.open(str(tmp_path / "src.ifc"))
        [e for e in f.by_type("IfcDoorType") if e.Name == "D900"][0].Name = "외부에서 바꾼 이름"
        f.write(str(tmp_path / "bad.ifc"))
        assert b.import_ifc("bad.ifc", "imp.dobim")["ok"]
        lst = ok(b.run("family.type.list", {}, project="imp.dobim"))
        by = {i["id"]: i for i in lst["items"]}
        assert by[ids["D900"]]["origin"] == "detached" and by[ids["D1000"]]["origin"] == "authored" and lst["groups_total"] == 0
        n = len(ftypes(b, "imp.dobim"))
        r = ok(place_v(b, {"width": 900.0}, FID2, 2500, project="imp.dobim"))                              # 분리 유형은 같은 값이어도 새 인스턴스를 달지 않는다
        assert r["type_created"] is True and r["type"] != ids["D900"] and len(ftypes(b, "imp.dobim")) == n + 1
        index_ok(b, "imp.dobim")
    finally:
        b.close()


# ---------------------------------------------------------------- 6. 값 색인
def test_6_값_색인은_모든_변경_경로에서_전수_조사와_같다(bench):
    rng = random.Random(20261206)
    ids = load(bench)
    index_ok(bench)                                                                                        # 색인을 만든 뒤부터 따라가는지 본다
    widths = [900.0, 950.0, 1000.0, 1100.0, 1200.0, 1300.0]
    n_ok = 0
    for step in range(70):
        cur = ftypes(bench)
        op = rng.choice(["set", "set", "dup", "del", "undo", "undo", "redo", "over", "reg", "place", "placev"])
        t = rng.choice(cur)
        u = rng.choice(cur)
        vals = {"width": rng.choice(widths), "fire_rating": rng.choice(["NONE", "EI30"])}
        if op == "set":
            r = tset(bench, t, vals)
        elif op == "dup":
            r = dup(bench, t, f"N{step}", vals)
        elif op == "del":
            r = bench.run("family.type.delete", {"type": t, "replace_with": u} if u != t else {"type": t})
        elif op == "undo":
            r = bench.run("history.undo", {})
        elif op == "redo":
            r = bench.run("history.redo", {})
        elif op == "over":
            name = bench.env.engine("p.dobim").st.el[t]["params"]["name"]
            r = bench.run("family.catalog.load", {"text": HDR + f"\n{name},{vals['width']},2100,{vals['fire_rating']},no\n", "family": "door.single", "types": [name], "on_exists": "overwrite"})
        elif op == "reg":
            r = bench.run("family.register", {"family": "door.single", "type_values": vals, "name": f"R{step}"})
        elif op == "place":
            r = bench.run("family.place", {"type": t, "host": F.W3, "offset": 800 + (step % 5) * 900})
        else:
            r = place_v(bench, vals, None, 800 + (step % 5) * 900)
        n_ok += bool(r["ok"])
        index_ok(bench)
    assert n_ok > 25                                                                                       # 시험이 거절만 하지 않았다
    assert ok(bench.run("model.validate", {}))["errors"] == 0


def test_6_dry_run_은_색인을_바꾸지_않는다(bench):
    ids = load(bench)
    index_ok(bench)
    d = bench.run("family.type.set", {"type": ids["D900"], "values": {"width": 1100.0}}, dry_run=True)
    assert d["ok"] and d["dry_run"] is True
    index_ok(bench)
    assert ok(place_v(bench, V1100))["type_created"] is True                                              # 편집은 일어나지 않았다


# ---------------------------------------------------------------- 7. 값 편집이 없는 프로젝트는 main 과 같다
def test_7_값_편집이_없는_흐름의_해시가_main_과_같다(bench):
    """기준값은 origin/main 6a1e106 에서 같은 흐름을 돌려 얻은 해시다(이 PR 이전과 같은 결과여야 한다)."""
    ids = load(bench)
    place(bench, ids["D900"], FID, 5000)
    r1 = ok(place_v(bench, {"width": 1000.0, "height": 2100.0, "fire_rating": "EI30", "is_external": True}, FID2, 2500))
    r2 = ok(place_v(bench, {"width": 1300.0}, FID3, 3800))
    r3 = ok(bench.run("family.register", {"family": "door.double", "name": "쌍문"}))
    r4 = ok(bench.run("family.register", {"family": "door.double", "name": "쌍문 다시"}))
    r5 = ok(bench.run("family.set_type", {"id": FID, "type_values": {"width": 1300.0}}))
    r6 = ok(bench.run("family.catalog.load", {"text": HDR + "\nX1300,1300,2100,NONE,no\nD1200,1500,2100,NONE,no\n", "family": "door.single", "types": ["X1300", "D1200"], "on_exists": "overwrite"}))
    assert ids == {"D1000": "2j9iNf5FXMdRG2jFWtYzZ$", "D1200": "1ISfoZEAPI1w9cpqIFFBYf", "D900": "0UsbMgRJnJ5v9XIlzOS9gl"}
    assert r1["type"] == ids["D1000"] and r1["type_created"] is False and r2 == {"id": FID3, "type": "3LerkAPwHMavNjGqZhHgt_", "type_created": True}
    assert r3 == {"created": True, "family": "door.double", "id": "3m5buxuK9NEey7vt4EKpJL"} and r4["created"] is False
    assert r5["type"] == "3LerkAPwHMavNjGqZhHgt_" and r5["type_created"] is False
    assert [x["status"] for x in r6["loaded"]] == ["reused", "overwritten"]
    assert hashes(bench) == {"derived": "7a5d7b37e33a951105a942d90e697c64d894341c84a0f46ba84dde81218d68f2",
                             "ifc": "5441a58e1ae5851b5839eaeac45f076bf004cbcdbcf9077969db97ea019ea08b",   # W2 아흔두 번째 PR: 기준 프로젝트의 조인(W1-W2) 하나가 IfcRelConnectsPathElements 로 더해진 의도한 변화(관계 줄을 뺀 해시는 이전 값 0f4731ee... 와 같다)
                             "state": "c82c6063f1cb87c3545561133413ccf2e0e2c8cc485364291726632bfd88aa79"}


# ---------------------------------------------------------------- 8. 레지스트리·스키마·예시·동작 표
def test_8_레지스트리와_스키마():
    reg = registry.load()
    c = reg["family.type.list"]
    assert c.examples and c.kind == "query" and c.risk == "read" and c.group == "family" and c.needs_project and c.idempotent
    for ex in c.examples:
        c.args_model.model_validate(ex)
    for bad in ({"limit": 0}, {"limit": 501}, {"family": "x" * 65}, {"duplicates": []}, {"z": 1}):
        with pytest.raises(Exception):
            c.args_model.model_validate(bad)


def test_8_예시가_성공한다(tmp_path):
    reg = registry.load()
    b = S.Bench(tmp_path)                                                                                  # tools/parity.py 처럼 예시마다 새 프로젝트
    try:
        S.build_authored(b)
        ok(b.run("family.register", {"id": "0" * 21 + "2", "family": "door.single", "type_values": {"width": 1100.0}, "name": "D1100"}))   # tools/parity.py 의 준비와 같다
        for ex in reg["family.type.list"].examples:
            r = b.run("family.type.list", ex)
            assert r["ok"], r
    finally:
        b.close()


def test_8_동작_표에_올라_있다():
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    by = {a["id"]: a for a in acts}
    assert by["family.type.list"]["commands"] == ["family.type.list"]
    assert by["family.type.edit"]["commands"] == ["family.type.duplicate", "family.type.set"]               # 이전 항목은 그대로
    assert by["family.type.manage"]["commands"] == ["family.type.rename", "family.type.delete"]
