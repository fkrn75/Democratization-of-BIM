# SPDX-License-Identifier: MPL-2.0
"""W2 쉰다섯 번째 PR(유형 카탈로그 보강: 111.9·108.8 후속 — 피트·인치 분수 표기 읽기·쓰기, 여러 레시피 version 내보내기).

1. 재현(이전 동작): 십진 읽기는 `3'-0 1/2"` 를 숫자로 읽지 못해 그 행이 오류였고, 내보내기는 십진 길이뿐·가장 높은 version 의 유형만 썼다
2. 읽기 규칙(family/catalog.py ftin_mm): 표기 표·공백 변형·음수·정확한 환산·표기와 무관한 같은 값·잘못된 표기의 이유·무작위 왕복
3. 읽기 명령: list·load 가 표기를 mm 로 읽고 같은 길이의 유형이 같은 유형으로 찾아진다(reused)·잘못된 행은 그 행만 오류·기호 없는 카탈로그는 이전과 같다
4. 내보내기 피트·인치(length_format): 바이트 고정·분모 선택·반올림 규칙(절반은 크기가 커지는 쪽)·근사 오차 알림·정확한 값의 왕복(list·load 가 같은 유형)·옵션 검사
5. 내보내기 여러 version(versions=all): 열 합집합·없는 값 칸 비움·읽으면 기본값·같은 이름은 높은 version·열 종류 충돌 건너뜀·기본(latest)은 이전과 같음
6. 하위호환: 옵션을 주지 않은 내보내기·표기가 없는 카탈로그는 바이트·해시가 이전과 같다. IFC 는 십진으로 불러온 것과 같다
7. 레지스트리·스키마·예시·동작 표
합성 데이터만 쓴다."""
import json
import random
import sys
from fractions import Fraction
from pathlib import Path

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import punits as PU
from dobim_core import registry
from dobim_core.family import catalog as CAT
from dobim_core.family import evaluate as FE

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

HDR = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##,is_external##YESNO##"
DOORS = HDR + "\nD900,900,2100,NONE,no\nD1000,1000,2100,EI30,yes\nD1200,1200,2400,EI60,no\n"
# 내보내기 바이트(door.single, 밀리미터, UTF-8, CRLF) — test_w2_catalog_export 의 기준값과 같다
GOLD_MM = ",fire_rating##OTHER##,frame_w##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,is_external##YESNO##,leaf_t##LENGTH##MILLIMETERS,width##LENGTH##MILLIMETERS\r\n" \
          "D900,NONE,50,2100,no,40,900\r\nD1000,EI30,50,2100,yes,40,1000\r\nD1200,EI60,50,2400,no,40,1200\r\n"
# 정확한 피트·인치 값(정수·반 인치): 십진(mm)과 표기가 같은 길이라는 것을 보인다
FT_HDR = ",width##LENGTH##FEET,height##LENGTH##FEET,frame_w##LENGTH##INCHES,leaf_t##LENGTH##INCHES"
FT_ROWS = "F3,3'-0\",7'-0\",2\",1 1/2\"\nF35,3'-6\",7' 0\",2\",1 1/2\"\n"
MM_HDR = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,frame_w##LENGTH##MILLIMETERS,leaf_t##LENGTH##MILLIMETERS"
MM_ROWS = "F3,914.4,2133.6,50.8,38.1\nF35,1066.8,2133.6,50.8,38.1\n"


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def hashes(b, project="p.dobim"):
    return {k: v for k, v in b.hashes(project).items() if k != "rev"}


def types_of(b, project="p.dobim"):
    eng = b.env.engine(project)
    return {eng.st.el[t]["params"]["name"]: eng.st.el[t]["params"] for t in sorted(eng.st.by_kind.get("ftype", ()))}


def load(b, types, text, family="door.single", project="p.dobim", **kw):
    return ok(b.run("family.catalog.load", {"text": text, "family": family, "types": list(types), **kw}, project=project))


def exp(b, project="p.dobim", family="door.single", **kw):
    return b.destructive("family.catalog.export", {"family": family, "path": "c.txt", "overwrite": True, **kw}, project)


def read(b, name="c.txt"):
    return (b.ws / name).read_bytes()


def lst(b, name="c.txt", **kw):
    if not {"recipe", "path", "family"} & set(kw):
        kw["family"] = "door.single"
    return ok(b.run("family.catalog.list", {"catalog": name, **kw}, project=None))


@pytest.fixture
def bench(tmp_path):
    b = S.Bench(tmp_path)
    S.build_authored(b)
    yield b
    b.close()


V0 = json.loads((Path(F.__file__).parent / "family" / "library" / "door.single.json").read_text(encoding="utf-8"))["version"]   # 기본 문 레시피의 version


def door_recipe():
    return json.loads((Path(F.__file__).parent / "family" / "library" / "door.single.json").read_text(encoding="utf-8"))


def rich(version=1, drop=(), add=None, **retype):
    """user.rich: door.single 에 각도·수·정수·문자 유형 매개변수를 더한 합성 레시피. drop 은 뺄 매개변수, add 는 더할 매개변수, retype 은 종류를 바꿀 매개변수."""
    data = door_recipe()
    data["id"] = "user.rich"
    data["version"] = version
    data["params"].update({
        "tilt": {"kind": "type", "type": "number", "unit": "deg", "default": 15, "min": -90, "max": 90},
        "ratio": {"kind": "type", "type": "number", "unit": "none", "default": 1.5},
        "count": {"kind": "type", "type": "int", "default": 2},
        "note": {"kind": "type", "type": "text", "default": "기본"}})
    for k in drop:
        del data["params"][k]
    data["params"].update(add or {})
    for k, v in retype.items():
        data["params"][k] = v
    return data


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_십진_읽기는_피트_인치_표기를_숫자로_읽지_못한다():
    for s in ("3'-0 1/2\"", "36\"", "2' 6\"", "1/2\""):
        with pytest.raises(ValueError):
            CAT.scale_dim(25.4, s)                                                                             # 이전의 길이 읽기(십진 칸만): 표기가 있는 칸은 거절
    col = CAT._column(1, "w##LENGTH##FEET")
    assert CAT.dim_value(col, "3") == 914.4 and CAT.dim_value(col, "1.5") == 457.2                              # 십진 칸은 지금도 같다


def test_1_재현_이전에는_분수_인치_행이_오류였고_내보내기에_피트_인치_옵션이_없었다():
    reg = registry.load()
    props = reg["family.catalog.export"].describe()["input_schema"]["properties"]
    assert {"length_format", "ftin_denominator", "versions"} <= set(props)                                      # 새 옵션
    assert PU.FRACTIONAL == ("ft-in", "in-frac")                                                                # 표시 쪽 분수 인치(103절)는 이전부터 있었고 읽는 길만 없었다


# ---------------------------------------------------------------- 2. 읽기 규칙
@pytest.mark.parametrize("s, mm", [
    ("3'-0 1/2\"", 927.1), ("3' 0.5\"", 927.1), ("36 1/2\"", 927.1), ("1/2\"", 12.7), ("-3'-6\"", -1066.8), ("2' 6\"", 762.0),
    ("3'", 914.4), ("36\"", 914.4), ("3'-0\"", 914.4), ("3' - 0 1/2\"", 927.1), ("+3'6\"", 1066.8), ("- 1/2\"", -12.7),
    ("3'6\"", 1066.8), ("3 ' - 6 \"", 1066.8), (" 3' - 6 1/2 \" ", 1079.5), ("1 /2\"", 12.7), ("1 / 2\"", 12.7), ("0\"", 0.0), ("0'-0\"", 0.0), ("-0\"", 0.0),
    ("12'-11 63/64\"", 3962.003125), ("1.5'", 457.2), ("0.5\"", 12.7), (".5\"", 12.7), ("5/4\"", 31.75), ("100'", 30480.0)])
def test_2_표기_표(s, mm):
    assert CAT.ftin_mm(s) == mm and CAT.is_ftin(s)


def test_2_같은_길이는_표기와_무관하게_같은_값이다():
    col_ft, col_in, col_mm = (CAT._column(1, f"w##LENGTH##{u}") for u in ("FEET", "INCHES", "MILLIMETERS"))
    same = [CAT.dim_value(col_ft, "3"), CAT.dim_value(col_in, "36"), CAT.dim_value(col_mm, "914.4"), CAT.dim_value(col_ft, "3'"), CAT.dim_value(col_in, "36\""),
            CAT.dim_value(col_mm, "3'-0\""), CAT.dim_value(col_ft, "3' - 0\""), CAT.dim_value(col_in, "0'-36\""), CAT.dim_value(col_mm, "35 12/12\"")]
    assert set(same) == {914.4}
    for ref, s in ((8.466666667, "1/3\""), (8.466666667, "0.333333333333\"")):                                 # 나누어떨어지지 않는 값도 소수 9자리 반올림으로 같다
        assert CAT.ftin_mm(s) == ref
    assert CAT.dim_value(col_ft, "3'") == CAT.dim_value(CAT._column(1, "w##LENGTH##METERS"), "0.9144")


def test_2_표기가_정하는_단위는_머리글_단위를_덮는다_기호_없는_칸은_머리글_단위():
    for unit in ("MILLIMETERS", "CENTIMETERS", "METERS", "INCHES", "FEET"):
        col = CAT._column(1, f"w##LENGTH##{unit}")
        assert CAT.dim_value(col, "3'-6\"") == 1066.8 and CAT.dim_value(col, "42\"") == 1066.8
    assert CAT.dim_value(CAT._column(1, "w##LENGTH##INCHES"), "42") == 1066.8                                   # 기호 없음 = 머리글 단위 그대로
    with pytest.raises(ValueError):
        CAT.dim_value(CAT._column(1, "w##LENGTH##INCHES"), "1/2")                                              # 기호 없는 분수는 단위가 모호해 오류 그대로


@pytest.mark.parametrize("s, why", [
    ("3'-0 1/0\"", "분모가 0"), ("1/0\"", "분모가 0"), ("1/2/3\"", "형식"), ("3'-", "`-`"), ("--6\"", "`-`"), ("0.5 1/2\"", "소수와 분수"), ("3'-0 1/2", "형식"),
    ("6\"'", "형식"), ("\"", "형식"), ("''", "형식"), ("1/2'", "형식"), ("3'-0 1/2\"x", "형식"), ("3\"4\"", "형식"), ("a\"", "형식"), ("1e2\"", "형식"),
    ("1/0.5\"", "형식"), ("9" * 41 + "\"", "자를 넘는다"), ("3'--6\"", "형식"), ("3\" 1/2\"", "형식")])
def test_2_잘못된_표기는_이유를_말한다(s, why):
    with pytest.raises(ValueError) as e:
        CAT.ftin_mm(s)
    assert why in str(e.value)


def test_2_범위를_넘는_값은_거절한다():
    col = CAT._column(1, "w##LENGTH##FEET")
    with pytest.raises(ValueError):
        CAT.dim_value(col, "1" * 20 + "'")                                                                      # 1e15 mm 초과


def test_2_표기_글자의_무작위_왕복_분모_상한_안의_값은_정확하다():
    rnd = random.Random(55)
    for _ in range(800):
        denom = rnd.choice(PU.DENOMS)
        k = rnd.randint(-40000, 40000)                                                                         # k/denom 인치
        inches = Fraction(k, denom)
        mm = round(float(inches * Fraction(127, 5)), 9)
        t = CAT.ftin_text(mm, denom)
        assert t is not None and CAT.ftin_mm(t) == mm, (k, denom, t)
        assert CAT.ftin_text(CAT.ftin_mm(t), denom) == t                                                       # 글자 -> 값 -> 글자가 같다(멱등)


def test_2_내보내기_반올림은_가장_가까운_눈금_절반은_크기가_커지는_쪽():
    half = 25.4 / 128                                                                                          # 1/64" 눈금의 절반(1/128")
    assert CAT.ftin_text(half, 64) == "0' - 1/64\"" and CAT.ftin_text(-half, 64) == "-0' - 1/64\""            # 정확히 절반: 위로(절대값이 큰 쪽)
    assert CAT.ftin_text(half * 0.99, 64) == "0' - 0\"" and CAT.ftin_text(-half * 0.99, 64) == "0' - 0\""     # 절반 미만: 0 이 되면 부호도 없다
    assert CAT.ftin_text(900.0, 64) == "2' - 11 7/16\"" and CAT.ftin_text(900.0, 4) == "2' - 11 1/2\"" and CAT.ftin_text(900.0, 1) == "2' - 11\""
    assert CAT.ftin_text(25.4 * 11.999, 16) == "1' - 0\""                                                      # 12" 로 올림하면 1' 로 넘어간다
    assert CAT.ftin_text(float("nan"), 64) is None and CAT.ftin_text(2e15, 64) is None
    assert CAT.ftin_text(900.0, 64) == PU.fraction_text(900.0 / 25.4, "ft-in", 64, True)                       # 표시(103절)와 같은 글자 규칙


# ---------------------------------------------------------------- 3. 읽기 명령
def test_3_list_가_표기를_mm_로_읽고_잘못된_행만_오류다(bench):
    text = ",width##LENGTH##FEET,height##LENGTH##INCHES,fire_rating##OTHER##\n" \
           "정상1,3'-0 1/2\",84\",NONE\n정상2,36 1/2\",7'-0\",EI30\n나쁨1,3'-0 1/0\",84\",NONE\n나쁨2,1/2/3\",84\",NONE\n정상3,3,84,NONE\n"
    r = ok(bench.run("family.catalog.list", {"text": text, "family": "door.single"}, project=None))
    assert [(i["name"], i["values"]["width"], i["values"]["height"]) for i in r["items"]] == [("정상1", 927.1, 2133.6), ("정상2", 927.1, 2133.6), ("정상3", 914.4, 2133.6)]
    assert r["counts"] == {"types": 5, "valid": 3, "invalid": 2} and [e["name"] for e in r["errors"]] == ["나쁨1", "나쁨2"]
    assert all(e["code"] == "bad_value" and e["column"] == 1 for e in r["errors"]) and "분모가 0" in r["errors"][0]["message"]
    plain = ok(bench.run("family.catalog.list", {"text": text}, project=None))                                  # 레시피 없이도 같은 값
    assert [(i["name"], i["values"]["width"]) for i in plain["items"]] == [("정상1", 927.1), ("정상2", 927.1), ("정상3", 914.4)]


def test_3_길이_칸이_아니면_표기를_읽지_않는다_문자_칸의_따옴표는_그대로(bench):
    text = ",width##LENGTH##FEET,ratio##NUMBER##,note##OTHER##,count##INTEGER##\n수칸,3',3',a'b\"c,1\n정상,3',1.5,a'b\"c,2\n"
    r = ok(bench.run("family.catalog.list", {"text": text}, project=None))
    assert [e["name"] for e in r["errors"]] == ["수칸"] and "숫자가 아니다" in r["errors"][0]["message"]       # NUMBER 칸에는 피트 기호를 쓸 수 없다
    assert r["items"][0]["values"] == {"width": 914.4, "ratio": 1.5, "note": "a'b\"c", "count": 2}               # OTHER(문자) 칸의 따옴표는 문자 그대로


def test_3_파일에서_읽는다_따옴표_없는_칸과_CSV_따옴표_칸_UTF16(bench):
    raw = ",width##LENGTH##FEET,height##LENGTH##FEET\r\nA,3'-0 1/2\",7'\r\nB,\"3'-0 1/2\"\"\",\"7'\"\r\n"
    (bench.ws / "r.txt").write_bytes(raw.encode("utf-8"))
    r = lst(bench, "r.txt")
    assert [(i["name"], i["values"]["width"], i["values"]["height"]) for i in r["items"]] == [("A", 927.1, 2133.6), ("B", 927.1, 2133.6)] and r["errors_total"] == 0
    (bench.ws / "u.txt").write_bytes(raw.encode("utf-16"))
    assert [i["values"]["width"] for i in lst(bench, "u.txt")["items"]] == [927.1, 927.1]


def test_3_같은_길이의_표기는_같은_유형으로_찾아진다(bench):
    m = load(bench, ["M"], ",width##LENGTH##MILLIMETERS\nM,914.4\n")["loaded"][0]["type"]
    r = load(bench, ["내인치", "내피트", "내피트인치", "내분수"], ",width##LENGTH##INCHES\n내인치,36\"\n내피트,3'\n내피트인치,3'-0\"\n내분수,35 12/12\"\n")
    assert r["counts"]["created"] == 0 and r["counts"]["reused"] == 4                                           # 값이 같은 유형 M 이 이미 있어 새로 만들지 않는다
    assert {x["type"] for x in r["loaded"]} == {m} and all(x["as"] == "M" for x in r["loaded"])
    assert len([1 for p in types_of(bench).values() if p["type_values"].get("width") == 914.4]) == 1


def test_3_피트_인치로_불러온_프로젝트는_십진으로_불러온_것과_같다_상태_IFC_해시(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        for b in (a, c):
            S.build_authored(b)
        ra = load(a, ["F3", "F35"], FT_HDR + "\n" + FT_ROWS)
        rc = load(c, ["F3", "F35"], MM_HDR + "\n" + MM_ROWS)
        assert ra["counts"]["created"] == rc["counts"]["created"] == 2
        assert hashes(a) == hashes(c)                                                                          # 모델·파생·IFC 해시가 같다
        assert [x["type"] for x in ra["loaded"]] == [x["type"] for x in rc["loaded"]]                           # 유형 id(내용 주소)가 같다
        assert set(hashes(a)) >= {"state", "derived", "ifc"}                                                    # 위 비교가 IFC 해시를 포함한다
        for b in (a, c):
            assert ok(b.run("model.validate", {}))["errors"] == 0
    finally:
        a.close()
        c.close()


def test_3_잘못된_행은_load_에서_그_행만_거절한다(bench):
    text = ",width##LENGTH##FEET\n좋음,3'-0 1/2\"\n나쁨,3'-0 1/0\"\n둘째,2' 6\"\n"
    r = load(bench, ["좋음", "나쁨", "둘째"], text)
    assert [x["name"] for x in r["loaded"]] == ["좋음", "둘째"] and r["counts"]["created"] == 2
    assert [(x["name"], x["code"]) for x in r["rejected"]] == [("나쁨", "bad_value")]
    assert types_of(bench)["좋음"]["type_values"]["width"] == 927.1 and types_of(bench)["둘째"]["type_values"]["width"] == 762.0


def test_3_표기가_없는_카탈로그는_결과가_이전과_같다(bench):
    r = load(bench, ["D900", "D1000", "D1200"], DOORS)
    assert r["counts"] == {"created": 3, "overwritten": 0, "unchanged": 0, "skipped": 0, "reused": 0, "rejected": 0}
    h = hashes(bench)
    r2 = load(bench, ["D900", "D1000", "D1200"], DOORS)
    assert r2["counts"]["unchanged"] == 3 and hashes(bench) == h                                                # 다시 불러오면 unchanged: 아무것도 쓰지 않는다
    revit = ",Width##LENGTH##FEET,HEIGHT##LENGTH##INCHES,Fire Rating##OTHER##,is-external##YESNO##\nA3ft,3,84,EI30,YES\nB3.5ft,3.5,80,NONE,no\n"
    r3 = load(bench, ["A3ft", "B3.5ft"], revit)
    assert r3["counts"]["created"] == 2
    assert types_of(bench)["A3ft"]["type_values"]["width"] == 914.4 and types_of(bench)["B3.5ft"]["type_values"]["height"] == 2032.0


def test_3_같은_이름_덮어쓰기_unchanged_는_표기가_달라도_값으로_판정한다(bench):
    load(bench, ["W"], ",width##LENGTH##MILLIMETERS\nW,914.4\n")
    r = load(bench, ["W"], ",width##LENGTH##FEET\nW,3'-0\"\n")
    assert r["loaded"][0]["status"] == "unchanged"
    r = load(bench, ["W"], ",width##LENGTH##FEET\nW,3'-0 1/2\"\n", on_exists="overwrite")
    assert r["loaded"][0]["status"] == "overwritten" and types_of(bench)["W"]["type_values"]["width"] == 927.1


# ---------------------------------------------------------------- 4. 내보내기: 피트·인치
def test_4_바이트_고정_피트_인치_분모_64(bench):
    load(bench, ["D900", "D1000", "D1200"], DOORS)
    r = ok(exp(bench, length_format="feet_inches"))
    gold = (",fire_rating##OTHER##,frame_w##LENGTH##FEET,height##LENGTH##FEET,is_external##YESNO##,leaf_t##LENGTH##FEET,width##LENGTH##FEET\r\n"
            "D900,NONE,\"0' - 1 31/32\"\"\",\"6' - 10 43/64\"\"\",no,\"0' - 1 37/64\"\"\",\"2' - 11 7/16\"\"\"\r\n"
            "D1000,EI30,\"0' - 1 31/32\"\"\",\"6' - 10 43/64\"\"\",yes,\"0' - 1 37/64\"\"\",\"3' - 3 3/8\"\"\"\r\n"
            "D1200,EI60,\"0' - 1 31/32\"\"\",\"7' - 10 31/64\"\"\",no,\"0' - 1 37/64\"\"\",\"3' - 11 1/4\"\"\"\r\n")
    assert read(bench) == gold.encode("utf-8")
    assert r["length_format"] == "feet_inches" and r["unit"] == "FEET" and r["counts"] == {"types": 3, "skipped": 0, "lossy": 3}
    assert r["ftin"]["denominator"] == 64 and r["ftin"]["inexact"] == 12 and 0 < r["ftin"]["max_error_mm"] <= 25.4 / 128 + 1e-9
    assert sorted(r["lossy"]) == ["D1000", "D1200", "D900"]


def test_4_분모마다_근사_오차는_눈금의_절반_이하다(bench):
    load(bench, ["D900", "D1000", "D1200"], DOORS)
    for d in PU.DENOMS:
        r = ok(exp(bench, length_format="feet_inches", ftin_denominator=d))
        assert r["ftin"]["denominator"] == d and r["ftin"]["max_error_mm"] <= 25.4 / (2 * d) + 1e-6, (d, r["ftin"])
        if d == 1:
            assert "7' - 10\"" in read(bench).decode("utf-8")                                                  # 정수 인치 눈금
    items = lst(bench)["items"]                                                                                # 마지막(분모 256)을 list 가 읽은 값: 처음 값과 눈금의 절반 이하 차이
    assert abs(items[0]["values"]["width"] - 900.0) <= 25.4 / 512 + 1e-6


def test_4_정확한_값은_lossy_가_아니고_왕복에서_같은_유형으로_찾아진다(bench):
    load(bench, ["F3", "F35"], FT_HDR + "\n" + FT_ROWS)
    r = ok(exp(bench, length_format="feet_inches"))
    assert r["counts"] == {"types": 2, "skipped": 0, "lossy": 0} and r["ftin"]["inexact"] == 0 and r["ftin"]["max_error_mm"] == 0.0 and "lossy" not in r
    h = hashes(bench)
    got = lst(bench)
    assert got["errors_total"] == 0 and [i["values"]["width"] for i in got["items"]] == [914.4, 1066.8]
    again = load(bench, ["F3", "F35"], read(bench).decode("utf-8"))
    assert again["counts"]["unchanged"] == 2 and hashes(bench) == h                                             # 같은 유형: 아무것도 쓰지 않는다


def test_4_왕복_다른_프로젝트에서_불러오면_같은_해시(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        for b in (a, c):
            S.build_authored(b)
        load(a, ["F3", "F35"], FT_HDR + "\n" + FT_ROWS)
        ok(exp(a, length_format="feet_inches", ftin_denominator=16, unit="INCHES", bom=True, newline="lf"))
        assert read(a).startswith("﻿".encode("utf-8")) and b"width##LENGTH##INCHES" in read(a)
        (c.ws / "c.txt").write_bytes(read(a))
        r = ok(c.run("family.catalog.load", {"catalog": "c.txt", "family": "door.single", "types": ["F3", "F35"]}))
        assert r["counts"]["created"] == 2 and hashes(c) == hashes(a)
        ok(exp(a))
        ok(exp(c))
        assert read(a) == read(c)                                                                              # 같은 유형은 기본 형식(십진)으로 같은 바이트
    finally:
        a.close()
        c.close()


def test_4_근사로_달라지는_유형은_알리고_경고하며_읽으면_가장_가까운_눈금이다(bench):
    load(bench, ["D900"], DOORS)
    b = exp(bench, length_format="feet_inches", ftin_denominator=8)
    r = ok(b)
    assert r["counts"]["lossy"] == 1 and r["lossy"] == ["D900"] and r["ftin"]["denominator"] == 8
    assert b["warnings"] and "1/8 인치로 반올림" in b["warnings"][0] and "최대 오차" in b["warnings"][0]
    w = lst(bench)["items"][0]["values"]["width"]
    assert w == round(float(Fraction(round(900 / 25.4 * 8), 8) * Fraction(127, 5)), 9)                          # 900 mm = 35.43" -> 35 1/2"
    assert abs(w - 900.0) <= 25.4 / 16 + 1e-9


def test_4_각도_숫자_문자_칸은_그대로이고_길이_칸만_표기가_바뀐다(bench):
    ok(bench.run("family.register", {"recipe": rich(), "name": "한", "type_values": {"width": 914.4, "note": "문 A", "tilt": 30.0, "count": 7, "ratio": 2.5}}))
    b = bench.destructive("family.catalog.export", {"family": "user.rich", "path": "r.txt", "length_format": "feet_inches", "angle_unit": "RADIANS"})
    r = ok(b)
    t = (bench.ws / "r.txt").read_text(encoding="utf-8").splitlines()
    assert t[0] == (",count##INTEGER##,fire_rating##OTHER##,frame_w##LENGTH##FEET,height##LENGTH##FEET,is_external##YESNO##,leaf_t##LENGTH##FEET,"
                    "note##OTHER##,ratio##NUMBER##,tilt##ANGLE##RADIANS,width##LENGTH##FEET")
    assert t[1].startswith("한,7,NONE,") and ",문 A,2.5,0.5235987756," in t[1] and t[1].endswith("\"3' - 0\"\"\"")
    assert r["counts"]["types"] == 1


def test_4_옵션_검사(bench):
    load(bench, ["D900"], DOORS)
    reg = registry.load()["family.catalog.export"].args_model
    for bad in ({"ftin_denominator": 64}, {"ftin_denominator": 32, "length_format": "decimal"},
                {"length_format": "feet_inches", "ftin_denominator": 3}, {"length_format": "feet_inches", "ftin_denominator": 512},
                {"length_format": "feet_inches", "unit": "METERS"}, {"length_format": "feet_inches", "unit": "MILLIMETERS"}, {"length_format": "frac"}, {"versions": "some"}):
        with pytest.raises(Exception):
            reg.model_validate({"family": "door.single", "path": "a.txt", **bad})
    for good in ({"length_format": "feet_inches", "unit": "INCHES"}, {"length_format": "feet_inches", "unit": "FEET", "ftin_denominator": 256},
                 {"length_format": "decimal", "unit": "METERS"}, {"versions": "all", "length_format": "feet_inches"}):
        reg.model_validate({"family": "door.single", "path": "a.txt", **good})
    e = bench.run("family.catalog.export", {"family": "door.single", "path": "c.txt", "ftin_denominator": 64})
    assert not e["ok"] and e["error"]["code"] == "SCHEMA_INVALID"
    r = ok(exp(bench, length_format="feet_inches", unit="INCHES"))
    assert r["unit"] == "INCHES" and b"width##LENGTH##INCHES" in read(bench)


def test_4_크기_상한과_큰_카탈로그_왕복(bench):
    rows = "".join(f"유형 {i:03d},{2 + i // 96}'-{(i // 8) % 12} {i % 8}/8\",{78 + i % 10}\",2\",1 1/2\"\n" for i in range(200))
    text = ",width##LENGTH##FEET,height##LENGTH##INCHES,frame_w##LENGTH##INCHES,leaf_t##LENGTH##INCHES\n" + rows   # 나머지 길이 칸도 눈금 위의 값이라 정확하다
    names = [f"유형 {i:03d}" for i in range(200)]
    for k in range(2):
        load(bench, names[k * 100:(k + 1) * 100], text)
    r = ok(exp(bench, length_format="feet_inches", ftin_denominator=8))
    assert r["counts"]["types"] == 200 and r["bytes"] == len(read(bench)) < CAT.MAX_BYTES
    assert len(json.dumps(r, ensure_ascii=False).encode("utf-8")) < 6000
    h = hashes(bench)
    for k in range(2):
        again = load(bench, names[k * 100:(k + 1) * 100], read(bench).decode("utf-8"))
        assert again["counts"]["unchanged"] == 100 and hashes(bench) == h                                       # 1/8 인치 눈금의 값만 썼으니 정확하다


# ---------------------------------------------------------------- 5. 내보내기: 여러 version
def reg_rich(b, version, name, tv=None, **kw):
    return ok(b.run("family.register", {"recipe": rich(version, **kw), "name": name, "type_values": tv or {}}))


def test_5_열은_합집합이고_없는_값은_빈_칸이다(bench):
    reg_rich(bench, 1, "구형A", {"width": 937.5, "note": "구", "count": 7})
    reg_rich(bench, 2, "신형B", {"width": 800.0, "extra_n": 5}, drop=("count", "note"), add={"extra_n": {"kind": "type", "type": "int", "default": 3}})
    b = exp(bench, family="user.rich", versions="all")
    r = ok(b)
    t = read(bench).decode("utf-8").split("\r\n")
    assert t[0] == (",count##INTEGER##,extra_n##INTEGER##,fire_rating##OTHER##,frame_w##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,is_external##YESNO##,"
                    "leaf_t##LENGTH##MILLIMETERS,note##OTHER##,ratio##NUMBER##,tilt##ANGLE##DEGREES,width##LENGTH##MILLIMETERS")
    assert t[1] == "구형A,7,,NONE,50,2100,no,40,구,1.5,15,937.5"                                                # 구형은 extra_n 이 없다 -> 빈 칸
    assert t[2] == "신형B,,5,NONE,50,2100,no,40,,1.5,15,800"                                                    # 신형은 count·note 가 없다 -> 빈 칸
    assert r["counts"] == {"types": 2, "skipped": 0, "lossy": 0} and r["versions"] == {"mode": "all", "types_by_version": {"2": 1, "1": 1}, "extra_columns": ["count", "note"]}
    assert b["warnings"] and "unknown=ignore" in b["warnings"][0] and "count" in b["warnings"][0]
    assert r["columns_total"] == 11


def test_5_합집합_파일을_가장_높은_version_으로_읽으면_빈_칸은_기본값_없는_열은_unknown_ignore(bench, tmp_path):
    reg_rich(bench, 1, "구형A", {"width": 937.5, "note": "구", "count": 7})
    reg_rich(bench, 2, "신형B", {"width": 800.0, "extra_n": 5}, drop=("count", "note"), add={"extra_n": {"kind": "type", "type": "int", "default": 3}})
    ok(exp(bench, family="user.rich", versions="all"))
    top = rich(2, drop=("count", "note"), add={"extra_n": {"kind": "type", "type": "int", "default": 3}})
    e = bench.run("family.catalog.list", {"catalog": "c.txt", "recipe": top}, project=None)
    assert e["ok"] and e["result"]["errors_total"] >= 2                                                         # 열 수준 오류: 레시피에 없는 count·note
    r = ok(bench.run("family.catalog.list", {"catalog": "c.txt", "recipe": top, "unknown": "ignore"}, project=None))
    assert r["errors_total"] == 0 and r["ignored"] == ["count", "note"]
    by = {i["name"]: i["values"] for i in r["items"]}
    assert by["구형A"]["width"] == 937.5 and "extra_n" not in by["구형A"] and by["신형B"]["extra_n"] == 5           # 구형의 extra_n 칸은 비어 값에 없다(= 레시피 기본값)
    c = S.Bench(tmp_path / "c")                                                                                # 다른 프로젝트에서 가장 높은 version 으로 불러오면 빈 칸은 레시피 기본값이다
    try:
        S.build_authored(c)
        (c.ws / "c.txt").write_bytes(read(bench))
        done = ok(c.run("family.catalog.load", {"catalog": "c.txt", "recipe": top, "unknown": "ignore", "types": ["구형A", "신형B"]}))
        assert done["counts"]["created"] == 2 and [w for w in c.run("family.catalog.load", {"catalog": "c.txt", "recipe": top, "unknown": "ignore", "types": ["구형A"]})["warnings"]]
        assert types_of(c)["구형A"]["type_values"]["extra_n"] == 3 and types_of(c)["신형B"]["type_values"]["extra_n"] == 5 and types_of(c)["구형A"]["type_values"]["width"] == 937.5
    finally:
        c.close()
    old = ok(bench.run("family.catalog.list", {"catalog": "c.txt", "recipe": rich(1), "unknown": "ignore"}, project=None))
    byo = {i["name"]: i["values"] for i in old["items"]}
    assert byo["구형A"]["count"] == 7 and byo["구형A"]["note"] == "구" and "count" not in byo["신형B"] and "note" not in byo["신형B"]   # 옛 레시피로 읽으면 신형의 칸은 비어 있다(= 옛 레시피 기본값)


def test_5_기본_latest_는_이전과_같고_모든_유형이_가장_높은_version_이면_all_과_바이트가_같다(bench):
    load(bench, ["D900", "D1000", "D1200"], DOORS)
    ok(exp(bench))
    base = read(bench)
    assert base == GOLD_MM.encode("utf-8")
    ok(exp(bench, versions="latest", length_format="decimal"))
    assert read(bench) == base                                                                                 # 새 옵션을 기본값으로 명시해도 같다
    r = ok(exp(bench, versions="all"))
    assert read(bench) == base and r["versions"] == {"mode": "all", "types_by_version": {str(V0): 3}} and "extra_columns" not in r["versions"]
    assert not exp(bench, versions="all").get("warnings")                                                       # 열이 같으면 경고도 없다


def test_5_다른_version_유형은_latest_에서는_건너뛰고_all_에서는_함께_쓴다(bench):
    load(bench, ["D900", "D1000", "D1200"], DOORS)
    rec = door_recipe()
    rec["version"] += 1
    ok(bench.run("family.register", {"recipe": rec, "name": "버전다름", "type_values": {"width": 700.0}}))
    r = ok(exp(bench))
    assert r["counts"] == {"types": 1, "skipped": 3, "lossy": 0} and {s["code"] for s in r["skipped"]} == {"other_recipe"}
    r = ok(exp(bench, versions="all"))
    assert r["counts"] == {"types": 4, "skipped": 0, "lossy": 0} and r["versions"]["types_by_version"] == {str(V0 + 1): 1, str(V0): 3}
    assert [l.split(",")[0] for l in read(bench).decode().split("\r\n")[1:] if l] == ["D900", "D1000", "D1200", "버전다름"]
    got = {i["name"]: i["values"] for i in lst(bench, recipe=rec)["items"]}
    assert got["D900"]["width"] == 900.0 and got["버전다름"]["width"] == 700.0 and "extra_columns" not in r["versions"]   # 열이 같으니 가장 높은 version 으로 그대로 읽힌다
    h = hashes(bench)
    again = ok(bench.run("family.catalog.load", {"catalog": "c.txt", "recipe": rec, "types": ["버전다름"]}))
    assert again["loaded"][0]["status"] == "unchanged" and hashes(bench) == h


def test_5_같은_이름은_가장_높은_version_만_쓰고_알린다(bench):
    reg_rich(bench, 1, "같은이름", {"width": 900.0})
    reg_rich(bench, 2, "같은이름", {"width": 950.0})
    reg_rich(bench, 1, "구형만", {"width": 910.0})
    r = ok(exp(bench, family="user.rich", versions="all"))
    assert r["counts"] == {"types": 2, "skipped": 1, "lossy": 0} and r["skipped"][0]["code"] == "shadowed" and "더 높은 version(2)" in r["skipped"][0]["reason"]
    assert r["versions"]["types_by_version"] == {"2": 1, "1": 1}
    rows = {x.name: x.cells for x in CAT.parse(read(bench).decode("utf-8")).rows}
    assert sorted(rows) == ["같은이름", "구형만"]                                                                # 같은 이름은 한 줄(높은 version 의 값)
    top ={i["name"]: i["values"]["width"] for i in ok(bench.run("family.catalog.list", {"catalog": "c.txt", "recipe": rich(2)}, project=None))["items"]}
    assert top == {"같은이름": 950.0, "구형만": 910.0}
    # 같은 version·같은 내용의 같은 이름은 이전처럼 거절(한 줄로 쓸 수 없다)
    twin = ok(bench.run("family.register", {"recipe": rich(2), "name": "같은이름", "type_values": {"width": 960.0}}))["id"]
    e = err(exp(bench, family="user.rich", versions="all"))
    assert e["details"]["duplicates"] == ["같은이름"] and twin


def test_5_종류가_충돌하는_version_의_유형은_건너뛴다(bench):
    reg_rich(bench, 1, "구형", {"width": 900.0, "ratio": 2.5})
    reg_rich(bench, 2, "신형", {"width": 800.0, "ratio": 3}, ratio={"kind": "type", "type": "int", "default": 2})   # ratio: 수 -> 정수(머리글 종류가 다르다)
    r = ok(exp(bench, family="user.rich", versions="all"))
    assert r["counts"] == {"types": 1, "skipped": 1, "lossy": 0} and r["skipped"][0]["code"] == "param_conflict" and "ratio" in r["skipped"][0]["reason"]
    assert [row.name for row in CAT.parse(read(bench).decode("utf-8")).rows] == ["신형"]
    assert "ratio##INTEGER##" in read(bench).decode("utf-8")
    e = err(exp(bench, family="user.rich", versions="all", types=["구형"]))
    assert e["details"]["skipped"][0]["code"] == "param_conflict"                                              # 쓸 수 있는 유형이 하나도 없으면 거절


def test_5_types_고르기와_없는_이름(bench):
    load(bench, ["D900", "D1000", "D1200"], DOORS)
    rec = door_recipe()
    rec["version"] += 1
    ok(bench.run("family.register", {"recipe": rec, "name": "버전다름", "type_values": {"width": 700.0}}))
    r = ok(exp(bench, versions="all", types=["D1200", "버전다름"]))
    assert r["counts"]["types"] == 2 and [l.split(",")[0] for l in read(bench).decode().split("\r\n")[1:] if l] == ["D1200", "버전다름"]
    e = err(exp(bench, versions="all", types=["D900", "없음"]), "NOT_FOUND")
    assert e["details"] == {"missing": ["없음"], "total": 1}


def test_5_범위를_벗어난_옛_값은_lossy_로_알린다(bench):
    reg_rich(bench, 1, "큰옛값", {"tilt": 80.0, "width": 900.0})
    tight = {"tilt": {"kind": "type", "type": "number", "unit": "deg", "default": 15, "min": -45, "max": 45}}
    reg_rich(bench, 2, "신형", {"width": 800.0}, **tight)
    r = ok(exp(bench, family="user.rich", versions="all"))
    assert r["counts"] == {"types": 2, "skipped": 0, "lossy": 1} and r["lossy"] == ["큰옛값"]                   # 가장 높은 version 의 범위(±45)를 벗어나 읽으면 받아들여지지 않는다


def test_5_피트_인치와_여러_version_을_함께_쓴다(bench):
    load(bench, ["F3", "F35"], FT_HDR + "\n" + FT_ROWS)
    rec = door_recipe()
    rec["version"] += 1
    ok(bench.run("family.register", {"recipe": rec, "name": "신형", "type_values": {"width": 1066.8, "height": 2133.6, "frame_w": 50.8, "leaf_t": 38.1}}))
    r = ok(exp(bench, versions="all", length_format="feet_inches"))
    assert r["counts"] == {"types": 3, "skipped": 0, "lossy": 0} and r["ftin"]["inexact"] == 0 and r["versions"]["types_by_version"] == {str(V0 + 1): 1, str(V0): 2}


# ---------------------------------------------------------------- 6. 하위호환
def test_6_옵션을_주지_않은_내보내기는_바이트가_이전과_같다_저장_다시_열기도(tmp_path):
    def export_to(s, name):
        a = {"family": "door.single", "path": name}
        return ok(s.run("family.catalog.export", a, confirm=err(s.run("family.catalog.export", a), "CONFIRM_REQUIRED")["details"]["confirm_token"]))
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D1200", "D900", "D1000"]}))
        r = export_to(s, "x.txt")
        assert set(r) == {"path", "family", "unit", "angle_unit", "encoding", "newline", "counts", "columns", "columns_total", "bytes", "sha256", "rev", "snapshot"}   # 새 키가 없다
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        export_to(s, "y.txt")
    finally:
        s.close()
    assert (tmp_path / "x.txt").read_bytes() == (tmp_path / "y.txt").read_bytes() == GOLD_MM.encode("utf-8")


def test_6_새_기능을_쓰지_않으면_프로젝트_해시_IFC_바이트가_그대로다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        load(b, ["D900", "D1000"], DOORS)
        h = hashes(b)
        rev = b.hashes()["rev"]
        x4 = b.export("a.ifc").read_bytes()
        ok(exp(b, length_format="feet_inches"))                                                                 # 내보내기는 프로젝트를 바꾸지 않는다
        ok(exp(b, versions="all"))
        err(exp(b, family="door.double"), "NOT_FOUND")
        assert hashes(b) == h and b.hashes()["rev"] == rev and b.export("b.ifc").read_bytes() == x4
    finally:
        b.close()


def test_6_IFC4_IFC2X3_검증_오류_0_피트_인치로_불러온_유형(tmp_path):
    import ifcopenshell
    import ifcopenshell.validate

    def errors(f):
        lg = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(f, lg, express_rules=True)
        return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = {x["name"]: x["type"] for x in load(b, ["F3", "F35"], FT_HDR + "\n" + FT_ROWS)["loaded"]}
        ok(b.run("family.place", {"id": "0" * 21 + "7", "type": ids["F3"], "host": F.W3, "offset": 5000}))
        f = ifcopenshell.open(str(b.export("a.ifc")))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["F3", "F35"] and errors(f) == []
        assert b.destructive("ifc.export", {"path": "a2.ifc", "schema": "IFC2X3"})["ok"]
        assert errors(ifcopenshell.open(str(tmp_path / "a2.ifc"))) == []
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        r = b.import_ifc("e1.ifc", "imp.dobim")
        assert r["ok"] and r["result"]["elements"]["foreign"] == 0 and r["result"]["elements"]["detached"] == 0
        assert S.trip(b.hashes("imp.dobim")) == h0 and b.export("e2.ifc", "imp.dobim").read_bytes() == e1.read_bytes()
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 레지스트리·스키마
def test_7_레지스트리와_스키마():
    reg = registry.load()
    d = reg["family.catalog.export"]
    sch = d.describe()["input_schema"]["properties"]
    assert sch["length_format"]["enum"] == ["decimal", "feet_inches"] and sch["versions"]["enum"] == ["latest", "all"]
    assert sch["ftin_denominator"]["enum"] == [1, 2, 4, 8, 16, 32, 64, 128, 256] and sch["ftin_denominator"]["default"] == 64
    assert sch["length_format"]["default"] == "decimal" and sch["versions"]["default"] == "latest"
    assert d.describe()["input_schema"]["required"] == ["family", "path"]
    assert len(d.examples) >= 3 and len(reg["family.catalog.list"].examples) >= 2
    for n in ("family.catalog.export", "family.catalog.list"):
        for ex in reg[n].examples:
            reg[n].args_model.model_validate(ex)
    assert len(reg) == 448                                                                                     # 명령 9개를 더한 W2 예순 번째 PR 이 기대 개수를 417 -> 426 으로 고쳤고, 명령 12개를 더한 W2 예순두 번째 PR 이 426 -> 438 로, 명령 1개(dopt.work.set)를 더한 W2 예순세 번째 PR 이 438 -> 439 로 고쳤다, 명령 1개(dopt.copy)를 더한 W2 예순네 번째 PR 이 439 -> 440 으로 고쳤다, 명령 1개(schedule.compare)를 더한 W2 예순다섯 번째 PR 이 440 -> 441 로 고쳤다, 명령 1개(phase.follow_host)를 더한 W2 일흔 번째 PR 이 441 -> 442 로 고쳤다, 명령 2개(phase.filter.set·phase.graphic.set)를 더한 W2 일흔두 번째 PR 이 442 -> 444 로 고쳤다, 명령 1개(space.rebound)를 더한 W2 일흔네 번째 PR 이 444 -> 445 로 고쳤다, 명령 1개(phase.move)를 더한 W2 일흔여섯 번째 PR 이 445 -> 446 으로 고쳤다, 명령 2개(spacesep.create·spacesep.set)를 더한 W2 여든한 번째 PR 이 446 -> 448 로 고쳤다


def test_7_예시가_성공한다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        reg = registry.load()
        ok(b.run("family.register", {"id": "0" * 21 + "2", "family": "door.single", "type_values": {"width": 1100.0}, "name": "D1100"}))   # tools/parity.py 의 준비와 같다
        for ex in reg["family.catalog.export"].examples:
            assert b.destructive("family.catalog.export", ex)["ok"]
        for ex in reg["family.catalog.list"].examples:
            assert b.run("family.catalog.list", ex, project=None)["ok"]                                         # 첫 예시는 범위 밖 행 하나를 일부러 보인다
        ft = [e for e in reg["family.catalog.list"].examples if "'" in e["text"]][0]
        got = {i["name"]: i["values"] for i in ok(b.run("family.catalog.list", ft, project=None))["items"]}
        assert got["D3ft"] == {"width": 914.4, "height": 2095.5} and got["D36in"] == {"width": 914.4, "height": 2146.3}
    finally:
        b.close()


def test_7_동작_표에_올라_있다():
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    by = {a["id"]: a for a in acts}
    assert by["family.catalog.export"]["commands"] == ["family.catalog.export"] and "피트·인치" in by["family.catalog.export"]["label"] and "version" in by["family.catalog.export"]["label"]
    assert by["family.catalog"]["commands"] == ["family.catalog.list", "family.catalog.load"] and "피트·인치" in by["family.catalog"]["label"]
