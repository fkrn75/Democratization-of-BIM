# SPDX-License-Identifier: MPL-2.0
"""W2 쉰한 번째 PR(FAM-11 후속: 패밀리 유형 복제·값 편집).

1. 재현(이전 동작): 프로젝트 안에서 기존 유형을 새 이름·다른 값의 유형으로 복제하거나, 유형 하나의 값만 고치는 길이 없었다
   (값을 고치려면 카탈로그 텍스트를 만들어 on_exists=overwrite 로 불러와야 했다)
2. family.type.duplicate: 새 유형(원본과 같은 레시피·덮어쓴 값)·id 는 내용 주소·이름 충돌 거절·값 검증(카탈로그 load 와 같은 규칙)·
   같은 값 거절(근거: 내용 주소·reused)·한 번의 실행 취소·dry_run
3. 새 유형이 카탈로그 내보내기·일람표·IFC4/IFC2X3 유형 Name 에 나타나고 왕복해도 같다
4. family.type.set: 처음부터 그 값으로 배치한 것과 상태·IFC 해시가 같음·카탈로그 overwrite 와 같음·호스트에 안 맞으면 거절·같은 값 거절
5. 쓰지 않은 프로젝트의 바이트 불변
6. 레지스트리·스키마·예시·동작 표
합성 데이터만 쓴다."""
import json
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import registry

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

HDR = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##,is_external##YESNO##"
DOORS = HDR + "\nD900,900,2100,NONE,no\nD1000,1000,2100,EI30,yes\nD1200,1200,2400,EI60,no\n"
FID = "0" * 21 + "7"        # 문 인스턴스 id(IFC GlobalId 첫 글자는 0~3 만 유효하다)
FID2 = "0" * 21 + "8"
LOW = "1" + "0" * 20 + "9"   # 낮은 벽(2400) id


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def hashes(b, project="p.dobim"):
    return {k: v for k, v in b.hashes(project).items() if k != "rev"}


def types_of(b, project="p.dobim"):
    """프로젝트의 패밀리 유형 {이름: params} (같은 이름이 둘이면 id 가 큰 쪽)."""
    eng = b.env.engine(project)
    return {eng.st.el[t]["params"]["name"]: eng.st.el[t]["params"] for t in sorted(eng.st.by_kind.get("ftype", ()))}


def load(b, types=("D900", "D1000", "D1200"), text=DOORS, family="door.single", project="p.dobim", **kw):
    r = ok(b.run("family.catalog.load", {"text": text, "family": family, "types": list(types), **kw}, project=project))
    return {x["name"]: x["type"] for x in r["loaded"]}


def place(b, tid, id_=FID, offset=5000, host=F.W3, **kw):
    return ok(b.run("family.place", {"id": id_, "type": tid, "host": host, "offset": offset, **kw}))


def dup(b, tid, name, values=None, **kw):
    a = {"type": tid, "name": name}
    if values is not None:
        a["values"] = values
    return b.run("family.type.duplicate", a, **kw)


def tset(b, tid, values, **kw):
    return b.run("family.type.set", {"type": tid, "values": values}, **kw)


@pytest.fixture
def bench(tmp_path):
    b = S.Bench(tmp_path)
    S.build_authored(b)
    yield b
    b.close()


def two_benches(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    for b in (a, c):
        S.build_authored(b)
    return a, c


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_이전에는_새_명령이_없고_값을_고치려면_카탈로그_overwrite_를_써야_했다(bench):
    reg = registry.load()
    assert {"family.type.rename", "family.type.delete", "family.catalog.load"} <= set(reg)                      # 이름 바꾸기·삭제·불러오기는 이전 PR 부터
    ids = load(bench)
    # 이전 길: 값 하나를 고치려고 카탈로그 한 줄을 써서 overwrite 로 불러온다(전체 열을 다 써야 한다)
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\nD900,1100,2100,NONE,no\n", "family": "door.single", "types": ["D900"], "on_exists": "overwrite"}))
    assert r["loaded"][0]["status"] == "overwritten" and r["loaded"][0]["type"] == ids["D900"]
    assert types_of(bench)["D900"]["type_values"]["width"] == 1100.0
    # 새 이름으로 복제하는 길은 없었다: 같은 값을 다른 이름으로 불러오면 새 유형이 아니라 기존 유형을 가리킨다(reused)
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\n복제본,1000,2100,EI30,yes\n", "family": "door.single", "types": ["복제본"]}))
    assert r["loaded"][0]["status"] == "reused" and r["loaded"][0]["as"] == "D1000"


# ---------------------------------------------------------------- 2. family.type.duplicate
def test_2_복제는_원본과_같은_레시피에_값을_덮어쓴_새_유형이다_처음부터_만든_것과_같다(tmp_path):
    a, c = two_benches(tmp_path)
    try:
        ia = load(a)
        r = ok(dup(a, ia["D900"], "D950", {"width": 950.0}))
        assert r["from"] == ia["D900"] and r["name"] == "D950" and r["family"] == "door.single"
        assert r["changed"] == {"width": {"from": 900.0, "to": 950.0}} and r["changed_total"] == 1
        have = a.env.engine("p.dobim").st.el
        assert r["type"] not in (ia["D900"], ia["D1000"], ia["D1200"]) and have[r["type"]]["origin"] == "authored"
        assert have[r["type"]]["params"]["recipe_hash"] == have[ia["D900"]]["params"]["recipe_hash"]
        assert have[r["type"]]["params"]["type_values"] == {**have[ia["D900"]]["params"]["type_values"], "width": 950.0}   # 나머지 값은 원본 그대로
        assert types_of(a)["D900"]["type_values"]["width"] == 900.0                                          # 원본은 그대로
        ic = load(c)                                                                                          # 처음부터 같은 유형을 만들면(내용 주소) 같은 id·같은 상태다
        ok(c.run("family.register", {"family": "door.single", "name": "D950", "type_values": {"width": 950.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}}))
        assert ic == ia and hashes(a) == hashes(c)
        assert tid_by_name(c, "D950") == r["type"]
    finally:
        a.close()
        c.close()


def tid_by_name(b, name, family="door.single", project="p.dobim"):
    eng = b.env.engine(project)
    return next(t for t in sorted(eng.st.by_kind["ftype"]) if eng.st.el[t]["params"]["name"] == name and eng.st.el[t]["family_id"] == family)


def test_2_여러_값을_한꺼번에_덮어쓰고_바뀐_값을_알린다(bench):
    ids = load(bench)
    r = ok(dup(bench, ids["D900"], "방화 D1300", {"width": 1300.0, "fire_rating": "EI60", "is_external": True}))
    assert r["changed_total"] == 3 and sorted(r["changed"]) == ["fire_rating", "is_external", "width"]
    assert r["changed"]["fire_rating"] == {"from": "NONE", "to": "EI60"} and r["changed"]["is_external"] == {"from": False, "to": True}
    tv = types_of(bench)["방화 D1300"]["type_values"]
    assert (tv["width"], tv["fire_rating"], tv["is_external"], tv["height"]) == (1300.0, "EI60", True, 2100.0)


def test_2_이름_충돌은_거절한다_원본_이름도_같다(bench):
    ids = load(bench)
    h = hashes(bench)
    e = err(dup(bench, ids["D900"], "D1000", {"width": 950.0}))
    assert e["path"] == "/name" and e["details"] == {"type": ids["D1000"]} and "이미 있다" in e["message"]
    e = err(dup(bench, ids["D900"], "D900", {"width": 950.0}))                                               # 원본과 같은 이름
    assert e["path"] == "/name" and e["details"] == {"type": ids["D900"]}
    assert hashes(bench) == h
    for bad in (" 앞공백", "뒤공백 ", "줄\n바꿈", "탭\t"):
        e = err(dup(bench, ids["D900"], bad, {"width": 950.0}))
        assert "유형 이름을 쓸 수 없다" in e["message"] and e["path"] == "/name"
    for bad in ("", "x" * 65):
        err(dup(bench, ids["D900"], bad, {"width": 950.0}), "SCHEMA_INVALID")
    ok(bench.run("family.register", {"family": "door.double", "name": "공용 이름"}))                         # 다른 패밀리의 유형과는 같아도 된다
    ok(dup(bench, ids["D900"], "공용 이름", {"width": 950.0}))
    assert hashes(bench) != h


def test_2_원본은_저작_유형만_분리된_가져온_유형은_거절한다(tmp_path):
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
        assert b.import_ifc("bad.ifc", "imp.dobim")["ok"] and b.env.engine("imp.dobim").st.el[ids["D900"]]["origin"] == "detached"
        h = hashes(b, "imp.dobim")
        err(dup(b, ids["D900"], "복제 시도", {"width": 950.0}, project="imp.dobim"), "ELEMENT_FROZEN")
        err(tset(b, ids["D900"], {"width": 950.0}, project="imp.dobim"), "ELEMENT_FROZEN")
        assert hashes(b, "imp.dobim") == h
        r = ok(dup(b, ids["D1000"], "가져온 뒤 복제", {"width": 1010.0}, project="imp.dobim"))                  # 저작 유형은 가져온 프로젝트에서도 복제된다
        assert b.env.engine("imp.dobim").st.el[r["type"]]["origin"] == "authored"
    finally:
        b.close()


def test_2_없는_유형_유형이_아닌_요소는_거절한다(bench):
    load(bench)
    err(dup(bench, F.W1, "벽", {}), "NOT_FOUND")
    err(dup(bench, "9" * 22, "없음", {}), "NOT_FOUND")
    err(tset(bench, F.W1, {"width": 1}), "NOT_FOUND")
    err(tset(bench, "9" * 22, {"width": 1}), "NOT_FOUND")


# ---------------------------------------------------------------- 2b. 같은 값 거절(근거)
def test_2_값이_원본과_모두_같으면_거절한다_내용_주소라_같은_유형은_하나다(bench):
    ids = load(bench)
    h = hashes(bench)
    e = err(dup(bench, ids["D900"], "D900 사본"))                                                              # values 를 주지 않으면 원본과 같다
    assert e["path"] == "/values" and e["details"] == {"type": ids["D900"]} and "같은 값의 유형(D900)" in e["message"] and "family.type.rename" in e["hint"]
    err(dup(bench, ids["D900"], "D900 사본", {}))
    err(dup(bench, ids["D900"], "D900 사본", {"width": 900.0}))                                                # 원본과 같은 값을 다시 주어도 같다
    err(dup(bench, ids["D900"], "D900 사본", {"width": 900}))                                                  # 900(정수)도 900.0 과 같은 값
    assert hashes(bench) == h


def test_2_값이_프로젝트의_다른_유형과_같아도_거절한다_카탈로그_load_의_reused_와_같은_뜻(bench):
    ids = load(bench)
    h = hashes(bench)
    e = err(dup(bench, ids["D900"], "D1000 사본", {"width": 1000.0, "fire_rating": "EI30", "is_external": True}))   # D1000 과 같은 값
    assert e["details"] == {"type": ids["D1000"]} and "D1000" in e["message"]
    assert hashes(bench) == h
    # 카탈로그 load 도 같은 값은 새 유형을 만들지 않고 기존 유형을 가리킨다: 두 명령이 같은 규칙으로 일관된다
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\nD1000 사본,1000,2100,EI30,yes\n", "family": "door.single", "types": ["D1000 사본"]}))
    assert r["loaded"][0]["status"] == "reused" and r["loaded"][0]["type"] == ids["D1000"]
    assert hashes(bench) == h


def test_2_복제_뒤에는_같은_값으로_다시_복제할_수_없다_이름만_바꾸는_길은_rename(bench):
    ids = load(bench)
    r = ok(dup(bench, ids["D900"], "D950", {"width": 950.0}))
    e = err(dup(bench, ids["D900"], "D950 또", {"width": 950.0}))
    assert e["details"] == {"type": r["type"]}
    ok(bench.run("family.type.rename", {"type": r["type"], "name": "D950 개정"}))


# ---------------------------------------------------------------- 2c. 값 검증(카탈로그 load 와 같은 규칙)
def test_2_값_검증_이름_종류_범위_제약은_카탈로그_load_와_같다(bench):
    ids = load(bench)
    h = hashes(bench)
    e = err(dup(bench, ids["D900"], "새", {"widht": 950.0}), "FAMILY_INVALID")                                  # 모르는 매개변수(비슷한 이름을 알려 준다)
    assert e["path"] == "/values/widht" and "width" in (e["hint"] or "")
    e = err(dup(bench, ids["D900"], "새", {"swing": "R"}), "FAMILY_INVALID")                                    # 인스턴스 매개변수는 유형 값이 아니다
    assert e["path"] == "/values/swing"
    err(dup(bench, ids["D900"], "새", {"width": "넓게"}), "FAMILY_INVALID")                                     # 종류(숫자) 불일치
    err(dup(bench, ids["D900"], "새", {"is_external": "yes"}), "FAMILY_INVALID")                                # 종류(참거짓) 불일치
    err(dup(bench, ids["D900"], "새", {"width": 50.0}), "FAMILY_INVALID")                                       # 범위 밖(카탈로그 list 가 D50 을 거절하는 값)
    err(dup(bench, ids["D900"], "새", {"width": 9000.0}), "FAMILY_INVALID")
    assert hashes(bench) == h
    lst = ok(bench.run("family.catalog.list", {"text": HDR + "\nD50,50,2100,NONE,no\n", "family": "door.single"}, project=None))
    assert lst["counts"]["invalid"] == 1                                                                        # 카탈로그도 같은 값을 거절한다
    ok(dup(bench, ids["D900"], "새", {"width": 1000.0}))                                                        # 범위 안은 된다
    ok(bench.run("family.catalog.load", {"text": HDR + "\n새2,1010,2100,NONE,no\n", "family": "door.single", "types": ["새2"]}))


def test_2_가져온_복제_유형의_단위는_내부_mm_도다(tmp_path):
    a, c = two_benches(tmp_path)
    try:
        ia = load(a)
        ok(dup(a, ia["D900"], "피트 3.5", {"width": 1066.8}))                                                    # 3.5ft = 1066.8mm
        ok(c.run("family.catalog.load", {"text": ",width##LENGTH##FEET\n피트 3.5,3.5\n", "family": "door.single", "types": ["피트 3.5"]}))
        assert types_of(a)["피트 3.5"]["type_values"]["width"] == types_of(c)["피트 3.5"]["type_values"]["width"] == 1066.8
    finally:
        a.close()
        c.close()


# ---------------------------------------------------------------- 2d. 실행 취소·dry_run
def test_2_한_번의_실행_취소_다시_하기_dry_run(bench):
    ids = load(bench)
    h = hashes(bench)
    rev = bench.hashes()["rev"]
    d = dup(bench, ids["D900"], "D950", {"width": 950.0}, dry_run=True)
    assert d["ok"] and d["dry_run"] is True and hashes(bench) == h and bench.hashes()["rev"] == rev            # dry_run 은 쓰지 않는다
    assert d["result"]["name"] == "D950"
    r = bench.run("family.type.duplicate", {"type": ids["D900"], "name": "D950", "values": {"width": 950.0}})
    assert r["ok"] and r["rev"] == rev + 1 and "D950" in types_of(bench)                                         # 로그 항목 하나
    ok(bench.run("history.undo", {}))
    assert hashes(bench) == h and "D950" not in types_of(bench)
    ok(bench.run("history.redo", {}))
    assert types_of(bench)["D950"]["type_values"]["width"] == 950.0
    assert ok(bench.run("model.validate", {}))["errors"] == 0


# ---------------------------------------------------------------- 3. 새 유형이 카탈로그·일람표·IFC 에 나타난다
def test_3_새_유형이_카탈로그_내보내기_일람표_IFC_유형_이름에_나타난다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        place(b, ids["D900"])
        r = ok(dup(b, ids["D900"], "현관 950", {"width": 950.0}))
        place(b, r["type"], FID2, 2500)                                                                        # 새 유형으로 인스턴스를 배치할 수 있다
        fields = {"category": "doors", "fields": ["name", "type", "width"]}
        s = json.dumps(ok(b.run("schedule.table", fields)), ensure_ascii=False)
        assert "현관 950" in s and "D900" in s                                                                  # 일람표 유형 열
        f = ifcopenshell.open(str(b.export("r4.ifc")))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["D1000", "D1200", "D900", "현관 950"]        # IFC4 유형 Name
        assert b.destructive("ifc.export", {"path": "r2.ifc", "schema": "IFC2X3"})["ok"]
        f2 = ifcopenshell.open(str(tmp_path / "r2.ifc"))
        assert sorted(e.Name for e in f2.by_type("IfcDoorStyle")) == ["D1000", "D1200", "D900", "현관 950"]    # IFC2X3 유형 Name
        assert b.destructive("family.catalog.export", {"family": "door.single", "path": "c.txt", "overwrite": True})["ok"]
        rows = [l.split(",")[0] for l in (b.ws / "c.txt").read_bytes().decode("utf-8").split("\r\n")[1:] if l]
        assert rows == ["D900", "D1000", "D1200", "현관 950"]                                                   # 카탈로그 내보내기(자연 순서)
        ok(b.run("family.catalog.load", {"catalog": "c.txt", "family": "door.single", "types": ["현관 950"]}))     # 내보낸 표를 다시 읽으면 unchanged
    finally:
        b.close()


def test_3_IFC_왕복_복제한_유형은_저작으로_돌아오고_해시가_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        place(b, ids["D900"])
        r = ok(dup(b, ids["D900"], "현관 950", {"width": 950.0}))
        place(b, r["type"], FID2, 2500)
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        imp = b.import_ifc("e1.ifc", "imp.dobim")
        assert imp["ok"] and imp["result"]["elements"]["foreign"] == 0 and imp["result"]["elements"]["detached"] == 0 and imp["result"]["warnings"] == [], imp
        assert S.trip(b.hashes("imp.dobim")) == h0
        assert b.env.engine("imp.dobim").st.el[r["type"]]["origin"] == "authored"
        assert b.export("e2.ifc", "imp.dobim").read_bytes() == e1.read_bytes()                                 # 내보내기 -> 가져오기 -> 내보내기 바이트 같음
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        ok(dup(b, r["type"], "가져온 뒤 복제", {"width": 960.0}, project="imp.dobim"))                          # 가져온 프로젝트에서도 복제한다
    finally:
        b.close()


# ---------------------------------------------------------------- 4. family.type.set
def test_4_값_편집은_처음부터_그_값으로_만든_같은_id_유형에_배치한_것과_같다(tmp_path):
    a, c = two_benches(tmp_path)
    try:
        ia = load(a, ["D900", "D1200"])
        place(a, ia["D900"])
        place(a, ia["D900"], FID2, 2500)
        r = ok(tset(a, ia["D900"], {"width": 1100.0, "fire_rating": "EI30"}))
        assert r["type"] == ia["D900"] and r["name"] == "D900" and r["instances"] == {"count": 2, "ids": [FID, FID2]}
        assert r["changed"] == {"fire_rating": {"from": "NONE", "to": "EI30"}, "width": {"from": 900.0, "to": 1100.0}} and r["changed_total"] == 2
        # 처음부터 그 값으로: 같은 id(유형 id 는 내용 주소가 아니라 만든 때의 id 를 그대로 둔다)·같은 이름으로 만들고 배치한다
        ok(c.run("family.register", {"id": ia["D900"], "family": "door.single", "name": "D900",
                                      "type_values": {"width": 1100.0, "height": 2100.0, "fire_rating": "EI30", "is_external": False}}))
        load(c, ["D1200"])
        place(c, ia["D900"])
        place(c, ia["D900"], FID2, 2500)
        assert hashes(a) == hashes(c)                                                                          # 상태·파생·IFC 해시가 같다
        row = a.env.engine("p.dobim").st.el[FID]["params"]
        assert row["type"] == ia["D900"] and row["width"] == 1100.0
        assert ok(a.run("model.validate", {}))["errors"] == 0
        ps = lambda b: {p: {k: v for k, v in d.items() if k != "id"} for p, d in b.env.engine("p.dobim").ifc.get_psets(FID).items() if p != "DoBIM_Intent"}   # noqa: E731
        assert ps(a) == ps(c)                                                                                  # 인스턴스 속성도 같다
        tps = lambda b: b.env.engine("p.dobim").ifc.get_psets(ia["D900"])   # noqa: E731
        assert tps(a) == tps(c)                                                                                # 유형 속성도 같다
    finally:
        a.close()
        c.close()


def test_4_쓰는_인스턴스가_없는_유형도_고친다_유형_속성이_따라간다(tmp_path):
    a, c = two_benches(tmp_path)
    try:
        ia = load(a, ["D900"])
        ok(tset(a, ia["D900"], {"width": 1050.0}))
        ok(c.run("family.register", {"id": ia["D900"], "family": "door.single", "name": "D900",
                                      "type_values": {"width": 1050.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}}))
        assert hashes(a) == hashes(c)
        assert ok(tset(a, ia["D900"], {"fire_rating": "EI60"}))["instances"] == {"count": 0, "ids": []}
    finally:
        a.close()
        c.close()


def test_4_카탈로그_overwrite_와_같은_결과다(tmp_path):
    a, c = two_benches(tmp_path)
    try:
        ia = load(a, ["D900", "D1200"])
        ic = load(c, ["D900", "D1200"])
        place(a, ia["D900"])
        place(c, ic["D900"])
        ok(tset(a, ia["D900"], {"width": 1100.0, "height": 2200.0}))
        r = ok(c.run("family.catalog.load", {"text": HDR + "\nD900,1100,2200,NONE,no\n", "family": "door.single", "types": ["D900"], "on_exists": "overwrite"}))
        assert r["loaded"][0]["status"] == "overwritten"
        assert hashes(a) == hashes(c)                                                                          # 새 명령은 같은 경로를 값 하나 고치기에 맞게 열었을 뿐이다
    finally:
        a.close()
        c.close()


def test_4_값_검증은_복제와_같다_아무것도_바꾸지_않는다(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    h = hashes(bench)
    e = err(tset(bench, ids["D900"], {"widht": 1.0}), "FAMILY_INVALID")
    assert e["path"] == "/values/widht"
    err(tset(bench, ids["D900"], {"swing": "R"}), "FAMILY_INVALID")
    err(tset(bench, ids["D900"], {"width": 50.0}), "FAMILY_INVALID")
    err(tset(bench, ids["D900"], {"width": "넓게"}), "FAMILY_INVALID")
    err(bench.run("family.type.set", {"type": ids["D900"], "values": {}}), "SCHEMA_INVALID")                   # 바꿀 값이 없으면 스키마 오류
    assert hashes(bench) == h


def test_4_값이_지금과_같거나_다른_유형과_같으면_거절한다(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    h = hashes(bench)
    e = err(tset(bench, ids["D900"], {"width": 900.0}))
    assert e["path"] == "/values" and "지금과 같다" in e["message"]
    e = err(tset(bench, ids["D900"], {"width": 1000.0, "fire_rating": "EI30", "is_external": True}))          # D1000 과 같은 값이 된다
    assert e["details"] == {"type": ids["D1000"]} and "D1000" in e["message"]
    assert hashes(bench) == h
    ok(tset(bench, ids["D900"], {"width": 1000.0}))                                                            # 하나라도 다르면 된다


def test_4_호스트에_안_맞으면_인스턴스를_알리고_아무것도_바꾸지_않는다(bench):
    ids = load(bench, ["D900", "D1000"])
    ok(bench.run("wall.create", {"id": LOW, "level": F.LV1, "axis": [0, 8000, 5000, 8000], "thickness": 200, "height": 2400}))   # 낮은 벽(2400)
    place(bench, ids["D900"], FID, 2500, host=LOW)
    place(bench, ids["D900"], FID2, 5000)                                                                       # 정상 벽의 인스턴스도 있다
    h = hashes(bench)
    e = err(tset(bench, ids["D900"], {"height": 2800.0}))                                                      # 2800 높이는 낮은 벽(2400)에 안 맞는다
    assert e["details"]["instance"] == FID and e["message"].startswith(f"인스턴스 {FID}:") and e["path"] == "/elevation"
    assert hashes(bench) == h and types_of(bench)["D900"]["type_values"]["height"] == 2100.0                  # 정상 인스턴스도 유형도 그대로
    ok(tset(bench, ids["D900"], {"height": 2300.0}))                                                           # 맞는 값으로는 된다
    assert bench.env.engine("p.dobim").st.el[FID]["params"]["height"] == 2300.0


def test_4_한_번의_실행_취소_다시_하기_dry_run(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    h = hashes(bench)
    rev = bench.hashes()["rev"]
    d = tset(bench, ids["D900"], {"width": 1100.0}, dry_run=True)
    assert d["ok"] and d["dry_run"] is True and hashes(bench) == h and bench.hashes()["rev"] == rev
    r = bench.run("family.type.set", {"type": ids["D900"], "values": {"width": 1100.0}})
    assert r["ok"] and r["rev"] == rev + 1
    assert bench.env.engine("p.dobim").st.el[FID]["params"]["width"] == 1100.0
    ok(bench.run("history.undo", {}))                                                                          # 유형·인스턴스가 한 번에 돌아온다
    assert hashes(bench) == h and bench.env.engine("p.dobim").st.el[FID]["params"]["width"] == 900.0
    ok(bench.run("history.redo", {}))
    assert types_of(bench)["D900"]["type_values"]["width"] == 1100.0
    assert ok(bench.run("model.validate", {}))["errors"] == 0


def test_4_사용자가_따로_단_속성은_값을_바꾼_뒤에도_남는다(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    ok(bench.run("pset.set", {"id": FID, "pset": "Pset_Z", "prop": "P", "value": "유지"}))
    before = {k: v for k, v in bench.env.engine("p.dobim").ifc.get_psets(FID).items() if k != "Pset_Z"}
    ok(tset(bench, ids["D900"], {"width": 1100.0}))
    after = bench.env.engine("p.dobim").ifc.get_psets(FID)
    assert after["Pset_Z"]["P"] == "유지" and set(before) == set(after) - {"Pset_Z"}


def test_4_이름은_그대로_일람표_IFC_이름_카탈로그가_새_값을_따른다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        place(b, ids["D900"])
        ok(tset(b, ids["D900"], {"width": 1100.0}))
        f = ifcopenshell.open(str(b.export("r4.ifc")))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["D1000", "D1200", "D900"]
        assert b.destructive("family.catalog.export", {"family": "door.single", "path": "c.txt", "overwrite": True})["ok"]
        assert b"D900,NONE,50,2100,no,40,1100\r\n" in (b.ws / "c.txt").read_bytes()
        fields = {"category": "doors", "fields": ["name", "type", "width"]}
        assert "1100" in json.dumps(ok(b.run("schedule.table", fields)), ensure_ascii=False)
    finally:
        b.close()


def test_4_IFC4_IFC2X3_검증_오류_0_복제와_값_편집_뒤_왕복(tmp_path):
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
        place(b, ids["D900"])
        place(b, ids["D1000"], FID2, 2500)
        r = ok(dup(b, ids["D1000"], "현관 1050", {"width": 1050.0}))
        ok(tset(b, ids["D900"], {"width": 1100.0}))
        ok(b.run("family.set_type", {"id": FID2, "type": r["type"]}))                                          # 복제한 유형으로 인스턴스를 옮긴다
        f = ifcopenshell.open(str(b.export("d4.ifc")))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["D1000", "D1200", "D900", "현관 1050"] and errors(f) == []
        assert b.destructive("ifc.export", {"path": "d2.ifc", "schema": "IFC2X3"})["ok"]
        f2 = ifcopenshell.open(str(tmp_path / "d2.ifc"))
        assert sorted(e.Name for e in f2.by_type("IfcDoorStyle")) == ["D1000", "D1200", "D900", "현관 1050"] and errors(f2) == []
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        imp = b.import_ifc("e1.ifc", "imp.dobim")
        assert imp["ok"] and imp["result"]["elements"]["foreign"] == 0 and imp["result"]["elements"]["detached"] == 0 and imp["result"]["warnings"] == [], imp
        assert S.trip(b.hashes("imp.dobim")) == h0 and b.export("e2.ifc", "imp.dobim").read_bytes() == e1.read_bytes()
        ok(tset(b, ids["D900"], {"width": 1120.0}, project="imp.dobim"))                                       # 가져온 프로젝트에서도 값을 바꾼다
    finally:
        b.close()


def test_4_저장하고_다시_열어도_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ids = {x["name"]: x["type"] for x in ok(s.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D900", "D1000", "D1200"]}))["loaded"]}
        ok(s.run("family.place", {"id": FID, "type": ids["D900"], "host": F.W3, "offset": 5000}))
        new = ok(s.run("family.type.duplicate", {"type": ids["D1000"], "name": "현관", "values": {"width": 1010.0}}))["type"]
        ok(s.run("family.type.set", {"type": ids["D900"], "values": {"width": 1100.0}}))
        h = {k: v for k, v in s.eng.hashes().items() if k != "rev"}
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert {k: v for k, v in s.eng.hashes().items() if k != "rev"} == h
        assert ok(s.run("model.validate", {}))["errors"] == 0
        assert s.eng.st.el[new]["params"]["type_values"]["width"] == 1010.0 and s.eng.st.el[FID]["params"]["width"] == 1100.0
    finally:
        s.close()


# ---------------------------------------------------------------- 5. 쓰지 않은 프로젝트는 그대로
def test_5_새_명령을_쓰지_않으면_저장_IFC_바이트가_그대로다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b, ["D900", "D1000"])
        place(b, ids["D900"])
        h = hashes(b)
        x4 = b.export("a.ifc").read_bytes()
        assert b.destructive("ifc.export", {"path": "a2.ifc", "schema": "IFC2X3"})["ok"]
        x2 = (tmp_path / "a2.ifc").read_bytes()
        rev = b.hashes()["rev"]
        err(dup(b, ids["D900"], "D1000", {"width": 950.0}))                                                    # 거절만 한 것
        err(dup(b, ids["D900"], "같은 값"))
        err(tset(b, ids["D900"], {"width": 900.0}))
        err(tset(b, ids["D900"], {"width": 50.0}), "FAMILY_INVALID")
        assert b.hashes()["rev"] == rev and hashes(b) == h
        ok(dup(b, ids["D900"], "임시", {"width": 950.0}))
        ok(b.run("history.undo", {}))                                                                          # 복제했다가 되돌린 것
        ok(tset(b, ids["D900"], {"width": 1100.0}))
        ok(b.run("history.undo", {}))                                                                          # 값을 바꿨다가 되돌린 것
        assert hashes(b) == h and b.export("b.ifc").read_bytes() == x4
        assert b.destructive("ifc.export", {"path": "b2.ifc", "schema": "IFC2X3"})["ok"] and (tmp_path / "b2.ifc").read_bytes() == x2
    finally:
        b.close()


# ---------------------------------------------------------------- 6. 레지스트리·스키마
def test_6_레지스트리와_스키마():
    reg = registry.load()
    for n in ("family.type.duplicate", "family.type.set"):
        c = reg[n]
        assert c.examples and c.kind == "mutation" and c.risk == "write" and c.group == "family" and c.needs_project
        for ex in c.examples:
            c.args_model.model_validate(ex)
    assert reg["family.type.duplicate"].describe()["input_schema"]["required"] == ["type", "name"]
    assert reg["family.type.set"].describe()["input_schema"]["required"] == ["type", "values"]
    for bad in ({"type": "x", "name": "a"}, {"type": F.W1}, {"type": F.W1, "name": "a", "values": {"w": None}}, {"type": F.W1, "name": "a", "values": [1]}, {"type": F.W1, "name": "a", "z": 1}):
        with pytest.raises(Exception):
            reg["family.type.duplicate"].args_model.model_validate(bad)
    for bad in ({"type": F.W1}, {"type": F.W1, "values": {}}, {"type": F.W1, "values": {"w": float("nan")}}):
        with pytest.raises(Exception):
            reg["family.type.set"].args_model.model_validate(bad)


def test_6_예시가_성공한다(tmp_path):
    reg = registry.load()
    for name in ("family.type.duplicate", "family.type.set"):
        b = S.Bench(tmp_path / name)                                                                           # tools/parity.py 처럼 예시마다 새 프로젝트
        try:
            S.build_authored(b)
            ok(b.run("family.register", {"id": "0" * 21 + "2", "family": "door.single", "type_values": {"width": 1100.0}, "name": "D1100"}))   # tools/parity.py 의 준비와 같다
            for ex in reg[name].examples:
                r = b.run(name, ex)
                assert r["ok"], (name, r)
            assert ok(b.run("model.validate", {}))["errors"] == 0
        finally:
            b.close()


def test_6_동작_표에_올라_있다():
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    by = {a["id"]: a for a in acts}
    assert by["family.type.edit"]["commands"] == ["family.type.duplicate", "family.type.set"]
    assert by["family.type.manage"]["commands"] == ["family.type.rename", "family.type.delete"]                  # 이전 항목은 그대로
