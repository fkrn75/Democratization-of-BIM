# SPDX-License-Identifier: MPL-2.0
"""W2 마흔아홉 번째 PR(FAM-11 후속: 유형 카탈로그 내보내기·유형 이름 바꾸기·삭제).

1. 재현(이전 동작): 카탈로그는 읽는 길뿐이었다(프로젝트 유형을 표로 내보낼 수 없었다). 유형은 이름을 바꾸거나 쓰는 인스턴스를 옮기며 지울 방법이 없었다
2. 순수 쓰기 규칙(family/catalog.py): 자연 순서·십진 글자(지수 없음·끝의 0 제거)·머리글 종류·이름 규칙·왕복 확인
3. family.catalog.export: 바이트 고정(열·행 순서·단위·BOM·줄 끝)·파일 규칙·건너뜀·왕복(list·load 가 같은 값, 다른 프로젝트에서 같은 유형)·프로젝트 불변
4. family.type.rename: 이름 충돌 거절·IFC 유형 Name·일람표·카탈로그가 새 이름을 따름·한 번의 실행 취소
5. family.type.delete: 쓰는 인스턴스는 거절 또는 replace_with 로 바꿔 끼우기(처음부터 그 유형으로 배치한 것과 같음)·호스트에 안 맞으면 거절
6. IFC4·IFC2X3 검증 오류 0·왕복·쓰지 않은 프로젝트의 바이트 불변
7. 레지스트리·스키마·예시·동작 표
합성 데이터만 쓴다."""
import hashlib
import json
import random
import sys
from pathlib import Path

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import registry
from dobim_core.family import catalog as CAT
from dobim_core.family import evaluate as FE

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

HDR = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##,is_external##YESNO##"
DOORS = HDR + "\nD900,900,2100,NONE,no\nD1000,1000,2100,EI30,yes\nD1200,1200,2400,EI60,no\n"
# 내보내기 바이트(door.single, 밀리미터, UTF-8, CRLF): 열은 매개변수 이름 순, 행은 유형 이름의 자연 순서
GOLD_MM = ",fire_rating##OTHER##,frame_w##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,is_external##YESNO##,leaf_t##LENGTH##MILLIMETERS,width##LENGTH##MILLIMETERS\r\n" \
          "D900,NONE,50,2100,no,40,900\r\nD1000,EI30,50,2100,yes,40,1000\r\nD1200,EI60,50,2400,no,40,1200\r\n"
FID = "0" * 21 + "7"        # 문 인스턴스 id(IFC GlobalId 첫 글자는 0~3 만 유효하다)
FID2 = "0" * 21 + "8"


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


def tid_of(b, name, family="door.single", project="p.dobim"):
    eng = b.env.engine(project)
    return next(t for t in sorted(eng.st.by_kind["ftype"]) if eng.st.el[t]["params"]["name"] == name and eng.st.el[t]["family_id"] == family)


def load(b, types=("D900", "D1000", "D1200"), text=DOORS, family="door.single", project="p.dobim", **kw):
    r = ok(b.run("family.catalog.load", {"text": text, "family": family, "types": list(types), **kw}, project=project))
    return {x["name"]: x["type"] for x in r["loaded"]}


def exp(b, project="p.dobim", **kw):
    return b.destructive("family.catalog.export", {"family": "door.single", "path": "c.txt", "overwrite": True, **kw}, project)


def read(b, name="c.txt"):
    return (b.ws / name).read_bytes()


def place(b, tid, id_=FID, offset=5000, host=F.W3, **kw):
    return ok(b.run("family.place", {"id": id_, "type": tid, "host": host, "offset": offset, **kw}))


@pytest.fixture
def bench(tmp_path):
    b = S.Bench(tmp_path)
    S.build_authored(b)
    yield b
    b.close()


def rich_recipe():
    """door.single 에 각도·무차원 수·정수·문자 유형 매개변수를 더한 합성 레시피(머리글 종류를 모두 쓴다)."""
    data = json.loads((Path(F.__file__).parent / "family" / "library" / "door.single.json").read_text(encoding="utf-8"))
    data["id"] = "user.rich"
    data["params"].update({
        "tilt": {"kind": "type", "type": "number", "unit": "deg", "default": 15, "min": -90, "max": 90},
        "ratio": {"kind": "type", "type": "number", "unit": "none", "default": 1.5},
        "count": {"kind": "type", "type": "int", "default": 2},
        "note": {"kind": "type", "type": "text", "default": "기본"}})
    return data


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_이전에는_카탈로그를_읽는_길뿐이었고_유형을_바꾸는_길이_없었다(bench):
    reg = registry.load()
    assert {"family.catalog.list", "family.catalog.load"} <= set(reg)                                          # 읽기·불러오기는 이전 PR 부터
    ids = load(bench)
    place(bench, ids["D900"])
    e = err(bench.run("element.delete", {"id": ids["D900"]}))                                                  # 이전: 쓰는 인스턴스가 있으면 지울 수 없고
    assert "인스턴스" in e["message"]
    assert ok(bench.run("family.set_type", {"id": FID, "type": ids["D1000"]}))["from"] == ids["D900"]            # 인스턴스를 하나씩 옮긴 뒤에야 지울 수 있었다
    assert ok(bench.run("element.delete", {"id": ids["D900"]}))["deleted"] == [ids["D900"]]
    assert "D900" not in types_of(bench)                                                                       # (이름은 바꿀 방법이 아예 없었다)


def test_1_재현_불러온_유형을_다시_파일로_내보내는_길이_없었다_내보낸_파일은_list_가_같은_값으로_읽는다(bench):
    load(bench)
    ok(exp(bench))
    r = ok(bench.run("family.catalog.list", {"catalog": "c.txt", "family": "door.single"}, project=None))
    assert [(i["name"], i["values"]["width"]) for i in r["items"]] == [("D900", 900.0), ("D1000", 1000.0), ("D1200", 1200.0)]
    assert r["errors_total"] == 0


# ---------------------------------------------------------------- 2. 순수 쓰기 규칙
def test_2_이름의_자연_순서는_숫자_덩어리를_수로_비교한다():
    names = ["D1200", "D900", "d5", "D1000", "D01", "D1", "D", "문 10", "문 9", "A-2-10", "A-2-9", "D100x"]
    # 숫자 덩어리는 수로(D900 < D1000), 수가 같으면 글자 순(D01 < D1), 글자 덩어리는 코드 포인트 순(대문자 < 소문자 < 한글)
    assert sorted(names, key=CAT.nat_key) == ["A-2-9", "A-2-10", "D", "D01", "D1", "D100x", "D900", "D1000", "D1200", "d5", "문 9", "문 10"]
    assert sorted(reversed(names), key=CAT.nat_key) == sorted(names, key=CAT.nat_key)                          # 입력 순서와 무관(결정적)


@pytest.mark.parametrize("v, f, s", [
    (900.0, 1.0, "900"), (900.0, 1000.0, "0.9"), (1100.0, 1000.0, "1.1"), (25.4, 25.4, "1"), (-12.5, 1.0, "-12.5"),
    (0.0, 1.0, "0"), (-0.0, 1.0, "0"), (1e15, 1.0, "1000000000000000"), (1e-7, 1.0, "0.0000001"),
    (2100.0, 304.8, "6.889763779528"), (50.0, 10.0, "5"), (180.0, 57.29577951308232, "3.14159265359")])
def test_2_길이_글자는_지수가_없고_끝의_0이_없고_읽으면_같은_값이다(v, f, s):
    t = CAT.dim_text(v, f)
    assert t == s, (t, s)
    assert CAT.scale_dim(f, t) == v and "e" not in t.lower()


def test_2_소수_9자리_넘는_값은_읽기가_반올림하는_가장_가까운_글자로_쓴다():
    t = CAT.dim_text(333.3333333333333, 1.0)
    assert t == "333.333333333" and CAT.scale_dim(1.0, t) == 333.333333333 != 333.3333333333333


def test_2_길이_글자_무작위_왕복_모든_단위():
    rnd = random.Random(49)
    factors = [1.0, 10.0, 1000.0, 25.4, 304.8, 57.29577951308232, 180 / 3.141592653589793]
    for _ in range(600):
        f = rnd.choice(factors)
        v = round(rnd.uniform(-5e4, 5e4), rnd.choice([0, 1, 3, 6, 9]))
        t = CAT.dim_text(v, f)
        assert t is not None and CAT.scale_dim(f, t) == v, (v, f, t)
        assert len(t) <= CAT.NUM_CHARS_MAX and "e" not in t.lower()


def test_2_종류별_값_글자와_머리글():
    assert CAT.value_text("NUMBER", None, 1.5) == "1.5" and CAT.value_text("NUMBER", None, 100.0) == "100" and CAT.value_text("NUMBER", None, 1e-7) == "0.0000001"
    assert CAT.value_text("INTEGER", None, 7) == "7" and CAT.value_text("YESNO", None, True) == "yes" and CAT.value_text("YESNO", None, False) == "no"
    assert CAT.value_text("OTHER", None, "EI30") == "EI30"
    assert CAT.value_text("NUMBER", None, 1e-40) is None                                                       # 40자를 넘는 칸은 쓸 수 없다
    r, _ = FE.load_recipe(rich_recipe())
    heads = {k: CAT.header_of(k, r.params[k], "METERS", "RADIANS") for k, p in r.params.items() if p.kind == "type"}
    assert heads["width"] == ("width##LENGTH##METERS", "LENGTH", "METERS") and heads["tilt"] == ("tilt##ANGLE##RADIANS", "ANGLE", "RADIANS")
    assert heads["ratio"][0] == "ratio##NUMBER##" and heads["count"][0] == "count##INTEGER##" and heads["is_external"][0] == "is_external##YESNO##"
    assert heads["note"][0] == "note##OTHER##" and heads["fire_rating"][0] == "fire_rating##OTHER##"          # 문자·열거는 Revit 과 같은 OTHER


def test_2_이름_규칙():
    assert CAT.name_problem("D900") is None and CAT.name_problem("문 한글, 따옴표 \"x\"") is None and CAT.name_problem("x" * 64) is None
    for bad in ("", " x", "x ", "x" * 65, "줄\n바꿈", "탭\t"):
        assert CAT.name_problem(bad), bad


def test_2_내보내기_텍스트_바이트_고정_모든_종류():
    r, _ = FE.load_recipe(rich_recipe())
    rows = [("A, \"큰\"", {"width": 937.5, "note": "한 줄\n두 줄", "tilt": 30, "count": 7}), ("D10", {}), ("D9", {"width": 1000.0, "is_external": True})]
    text, cols, skipped, lossy = CAT.export_text(r, rows, length_unit="METERS", angle_unit="DEGREES", newline="lf")
    assert text == (",count##INTEGER##,fire_rating##OTHER##,frame_w##LENGTH##METERS,height##LENGTH##METERS,is_external##YESNO##,leaf_t##LENGTH##METERS,note##OTHER##,ratio##NUMBER##,tilt##ANGLE##DEGREES,width##LENGTH##METERS\n"
                    "\"A, \"\"큰\"\"\",7,NONE,0.05,2.1,no,0.04,\"한 줄\n두 줄\",1.5,30,0.9375\n"
                    "D9,2,NONE,0.05,2.1,yes,0.04,기본,1.5,15,1\n"
                    "D10,2,NONE,0.05,2.1,no,0.04,기본,1.5,15,0.9\n")
    assert skipped == [] and lossy == [] and [c["name"] for c in cols] == sorted(c["name"] for c in cols)
    assert cols[0] == {"name": "count", "kind": "INTEGER"} and {"name": "width", "kind": "LENGTH", "unit": "METERS"} in cols
    text2, _, _, _ = CAT.export_text(r, rows, length_unit="METERS", angle_unit="DEGREES", newline="crlf")
    assert text2.count("\r\n") == 4 and "\r\n" not in text and text2.replace("\r\n", "\n") == text            # 줄 끝만 다르다(따옴표 안의 줄바꿈은 그대로)


def test_2_쓸_수_없는_이름은_건너뛰고_값이_다시_읽어_달라지는_유형은_lossy_다():
    r, _ = FE.load_recipe(rich_recipe())
    rows = [("ok", {}), (" 앞공백", {}), ("x" * 65, {}), ("값이 길다", {"ratio": 1e-40}), ("소수 많음", {"width": 1111.1111111111}),
            ("문자 앞공백", {"note": " 앞"}), ("빈 문자", {"note": ""}), ("나쁜 값", {"width": "문자"})]
    text, cols, skipped, lossy = CAT.export_text(r, rows)
    assert {s["name"]: s["code"] for s in skipped} == {" 앞공백": "name_unwritable", "x" * 39 + "…": "name_unwritable",     # 이름은 40자로 줄여 싣는다
                                                      "값이 길다": "value_unwritable", "나쁜 값": "invalid_values"}
    assert [row.name for row in CAT.parse(text).rows] == ["ok", "문자 앞공백", "빈 문자", "소수 많음"]            # 쓴 행은 건너뛴 행을 뺀 나머지
    assert sorted(lossy) == ["문자 앞공백", "빈 문자", "소수 많음"]                                              # 소수 9자리 넘음·문자 앞공백(읽기가 뗀다)·빈 문자(기본값이 된다)
    assert "ok" not in lossy


# ---------------------------------------------------------------- 3. family.catalog.export
def test_3_바이트_고정_밀리미터_UTF8_CRLF(bench):
    load(bench)
    r = ok(exp(bench))
    assert read(bench) == GOLD_MM.encode("utf-8")
    assert r["bytes"] == len(GOLD_MM.encode("utf-8")) and r["sha256"] == hashlib.sha256(GOLD_MM.encode("utf-8")).hexdigest()
    assert r["counts"] == {"types": 3, "skipped": 0, "lossy": 0} and r["encoding"] == "utf-8" and r["newline"] == "crlf" and r["path"] == "c.txt"
    assert r["family"] == {"id": "door.single", "name": "외여닫이문"} and r["columns_total"] == 6 and r["snapshot"] is None
    assert [c["name"] for c in r["columns"]] == ["fire_rating", "frame_w", "height", "is_external", "leaf_t", "width"]
    assert r["columns"][1] == {"name": "frame_w", "kind": "LENGTH", "unit": "MILLIMETERS"} and r["columns"][0] == {"name": "fire_rating", "kind": "OTHER"}


def test_3_BOM_LF_단위_선택은_바이트_하나로_정해진다(bench):
    load(bench)
    ok(exp(bench, unit="METERS", bom=True, newline="lf"))
    assert read(bench) == ("﻿,fire_rating##OTHER##,frame_w##LENGTH##METERS,height##LENGTH##METERS,is_external##YESNO##,leaf_t##LENGTH##METERS,width##LENGTH##METERS\n"
                           "D900,NONE,0.05,2.1,no,0.04,0.9\nD1000,EI30,0.05,2.1,yes,0.04,1\nD1200,EI60,0.05,2.4,no,0.04,1.2\n").encode("utf-8")
    ok(exp(bench, unit="CENTIMETERS"))
    assert b"D900,NONE,5,210,no,4,90\r\n" in read(bench) and b"width##LENGTH##CENTIMETERS" in read(bench)
    ok(exp(bench, unit="INCHES"))
    assert b"D900,NONE,1.968503937,82.67716535433,no,1.5748031496,35.43307086614\r\n" in read(bench)
    ok(exp(bench, unit="FEET"))
    assert b"D1000,EI30,0.16404199475,6.889763779528,yes,0.1312335958,3.280839895013\r\n" in read(bench)
    assert read(bench).startswith(b",fire_rating##OTHER##,frame_w##LENGTH##FEET,")


def test_3_내보낸_바이트는_같은_입력이면_세션_저장_다시_열기와_무관하게_같다(tmp_path):
    def export_to(s, name):
        a = {"family": "door.single", "path": name}
        return ok(s.run("family.catalog.export", a, confirm=err(s.run("family.catalog.export", a), "CONFIRM_REQUIRED")["details"]["confirm_token"]))
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D1200", "D900", "D1000"]}))
        export_to(s, "x.txt")
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        export_to(s, "y.txt")
    finally:
        s.close()
    assert (tmp_path / "x.txt").read_bytes() == (tmp_path / "y.txt").read_bytes() == GOLD_MM.encode("utf-8")   # 저장은 키를 정렬해 올려도 열 순서가 같다


def test_3_유형_고르기와_행_순서(bench):
    load(bench)
    ok(bench.run("family.register", {"family": "door.single", "name": "D50", "type_values": {"width": 700.0}}))
    ok(exp(bench))
    names = [l.split(",")[0] for l in read(bench).decode().split("\r\n")[1:] if l]
    assert names == ["D50", "D900", "D1000", "D1200"]                                                          # 자연 순서: 수로 비교
    r = ok(exp(bench, types=["D1200", "D900"]))
    assert [l.split(",")[0] for l in read(bench).decode().split("\r\n")[1:] if l] == ["D900", "D1200"] and r["counts"]["types"] == 2   # 고른 순서와 무관
    before = read(bench)
    e = err(exp(bench, types=["D900", "없는유형", "또없는"]), "NOT_FOUND")
    assert e["details"] == {"missing": ["또없는", "없는유형"], "total": 2} and e["path"] == "/types"
    assert read(bench) == before                                                                               # 거절하면 파일을 건드리지 않는다


def test_3_프로젝트는_바뀌지_않는다_이력_해시_IFC(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        place(b, ids["D900"])
        h, rev = hashes(b), b.hashes()["rev"]
        x4 = b.export("a.ifc").read_bytes()
        log = ok(b.run("history.list", {"limit": 5}))
        ok(exp(b))
        ok(exp(b, unit="FEET", bom=True))
        assert hashes(b) == h and b.hashes()["rev"] == rev and b.export("b.ifc").read_bytes() == x4
        assert ok(b.run("history.list", {"limit": 5})) == log                                                   # 이력에 남지 않는다
    finally:
        b.close()


def test_3_파일_규칙_확장자_작업폴더_덮어쓰기_스냅숏(bench):
    load(bench)
    for bad in ("c.ifc", "c.json", "c", "../escape.txt", ".dobim-snapshots/c.txt", "c.dobim", "c.txt-wal"):
        e = bench.run("family.catalog.export", {"family": "door.single", "path": bad})
        assert not e["ok"] and e["error"]["code"] == "PATH_DENIED", (bad, e)
    (bench.ws / "sub").mkdir()
    e = bench.run("family.catalog.export", {"family": "door.single", "path": "sub"})
    assert e["error"]["code"] == "PATH_DENIED"
    ok(bench.destructive("family.catalog.export", {"family": "door.single", "path": "new.csv"}))                 # .csv 도 된다
    assert (bench.ws / "new.csv").read_bytes() == GOLD_MM.encode("utf-8")
    e = err(bench.run("family.catalog.export", {"family": "door.single", "path": "new.csv"}), "FILE_EXISTS")     # 기존 파일은 overwrite 없이는 거절(미리보기 단계에서)
    assert "overwrite" in e["hint"]
    (bench.ws / "new.csv").write_bytes(b"old")
    r = ok(bench.destructive("family.catalog.export", {"family": "door.single", "path": "new.csv", "overwrite": True, "unit": "METERS"}))
    assert r["snapshot"] and (bench.ws / r["snapshot"]).read_bytes() == b"old"                                  # 덮어쓰기 전에 스냅숏
    assert (bench.ws / "new.csv").read_bytes() != b"old"
    pv = err(bench.run("family.catalog.export", {"family": "door.single", "path": "pv.txt"}), "CONFIRM_REQUIRED")["details"]["preview"]
    assert pv == {"will_write": "pv.txt", "family": "door.single", "overwrites": False, "snapshot_before_overwrite": False}
    assert not (bench.ws / "pv.txt").exists()
    dr = bench.run("family.catalog.export", {"family": "door.single", "path": "pv.txt"}, dry_run=True)
    assert dr["error"]["code"] == "CONFIRM_REQUIRED" and not (bench.ws / "pv.txt").exists()                     # dry_run 도 쓰지 않는다


def test_3_거절_사유_유형_없음_중복_이름_전부_건너뜀(bench):
    err(exp(bench), "NOT_FOUND")                                                                               # 그 패밀리의 유형이 프로젝트에 없다
    load(bench)
    twin = ok(bench.run("family.register", {"family": "door.single", "name": "D900", "type_values": {"width": 905.0}}))["id"]   # 같은 이름의 둘째 유형
    e = err(exp(bench))
    assert e["details"] == {"duplicates": ["D900"], "total": 1} and "family.type.rename" in e["hint"]
    ok(exp(bench, types=["D1000", "D1200"]))                                                                   # 겹치는 이름을 빼면 된다
    err(exp(bench, types=["D900"]))                                                                            # 고른 이름이 겹치면 거절
    ok(bench.run("family.type.rename", {"type": twin, "name": "D905"}))                                        # 이름을 바꾸면 내보낼 수 있다
    assert ok(exp(bench))["counts"]["types"] == 4


def test_3_이름이_쓸_수_없는_유형은_건너뛰고_알린다(bench):
    load(bench, ["D900"])
    ok(bench.run("family.register", {"family": "door.single", "name": " 앞공백", "type_values": {"width": 910.0}}))
    ok(bench.run("family.register", {"family": "door.single", "name": "x" * 64, "type_values": {"width": 920.0}}))
    r = ok(exp(bench))
    assert r["counts"] == {"types": 2, "skipped": 1, "lossy": 0} and r["skipped"][0]["code"] == "name_unwritable"
    assert [l.split(",")[0] for l in read(bench).decode().split("\r\n")[1:] if l] == ["D900", "x" * 64]
    e = err(exp(bench, types=[" 앞공백"]))
    assert e["details"]["skipped"][0]["code"] == "name_unwritable"                                              # 쓸 수 있는 유형이 하나도 없으면 거절


def test_3_다른_레시피로_올라온_유형은_건너뛴다(bench):
    load(bench)
    rec = json.loads((Path(F.__file__).parent / "family" / "library" / "door.single.json").read_text(encoding="utf-8"))
    rec["version"] += 1                                                                                        # 같은 id·다른 version
    ok(bench.run("family.register", {"recipe": rec, "name": "버전다름", "type_values": {"width": 700.0}}))
    r = ok(exp(bench))                                                                                         # 가장 높은 version 의 열을 따른다
    assert [l.split(",")[0] for l in read(bench).decode().split("\r\n")[1:] if l] == ["버전다름"]
    assert r["counts"] == {"types": 1, "skipped": 3, "lossy": 0} and {s["code"] for s in r["skipped"]} == {"other_recipe"}
    assert sorted(s["name"] for s in r["skipped"]) == ["D1000", "D1200", "D900"]


def test_3_값을_다시_읽어_달라지면_lossy_로_알리고_경고한다(bench):
    rec = rich_recipe()
    ok(bench.run("family.register", {"recipe": rec, "name": "정확", "type_values": {"width": 937.5, "note": "문 A", "tilt": 30.0}}))
    ok(bench.run("family.register", {"recipe": rec, "name": "소수많음", "type_values": {"width": 1111.1111111111}}))
    ok(bench.run("family.register", {"recipe": rec, "name": "앞공백", "type_values": {"width": 800.0, "note": " 앞"}}))
    b = bench.destructive("family.catalog.export", {"family": "user.rich", "path": "rich.txt", "unit": "METERS"})
    r = ok(b)
    assert r["counts"] == {"types": 3, "skipped": 0, "lossy": 2} and sorted(r["lossy"]) == ["소수많음", "앞공백"]
    assert b["warnings"] and "다시 읽으면 값이 달라진다" in b["warnings"][0]
    t = (bench.ws / "rich.txt").read_text(encoding="utf-8")
    assert t.splitlines()[0] == ",count##INTEGER##,fire_rating##OTHER##,frame_w##LENGTH##METERS,height##LENGTH##METERS,is_external##YESNO##,leaf_t##LENGTH##METERS,note##OTHER##,ratio##NUMBER##,tilt##ANGLE##DEGREES,width##LENGTH##METERS"
    assert "정확,2,NONE,0.05,2.1,no,0.04,문 A,1.5,30,0.9375" in t


@pytest.mark.parametrize("unit", ["MILLIMETERS", "CENTIMETERS", "METERS", "INCHES", "FEET"])
def test_3_왕복_내보낸_표를_list_load_가_같은_값으로_읽는다(bench, unit):
    load(bench)
    ok(bench.run("family.register", {"family": "door.single", "name": "홀수", "type_values": {"width": 937.5, "height": 2031.25, "frame_w": 60.0, "leaf_t": 45.5, "is_external": True, "fire_rating": "EI60"}}))
    r = ok(exp(bench, unit=unit))
    assert r["counts"] == {"types": 4, "skipped": 0, "lossy": 0} and r["unit"] == unit
    lst = ok(bench.run("family.catalog.list", {"catalog": "c.txt", "family": "door.single"}, project=None))
    assert lst["errors_total"] == 0 and lst["counts"] == {"types": 4, "valid": 4, "invalid": 0}
    have = types_of(bench)
    rec, _ = FE.load_recipe(have["D900"]["recipe"])
    for it in lst["items"]:                                                                                    # 내보낸 표를 list 가 읽은 값 == 프로젝트의 유형 값(모든 열)
        assert FE.canon(FE.resolve_values(rec, it["values"], None)[0]) == FE.canon(have[it["name"]]["type_values"]), it["name"]
        assert set(it["values"]) == set(have[it["name"]]["type_values"])                                       # 모든 유형 매개변수 칸을 채운다
    h = hashes(bench)
    loaded = ok(bench.run("family.catalog.load", {"catalog": "c.txt", "family": "door.single", "types": ["D900", "D1000", "D1200", "홀수"]}))
    assert loaded["counts"]["unchanged"] == 4 and hashes(bench) == h                                           # load 가 모두 unchanged: 아무것도 쓰지 않는다


def test_3_왕복_다른_프로젝트에서_불러오면_같은_유형이_된다(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        for b in (a, c):
            S.build_authored(b)
        load(a, ["D900", "D1000", "D1200"])
        ok(exp(a, unit="INCHES", bom=True, newline="lf"))
        (c.ws / "c.txt").write_bytes((a.ws / "c.txt").read_bytes())
        r = ok(c.run("family.catalog.load", {"catalog": "c.txt", "family": "door.single", "types": ["D900", "D1000", "D1200"]}))
        assert r["counts"]["created"] == 3
        assert hashes(c) == hashes(a)                                                                          # 이름·값·id·IFC 까지 같다
        assert {n: p["type_values"] for n, p in types_of(a).items()} == {n: p["type_values"] for n, p in types_of(c).items()}
        ok(exp(c))
        ok(exp(a))
        assert read(a) == read(c) == GOLD_MM.encode("utf-8")                                                    # 단위·BOM·줄 끝이 달라도 같은 유형은 기본 형식으로 같은 바이트
    finally:
        a.close()
        c.close()


def test_3_왕복_Revit_모양_카탈로그를_읽어_정규화해_내보낸다(bench):
    revit = ",Width##LENGTH##FEET,HEIGHT##LENGTH##INCHES,Fire Rating##OTHER##,is-external##YESNO##\nA3ft,3,84,EI30,YES\nB3.5ft,3.5,80,NONE,no\n"
    ok(bench.run("family.catalog.load", {"text": revit, "family": "door.single", "types": ["A3ft", "B3.5ft"]}))
    ok(exp(bench))                                                                                             # 대소문자·공백·하이픈이 다른 열 이름·피트·인치가 정규 형식(밀리미터)이 된다
    assert read(bench) == (",fire_rating##OTHER##,frame_w##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,is_external##YESNO##,leaf_t##LENGTH##MILLIMETERS,width##LENGTH##MILLIMETERS\r\n"
                           "A3ft,EI30,50,2133.6,yes,40,914.4\r\nB3.5ft,NONE,50,2032,no,40,1066.8\r\n").encode("utf-8")
    assert [x["status"] for x in ok(bench.run("family.catalog.load", {"catalog": "c.txt", "family": "door.single", "types": ["A3ft", "B3.5ft"]}))["loaded"]] == ["unchanged"] * 2


def test_3_큰_카탈로그_200개도_왕복이_같다(bench):
    rows = "".join(f"유형 {i:03d},{600 + i * 3.5},{2000 + i}\n" for i in range(200))
    text = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS\n" + rows
    names = [f"유형 {i:03d}" for i in range(200)]
    for k in range(2):
        ok(bench.run("family.catalog.load", {"text": text, "family": "door.single", "types": names[k * 100:(k + 1) * 100]}))
    r = ok(exp(bench, unit="FEET"))
    assert r["counts"] == {"types": 200, "skipped": 0, "lossy": 0} and r["bytes"] == len(read(bench)) < CAT.MAX_BYTES
    assert len(json.dumps(r, ensure_ascii=False).encode("utf-8")) < 6000
    h = hashes(bench)
    ok(bench.run("family.catalog.load", {"catalog": "c.txt", "family": "door.single", "types": names[:100]}))
    ok(bench.run("family.catalog.load", {"catalog": "c.txt", "family": "door.single", "types": names[100:]}))
    assert hashes(bench) == h                                                                                  # 전부 unchanged


# ---------------------------------------------------------------- 4. family.type.rename
def test_4_이름_바꾸기는_요소_행의_이름_하나만_바꾼다(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    before = {k: dict(v) for k, v in bench.env.engine("p.dobim").st.el.items()}
    r = ok(bench.run("family.type.rename", {"type": ids["D900"], "name": "현관 900"}))
    assert r == {"type": ids["D900"], "name": "현관 900", "from": "D900"}
    after = bench.env.engine("p.dobim").st.el
    assert [k for k in after if after[k] != before[k]] == [ids["D900"]]                                         # 바뀐 행은 그 유형 하나
    assert {k: v for k, v in after[ids["D900"]]["params"].items() if k != "name"} == {k: v for k, v in before[ids["D900"]]["params"].items() if k != "name"}
    assert list(bench.env.engine("p.dobim").st.out[("of_type", FID)]) == [ids["D900"]]                          # 인스턴스 관계는 그대로(유형 id 가 그대로)
    assert types_of(bench)["현관 900"]["type_values"]["width"] == 900.0 and "D900" not in types_of(bench)


def test_4_같은_패밀리의_다른_유형과_이름이_겹치면_거절하고_다른_패밀리는_괜찮다(bench):
    ids = load(bench)
    h = hashes(bench)
    e = err(bench.run("family.type.rename", {"type": ids["D900"], "name": "D1000"}))
    assert e["path"] == "/name" and e["details"] == {"type": ids["D1000"]} and "이미 있다" in e["message"]
    assert hashes(bench) == h
    err(bench.run("family.type.rename", {"type": ids["D900"], "name": "D900"}))                                  # 지금과 같은 이름
    ok(bench.run("family.register", {"family": "door.double", "name": "공용 이름"}))                             # 다른 패밀리의 유형과는 같아도 된다
    ok(bench.run("family.type.rename", {"type": ids["D900"], "name": "공용 이름"}))
    err(bench.run("family.type.rename", {"type": ids["D1000"], "name": "공용 이름"}))                            # 이제 같은 패밀리에 있다


def test_4_이름_규칙_카탈로그가_읽는_이름만(bench):
    ids = load(bench)
    for bad in (" 앞공백", "뒤공백 ", "줄\n바꿈", "탭\t"):
        e = err(bench.run("family.type.rename", {"type": ids["D900"], "name": bad}))
        assert "유형 이름을 쓸 수 없다" in e["message"] and e["path"] == "/name"
    for bad in ("", "x" * 65):
        err(bench.run("family.type.rename", {"type": ids["D900"], "name": bad}), "SCHEMA_INVALID")
    err(bench.run("family.type.rename", {"type": F.W1, "name": "벽"}), "NOT_FOUND")                               # 유형이 아닌 요소
    err(bench.run("family.type.rename", {"type": "9" * 22, "name": "없음"}), "NOT_FOUND")


def test_4_한_번의_실행_취소_다시_하기_dry_run(bench):
    ids = load(bench)
    h = hashes(bench)
    rev = bench.hashes()["rev"]
    dr = bench.run("family.type.rename", {"type": ids["D900"], "name": "임시"}, dry_run=True)
    assert dr["ok"] and dr["dry_run"] is True and hashes(bench) == h and bench.hashes()["rev"] == rev          # dry_run 은 쓰지 않는다
    ok(bench.run("family.type.rename", {"type": ids["D900"], "name": "임시"}))
    assert bench.hashes()["rev"] == rev + 1 and hashes(bench) != h
    ok(bench.run("history.undo", {}))
    assert hashes(bench) == h and "D900" in types_of(bench)                                                    # 한 번에 되돌린다
    ok(bench.run("history.redo", {}))
    assert "임시" in types_of(bench) and "D900" not in types_of(bench)


def test_4_일람표_IFC_유형_이름_카탈로그가_새_이름을_따른다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        place(b, ids["D900"])
        fields = {"category": "doors", "fields": ["name", "type", "width"]}
        s0 = json.dumps(ok(b.run("schedule.table", fields)), ensure_ascii=False)
        assert "D900" in s0
        ok(b.run("family.type.rename", {"type": ids["D900"], "name": "현관 900"}))
        s1 = json.dumps(ok(b.run("schedule.table", fields)), ensure_ascii=False)
        assert "현관 900" in s1 and "D900" not in s1 and s0.replace("D900", "현관 900") == s1                   # 일람표의 유형 열만 바뀐다
        f = ifcopenshell.open(str(b.export("r4.ifc")))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["D1000", "D1200", "현관 900"]                 # IFC4 유형 Name
        assert b.run("schedule.table", fields)["ok"]
        r = b.destructive("ifc.export", {"path": "r2.ifc", "schema": "IFC2X3"})
        assert r["ok"], r
        f2 = ifcopenshell.open(str(tmp_path / "r2.ifc"))
        assert sorted(e.Name for e in f2.by_type("IfcDoorStyle")) == ["D1000", "D1200", "현관 900"]               # IFC2X3 유형 Name
        ok(exp(b))
        assert read(b).decode().split("\r\n")[1:4] == ["D1000,EI30,50,2100,yes,40,1000", "D1200,EI60,50,2400,no,40,1200", "현관 900,NONE,50,2100,no,40,900"]   # 카탈로그 내보내기
        r2 = ok(b.run("family.catalog.load", {"catalog": "c.txt", "family": "door.single", "types": ["현관 900", "D1000", "D1200"]}))
        assert [x["status"] for x in r2["loaded"]] == ["unchanged"] * 3                                         # 새 이름으로 찾는다
        r3 = ok(b.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D900"]}))
        assert [(x["status"], x["as"]) for x in r3["loaded"]] == [("reused", "현관 900")]                        # 옛 이름은 값이 같은 다른 이름 유형(reused)
    finally:
        b.close()


def test_4_IFC_왕복_이름을_바꾼_유형은_저작으로_돌아오고_해시가_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        place(b, ids["D900"])
        ok(b.run("family.type.rename", {"type": ids["D900"], "name": "현관 900"}))
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        r = b.import_ifc("e1.ifc", "imp.dobim")
        assert r["ok"] and r["result"]["elements"]["foreign"] == 0 and r["result"]["elements"]["detached"] == 0 and r["result"]["warnings"] == [], r
        assert S.trip(b.hashes("imp.dobim")) == h0
        assert b.env.engine("imp.dobim").st.el[ids["D900"]]["origin"] == "authored" and types_of(b, "imp.dobim")["현관 900"]["type_values"]["width"] == 900.0
        assert b.export("e2.ifc", "imp.dobim").read_bytes() == e1.read_bytes()                                  # 내보내기 -> 가져오기 -> 내보내기 바이트 같음
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        ok(b.run("family.type.rename", {"type": ids["D900"], "name": "가져온 뒤 개정"}, project="imp.dobim"))      # 가져온 프로젝트에서도 바꿀 수 있다
    finally:
        b.close()


def test_4_분리된_가져온_유형은_이름을_바꾸지_않는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = load(b)
        place(b, ids["D900"])
        b.export("src.ifc")
        f = ifcopenshell.open(str(tmp_path / "src.ifc"))
        [e for e in f.by_type("IfcDoorType") if e.Name == "D900"][0].Name = "외부에서 바꾼 이름"                   # 외부 도구가 이름만 바꾸면 그 유형은 분리된다
        f.write(str(tmp_path / "bad.ifc"))
        assert b.import_ifc("bad.ifc", "imp.dobim")["ok"] and b.env.engine("imp.dobim").st.el[ids["D900"]]["origin"] == "detached"
        err(b.run("family.type.rename", {"type": ids["D900"], "name": "시도"}, project="imp.dobim"), "ELEMENT_FROZEN")
        err(b.run("family.type.delete", {"type": ids["D1000"], "replace_with": ids["D900"]}, project="imp.dobim"), "ELEMENT_FROZEN")   # 분리 유형으로 바꿔 끼울 수도 없다
        assert types_of(b, "imp.dobim")["D900"]["type_values"]["width"] == 900.0 and b.env.engine("imp.dobim").st.el[ids["D1000"]]["origin"] == "authored"   # 아무것도 바뀌지 않았다
    finally:
        b.close()


# ---------------------------------------------------------------- 5. family.type.delete
def test_5_쓰는_인스턴스가_없으면_element_delete_와_같다(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        for b in (a, c):
            S.build_authored(b)
            load(b)
        ida = tid_of(a, "D900")
        r = ok(a.run("family.type.delete", {"type": ida}))
        assert r == {"deleted": [ida]}
        ok(c.run("element.delete", {"id": ida}))
        assert hashes(a) == hashes(c) and "D900" not in types_of(a)
        assert a.hashes()["rev"] == c.hashes()["rev"]
    finally:
        a.close()
        c.close()


def test_5_쓰는_인스턴스가_있으면_거절하고_어느_인스턴스인지_알린다(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    place(bench, ids["D900"], FID2, 2500)
    h = hashes(bench)
    e = err(bench.run("family.type.delete", {"type": ids["D900"]}))
    assert e["path"] == "/type" and "replace_with" in e["hint"] and e["details"] == {"instances": [FID, FID2], "total": 2}
    assert hashes(bench) == h


def test_5_replace_with_로_인스턴스를_바꿔_끼운_뒤_지운다_처음부터_그_유형으로_배치한_것과_같다(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        for b in (a, c):
            S.build_authored(b)
        ia = load(a, ["D900", "D1200"])
        place(a, ia["D900"])
        place(a, ia["D900"], FID2, 2500)
        r = ok(a.run("family.type.delete", {"type": ia["D900"], "replace_with": ia["D1200"]}))
        assert r["deleted"] == [ia["D900"]] and r["replaced"] == {"with": ia["D1200"], "count": 2, "instances": [FID, FID2]}
        ic = load(c, ["D1200"])
        place(c, ic["D1200"])
        place(c, ic["D1200"], FID2, 2500)
        assert hashes(a) == hashes(c)                                                                          # 상태·파생·IFC 해시가 같다
        row = a.env.engine("p.dobim").st.el[FID]["params"]
        assert row["type"] == ia["D1200"] and row["height"] == 2400.0 and row["width"] == 1200.0
        assert ok(a.run("model.validate", {}))["errors"] == 0
        ps = lambda b: {p: {k: v for k, v in d.items() if k != "id"} for p, d in b.env.engine("p.dobim").ifc.get_psets(FID).items() if p != "DoBIM_Intent"}  # noqa: E731
        assert ps(a) == ps(c)                                                                                  # 인스턴스 속성도 같다
    finally:
        a.close()
        c.close()


def test_5_바꿔_끼우는_것은_한_번의_실행_취소_다시_하기_dry_run(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    h = hashes(bench)
    rev = bench.hashes()["rev"]
    dr = bench.run("family.type.delete", {"type": ids["D900"], "replace_with": ids["D1000"]}, dry_run=True)
    assert dr["ok"] and hashes(bench) == h and bench.hashes()["rev"] == rev                                   # dry_run 은 쓰지 않는다(IFC 해시까지 그대로)
    import ifcopenshell
    f = ifcopenshell.open(str(bench.export("b.ifc")))
    assert f.by_type("IfcMappedItem") and all(m.MappingSource is not None for m in f.by_type("IfcMappedItem"))   # 끊긴 매핑 항목이 없다
    r = bench.run("family.type.delete", {"type": ids["D900"], "replace_with": ids["D1000"]})
    assert r["ok"] and r["rev"] == rev + 1 and "D900" not in types_of(bench)                                    # 로그 항목 하나(한 번의 실행 취소 단위)
    ok(bench.run("history.undo", {}))
    assert hashes(bench) == h and bench.env.engine("p.dobim").st.el[FID]["params"]["type"] == ids["D900"]       # 유형·인스턴스가 한 번에 돌아온다
    ok(bench.run("history.redo", {}))
    assert "D900" not in types_of(bench) and bench.env.engine("p.dobim").st.el[FID]["params"]["type"] == ids["D1000"]
    assert ok(bench.run("model.validate", {}))["errors"] == 0


def test_5_호스트에_안_맞으면_아무것도_바꾸지_않고_거절한다(bench):
    ids = load(bench, ["D900", "D1000"])
    ids.update(load(bench, ["D2800"], text=HDR + "\nD2800,900,2800,NONE,no\n"))
    ok(bench.run("wall.create", {"id": "1" + "0" * 20 + "9", "level": F.LV1, "axis": [0, 8000, 5000, 8000], "thickness": 200, "height": 2400}))   # 낮은 벽(2400)
    place(bench, ids["D900"], FID, 2500, host="1" + "0" * 20 + "9")
    place(bench, ids["D900"], FID2, 5000)                                                                      # 정상 벽의 인스턴스도 있다
    h = hashes(bench)
    e = err(bench.run("family.type.delete", {"type": ids["D900"], "replace_with": ids["D2800"]}))              # 2800 높이는 낮은 벽(2400)에 안 맞는다
    assert e["details"]["instance"] == FID and e["message"].startswith(f"인스턴스 {FID}:") and e["path"] == "/elevation"
    assert hashes(bench) == h and "D900" in types_of(bench)                                                    # 정상 인스턴스도 그대로
    ok(bench.run("family.type.delete", {"type": ids["D900"], "replace_with": ids["D1000"]}))                    # 맞는 유형으로는 된다


def test_5_레시피가_맞지_않거나_다른_패밀리면_거절한다(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    other = ok(bench.run("family.register", {"family": "door.double", "name": "쌍문"}))["id"]
    e = err(bench.run("family.type.delete", {"type": ids["D900"], "replace_with": other}))
    assert e["path"] == "/replace_with" and "다른 패밀리" in e["message"]
    e = err(bench.run("family.type.delete", {"type": ids["D900"], "replace_with": ids["D900"]}))
    assert "자신" in e["message"]
    err(bench.run("family.type.delete", {"type": ids["D900"], "replace_with": F.W1}), "NOT_FOUND")             # 유형이 아닌 요소
    err(bench.run("family.type.delete", {"type": ids["D900"], "replace_with": "9" * 22}), "NOT_FOUND")
    err(bench.run("family.type.delete", {"type": F.W1}), "NOT_FOUND")
    assert "D900" in types_of(bench)
    ok(bench.run("family.type.delete", {"type": ids["D1200"], "replace_with": ids["D1000"]}))                  # 쓰는 인스턴스가 없으면 replace_with 는 필요 없지만 검사는 한다
    assert "D1200" not in types_of(bench)


def test_5_사용자가_따로_단_속성은_바꿔_끼운_뒤에도_남는다(bench):
    ids = load(bench)
    place(bench, ids["D900"])
    ok(bench.run("pset.set", {"id": FID, "pset": "Pset_Z", "prop": "P", "value": "유지"}))                      # 사용자가 따로 단 인스턴스 속성
    before = {k: v for k, v in bench.env.engine("p.dobim").ifc.get_psets(FID).items() if k != "Pset_Z"}
    ok(bench.run("family.type.delete", {"type": ids["D900"], "replace_with": ids["D1200"]}))
    after = bench.env.engine("p.dobim").ifc.get_psets(FID)
    assert after["Pset_Z"]["P"] == "유지" and set(before) == set(after) - {"Pset_Z"}                           # 속성셋 구성은 같고 사용자 속성은 그대로


def test_5_IFC4_IFC2X3_검증_오류_0_바꿔_끼운_뒤_왕복(tmp_path):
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
        ok(b.run("family.type.rename", {"type": ids["D1000"], "name": "현관"}))
        ok(b.run("family.type.delete", {"type": ids["D900"], "replace_with": ids["D1200"]}))
        f = ifcopenshell.open(str(b.export("d4.ifc")))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["D1200", "현관"] and errors(f) == []
        assert b.destructive("ifc.export", {"path": "d2.ifc", "schema": "IFC2X3"})["ok"]
        f2 = ifcopenshell.open(str(tmp_path / "d2.ifc"))
        assert sorted(e.Name for e in f2.by_type("IfcDoorStyle")) == ["D1200", "현관"] and errors(f2) == []
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        r = b.import_ifc("e1.ifc", "imp.dobim")
        assert r["ok"] and r["result"]["elements"]["foreign"] == 0 and r["result"]["elements"]["detached"] == 0 and r["result"]["warnings"] == [], r
        assert S.trip(b.hashes("imp.dobim")) == h0 and b.export("e2.ifc", "imp.dobim").read_bytes() == e1.read_bytes()
    finally:
        b.close()


# ---------------------------------------------------------------- 6. 쓰지 않은 프로젝트는 그대로
def test_6_새_명령을_쓰지_않으면_저장_IFC_바이트가_그대로다(tmp_path):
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
        err(b.run("family.type.rename", {"type": ids["D900"], "name": "D1000"}))                               # 거절만 한 것
        err(b.run("family.type.delete", {"type": ids["D900"]}))
        ok(exp(b))                                                                                              # 읽기만 한 것
        assert b.hashes()["rev"] == rev and hashes(b) == h
        ok(b.run("family.type.rename", {"type": ids["D900"], "name": "임시"}))
        ok(b.run("history.undo", {}))                                                                           # 이름을 바꿨다가 되돌린 것
        assert hashes(b) == h and b.export("b.ifc").read_bytes() == x4
        assert b.destructive("ifc.export", {"path": "b2.ifc", "schema": "IFC2X3"})["ok"] and (tmp_path / "b2.ifc").read_bytes() == x2
        ok(b.run("family.type.delete", {"type": ids["D1000"], "replace_with": ids["D900"]}))
        ok(b.run("history.undo", {}))                                                                           # 지웠다가 되돌린 것: 유형이 되살아나 해시가 같다
        assert hashes(b) == h                                                                                   # (IFC 개체 번호는 element.delete 를 되돌렸을 때와 같이 달라질 수 있어 해시로 본다)
    finally:
        b.close()


def test_6_저장하고_다시_열어도_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ids = {x["name"]: x["type"] for x in ok(s.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D900", "D1000", "D1200"]}))["loaded"]}
        ok(s.run("family.place", {"id": FID, "type": ids["D900"], "host": F.W3, "offset": 5000}))
        ok(s.run("family.type.rename", {"type": ids["D1000"], "name": "현관"}))
        ok(s.run("family.type.delete", {"type": ids["D900"], "replace_with": ids["D1200"]}))
        h = {k: v for k, v in s.eng.hashes().items() if k != "rev"}
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert {k: v for k, v in s.eng.hashes().items() if k != "rev"} == h
        assert ok(s.run("model.validate", {}))["errors"] == 0
        assert s.eng.st.el[FID]["params"]["type"] == ids["D1200"] and sorted(s.eng.st.el[t]["params"]["name"] for t in s.eng.st.by_kind["ftype"]) == ["D1200", "현관"]
    finally:
        s.close()


# ---------------------------------------------------------------- 7. 레지스트리·스키마
def test_7_레지스트리와_스키마():
    reg = registry.load()
    for n, kind, risk in (("family.catalog.export", "session", "destructive"), ("family.type.rename", "mutation", "write"), ("family.type.delete", "mutation", "write")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "family" and reg[n].needs_project
    assert reg["family.catalog.export"].preview is not None
    sch = reg["family.catalog.export"].describe()["input_schema"]
    assert sch["properties"]["unit"]["enum"] == ["MILLIMETERS", "CENTIMETERS", "METERS", "INCHES", "FEET"]
    assert sch["properties"]["angle_unit"]["enum"] == ["DEGREES", "RADIANS"] and sch["properties"]["newline"]["enum"] == ["crlf", "lf"]
    assert sch["required"] == ["family", "path"]
    assert reg["family.type.rename"].describe()["input_schema"]["required"] == ["type", "name"]
    assert reg["family.type.delete"].describe()["input_schema"]["required"] == ["type"]
    for n in ("family.catalog.export", "family.type.rename", "family.type.delete"):
        for ex in reg[n].examples:
            reg[n].args_model.model_validate(ex)
    for bad in ({"family": "door.single", "path": "a.txt", "types": ["a", "a"]}, {"family": "door.single", "path": "a.txt", "unit": "KM"},
                {"family": "door.single", "path": "a.txt", "types": []}, {"family": "door.single"}):
        with pytest.raises(Exception):
            reg["family.catalog.export"].args_model.model_validate(bad)


def test_7_예시가_성공한다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        reg = registry.load()
        ok(b.run("family.register", {"id": "0" * 21 + "2", "family": "door.single", "type_values": {"width": 1100.0}, "name": "D1100"}))   # tools/parity.py 의 준비와 같다
        for ex in reg["family.catalog.export"].examples:
            assert b.destructive("family.catalog.export", ex)["ok"]
        for name in ("family.type.rename", "family.type.delete"):
            for ex in reg[name].examples:
                r = b.run(name, ex)
                assert r["ok"], (name, r)
            if name == "family.type.rename":
                assert types_of(b)["D1100 개정"]
        assert ok(b.run("model.validate", {}))["errors"] == 0
    finally:
        b.close()


def test_7_동작_표에_올라_있다():
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    by = {a["id"]: a for a in acts}
    assert by["family.catalog.export"]["commands"] == ["family.catalog.export"]
    assert by["family.type.manage"]["commands"] == ["family.type.rename", "family.type.delete"]
    assert by["family.catalog"]["commands"] == ["family.catalog.list", "family.catalog.load"]                    # 이전 항목은 그대로
