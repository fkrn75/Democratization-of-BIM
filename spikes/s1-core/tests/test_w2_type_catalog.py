# SPDX-License-Identifier: MPL-2.0
"""W2 마흔여섯 번째 PR(FAM-11: 패밀리 유형 카탈로그).

1. 재현(이전 동작): 같은 유형 여러 개를 만들려면 family.register 를 유형마다 불러야 했고 카탈로그를 읽는 길이 없었다.
   카탈로그로 만든 유형은 family.register 가 만든 것과 같은 행(상태 해시가 같음)이다
2. 순수 읽기 규칙(family/catalog.py): 머리글·단위 환산·인코딩·CSV 따옴표·행 오류
3. family.catalog.list: 레시피와 맞춰 보기(없는 매개변수·인스턴스 매개변수·종류 불일치), 값 평가, 쪽 나누기, 파일 읽기, 프로젝트를 바꾸지 않음
4. family.catalog.load: 고른 유형만·정책(skip·overwrite)·한 번의 실행 취소 단위·덮어쓸 때 인스턴스 다시 평가·거절 사유
5. 결과 고정: 유형 매개변수 값·속성·일람표·도면(SVG)이 family.register 와 같다
6. IFC4·IFC2X3 내보내기 검증 오류 0, 왕복 해시, 카탈로그를 쓰지 않은 프로젝트의 바이트 불변
7. 레지스트리·스키마·동작 표
합성 데이터만 쓴다."""
import json
import sys
from pathlib import Path

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import dispatch
from dobim_core import fixture as F
from dobim_core import registry
from dobim_core.family import catalog as CAT
from dobim_core.family import evaluate as FE

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

HDR = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##,is_external##YESNO##"
DOORS = HDR + "\nD900,900,2100,NONE,no\nD1000,1000,2100,EI30,yes\nD1200,1200,2400,EI60,no\n"
FID = "0" * 21 + "7"      # 문 인스턴스 id(IFC GlobalId 첫 글자는 0~3 만 유효하다)


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def hashes(b, project="p.dobim"):
    return {k: v for k, v in b.hashes(project).items() if k != "rev"}


def types_of(b, project="p.dobim"):
    """프로젝트의 패밀리 유형 {이름: params}."""
    eng = b.env.engine(project)
    return {eng.st.el[t]["params"]["name"]: eng.st.el[t]["params"] for t in sorted(eng.st.by_kind.get("ftype", ()))}


def load(b, types, text=DOORS, family="door.single", **kw):
    return b.run("family.catalog.load", {"text": text, "family": family, "types": types, **kw})


@pytest.fixture
def bench(tmp_path):
    b = S.Bench(tmp_path)
    S.build_authored(b)
    yield b
    b.close()


def lst(b, **a):
    return b.run("family.catalog.list", a, project=None)


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_카탈로그로_만든_유형은_family_register_가_만든_유형과_같은_행이다(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        S.build_authored(a)
        S.build_authored(c)
        for name, w, h, fr, ext in (("D900", 900, 2100, "NONE", False), ("D1000", 1000, 2100, "EI30", True)):   # 이전: 유형마다 register 를 불렀다
            ok(a.run("family.register", {"family": "door.single", "name": name,
                                         "type_values": {"width": float(w), "height": float(h), "fire_rating": fr, "is_external": ext}}))
        r = ok(load(c, ["D900", "D1000"]))                                                                      # 지금: 카탈로그에서 한 번에
        assert r["counts"]["created"] == 2 and [x["status"] for x in r["loaded"]] == ["created", "created"]
        assert hashes(a) == hashes(c)                                                                          # 상태·파생·IFC 해시가 같다
        assert {n: p["type_values"] for n, p in types_of(a).items()} == {n: p["type_values"] for n, p in types_of(c).items()}
    finally:
        a.close()
        c.close()


def test_1_재현_이전_family_list_는_라이브러리_목록뿐이고_종류_레지스트리는_그대로다():
    from dobim_core import kinds as K
    reg = registry.load()
    assert {"family.catalog.list", "family.catalog.load"} <= set(reg)
    assert "catalog" not in K.ELEMENT_KINDS and "ftype" in K.ELEMENT_KINDS                                      # 새 요소 종류를 만들지 않는다(유형은 기존 ftype)


# ---------------------------------------------------------------- 2. 순수 읽기 규칙
def _cols(text):
    return CAT.parse(text).columns


def test_2_머리글_종류와_단위는_내부_mm_도로_환산한다():
    cat = CAT.parse(",a##LENGTH##METERS,b##LENGTH##CENTIMETERS,c##LENGTH##INCHES,d##LENGTH##FEET,e##ANGLE##RADIANS,f##ANGLE##DEGREES\nT,1.1,12.5,1,1,3.141592653589793,90\n")
    assert [c.error for c in cat.columns] == [None] * 6
    v, e = CAT.plain_row_values(cat.rows[0], cat)
    assert e is None
    assert v["a"] == 1100.0 and v["b"] == 125.0 and v["c"] == 25.4 and v["d"] == 304.8                         # 십진 환산이라 1.1 m = 1100.0(1100.0000000000002 아님)
    assert v["e"] == 180.0 and v["f"] == 90.0


def test_2_종류_단위_머리글_오류는_열마다_구조화된_오류로_모은다():
    cat = CAT.parse(",a##LENGTH,b##LENGTH##FURLONGS,c##MASS##KG,d##TEXT##MM,e,f##LENGTH##METERS,F##number##,##LENGTH##METERS\nT,1,2,3,4,5,6,7\n")
    codes = {c.header.split("#")[0]: (c.error or {}).get("code") for c in cat.columns}
    assert codes == {"a": "unit_required", "b": "unknown_unit", "c": "unknown_kind", "d": "unit_not_allowed", "e": "bad_header", "f": None, "F": "duplicate_column", "": "bad_header"}
    assert [c.index for c in cat.columns] == [1, 2, 3, 4, 5, 6, 7, 8]                                        # 이름 없는 머리글(8번)도 형식 오류 열이다
    assert all(e["code"] and e["message"] for e in (c.error for c in cat.columns if c.error))


def test_2_숫자_칸은_엄격하다_밑줄_NaN_거대_지수_천단위_쉼표는_오류():
    cat = CAT.parse(",w##LENGTH##MILLIMETERS\nok,1_000\nok2,nan\nok3,1e999\nok4,\"1,000\"\nok5,+12.5\nok6,.5\nok7,-3\nok8,1e3\n")
    got = [CAT.plain_row_values(r, cat) for r in cat.rows]
    assert [bool(e) for _, e in got] == [True, True, True, True, False, False, False, False]
    assert [v.get("w") for v, e in got if not e] == [12.5, 0.5, -3.0, 1000.0]
    assert all(e["code"] == "bad_value" and e["line"] for _, e in got if e)


def test_2_정수_참거짓_문자_종류():
    cat = CAT.parse(",n##INTEGER##,y##YESNO##,t##TEXT##,m##NUMBER##,o##OTHER##\nA,3,Yes,안녕,2.5,xyz\nB,3.0,maybe,,,\nC,-1,0,,1e2,\n")
    (a, ea), (b, eb), (c, ec) = [CAT.plain_row_values(r, cat) for r in cat.rows]
    assert ea is None and a == {"n": 3, "y": True, "t": "안녕", "m": 2.5, "o": "xyz"}
    assert eb["code"] == "bad_value" and "정수" in eb["message"]
    assert ec is None and c == {"n": -1, "y": False, "m": 100.0}                                               # 빈 칸은 값에 넣지 않는다


def test_2_CSV_규칙_따옴표_쉼표_줄바꿈_빈줄_CRLF_행_오류():
    text = (',w##LENGTH##MILLIMETERS,note##TEXT##\r\n"A, 큰",900,"한 줄\r\n두 줄"\r\n\r\n,\r\n"B ""따옴표""",1000,x\r\n'
            ',500,x\r\n"A, 큰",1,x\r\n' + "L" * 65 + ",1,x\r\nZ,1,x,extra\r\n")
    cat = CAT.parse(text)
    assert [r.name for r in cat.rows] == ['A, 큰', 'B "따옴표"', "", "A, 큰", "L" * 65, "Z"]
    assert cat.rows[0].cells[2] == "한 줄\r\n두 줄"
    assert [r.error["code"] for r in CAT.parse(',w##LENGTH##MILLIMETERS\n"줄\n바꿈",1\n"탭\t이름",1\n').rows] == ["bad_name", "bad_name"]   # 이름의 제어 문자는 거절(값 칸의 줄바꿈은 허용)
    codes = [r.error["code"] if r.error else None for r in cat.rows]
    assert codes == [None, None, "empty_name", "duplicate_name", "name_too_long", "extra_cells"]
    assert cat.rows[3].error["line"] == cat.rows[3].line


def test_2_빈_머리글_칸_행_끝_쉼표는_열이_아니다():
    cat = CAT.parse(",w##LENGTH##MILLIMETERS,,\nA,900,,\n")
    assert [c.index for c in cat.columns] == [1] and cat.rows[0].error is None


@pytest.mark.parametrize("text, why", [("", "비었다"), ("\n\n", "비었다"), (",\nA\n", "열이 없다"), ('x,"a\n', "CSV"), ("\x00,a##TEXT##\n", "NUL")])
def test_2_파일_전체가_틀리면_ValueError(text, why):
    with pytest.raises(ValueError) as ei:
        CAT.parse(text)
    assert why in str(ei.value)


def test_2_인코딩_UTF8_BOM_UTF16_BOM만_자동으로_받고_나머지는_거절한다():
    body = ",w##LENGTH##MILLIMETERS\n한글,900\n"
    assert CAT.decode(body.encode("utf-8"))[1] == "utf-8" and CAT.decode(b"\xef\xbb\xbf" + body.encode("utf-8"))[1] == "utf-8-bom"
    assert CAT.decode(body.encode("utf-16"))[0] == body and CAT.decode(body.encode("utf-16"))[1] == "utf-16"        # BOM 있는 UTF-16(LE)
    assert CAT.decode(b"\xfe\xff" + body.encode("utf-16-be"))[0] == body                                           # BOM 있는 UTF-16(BE)
    with pytest.raises(ValueError):
        CAT.decode(body.encode("cp949"))                                                                          # BOM 없는 cp949 는 자동으로 받지 않는다
    assert CAT.decode(body.encode("cp949"), "cp949")[0] == body                                                    # 명시하면 읽는다
    assert CAT.decode(body.encode("utf-16-le"), "utf-16")[0] == body                                              # BOM 없는 UTF-16 도 명시하면 읽는다
    with pytest.raises(ValueError):
        CAT.decode(b"x" * (CAT.MAX_BYTES + 1))
    with pytest.raises(ValueError):
        CAT.decode(body.encode("utf-8"), "latin-1")
    ascii_body = ",w##LENGTH##MILLIMETERS\nA,900\n"
    assert "NUL" in str(pytest.raises(ValueError, CAT.parse, ascii_body.encode("utf-16-le").decode("utf-8")).value)   # BOM 없는 영문 UTF-16 을 UTF-8 로 읽으면 NUL 로 알아챈다


def test_2_상한_행_열():
    rows = "".join(f"T{i},1\n" for i in range(CAT.MAX_ROWS + 1))
    with pytest.raises(ValueError, match="유형이"):
        CAT.parse(",w##LENGTH##MILLIMETERS\n" + rows)
    ok_rows = "".join(f"T{i},1\n" for i in range(CAT.MAX_ROWS))
    assert len(CAT.parse(",w##LENGTH##MILLIMETERS\n" + ok_rows).rows) == CAT.MAX_ROWS
    with pytest.raises(ValueError, match="열이"):
        CAT.parse("," + ",".join(f"p{i}##TEXT##" for i in range(CAT.MAX_COLS + 1)) + "\nA\n")


# ---------------------------------------------------------------- 3. family.catalog.list
def test_3_목록은_유형_이름과_환산한_값을_돌려주고_프로젝트를_바꾸지_않는다(bench):
    h = hashes(bench)
    r = ok(lst(bench, text=DOORS, family="door.single"))
    assert r["family"] == {"id": "door.single", "name": r["family"]["name"]} and r["encoding"] == "text"
    assert [(i["name"], i["line"]) for i in r["items"]] == [("D900", 2), ("D1000", 3), ("D1200", 4)]
    assert r["items"][1]["values"] == {"width": 1000.0, "height": 2100.0, "fire_rating": "EI30", "is_external": True}
    assert r["counts"] == {"types": 3, "valid": 3, "invalid": 0} and r["errors"] == [] and r["errors_total"] == 0
    assert [(c["name"], c["param"], c["ok"]) for c in r["columns"]] == [("width", "width", True), ("height", "height", True), ("fire_rating", "fire_rating", True), ("is_external", "is_external", True)]
    assert hashes(bench) == h and types_of(bench) == {}                                                       # 읽기만 한다


def test_3_목록은_프로젝트_없이도_돈다(tmp_path):
    env = dispatch.Env(tmp_path)
    r = dispatch.run(env, "family.catalog.list", {"text": DOORS, "family": "door.single"})
    assert r["ok"] and len(r["result"]["items"]) == 3 and r["page"]["total"] == 3
    r = dispatch.run(env, "family.catalog.list", {"text": ",w##LENGTH##METERS\nA,0.9\n"})                     # 패밀리 없이: 머리글 종류대로 읽는다
    assert r["ok"] and r["result"]["family"] is None and r["result"]["items"][0]["values"] == {"w": 900.0}


def test_3_머리글_이름_대소문자_공백_하이픈은_같은_이름이다(bench):
    t = ",Fire Rating##OTHER##,Is-External##YESNO##,WIDTH##LENGTH##MILLIMETERS\nA,EI60,yes,1100\n"
    r = ok(lst(bench, text=t, family="door.single"))
    assert r["errors"] == [] and r["items"][0]["values"] == {"fire_rating": "EI60", "is_external": True, "width": 1100.0}
    assert [c["param"] for c in r["columns"]] == ["fire_rating", "is_external", "width"]


def test_3_레시피에_없는_매개변수_인스턴스_매개변수_종류_불일치를_알린다(bench):
    t = (",widht##LENGTH##MILLIMETERS,swing##OTHER##,width##OTHER##,height##NUMBER##,leaf_t##LENGTH##MILLIMETERS,is_external##TEXT##,fire_rating##LENGTH##METERS\n"
         "A,1,L,2,3,40,x,1\n")
    r = ok(lst(bench, text=t, family="door.single"))
    by = {e["name"]: e for e in r["errors"] if "column" in e and "line" not in e}
    assert by["widht"]["code"] == "unknown_param" and "width" in by["widht"]["message"]                         # 비슷한 이름을 알려 준다
    assert by["swing"]["code"] == "wrong_kind" and "인스턴스" in by["swing"]["message"]
    assert by["width"]["code"] == "kind_mismatch" and "LENGTH" in by["width"]["message"]                        # 길이는 OTHER 로 받지 않는다
    assert by["height"]["code"] == "kind_mismatch"                                                             # mm 수는 NUMBER(단위 없음)가 아니다
    assert by["is_external"]["code"] == "kind_mismatch" and by["fire_rating"]["code"] == "kind_mismatch"
    assert "leaf_t" not in by                                                                                 # 맞는 열은 오류가 없다
    assert r["errors_total"] == len(r["errors"]) == 6
    assert {c["name"]: c["ok"] for c in r["columns"]} == {"widht": False, "swing": False, "width": False, "height": False, "leaf_t": True, "is_external": False, "fire_rating": False}


def test_3_unknown_ignore_는_레시피에_없는_열만_무시한다(bench):
    t = ",width##LENGTH##MILLIMETERS,maker##TEXT##,swing##OTHER##\nA,1000,acme,L\n"
    r = ok(lst(bench, text=t, family="door.single", unknown="ignore"))
    assert [e["code"] for e in r["errors"]] == ["wrong_kind"] and r["ignored"] == ["maker"]                  # 인스턴스 매개변수는 무시하지 않는다
    assert r["items"][0]["values"] == {"width": 1000.0}
    assert {c["name"]: c.get("ignored", False) for c in r["columns"]}["maker"] is True


def test_3_행_오류는_행만_오류_목록에_넣고_나머지는_계속한다(bench):
    t = HDR + "\nA,900,2100,NONE,no\nB,100,2100,NONE,no\nC,1000,2100,EI99,no\nD,abc,2100,NONE,no\nE,1000,2100,NONE,maybe\nA,1,1,1,1\n,1000,2100,NONE,no\nF,1000,2100,NONE,yes\n"
    r = ok(lst(bench, text=t, family="door.single"))
    assert [i["name"] for i in r["items"]] == ["A", "F"]
    assert r["counts"] == {"types": 8, "valid": 2, "invalid": 6}
    msgs = {e["name"]: e for e in r["errors"]}
    assert msgs["B"]["code"] == "bad_value" and "범위" in msgs["B"]["message"] and msgs["B"]["line"] == 3 and msgs["B"]["column"] == 1
    assert "EI99" in msgs["C"]["message"] and "숫자" in msgs["D"]["message"] and "참거짓" in msgs["E"]["message"]
    assert msgs["A"]["code"] == "duplicate_name" and msgs[""]["code"] == "empty_name"


def test_3_값은_레시피의_제약까지_평가한다(bench):
    rec = json.loads((Path(F.__file__).parent / "family" / "library" / "door.single.json").read_text(encoding="utf-8"))
    rec["id"] = "user.door1"
    t = ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS\nok,900,2100\nbad,1100,2100\nbad2,500,1800\n"
    assert [i["name"] for i in ok(lst(bench, text=t, recipe=rec))["items"]] == ["ok", "bad", "bad2"]                # 제약이 없으면 모두 통과한다
    rec["constraints"] = [{"expr": "width != 1100", "message": "폭 1100 은 쓰지 않는다"}]                          # 표본(기본값·극값)은 통과하고 카탈로그의 한 값만 깬다
    r = ok(lst(bench, text=t, recipe=rec))
    assert [i["name"] for i in r["items"]] == ["ok", "bad2"]
    assert [e["name"] for e in r["errors"]] == ["bad"] and r["errors"][0]["code"] == "invalid" and "폭 1100" in r["errors"][0]["message"]


def test_3_쪽_나누기_커서(bench):
    rows = "".join(f"T{i:03d},{900 + i}\n" for i in range(25))
    t = ",width##LENGTH##MILLIMETERS\n" + rows
    seen, cursor, pages = [], None, 0
    while True:
        r = ok_page = lst(bench, text=t, family="door.single", limit=10, **({"cursor": cursor} if cursor else {}))
        assert r["ok"], r
        seen += [i["name"] for i in r["result"]["items"]]
        pages += 1
        cursor = r["page"]["next_cursor"]
        assert r["page"]["total"] == 25
        if not cursor:
            break
    assert pages == 3 and seen == [f"T{i:03d}" for i in range(25)]
    err(lst(bench, text=t, family="door.single", cursor="zzz"), "SCHEMA_INVALID")


def test_3_파일_읽기_작업_폴더_안만_기본은_레시피_옆_같은_이름_txt(tmp_path):
    b = S.Bench(tmp_path)
    try:
        (tmp_path / "doors.txt").write_bytes(b"\xef\xbb\xbf" + DOORS.encode("utf-8"))
        r = ok(lst(b, catalog="doors.txt", family="door.single"))
        assert r["encoding"] == "utf-8-bom" and r["counts"]["valid"] == 3
        (tmp_path / "w16.txt").write_bytes(DOORS.encode("utf-16"))
        assert ok(lst(b, catalog="w16.txt", family="door.single"))["encoding"] == "utf-16"
        (tmp_path / "ko.txt").write_bytes(",width##LENGTH##MILLIMETERS\n문 한글,900\n".encode("cp949"))
        e = err(lst(b, catalog="ko.txt", family="door.single"))
        assert "인코딩" in e["message"] and e["path"] == "/catalog"
        assert ok(lst(b, catalog="ko.txt", family="door.single", encoding="cp949"))["items"][0]["name"] == "문 한글"
        rec = json.loads((Path(F.__file__).parent / "family" / "library" / "door.single.json").read_text(encoding="utf-8"))
        rec["id"] = "user.door2"
        (tmp_path / "myfam.json").write_text(json.dumps(rec), encoding="utf-8")
        (tmp_path / "myfam.txt").write_text(DOORS, encoding="utf-8")
        r = ok(lst(b, path="myfam.json"))                                                                     # 레시피 파일 옆의 같은 이름 .txt
        assert r["family"]["id"] == "user.door2" and r["counts"]["valid"] == 3
        err(lst(b, catalog="none.txt"), "NOT_FOUND")
        err(lst(b, catalog="../x.txt"), "PATH_DENIED")
        (tmp_path / "big.txt").write_bytes(b"," + b"x" * CAT.MAX_BYTES)
        assert "KB" in err(lst(b, catalog="big.txt"))["message"]
        (tmp_path / "sub.txt").mkdir()
        err(lst(b, catalog="sub.txt"))
    finally:
        b.close()


def test_3_인자_검사():
    for a in ({}, {"text": "a", "catalog": "b.txt"}, {"text": ",a##TEXT##\nx\n", "family": "door.single", "path": "r.json"}, {"text": "x", "limit": 0}):
        with pytest.raises(Exception):
            registry.load()["family.catalog.list"].args_model.model_validate(a)
    for a in ({"text": "x", "family": "door.single"}, {"text": "x", "family": "door.single", "types": []}, {"text": "x", "family": "door.single", "types": ["a", "a"]},
              {"text": "x", "types": ["a"]}, {"text": "x", "family": "door.single", "types": ["a"], "on_exists": "merge"}):
        with pytest.raises(Exception):
            registry.load()["family.catalog.load"].args_model.model_validate(a)


# ---------------------------------------------------------------- 4. family.catalog.load
def test_4_고른_유형만_만들고_값이_유형_매개변수에_들어간다(bench):
    r = ok(load(bench, ["D1000", "D900"]))
    assert r["counts"] == {"created": 2, "overwritten": 0, "unchanged": 0, "skipped": 0, "reused": 0, "rejected": 0}
    assert [x["name"] for x in r["loaded"]] == ["D1000", "D900"]                                              # 고른 순서대로
    t = types_of(bench)
    assert sorted(t) == ["D1000", "D900"] and "D1200" not in t                                                # 고르지 않은 유형은 만들지 않는다
    assert t["D1000"]["type_values"] == {"width": 1000.0, "height": 2100.0, "frame_w": 50.0, "leaf_t": 40.0, "fire_rating": "EI30", "is_external": True}
    assert t["D900"]["type_values"]["fire_rating"] == "NONE" and t["D900"]["type_values"]["is_external"] is False
    el = bench.env.engine("p.dobim").st.el
    assert all(el[x["type"]]["kind"] == "ftype" and el[x["type"]]["origin"] == "authored" and el[x["type"]]["family_id"] == "door.single" for x in r["loaded"])
    assert ok(bench.run("model.validate", {}))["errors"] == 0


def test_4_빈_칸은_기본값_단위는_머리글_단위로_환산(bench):
    t = ",width##LENGTH##METERS,height##LENGTH##INCHES,fire_rating##OTHER##\nM,1.1,,\nI,0.9,82.6771653543,EI60\n"
    r = ok(load(bench, ["M", "I"], text=t))
    assert r["counts"]["created"] == 2
    ty = types_of(bench)
    assert ty["M"]["type_values"]["width"] == 1100.0 and ty["M"]["type_values"]["height"] == 2100.0 and ty["M"]["type_values"]["fire_rating"] == "NONE"   # 빈 칸 = 기본값
    assert ty["I"]["type_values"]["height"] == pytest.approx(2100.0, abs=1e-6) and ty["I"]["type_values"]["width"] == 900.0


def test_4_고른_이름이_없거나_행이_틀렸거나_평가가_안_되면_그_유형만_거절한다(bench):
    t = HDR + "\nA,900,2100,NONE,no\nB,100,2100,NONE,no\nC,1000,2100,NONE,no\nA,1,1,1,1\n"
    r = ok(load(bench, ["A", "B", "Z", "C"], text=t))
    assert r["counts"]["created"] == 2 and r["counts"]["rejected"] == 2
    assert [(x["name"], x["code"]) for x in r["rejected"]] == [("B", "bad_value"), ("Z", "not_found")]
    assert sorted(types_of(bench)) == ["A", "C"]
    assert types_of(bench)["A"]["type_values"]["width"] == 900.0                                              # 중복 이름은 앞 행이 이긴다
    rec = json.loads((Path(F.__file__).parent / "family" / "library" / "door.single.json").read_text(encoding="utf-8"))
    rec["id"] = "user.door3"
    rec["constraints"] = [{"expr": "width != 1100", "message": "폭 1100 은 쓰지 않는다"}]
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\nW,900,2100,NONE,no\nX,1100,2100,NONE,no\n", "recipe": rec, "types": ["W", "X"]}))
    assert [(x["name"], x["code"]) for x in r["rejected"]] == [("X", "invalid")] and "폭 1100" in r["rejected"][0]["reason"]
    assert r["counts"]["created"] == 1 and "X" not in types_of(bench)


def test_4_열_수준_오류는_아무것도_만들지_않고_거절한다(bench):
    h = hashes(bench)
    for hdr, code in ((",widht##LENGTH##MILLIMETERS", "unknown_param"), (",swing##OTHER##", "wrong_kind"), (",width##OTHER##", "kind_mismatch"), (",width##LENGTH", "unit_required")):
        e = err(load(bench, ["A"], text=hdr + "\nA,900\n"), "FAMILY_INVALID")
        assert e["details"]["issues"][0]["code"] == code and e["path"] == "/catalog"
    assert hashes(bench) == h and types_of(bench) == {}
    r = ok(load(bench, ["A"], text=",width##LENGTH##MILLIMETERS,maker##TEXT##\nA,900,acme\n", unknown="ignore"))      # 레시피에 없는 열만 무시한다
    assert r["counts"]["created"] == 1


def test_4_한_번의_실행_취소_단위이고_다시_하기와_dry_run(bench):
    h0 = hashes(bench)
    rev0 = bench.hashes()["rev"]
    dr = bench.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D900", "D1000"]}, dry_run=True)
    assert dr["ok"] and dr.get("dry_run") is True and hashes(bench) == h0 and types_of(bench) == {}
    ok(load(bench, ["D900", "D1000", "D1200"]))
    assert bench.hashes()["rev"] == rev0 + 1 and len(types_of(bench)) == 3                                     # 커맨드 하나 = 이력 한 칸
    h1 = hashes(bench)
    ok(bench.run("history.undo", {}))
    assert hashes(bench) == h0 and types_of(bench) == {}                                                       # 한 번에 모두 되돌린다
    ok(bench.run("history.redo", {}))
    assert hashes(bench) == h1


def test_4_skip_는_같은_이름의_유형을_건너뛰고_값이_같으면_unchanged(bench):
    ok(load(bench, ["D900", "D1000"]))
    h = hashes(bench)
    r = ok(load(bench, ["D900", "D1000"]))                                                                    # 거듭 불러도 같다
    assert r["counts"]["unchanged"] == 2 and r["counts"]["created"] == 0 and [x["status"] for x in r["loaded"]] == ["unchanged"] * 2
    assert hashes(bench) == h
    t2 = DOORS.replace("D900,900,2100,NONE,no", "D900,950,2100,NONE,no")
    r = ok(load(bench, ["D900", "D1200"], text=t2))                                                           # 값이 다른 같은 이름: 건너뜀
    assert [(x["name"], x["status"]) for x in r["loaded"]] == [("D900", "skipped"), ("D1200", "created")]
    assert types_of(bench)["D900"]["type_values"]["width"] == 900.0


def test_4_값이_같은_유형이_다른_이름으로_있으면_새로_만들지_않는다(bench):
    ok(bench.run("family.register", {"family": "door.single", "name": "기존", "type_values": {"width": 900.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}}))
    h = hashes(bench)
    r = ok(load(bench, ["D900"]))
    assert r["loaded"] == [{"name": "D900", "type": r["loaded"][0]["type"], "status": "reused", "as": "기존"}] and r["counts"]["reused"] == 1
    assert hashes(bench) == h and list(types_of(bench)) == ["기존"]                                            # 유형은 내용으로 id 가 정해진다
    t = HDR + "\nP,1000,2100,NONE,no\nQ,1000,2100,NONE,no\n"
    r = ok(load(bench, ["P", "Q"], text=t))                                                                   # 한 카탈로그 안에서 값이 같은 두 이름도 하나로
    assert [x["status"] for x in r["loaded"]] == ["created", "reused"] and r["loaded"][1]["as"] == "P"


def test_4_overwrite_는_유형_id_를_두고_값을_바꾼다(bench):
    r0 = ok(load(bench, ["D900"]))
    tid = r0["loaded"][0]["type"]
    t2 = DOORS.replace("D900,900,2100,NONE,no", "D900,950,2200,EI60,yes")
    r = ok(load(bench, ["D900"], text=t2, on_exists="overwrite"))
    assert r["loaded"] == [{"name": "D900", "type": tid, "status": "overwritten"}] and r["counts"]["overwritten"] == 1
    p = types_of(bench)["D900"]
    assert (p["type_values"]["width"], p["type_values"]["height"], p["type_values"]["fire_rating"], p["type_values"]["is_external"]) == (950.0, 2200.0, "EI60", True)
    assert len(types_of(bench)) == 1 and ok(bench.run("model.validate", {}))["errors"] == 0
    h = hashes(bench)
    assert ok(load(bench, ["D900"], text=t2, on_exists="overwrite"))["counts"]["unchanged"] == 1               # 같은 값을 다시 덮어쓰면 바뀌지 않는다
    assert hashes(bench) == h
    ok(bench.run("history.undo", {}))
    ok(bench.run("history.undo", {}))
    assert types_of(bench) == {}


def test_4_overwrite_는_그_유형의_속성도_새_값으로_맞춘다(bench):
    tid = ok(load(bench, ["D900"]))["loaded"][0]["type"]
    eng = bench.env.engine("p.dobim")
    old = {p: dict(v) for p, v in eng.ifc.get_psets(tid).items() if p != "DoBIM_Intent"}
    ok(load(bench, ["D900"], text=DOORS.replace("D900,900,2100,NONE,no", "D900,900,2100,EI60,yes"), on_exists="overwrite"))
    new = {p: dict(v) for p, v in bench.env.engine("p.dobim").ifc.get_psets(tid).items() if p != "DoBIM_Intent"}
    assert new != old
    ref = S.Bench(bench.ws / "ref")                                                                            # family.register 로 처음부터 새 값으로 만든 유형과 같은 속성이다
    try:
        S.build_authored(ref)
        t2 = ok(ref.run("family.register", {"family": "door.single", "name": "D900", "type_values": {"width": 900.0, "height": 2100.0, "fire_rating": "EI60", "is_external": True}}))["id"]
        want = {p: dict(v) for p, v in ref.env.engine("p.dobim").ifc.get_psets(t2).items() if p != "DoBIM_Intent"}
        assert {p: {k: v for k, v in d.items() if k != "id"} for p, d in new.items()} == {p: {k: v for k, v in d.items() if k != "id"} for p, d in want.items()}
    finally:
        ref.close()


def test_4_overwrite_는_그_유형을_쓰는_인스턴스를_새_값으로_다시_평가한다(bench):
    tid = ok(load(bench, ["D900"]))["loaded"][0]["type"]
    ok(bench.run("family.place", {"id": FID, "type": tid, "host": F.W3, "offset": 5000}))
    row = bench.env.engine("p.dobim").st.el[FID]["params"]
    assert (row["width"], row["height"]) == (900.0, 2100.0)
    r = ok(load(bench, ["D900"], text=DOORS.replace("D900,900,2100,NONE,no", "D900,1200,2400,NONE,no"), on_exists="overwrite"))
    assert r["counts"]["overwritten"] == 1
    row = bench.env.engine("p.dobim").st.el[FID]["params"]
    assert (row["width"], row["height"]) == (1200.0, 2400.0)                                                   # 개구부 값이 새 값으로 다시 계산됐다
    assert row["type"] == tid and ok(bench.run("model.validate", {}))["errors"] == 0
    s = ok(bench.run("schedule.table", {"category": "doors", "fields": ["type", "width", "height"]}))
    assert "D900" in json.dumps(s, ensure_ascii=False) and "1200" in json.dumps(s)                              # 일람표에도 새 값이 나온다
    ok(bench.run("history.undo", {}))                                                                          # 덮어쓰기도 한 번에 되돌린다
    row = bench.env.engine("p.dobim").st.el[FID]["params"]
    assert (row["width"], row["height"]) == (900.0, 2100.0)


def test_4_덮어쓴_인스턴스는_처음부터_새_값으로_만든_것과_해시가_같다(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        S.build_authored(a)
        S.build_authored(c)
        tid = ok(load(a, ["D900"]))["loaded"][0]["type"]
        ok(a.run("family.place", {"id": FID, "type": tid, "host": F.W3, "offset": 5000}))
        ok(load(a, ["D900"], text=DOORS.replace("D900,900,2100,NONE,no", "D900,1200,2400,EI60,yes"), on_exists="overwrite"))
        ok(load(c, ["D900"], text=DOORS.replace("D900,900,2100,NONE,no", "D900,1200,2400,EI60,yes")))
        tid2 = types_of(c) and next(iter(c.env.engine("p.dobim").st.by_kind["ftype"]))
        ok(c.run("family.place", {"id": FID, "type": tid2, "host": F.W3, "offset": 5000}))
        ia, ic = a.env.engine("p.dobim").st.el[FID]["params"], c.env.engine("p.dobim").st.el[FID]["params"]
        assert {k: v for k, v in ia.items() if k != "type"} == {k: v for k, v in ic.items() if k != "type"}
        pa = {p: {k: v for k, v in d.items() if k != "id"} for p, d in a.env.engine("p.dobim").ifc.get_psets(FID).items() if p != "DoBIM_Intent"}
        pc = {p: {k: v for k, v in d.items() if k != "id"} for p, d in c.env.engine("p.dobim").ifc.get_psets(FID).items() if p != "DoBIM_Intent"}
        assert pa == pc
    finally:
        a.close()
        c.close()


def test_4_덮어쓸_때_인스턴스가_새_값을_못_받으면_그_유형만_거절한다(bench):
    ids = {x["name"]: x["type"] for x in ok(load(bench, ["D900", "D1000"]))["loaded"]}
    ok(bench.run("family.place", {"id": FID, "type": ids["D900"], "host": F.W3, "offset": 5000}))
    h = hashes(bench)
    t = HDR + "\nD900,900,3500,NONE,no\nD1000,1000,2200,NONE,no\n"                                             # 높이 3500 은 벽 높이(3000)를 넘어 호스트에 맞지 않는다
    r = ok(load(bench, ["D900", "D1000"], text=t, on_exists="overwrite"))
    assert [(x["name"], x["status"]) for x in r["loaded"]] == [("D1000", "overwritten")]
    assert [(x["name"], x["code"]) for x in r["rejected"]] == [("D900", "instances_invalid")] and "높이" in r["rejected"][0]["reason"]
    assert types_of(bench)["D900"]["type_values"]["height"] == 2100.0 and types_of(bench)["D1000"]["type_values"]["height"] == 2200.0
    assert bench.env.engine("p.dobim").st.el[FID]["params"]["height"] == 2100.0
    assert hashes(bench) != h


def test_4_overwrite_거절_사유_같은_이름이_여럿_다른_레시피_외래_값이_같은_다른_유형(bench):
    ok(bench.run("family.register", {"family": "door.single", "name": "중복", "type_values": {"width": 800.0}}))
    ok(bench.run("family.register", {"family": "door.single", "name": "중복", "type_values": {"width": 810.0}}))
    ok(bench.run("family.register", {"family": "door.single", "name": "다른값", "type_values": {"width": 1000.0}}))
    ok(load(bench, ["D900"]))
    t = HDR + "\n중복,900,2100,NONE,no\nD900,1000,2100,NONE,no\n"
    r = ok(load(bench, ["중복", "D900"], text=t, on_exists="overwrite"))
    assert [(x["name"], x["code"]) for x in r["rejected"]] == [("중복", "ambiguous_name"), ("D900", "duplicate_values")]
    r = ok(load(bench, ["중복"], text=t))                                                                      # skip 은 같은 이름이 여럿이어도 건너뛴다
    assert r["loaded"][0]["status"] == "skipped"
    rec = json.loads((Path(F.__file__).parent / "family" / "library" / "door.single.json").read_text(encoding="utf-8"))
    rec["version"] = rec["version"] + 1                                                                        # 같은 id·다른 version 의 레시피로 올라온 유형
    ok(bench.run("family.register", {"recipe": rec, "name": "버전다름", "type_values": {"width": 700.0}}))
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\n버전다름,950,2100,NONE,no\n", "family": "door.single", "types": ["버전다름"], "on_exists": "overwrite"}))
    assert [(x["name"], x["code"]) for x in r["rejected"]] == [("버전다름", "other_recipe")] and types_of(bench)["버전다름"]["type_values"]["width"] == 700.0
    r = ok(bench.run("family.catalog.load", {"text": HDR + "\n버전다름,950,2100,NONE,no\n", "family": "door.single", "types": ["버전다름"]}))
    assert r["loaded"][0]["status"] == "skipped"                                                               # skip 은 다른 레시피여도 이름이 있으면 건너뛴다


def test_4_가져온_분리_유형은_덮어쓰지_않는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        tid = ok(load(b, ["D900"]))["loaded"][0]["type"]
        ok(b.run("family.place", {"id": FID, "type": tid, "host": F.W3, "offset": 5000}))
        b.export("src.ifc")
        f = ifcopenshell.open(str(tmp_path / "src.ifc"))
        [e for e in f.by_type("IfcDoorType") if e.Name == "D900"][0].Name = "외부에서 바꾼 이름"                     # 외부 도구가 유형 이름만 바꾸면 그 유형은 분리된다
        f.write(str(tmp_path / "bad.ifc"))
        assert b.import_ifc("bad.ifc", "imp.dobim")["ok"]
        assert b.env.engine("imp.dobim").st.el[tid]["origin"] == "detached"
        text = DOORS.replace("D900,900,2100,NONE,no", "D900,950,2100,NONE,no")
        r = ok(b.run("family.catalog.load", {"text": text, "family": "door.single", "types": ["D900"], "on_exists": "overwrite"}, project="imp.dobim"))
        assert r["counts"]["overwritten"] == 0                                                                  # 분리된 유형(과 그 인스턴스)은 형상이 동결돼 있어 값을 바꾸지 않는다
        assert b.env.engine("imp.dobim").st.el[tid]["params"]["type_values"]["width"] == 900.0
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def types_id(b, name, project="p.dobim"):
    eng = b.env.engine(project)
    return next(t for t in sorted(eng.st.by_kind["ftype"]) if eng.st.el[t]["params"]["name"] == name)

def test_4_덮어쓴_뒤_옛_값으로_다시_배치하거나_등록하면_새_유형이_되고_거듭해도_늘지_않는다(bench):
    tid = ok(load(bench, ["D900"]))["loaded"][0]["type"]
    ok(load(bench, ["D900"], text=DOORS.replace("D900,900,2100,NONE,no", "D900,950,2100,NONE,no"), on_exists="overwrite"))
    old = {"width": 900.0, "height": 2100.0, "fire_rating": "NONE", "is_external": False}
    r1 = ok(bench.run("family.register", {"family": "door.single", "name": "옛값", "type_values": old}))
    assert r1["created"] is True and r1["id"] != tid                                                           # 옛 값의 파생 id 는 덮어쓴 유형이 차지하고 있다: 새 id
    r2 = ok(bench.run("family.register", {"family": "door.single", "name": "옛값", "type_values": old}))
    assert r2["created"] is False and r2["id"] == r1["id"]                                                     # 거듭해도 같은 유형
    p = ok(bench.run("family.place", {"id": FID, "family": "door.single", "type_values": old, "host": F.W3, "offset": 5000}))
    assert p["type"] == r1["id"] and p["type_created"] is False
    assert types_of(bench)["D900"]["type_values"]["width"] == 950.0                                            # 덮어쓴 유형은 그대로


def test_4_응답은_상한_안이다(bench):
    rows = "".join(f"유형 {i:03d},{600 + i}\n" for i in range(100))
    r = bench.run("family.catalog.load", {"text": ",width##LENGTH##MILLIMETERS\n" + rows + "bad,1\n", "family": "door.single",
                                          "types": [f"유형 {i:03d}" for i in range(90)] + ["bad", "none", "none2", "none3", "none4", "none5", "none6", "none7", "none8", "none9"]})
    assert r["ok"], r
    assert r["result"]["counts"]["created"] == 90 and r["result"]["counts"]["rejected"] == 10 and r["result"].get("truncated") is True
    assert len(r["result"]["loaded"]) == 20 and len(r["result"]["rejected"]) == 8
    assert len(json.dumps(r, ensure_ascii=False).encode("utf-8")) < 6000 * 1.3                                  # 봉투 상한(6,000B)에 affected 가 더해져도 크게 넘지 않는다


# ---------------------------------------------------------------- 5. 결과 고정(일람표·도면·속성)
def _svg(b, name, project="p.dobim"):
    if F.V1 not in b.env.engine(project).st.el:
        ok(b.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project=project))
    r = b.destructive("view.export", {"id": F.V1, "path": name, "overwrite": True}, project)
    assert r["ok"], r
    return (b.ws / name).read_bytes()


def test_5_카탈로그로_만든_유형의_일람표_도면은_family_register_와_같다(tmp_path):
    a, c = S.Bench(tmp_path / "a"), S.Bench(tmp_path / "c")
    try:
        for b in (a, c):
            S.build_authored(b)
        tv = {"width": 1000.0, "height": 2100.0, "fire_rating": "EI30", "is_external": True}
        ta = ok(a.run("family.register", {"family": "door.single", "name": "D1000", "type_values": tv}))["id"]
        tc = ok(load(c, ["D1000"]))["loaded"][0]["type"]
        for b, t in ((a, ta), (c, tc)):
            ok(b.run("family.place", {"id": FID, "type": t, "host": F.W3, "offset": 5000}))
        sa = ok(a.run("schedule.table", {"category": "doors", "fields": ["name", "type", "width", "height", "fire_rating", "is_external"]}))
        sc = ok(c.run("schedule.table", {"category": "doors", "fields": ["name", "type", "width", "height", "fire_rating", "is_external"]}))
        assert sa == sc and "D1000" in json.dumps(sc, ensure_ascii=False)                                       # 일람표 행에 유형 이름이 나온다
        assert _svg(a, "a.svg") == _svg(c, "c.svg")                                                            # 도면(평면 SVG)이 같은 바이트
        assert hashes(a) == hashes(c)
    finally:
        a.close()
        c.close()


def test_5_결과_유형_매개변수_값_속성_고정(bench):
    tid = ok(load(bench, ["D1200"]))["loaded"][0]["type"]
    ps = bench.env.engine("p.dobim").ifc.get_psets(tid)
    flat = {k: v for d in ps.values() for k, v in d.items()}
    assert flat.get("FireRating") == "EI60" and flat.get("IsExternal") is False                                  # 유형 수준 표준 속성셋
    assert types_of(bench)["D1200"]["type_values"] == {"width": 1200.0, "height": 2400.0, "frame_w": 50.0, "leaf_t": 40.0, "fire_rating": "EI60", "is_external": False}


# ---------------------------------------------------------------- 6. IFC
def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _export2x3(b, name, project="p.dobim"):
    args = {"path": name, "schema": "IFC2X3"}
    r = b.run("ifc.export", args, project=project)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return b.run("ifc.export", args, confirm=r["error"]["details"]["confirm_token"], project=project)


def test_6_IFC4_IFC2X3_검증_오류_0_유형_이름이_IFC_유형_이름이다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = {x["name"]: x["type"] for x in ok(load(b, ["D900", "D1000", "D1200"]))["loaded"]}
        ok(b.run("family.place", {"id": FID, "type": ids["D1000"], "host": F.W3, "offset": 5000}))
        f = ifcopenshell.open(str(b.export("c4.ifc")))
        assert sorted(e.Name for e in f.by_type("IfcDoorType")) == ["D1000", "D1200", "D900"] and _ifc_errors(f) == []
        r = _export2x3(b, "c2.ifc")
        assert r["ok"], r
        f2 = ifcopenshell.open(str(tmp_path / "c2.ifc"))
        assert f2.schema == "IFC2X3" and sorted(e.Name for e in f2.by_type("IfcDoorStyle")) == ["D1000", "D1200", "D900"] and _ifc_errors(f2) == []
    finally:
        b.close()


def test_6_불러온_유형은_IFC_왕복에서_register_유형과_같게_보존된다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ids = {x["name"]: x["type"] for x in ok(load(b, ["D900", "D1000"]))["loaded"]}
        ok(b.run("family.place", {"id": FID, "type": ids["D1000"], "host": F.W3, "offset": 5000}))
        h0 = S.trip(b.hashes())
        e1 = b.export("e1.ifc")
        r = b.import_ifc("e1.ifc", "imp.dobim")
        assert r["ok"] and r["result"]["elements"]["foreign"] == 0 and r["result"]["elements"]["detached"] == 0 and r["result"]["warnings"] == [], r
        assert S.trip(b.hashes("imp.dobim")) == h0                                                             # 가져온 프로젝트의 해시 3종이 같다
        assert {n: p["type_values"] for n, p in types_of(b, "imp.dobim").items()} == {n: p["type_values"] for n, p in types_of(b).items()}
        e2 = b.export("e2.ifc", "imp.dobim")
        assert e1.read_bytes() == e2.read_bytes()                                                              # 내보내기 -> 가져오기 -> 내보내기 바이트 같음
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        r2 = ok(b.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D900", "D1000", "D1200"]}, project="imp.dobim"))   # 가져온 프로젝트에서도 이어서 불러온다
        assert [x["status"] for x in r2["loaded"]] == ["unchanged", "unchanged", "created"]
    finally:
        b.close()


def test_6_카탈로그를_쓰지_않으면_저장_IFC_도면_바이트가_그대로다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("family.place", {"id": FID, "family": "door.single", "values": {"swing": "R"}, "host": F.W3, "offset": 5000}))
        xs = _svg(b, "a.svg")                                                                                  # 뷰를 먼저 만든다(그 뒤의 기준)
        h = hashes(b)
        x4 = b.export("a.ifc").read_bytes()
        assert _export2x3(b, "a2.ifc")["ok"]
        x2 = (tmp_path / "a2.ifc").read_bytes()
        rev = b.hashes()["rev"]
        ok(lst(b, text=DOORS, family="door.single"))                                                           # 읽기만 한 프로젝트
        ok(b.run("family.catalog.load", {"text": ",width##LENGTH##MILLIMETERS\nA,not-a-number\n", "family": "door.single", "types": ["A", "B"]}))   # 거절만 한 불러오기
        ok(load(b, ["D900"]))                                                                                  # 값이 같은 유형이 이미 있어(family.place 가 만든 기본 유형) 아무것도 만들지 않는 불러오기
        assert b.hashes()["rev"] == rev and hashes(b) == h                                                     # 이력에도 남지 않는다
        ok(load(b, ["D1000"]))                                                                                 # 만들었다가
        ok(b.run("history.undo", {}))                                                                          # 되돌린 불러오기
        assert hashes(b) == h and "D1000" not in types_of(b)
        assert b.export("b.ifc").read_bytes() == x4                                                            # IFC4 바이트가 처음과 같다
        assert _export2x3(b, "b2.ifc")["ok"] and (tmp_path / "b2.ifc").read_bytes() == x2                       # IFC2X3 도
        assert _svg(b, "b.svg") == xs                                                                          # 도면도
    finally:
        b.close()

def test_6_저장하고_다시_열어도_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D900", "D1000"]}))
        h = {k: v for k, v in s.eng.hashes().items() if k != "rev"}
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert {k: v for k, v in s.eng.hashes().items() if k != "rev"} == h
        assert ok(s.run("model.validate", {}))["errors"] == 0
        assert [x["status"] for x in ok(s.run("family.catalog.load", {"text": DOORS, "family": "door.single", "types": ["D900"]}))["loaded"]] == ["unchanged"]
    finally:
        s.close()


# ---------------------------------------------------------------- 7. 레지스트리·스키마
def test_7_레지스트리와_스키마():
    reg = registry.load()
    for n, kind, risk in (("family.catalog.list", "query", "read"), ("family.catalog.load", "mutation", "write")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "family"
        sch = reg[n].describe()["input_schema"]
        assert sch["properties"]["encoding"]["enum"] == ["auto", "utf-8", "utf-16", "cp949"]
    assert reg["family.catalog.list"].needs_project is False and reg["family.catalog.load"].needs_project is True
    assert "types" in reg["family.catalog.load"].describe()["input_schema"]["required"]
    for n in ("family.catalog.list", "family.catalog.load"):
        for ex in reg[n].examples:
            reg[n].args_model.model_validate(ex)

def test_7_예시가_성공한다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        reg = registry.load()
        for name in ("family.catalog.list", "family.catalog.load"):
            for ex in reg[name].examples:
                r = b.run(name, ex)
                assert r["ok"], (name, r)
        assert ok(b.run("model.validate", {}))["errors"] == 0
    finally:
        b.close()


def test_7_동작_표에_올라_있다():
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    row = next(a for a in acts if a["id"] == "family.catalog")
    assert row["commands"] == ["family.catalog.list", "family.catalog.load"]
