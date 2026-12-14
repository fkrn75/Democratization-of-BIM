# SPDX-License-Identifier: MPL-2.0
"""W2 쉰여덟 번째 PR(유형 카탈로그 면적·체적 열: 114.9 후속 — 면적(mm2)·체적(mm3) 수 매개변수, AREA·VOLUME 열 읽기·내보내기).

1. 기준(이전 동작): 면적·체적 머리글은 레시피 없이도 읽혔고 레시피에 면적·체적 매개변수가 없어 레시피를 주면 AREA·VOLUME 열이 거절되었다.
   면적·체적 열이 없는 카탈로그의 읽기 결과·내보낸 바이트·응답 키는 그대로, 기본 라이브러리 레시피에는 면적·체적 매개변수가 없다
2. 읽기 단위표: Revit 유형 카탈로그의 단위 이름(SQUARE_*·CUBIC_*·LITERS) 환산 계수를 정확값(1 in = 25.4 mm)과 따로 대조, 모르는 단위 거절
3. 레시피와 맞춰 보기: AREA 는 mm2·VOLUME 은 mm3 수 매개변수에만, 길이·각도·단위 없는 수·정수·문자와 서로 어긋나면 그 열만 kind_mismatch
4. 행·칸 오류: 단위 글자가 붙은 칸(`12 m2`)·피트 기호·범위 밖·레시피 범위 밖은 그 행만 오류
5. 내보내기: 열 머리글·기본 단위(내부 mm²·mm³)·단위 선택·글자 규칙·lossy 규칙(길이 십진 칸과 같다)·응답 키(열이 있을 때만)
6. 왕복: 읽기 -> 내보내기 -> 읽기가 같은 유형 값·같은 해시, 다른 프로젝트에 불러와도 같은 유형 id, Revit 모양(SQUARE_FEET·CUBIC_FEET) 입력
7. IFC: 면적·체적 매개변수를 속성으로 싣는 레시피의 IFC4·IFC2X3 검증 오류 0·왕복 해시
8. 레지스트리·스키마·예시·동작 표
합성 데이터만 쓴다."""
import csv
import io
import json
import random
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import registry
from dobim_core.family import catalog as CAT
from dobim_core.family import evaluate as FE
from dobim_core.family import recipe as R
from test_w2_catalog_units import DOORS, GOLD_MM, S, door_recipe, err, exp, hashes, load, ok, read, types_of

LIB = Path(F.__file__).parent / "family" / "library"
FID = "0" * 21 + "7"   # 문 인스턴스 id

IN = Fraction(254, 10)          # 1 in = 25.4 mm 정확값(국제 인치)
FT = 12 * IN
YD = 3 * FT
# 단위 이름 -> 정확한 mm² 또는 mm³ 값(환산 계수 표를 따로 대조하는 기준: 코드의 표를 읽지 않고 정의에서 구한다)
AREA_EXACT = {"SQUARE_MILLIMETERS": Fraction(1), "SQUARE_CENTIMETERS": Fraction(100), "SQUARE_METERS": Fraction(10 ** 6), "SQUARE_INCHES": IN ** 2, "SQUARE_FEET": FT ** 2}
VOLUME_EXACT = {"CUBIC_MILLIMETERS": Fraction(1), "CUBIC_CENTIMETERS": Fraction(1000), "CUBIC_METERS": Fraction(10 ** 9), "CUBIC_INCHES": IN ** 3, "CUBIC_FEET": FT ** 3,
                "CUBIC_YARDS": YD ** 3, "LITERS": Fraction(10 ** 6)}


def areal(version=1, drop=(), add=None, **retype):
    """user.areal: door.single 에 면적(mm2)·체적(mm3)·단위 없는 수·정수 유형 매개변수와 그 값을 속성으로 싣는 속성셋을 더한 합성 레시피."""
    data = door_recipe()
    data["id"] = "user.areal"
    data["version"] = version
    data["params"].update({
        "glass_area": {"kind": "type", "type": "number", "unit": "mm2", "default": 1800000, "min": 0, "max": 50000000},
        "tank": {"kind": "type", "type": "number", "unit": "mm3", "default": 200000000, "min": 0, "max": 1e12},
        "ratio": {"kind": "type", "type": "number", "unit": "none", "default": 1.5},
        "count": {"kind": "type", "type": "int", "default": 2}})
    data["psets"]["DoBIM_Quantities"] = {"on": "type", "props": {"GlassArea": {"expr": "glass_area"}, "TankVolume": {"expr": "tank"}}}
    for k in drop:
        del data["params"][k]
    data["params"].update(add or {})
    for k, v in retype.items():
        data["params"][k] = v
    return data


@pytest.fixture
def bench(tmp_path):
    b = S.Bench(tmp_path)
    S.build_authored(b)
    yield b
    b.close()


def reg(b, name, tv=None, version=1, **kw):
    return ok(b.run("family.register", {"recipe": areal(version, **kw), "name": name, "type_values": tv or {}}))


def ex_a(b, **kw):
    return exp(b, family="user.areal", **kw)


def col(h):
    return CAT._column(1, h)


def listed(b, text=None, **kw):
    """레시피 user.areal 로 읽은 list 결과(파일 c.txt 또는 text)."""
    a = {"recipe": areal(), **kw}
    a.update({"text": text} if text is not None else {"catalog": "c.txt"})
    return ok(b.run("family.catalog.list", a, project=None))


def values_of(p):
    r, _ = FE.load_recipe(p["recipe"])
    return FE.resolve_values(r, p["type_values"], None)[0]


# ---------------------------------------------------------------- 1. 기준(이전 동작)
def test_1_면적_체적_머리글은_레시피_없이도_읽히고_내부_mm2_mm3_로_환산된다(bench):
    text = ",glass##AREA##SQUARE_METERS,tank##VOLUME##LITERS,small##AREA##SQUARE_FEET\nW1,1.5,200,0.25\nW2,0,0.001,10\n"
    r = ok(bench.run("family.catalog.list", {"text": text}, project=None))
    assert r["errors"] == [] and {c["kind"] for c in r["columns"]} == {"AREA", "VOLUME"}
    assert {i["name"]: i["values"] for i in r["items"]} == {"W1": {"glass": 1500000.0, "tank": 200000000.0, "small": 23225.76},
                                                           "W2": {"glass": 0.0, "tank": 1000.0, "small": 929030.4}}


def test_1_면적_체적_열이_없는_레시피는_내보낸_바이트와_응답_키가_이전과_같다(bench):
    load(bench, ["D900", "D1000", "D1200"], DOORS)
    r = ok(exp(bench))
    assert read(bench).decode("utf-8") == GOLD_MM
    assert set(r) == {"path", "family", "unit", "angle_unit", "encoding", "newline", "counts", "columns", "columns_total", "bytes", "sha256", "rev", "snapshot"}   # area_unit·volume_unit 키가 없다
    r2 = ok(exp(bench, area_unit="SQUARE_METERS", volume_unit="LITERS"))                                          # 면적·체적 열이 없는 패밀리는 그 옵션을 무시한다
    assert read(bench).decode("utf-8") == GOLD_MM and set(r2) == set(r) and r2["sha256"] == r["sha256"]


def test_1_기본_라이브러리_레시피에는_면적_체적_매개변수가_없다():
    units = set()
    for f in sorted(LIB.glob("*.json")):
        for p in json.loads(f.read_text(encoding="utf-8"))["params"].values():
            units.add(p.get("unit"))
    assert units <= {"mm", "deg", "none", None}                                                                   # 기존 패밀리의 값·해시·IFC 는 이번 변경과 무관하다


def test_1_기본_문_레시피로_AREA_열은_여전히_거절되고_안내가_길이를_권한다(bench):
    text = ",width##AREA##SQUARE_METERS\nD1,1\n"
    r = ok(bench.run("family.catalog.list", {"text": text, "family": "door.single"}, project=None))
    assert r["errors"][0]["code"] == "kind_mismatch" and "AREA" in r["errors"][0]["message"] and "LENGTH" in r["errors"][0]["message"]
    e = err(bench.run("family.catalog.load", {"text": text, "family": "door.single", "types": ["D1"]}), "FAMILY_INVALID")
    assert "AREA" in e["message"]


def test_1_unit_은_mm2_mm3_만_새로_받는다():
    for u in ("mm2", "mm3"):
        assert R.Param(kind="type", type="number", unit=u, default=1).unit == u
    assert R.Param(kind="type", default=1).unit == "mm"                                                           # 생략하면 길이 그대로
    for bad in ("m2", "cm2", "ft2", "area", "MM2"):
        with pytest.raises(Exception):
            R.Param(kind="type", type="number", unit=bad, default=1)
    for t, d in (("int", 1), ("bool", True), ("text", "a")):
        with pytest.raises(Exception):
            R.Param(kind="type", type=t, unit="mm2", default=d)                                                   # 수가 아닌 매개변수는 단위가 none 이다


# ---------------------------------------------------------------- 2. 읽기 단위표
@pytest.mark.parametrize("unit,exact", sorted(AREA_EXACT.items()))
def test_2_면적_단위_환산_계수는_정확값이다(unit, exact):
    c = col(f"a##AREA##{unit}")
    assert c.error is None and Fraction(Decimal(repr(c.factor))) == exact
    assert CAT.dim_value(c, "1") == float(exact) and CAT.dim_value(c, "0.5") == round(float(exact / 2), 9)


@pytest.mark.parametrize("unit,exact", sorted(VOLUME_EXACT.items()))
def test_2_체적_단위_환산_계수는_정확값이다(unit, exact):
    c = col(f"v##VOLUME##{unit}")
    assert c.error is None and Fraction(Decimal(repr(c.factor))) == exact
    assert CAT.dim_value(c, "1") == float(exact) and CAT.dim_value(c, "2.5") == round(float(exact * Fraction(5, 2)), 9)


def test_2_단위_사이의_항등식():
    def v(kind, unit, s):
        return CAT.dim_value(col(f"x##{kind}##{unit}"), s)
    assert v("AREA", "SQUARE_FEET", "1") == v("AREA", "SQUARE_INCHES", "144") == 92903.04
    assert v("AREA", "SQUARE_METERS", "1") == v("AREA", "SQUARE_CENTIMETERS", "10000") == v("AREA", "SQUARE_MILLIMETERS", "1000000")
    assert v("VOLUME", "LITERS", "1") == v("VOLUME", "CUBIC_CENTIMETERS", "1000") == 1000000.0
    assert v("VOLUME", "CUBIC_METERS", "1") == v("VOLUME", "LITERS", "1000") == 1e9
    assert v("VOLUME", "CUBIC_YARDS", "1") == v("VOLUME", "CUBIC_FEET", "27") == v("VOLUME", "CUBIC_INCHES", "46656") == 764554857.984
    assert v("AREA", "SQUARE_METERS", "0.1") == 100000.0 and v("AREA", "SQUARE_METERS", "1.1") == 1100000.0     # 부동소수 잡음(1100000.0000000002)이 없다


def test_2_무작위_글자의_환산이_정확한_유리수_계산과_같다():
    rnd = random.Random(58)
    for kind, table in (("AREA", AREA_EXACT), ("VOLUME", VOLUME_EXACT)):
        for unit, exact in table.items():
            c = col(f"x##{kind}##{unit}")
            for _ in range(60):
                s = f"{rnd.randint(0, 99999)}.{rnd.randint(0, 99999):05d}" if rnd.random() < .7 else str(rnd.randint(0, 10 ** 6))
                assert CAT.dim_value(c, s) == round(float(Fraction(s) * exact), 9), (unit, s)


@pytest.mark.parametrize("h,code", [("a##AREA##", "unit_required"), ("a##AREA", "unit_required"), ("a##VOLUME##", "unit_required"),
                                    ("a##AREA##SQUARE_YARDS", "unknown_unit"), ("a##AREA##M2", "unknown_unit"), ("a##AREA##CUBIC_METERS", "unknown_unit"),
                                    ("a##AREA##LITERS", "unknown_unit"), ("a##VOLUME##SQUARE_METERS", "unknown_unit"), ("a##VOLUME##GALLONS", "unknown_unit"),
                                    ("a##VOLUME##CUBIC_KILOMETERS", "unknown_unit"), ("a##AREA##METERS", "unknown_unit"), ("a##LENGTH##LITERS", "unknown_unit"),
                                    ("a##NUMBER##LITERS", "unit_not_allowed")])
def test_2_모르는_단위와_잘못된_짝은_그_열만_머리글_오류다(h, code):
    assert col(h).error["code"] == code


def test_2_단위_이름은_대소문자를_가리지_않고_받는다_기존_규칙():
    assert col("a##area##square_feet").factor == 92903.04 and col("a##Volume##Liters").factor == 1e6


def test_2_받는_단위_목록이_고정되어_있다():
    assert CAT.AREA_UNITS == ("SQUARE_MILLIMETERS", "SQUARE_CENTIMETERS", "SQUARE_METERS", "SQUARE_INCHES", "SQUARE_FEET")
    assert CAT.VOLUME_UNITS == ("CUBIC_MILLIMETERS", "CUBIC_CENTIMETERS", "CUBIC_METERS", "CUBIC_INCHES", "CUBIC_FEET", "CUBIC_YARDS", "LITERS")
    assert CAT.LENGTH_UNITS == ("MILLIMETERS", "CENTIMETERS", "METERS", "INCHES", "FEET") and CAT.ANGLE_UNITS == ("DEGREES", "RADIANS")   # 길이·각도 목록은 그대로
    assert "LITERS" in col("a##VOLUME##X").error["message"] and "SQUARE_FEET" in col("a##AREA##X").error["message"]    # 오류 문장이 받는 단위를 알린다


# ---------------------------------------------------------------- 3. 레시피와 맞춰 보기
def test_3_AREA_는_mm2_VOLUME_은_mm3_수_매개변수에만_묶인다(bench):
    text = ",glass_area##AREA##SQUARE_METERS,tank##VOLUME##CUBIC_METERS,width##LENGTH##METERS\nA,1.2,0.5,1\n"
    r = listed(bench, text)
    assert r["errors"] == [] and r["items"][0]["values"] == {"glass_area": 1200000.0, "tank": 500000000.0, "width": 1000.0}
    assert [c["param"] for c in r["columns"]] == ["glass_area", "tank", "width"] and all(c["ok"] for c in r["columns"])


@pytest.mark.parametrize("header,param", [("AREA##SQUARE_METERS", "tank"), ("VOLUME##CUBIC_METERS", "glass_area"), ("LENGTH##METERS", "glass_area"), ("LENGTH##METERS", "tank"),
                                           ("ANGLE##DEGREES", "glass_area"), ("NUMBER##", "glass_area"), ("NUMBER##", "tank"), ("INTEGER##", "glass_area"),
                                           ("OTHER##", "glass_area"), ("OTHER##", "tank"), ("TEXT##", "tank"), ("YESNO##", "glass_area"),
                                           ("AREA##SQUARE_METERS", "width"), ("VOLUME##LITERS", "height"), ("AREA##SQUARE_METERS", "count"), ("AREA##SQUARE_METERS", "ratio"),
                                           ("VOLUME##LITERS", "fire_rating"), ("AREA##SQUARE_METERS", "is_external")])
def test_3_어긋난_짝은_그_열만_kind_mismatch_이고_다른_열은_읽는다(bench, header, param):
    r = listed(bench, f",{param}##{header},leaf_t##LENGTH##MILLIMETERS\nA,1,40\n")
    bad = [e for e in r["errors"] if e["code"] == "kind_mismatch"]
    assert len(bad) == 1 and bad[0]["column"] == 1 and param in bad[0]["message"]
    assert [c["ok"] for c in r["columns"]] == [False, True] and r["items"][0]["values"] == {"leaf_t": 40.0}


def test_3_어긋난_짝이_있으면_load_는_아무것도_만들지_않고_거절한다(bench):
    h = hashes(bench)
    e = err(bench.run("family.catalog.load", {"text": ",glass_area##VOLUME##LITERS\nA,1\n", "recipe": areal(), "types": ["A"]}), "FAMILY_INVALID")
    assert "glass_area" in e["message"] and "VOLUME" in e["message"] and hashes(bench) == h


def test_3_안내문은_단위에_맞는_머리글을_권한다(bench):
    def why(header, param):
        return listed(bench, f",{param}##{header}\nA,1\n")["errors"][0]["message"]
    assert "AREA·VOLUME 머리글" in why("LENGTH##METERS", "glass_area") and "AREA·VOLUME 머리글" in why("NUMBER##", "tank")
    assert "LENGTH·ANGLE 머리글" in why("NUMBER##", "width")                                                       # 기존 안내문은 그대로
    assert "수(mm2)" in why("LENGTH##METERS", "glass_area") and "수(mm3)" in why("LENGTH##METERS", "tank")


def test_3_unknown_ignore_는_종류_불일치를_무시하지_않는다(bench):
    r = listed(bench, ",glass_area##VOLUME##LITERS,nothing##AREA##SQUARE_FEET\nA,1,2\n", unknown="ignore")
    assert [e["code"] for e in r["errors"]] == ["kind_mismatch"] and r["ignored"] == ["nothing"]


# ---------------------------------------------------------------- 4. 행·칸 오류
@pytest.mark.parametrize("cell", ["12 m2", "12m2", "1,5", "3'", "3\"", "1/2", "abc", "1e", "--1", "1.2.3", "0x10", "1" * 41, "1e400", "∞"])
def test_4_단위_글자_기호가_붙은_칸은_그_행만_bad_value_이다(bench, cell):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(["B", cell, "100"])
    r = listed(bench, ",glass_area##AREA##SQUARE_METERS,tank##VOLUME##LITERS\nA,1,2\n" + buf.getvalue())
    assert [i["name"] for i in r["items"]] == ["A"] and r["counts"] == {"types": 2, "valid": 1, "invalid": 1}
    e = r["errors"][0]
    assert e["code"] == "bad_value" and e["name"] == "B" and e["column"] == 1 and "glass_area" in e["message"]


def test_4_레시피_범위를_넘으면_그_행만_오류이고_빈_칸은_기본값이다(bench):
    text = ",glass_area##AREA##SQUARE_METERS,tank##VOLUME##LITERS\nOK,1,2\n음수,-1,2\n너무큼,100,2\n큼체적,1,9999999\n빈칸,,\n"
    r = listed(bench, text)
    assert [i["name"] for i in r["items"]] == ["OK", "빈칸"] and r["items"][1]["values"] == {}                       # 빈 칸은 값에 넣지 않는다(레시피 기본값)
    assert sorted(e["name"] for e in r["errors"]) == ["너무큼", "음수", "큼체적"] and all(e["code"] == "bad_value" for e in r["errors"])
    lo = ok(bench.run("family.catalog.load", {"text": text, "recipe": areal(), "types": ["OK", "음수", "빈칸"]}))
    assert lo["counts"]["created"] == 2 and [x["name"] for x in lo["rejected"]] == ["음수"]
    tv = {n: values_of(p) for n, p in types_of(bench).items()}
    assert (tv["OK"]["glass_area"], tv["OK"]["tank"]) == (1000000.0, 2000000.0) and (tv["빈칸"]["glass_area"], tv["빈칸"]["tank"]) == (1800000.0, 200000000.0)


def test_4_읽기_범위는_1e15_이고_넘으면_그_행만_오류다():
    assert CAT.dim_value(col("v##VOLUME##CUBIC_METERS"), "1000000") == 1e15
    for h, s in (("v##VOLUME##CUBIC_METERS", "1000001"), ("a##AREA##SQUARE_METERS", "1e10")):
        with pytest.raises(ValueError):
            CAT.dim_value(col(h), s)


def test_4_피트_인치_기호는_길이_칸만_읽는다_114_규칙_그대로():
    with pytest.raises(ValueError):
        CAT.dim_value(col("a##AREA##SQUARE_FEET"), "3'-0\"")
    assert CAT.dim_value(col("a##LENGTH##FEET"), "3'-0\"") == 914.4


# ---------------------------------------------------------------- 5. 내보내기
def test_5_머리글_기본_단위는_내부_단위이고_값은_내부_값_그대로다(bench):
    reg(bench, "유리A", {"glass_area": 1800000.0, "tank": 200000000.0})
    reg(bench, "유리B", {"glass_area": 1234567.5, "tank": 1000.0, "width": 1000.0})
    r = ok(ex_a(bench))
    t = read(bench).decode("utf-8").split("\r\n")
    assert t[0] == (",count##INTEGER##,fire_rating##OTHER##,frame_w##LENGTH##MILLIMETERS,glass_area##AREA##SQUARE_MILLIMETERS,height##LENGTH##MILLIMETERS,"
                    "is_external##YESNO##,leaf_t##LENGTH##MILLIMETERS,ratio##NUMBER##,tank##VOLUME##CUBIC_MILLIMETERS,width##LENGTH##MILLIMETERS")
    assert t[1] == "유리A,2,NONE,50,1800000,2100,no,40,1.5,200000000,900" and t[2] == "유리B,2,NONE,50,1234567.5,2100,no,40,1.5,1000,1000"
    assert r["area_unit"] == "SQUARE_MILLIMETERS" and r["volume_unit"] == "CUBIC_MILLIMETERS" and r["counts"]["lossy"] == 0
    kinds = {c["name"]: (c["kind"], c.get("unit")) for c in r["columns"]}
    assert kinds["glass_area"] == ("AREA", "SQUARE_MILLIMETERS") and kinds["tank"] == ("VOLUME", "CUBIC_MILLIMETERS") and kinds["ratio"] == ("NUMBER", None)


def test_5_단위를_고르면_머리글과_값_글자가_바뀐다(bench):
    reg(bench, "유리A", {"glass_area": 1800000.0, "tank": 200000000.0})
    r = ok(ex_a(bench, area_unit="SQUARE_METERS", volume_unit="LITERS"))
    t = read(bench).decode("utf-8").split("\r\n")
    assert "glass_area##AREA##SQUARE_METERS" in t[0] and "tank##VOLUME##LITERS" in t[0] and t[1] == "유리A,2,NONE,50,1.8,2100,no,40,1.5,200,900"
    assert r["area_unit"] == "SQUARE_METERS" and r["volume_unit"] == "LITERS"
    ok(ex_a(bench, area_unit="SQUARE_FEET", volume_unit="CUBIC_YARDS"))
    t = read(bench).decode("utf-8").split("\r\n")
    assert "glass_area##AREA##SQUARE_FEET" in t[0] and "tank##VOLUME##CUBIC_YARDS" in t[0]


@pytest.mark.parametrize("au", CAT.AREA_UNITS)
@pytest.mark.parametrize("vu", CAT.VOLUME_UNITS)
def test_5_단위_조합마다_list_값이_프로젝트_값과_같고_load_는_모두_unchanged_이다(bench, au, vu):
    reg(bench, "유리A", {"glass_area": 1800000.0, "tank": 200000000.0})
    reg(bench, "유리B", {"glass_area": 123456.789, "tank": 12345.6789012, "width": 1000.0})
    reg(bench, "유리C", {"glass_area": 0.0, "tank": 0.0, "width": 700.0})
    r = ok(ex_a(bench, area_unit=au, volume_unit=vu))
    assert r["counts"] == {"types": 3, "skipped": 0, "lossy": 0}, r
    items = {i["name"]: i["values"] for i in listed(bench)["items"]}
    for n, p in types_of(bench).items():
        if p["recipe"]["id"] == "user.areal":
            tv = values_of(p)
            assert items[n]["glass_area"] == tv["glass_area"] and items[n]["tank"] == tv["tank"], (n, au, vu)
    h = hashes(bench)
    again = ok(bench.run("family.catalog.load", {"catalog": "c.txt", "recipe": areal(), "types": ["유리A", "유리B", "유리C"]}))
    assert again["counts"]["unchanged"] == 3 and hashes(bench) == h


def test_5_큰_정수는_지수_표기_없이_정수로_나온다(bench):
    reg(bench, "큰값", {"glass_area": 50000000.0, "tank": 1e12})
    ok(ex_a(bench))
    row = read(bench).decode("utf-8").split("\r\n")[1].split(",")
    assert "50000000" in row and "1000000000000" in row and not any("e" in c.lower() for c in row[3:])


def test_5_9자리를_넘는_값은_lossy_이고_가장_가까운_글자를_쓴다_길이_칸과_같다(bench):
    reg(bench, "미세", {"glass_area": 1.23456789012, "tank": 5.000000000123})
    e = ex_a(bench)
    r = ok(e)
    assert r["counts"]["lossy"] == 1 and r["lossy"] == ["미세"] and any("다시 읽으면 값이 달라진다" in w for w in e["warnings"])
    got = listed(bench)["items"][0]["values"]
    assert got["glass_area"] == 1.23456789 and got["tank"] == 5.0                                                 # 읽기가 소수 9자리로 반올림


def test_5_큰_단위의_미세한_값은_자릿수를_늘려_쓴다_건너뛰지_않는다():
    """CUBIC_METERS 는 계수가 1e9 라 소수 9자리 mm³ 를 되읽으려면 단위 값에 18자리가 필요하다(길이 단위는 16자리로 충분했다)."""
    v = 12345.6789012
    s = CAT.dim_text(v, 1e9)
    assert s is not None and len(s) <= CAT.NUM_CHARS_MAX and CAT.scale_dim(1e9, s) == v
    assert CAT.dim_text(1.0, 1e9) == "0.000000001" and CAT.dim_text(2.5e9, 1e9) == "2.5"
    assert CAT.dim_text(900.0, 1000.0) == "0.9" and CAT.dim_text(900.0, 1.0) == "900"                             # 길이 칸 글자는 이전과 같다


def test_5_무작위_값의_모든_단위_왕복이_정확하다():
    rnd = random.Random(580)
    for kind, table in (("AREA", AREA_EXACT), ("VOLUME", VOLUME_EXACT)):
        for unit in table:
            c = col(f"x##{kind}##{unit}")
            for _ in range(80):
                v = round(rnd.choice([rnd.uniform(0, 1e6), rnd.uniform(0, 1e12), float(rnd.randint(0, 10 ** 9)), rnd.randint(0, 10 ** 6) / 1000]), 9)
                s = CAT.value_text(kind, c.factor, v)
                assert s is not None and CAT.dim_value(c, s) == v, (unit, v, s)                                     # 9자리 이내의 값은 어느 단위로 써도 되읽힌다


def test_5_피트_인치_길이_표기와_함께_써도_면적_체적_칸은_십진이다(bench):
    reg(bench, "유리A", {"glass_area": 1800000.0, "tank": 200000000.0, "width": 914.4})
    r = ok(ex_a(bench, length_format="feet_inches", area_unit="SQUARE_FEET"))
    t = read(bench).decode("utf-8").split("\r\n")
    h, row = t[0].split(","), next(csv.reader(io.StringIO(t[1])))
    assert "glass_area##AREA##SQUARE_FEET" in h and "width##LENGTH##FEET" in h and r["ftin"]["inexact"] == 3         # 근사 알림은 길이 칸만 센다(frame_w·height·leaf_t 는 눈금 위가 아니다). 면적 칸은 세지 않는다
    assert float(row[h.index("glass_area##AREA##SQUARE_FEET")]) == pytest.approx(1800000 / 92903.04, abs=1e-9) and row[h.index("width##LENGTH##FEET")] == "3' - 0\""
    assert listed(bench)["items"][0]["values"]["glass_area"] == 1800000.0


def test_5_여러_version_내보내기에서_면적_열의_종류가_어긋나면_건너뛴다(bench):
    reg(bench, "신형", {"glass_area": 2000000.0}, version=2)
    reg(bench, "구형", {"glass_area": 3.0}, version=1, glass_area={"kind": "type", "type": "number", "unit": "mm", "default": 5, "min": 0, "max": 100})   # 구형은 같은 이름이 길이
    r = ok(ex_a(bench, versions="all"))
    assert [s["code"] for s in r["skipped"]] == ["param_conflict"] and r["skipped"][0]["name"] == "구형" and r["counts"]["types"] == 1
    assert "glass_area##AREA##SQUARE_MILLIMETERS" in read(bench).decode("utf-8").split("\r\n")[0]


def test_5_옵션_검사(bench):
    m = registry.load()["family.catalog.export"].args_model
    for bad in ({"area_unit": "SQUARE_YARDS"}, {"area_unit": "LITERS"}, {"volume_unit": "SQUARE_METERS"}, {"volume_unit": "GALLONS"}, {"area_unit": "METERS"}, {"area_unit": "square_feet"}):
        with pytest.raises(Exception):
            m.model_validate({"family": "door.single", "path": "a.txt", **bad})
    for good in ({"area_unit": "SQUARE_FEET", "volume_unit": "CUBIC_YARDS"}, {"volume_unit": "LITERS", "length_format": "feet_inches"}, {"area_unit": "SQUARE_INCHES", "versions": "all"}):
        m.model_validate({"family": "door.single", "path": "a.txt", **good})
    e = bench.run("family.catalog.export", {"family": "door.single", "path": "c.txt", "area_unit": "SQUARE_YARDS"})
    assert not e["ok"] and e["error"]["code"] == "SCHEMA_INVALID"


# ---------------------------------------------------------------- 6. 왕복
def test_6_읽기_내보내기_읽기가_같은_유형이고_다른_프로젝트에서도_같은_id_해시다(tmp_path):
    a, b = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "b")
    try:
        for x in (a, b):
            S.build_authored(x)
        text = (",glass_area##AREA##SQUARE_FEET,tank##VOLUME##CUBIC_FEET,width##LENGTH##FEET,ratio##NUMBER##,count##INTEGER##\n"
                "창 A,12.5,3,3,2.5,1\n창 B,20,0.5,2.5,1,4\n창 C,0.25,100,3,,\n")
        names = ["창 A", "창 B", "창 C"]
        got = ok(a.run("family.catalog.load", {"text": text, "recipe": areal(), "types": names}))
        assert got["counts"]["created"] == 3
        ids = {x["name"]: x["type"] for x in got["loaded"]}
        ok(ex_a(a, area_unit="SQUARE_METERS", volume_unit="LITERS"))
        (b.ws / "c.txt").write_bytes((a.ws / "c.txt").read_bytes())
        got2 = ok(b.run("family.catalog.load", {"catalog": "c.txt", "recipe": areal(), "types": names}))
        assert {x["name"]: x["type"] for x in got2["loaded"]} == ids and got2["counts"]["created"] == 3             # 단위를 바꿔 쓰고 읽어도 같은 유형 id
        assert hashes(a) == hashes(b)
        for au, vu in (("SQUARE_MILLIMETERS", "CUBIC_FEET"), ("SQUARE_FEET", "CUBIC_YARDS"), ("SQUARE_INCHES", "CUBIC_CENTIMETERS")):
            ok(ex_a(a, area_unit=au, volume_unit=vu))
            assert ok(a.run("family.catalog.load", {"catalog": "c.txt", "recipe": areal(), "types": names}))["counts"]["unchanged"] == 3
    finally:
        a.close()
        b.close()


def test_6_Revit_모양_입력의_mm_값(bench):
    text = ",glass_area##AREA##SQUARE_FEET,tank##VOLUME##CUBIC_FEET,width##LENGTH##FEET\nR1,10.7639,1.5,3\n"
    got = ok(bench.run("family.catalog.load", {"text": text, "recipe": areal(), "types": ["R1"]}))
    tv = values_of(types_of(bench)["R1"])
    assert tv["glass_area"] == round(float(Fraction("10.7639") * FT ** 2), 9) and tv["tank"] == round(float(Fraction("1.5") * FT ** 3), 9) and tv["width"] == 914.4
    assert got["counts"]["created"] == 1


def test_6_같은_값을_다른_단위로_불러오면_reused_이다(bench):
    a = ok(bench.run("family.catalog.load", {"text": ",glass_area##AREA##SQUARE_METERS\nM,1.8\n", "recipe": areal(), "types": ["M"]}))
    b = ok(bench.run("family.catalog.load", {"text": ",glass_area##AREA##SQUARE_MILLIMETERS\nN,1800000\n", "recipe": areal(), "types": ["N"]}))
    assert b["counts"]["reused"] == 1 and b["loaded"][0]["type"] == a["loaded"][0]["type"]


def test_6_저장하고_다시_열어도_같은_바이트다(tmp_path):
    def export_to(s, name):
        a = {"family": "user.areal", "path": name, "area_unit": "SQUARE_INCHES"}
        return ok(s.run("family.catalog.export", a, confirm=err(s.run("family.catalog.export", a), "CONFIRM_REQUIRED")["details"]["confirm_token"]))
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("family.register", {"recipe": areal(), "name": "한", "type_values": {"glass_area": 1234.5, "tank": 99.0}}))
        r = export_to(s, "x.txt")
        assert r["area_unit"] == "SQUARE_INCHES"
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        export_to(s, "y.txt")
    finally:
        s.close()
    assert (tmp_path / "x.txt").read_bytes() == (tmp_path / "y.txt").read_bytes() and b"glass_area##AREA##SQUARE_INCHES" in (tmp_path / "x.txt").read_bytes()


# ---------------------------------------------------------------- 7. IFC
def test_7_IFC4_IFC2X3_검증_오류_0_면적_체적_속성은_내부_값으로_실린다_왕복(tmp_path):
    import ifcopenshell
    import ifcopenshell.util.element
    import ifcopenshell.validate

    def errors(f):
        lg = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(f, lg, express_rules=True)
        return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        got = ok(b.run("family.catalog.load", {"text": ",glass_area##AREA##SQUARE_METERS,tank##VOLUME##LITERS\n창 A,1.8,200\n", "recipe": areal(), "types": ["창 A"]}))
        ok(b.run("family.place", {"id": FID, "type": got["loaded"][0]["type"], "host": F.W3, "offset": 5000}))
        f = ifcopenshell.open(str(b.export("a4.ifc")))
        t = [x for x in f.by_type("IfcDoorType") if x.Name == "창 A"][0]
        ps = ifcopenshell.util.element.get_psets(t)["DoBIM_Quantities"]
        assert ps["GlassArea"] == 1.8 and ps["TankVolume"] == 0.2                                                    # IfcAreaMeasure·IfcVolumeMeasure, 프로젝트 단위(m²·m³)로 환산해 싣는다(118절: 이전에는 내부 값 1800000.0·200000000.0 을 단위 없는 수로 실었다)
        assert {p.Name: p.NominalValue.is_a() for ps_ in t.HasPropertySets if ps_.Name == "DoBIM_Quantities" for p in ps_.HasProperties} == {"GlassArea": "IfcAreaMeasure", "TankVolume": "IfcVolumeMeasure"}
        assert errors(f) == []
        assert b.destructive("ifc.export", {"path": "a2.ifc", "schema": "IFC2X3"})["ok"] and errors(ifcopenshell.open(str(tmp_path / "a2.ifc"))) == []
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        r = b.import_ifc("e1.ifc", "imp.dobim")
        assert r["ok"] and S.trip(b.hashes("imp.dobim")) == h0 and b.export("e2.ifc", "imp.dobim").read_bytes() == e1.read_bytes()
    finally:
        b.close()


def test_7_면적_체적_매개변수가_없는_프로젝트의_IFC_바이트는_카탈로그_작업과_무관하다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        load(b, ["D900", "D1000"], DOORS)
        x4 = b.export("a.ifc").read_bytes()
        h = hashes(b)
        ok(exp(b, area_unit="SQUARE_FEET", volume_unit="LITERS"))
        assert b.export("b.ifc").read_bytes() == x4 and hashes(b) == h
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 레지스트리·스키마·예시·동작 표
def test_8_레지스트리_스키마_예시():
    r = registry.load()
    assert len(r) == 448                                                                                          # 명령 9개를 더한 W2 예순 번째 PR 이 기대 개수를 417 -> 426 으로 고쳤고, 명령 12개를 더한 W2 예순두 번째 PR 이 426 -> 438 로, 명령 1개(dopt.work.set)를 더한 W2 예순세 번째 PR 이 438 -> 439 로 고쳤다, 명령 1개(dopt.copy)를 더한 W2 예순네 번째 PR 이 439 -> 440 으로 고쳤다, 명령 1개(schedule.compare)를 더한 W2 예순다섯 번째 PR 이 440 -> 441 로 고쳤다, 명령 1개(phase.follow_host)를 더한 W2 일흔 번째 PR 이 441 -> 442 로 고쳤다, 명령 2개(phase.filter.set·phase.graphic.set)를 더한 W2 일흔두 번째 PR 이 442 -> 444 로 고쳤다, 명령 1개(space.rebound)를 더한 W2 일흔네 번째 PR 이 444 -> 445 로 고쳤다, 명령 1개(phase.move)를 더한 W2 일흔여섯 번째 PR 이 445 -> 446 으로 고쳤다, 명령 2개(spacesep.create·spacesep.set)를 더한 W2 여든한 번째 PR 이 446 -> 448 로 고쳤다
    props = r["family.catalog.export"].args_model.model_json_schema()["properties"]
    assert props["area_unit"]["default"] == "SQUARE_MILLIMETERS" and props["volume_unit"]["default"] == "CUBIC_MILLIMETERS"
    assert props["area_unit"]["enum"] == list(CAT.AREA_UNITS) and props["volume_unit"]["enum"] == list(CAT.VOLUME_UNITS)
    for n in ("family.catalog.export", "family.catalog.list"):
        for ex in r[n].examples:
            r[n].args_model.model_validate(ex)
    assert any("AREA" in e.get("text", "") for e in r["family.catalog.list"].examples) and any("area_unit" in e for e in r["family.catalog.export"].examples)


def test_8_예시가_성공하고_면적_예시의_값이_맞다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("family.register", {"id": "0" * 21 + "2", "family": "door.single", "type_values": {"width": 1100.0}, "name": "D1100"}))
        rg = registry.load()
        for ex in rg["family.catalog.export"].examples:
            assert b.destructive("family.catalog.export", ex)["ok"]
        ex = [e for e in rg["family.catalog.list"].examples if "AREA" in e.get("text", "")][0]
        got = ok(b.run("family.catalog.list", ex, project=None))
        assert got["errors"] == [] and {i["name"]: i["values"] for i in got["items"]}["W1"] == {"glass_area": round(float(Fraction("12.5") * FT ** 2), 9), "tank": 200000000.0}
    finally:
        b.close()


def test_8_동작_표():
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    by = {a["id"]: a for a in acts}
    assert "면적·체적" in by["family.catalog.export"]["label"] and "피트·인치" in by["family.catalog.export"]["label"]
    assert "면적·체적" in by["family.catalog"]["label"] and "피트·인치" in by["family.catalog"]["label"]
    assert by["family.catalog.export"]["commands"] == ["family.catalog.export"] and by["family.catalog"]["commands"] == ["family.catalog.list", "family.catalog.load"]
