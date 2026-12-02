# SPDX-License-Identifier: MPL-2.0
"""W2 서른여덟 번째 PR(DATA-04: 글로벌 매개변수).

1. 재현(이전 동작): 프로젝트 전역 값·식이 없어 같은 높이를 쓰는 벽을 하나씩 고쳐야 했고, 글로벌 명령도 요소 종류도 없었다
2. 순수 규칙: 이름·형식·값 정규화·식 평가 순서·순환·행 검사(gparams.py)
3. 만들기·고치기·지우기·목록: 형식별 값, 식(다른 글로벌 참조), 순환·형식 불일치·식 오류 거절, 쪽 나눔
4. 연결: 벽 height·base_offset, 문 sill·height, 레벨 elevation. 글로벌을 바꾸면 연결된 요소가 같은 트랜잭션에서 갱신(원자적)
5. 직접 편집 거절: 연결된 매개변수를 다른 명령이 바꾸면 GPARAM_BOUND 로 전체 거절, 같은 값·다른 매개변수는 통과
6. 지우기 규칙·실행 취소·요소 삭제·복사·치수 구속과의 상호작용
7. 저장 재열기·IFC 왕복·정의 검사·가져오기 규칙·병합 참조 옮기기
8. 하위호환: 쓰지 않으면 훅을 부르지 않고 저장·IFC·해시가 그대로, 레지스트리·스키마
합성 데이터만 쓴다."""
import json
import sys
import types

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import gparams as GP
from dobim_core import kinds as K
from dobim_core import viewdefs as VD
from dobim_core.errors import DobimError

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

LV3 = "3" + "0" * 20 + "3"


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def params(s, e):
    return s.eng.st.el[e]["params"]


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


def create(s, name="FloorH", t="length", **kw):
    if "value" not in kw and "expr" not in kw:
        kw["value"] = 3000
    return ok(s.run("gparam.create", {"name": name, "type": t, **kw}))


def bind(s, name, eid, prop):
    return ok(s.run("gparam.bind", {"name": name, "id": eid, "property": prop}))


def gp(s, name):
    return next(i for i in ok(s.run("gparam.list", {"limit": 200, "binds_limit": 150}))["items"] if i["name"] == name)


def val(s, name):
    return gp(s, name)["value"]


@pytest.fixture
def vs(base):
    return base


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_글로벌_매개변수도_명령도_없었고_같은_높이를_벽마다_고쳐야_했다(vs):
    from dobim_core import registry
    reg = registry.load()
    assert {"gparam.create", "gparam.set", "gparam.delete", "gparam.list", "gparam.bind", "gparam.unbind", "gparam.sync"} <= set(reg)   # 이전 origin/main 의 레지스트리에는 이 명령들이 없었다
    assert "gparam" in K.ELEMENT_KINDS                                                      # 이전에는 이 요소 종류도 없었다
    ok(vs.run("wall.set", {"id": F.W2, "height": 3000}))
    ok(vs.run("wall.set", {"id": F.W1, "height": 3500}))                                    # 연결이 없으면 한 벽을 고쳐도 다른 벽은 그대로(이전 동작과 같다)
    assert params(vs, F.W2)["height"] == 3000.0 and params(vs, F.W1)["height"] == 3500.0


# ---------------------------------------------------------------- 2. 순수 규칙
def test_2_이름은_식에서_그대로_쓰이는_식별자_모양이다():
    for good in ("FloorH", "층고", "H_1", "a", "가" * 40, "A" + "b" * 39):
        assert GP.name_error(good) is None, good
    for bad in ("", "1a", "a-b", "a b", "_a", "a.b", "가" * 41, "min", "and", "true", "True", "if", "None", "clamp", "ａ", "á", 5, None):
        assert GP.name_error(bad) is not None, bad


def test_2_수는_소수_여섯째_자리로_정규화하고_형식에_맞지_않으면_GPARAM_TYPE():
    assert GP.coerce("length", 3000) == 3000.0 and type(GP.coerce("length", 3000)) is float
    assert GP.coerce("length", 3000.1234567) == 3000.123457 and GP.coerce("number", -0.0) == 0.0 and str(GP.coerce("number", -0.0)) == "0.0"
    assert GP.coerce("integer", 3) == 3 and type(GP.coerce("integer", 3.0)) is int and GP.coerce("bool", True) is True and GP.coerce("text", "가나") == "가나"
    for t, v in (("length", True), ("length", "3"), ("length", 1e10), ("length", float("inf")), ("integer", 3.5), ("integer", True), ("bool", 1), ("bool", "true"),
                 ("text", 3), ("text", "x" * 256), ("text", "a\x00b"), ("angle", False)):
        with pytest.raises(DobimError) as ei:
            GP.coerce(t, v)
        assert ei.value.code == "GPARAM_TYPE", (t, v)


def test_2_행_검사는_저장_형태만_받는다():
    base = {"name": "G", "type": "length", "value": 3000.0}
    assert GP.params_error(base) is None and K.row_params_error("gparam", base) is None
    assert GP.params_error({"name": "G", "type": "length", "expr": "H / 3", "group": "층고", "desc": "d", "binds": [GP.ref_of("wall", F.W1, "height")]}) is None
    ref = GP.ref_of("wall", F.W1, "height")
    for bad in ({**base, "value": 3000},                                   # 길이 값은 float 여야 한다(정수는 저장 형식이 아니다)
                {**base, "value": 3000.1234567},                           # 정규화되지 않은 값
                {**base, "expr": "1"},                                     # value 와 expr 을 함께
                {"name": "G", "type": "length"},                           # 둘 다 없다
                {**base, "type": "x"}, {**base, "name": "1a"}, {**base, "extra": 1}, {**base, "group": ""}, {**base, "desc": ""},
                {**base, "binds": []}, {**base, "binds": [ref, ref]}, {**base, "binds": ["wall:" + "1" * 22 + "#axis"]}, {**base, "binds": ["slab:" + "1" * 22 + "#height"]},
                {**base, "type": "number", "value": 1.0, "binds": [ref]},  # 연결은 길이 형식만
                {"name": "G", "type": "length", "expr": " 1"}, {"name": "G", "type": "length", "expr": "1 +"}, {"name": "G", "type": "length", "expr": "x" * 301},
                {"name": "G", "type": "integer", "value": 3.0}, {"name": "G", "type": "bool", "value": 1}, {"name": "G", "type": "text", "value": 3},
                {"name": "G", "type": "length", "value": float("nan")}, {"name": "G", "type": "length", "value": 2e9}):
        assert GP.params_error(bad) is not None, bad
    assert GP.params_error([]) is not None and GP.params_error({"name": "G"}) is not None


def test_2_연결_참조는_종류와_매개변수가_짝이_맞아야_한다():
    assert GP.parse_ref(GP.ref_of("wall", F.W1, "base_offset")) == ("wall", F.W1, "base_offset")
    assert GP.parse_ref(GP.ref_of("door", F.D1, "sill")) == ("door", F.D1, "sill") and GP.parse_ref(GP.ref_of("level", F.LV1, "elevation"))
    for bad in ("wall:" + F.W1 + "#sill", "door:" + F.D1 + "#base_offset", "level:" + F.LV1 + "#height", "wall:short#height", "x", None, 3):
        assert GP.parse_ref(bad) is None, bad
    assert GP.read_prop({"params": {"height": 3000}}, "height") == 3000.0 and GP.read_prop({"params": {}}, "base_offset") == 0.0


def rows(**kw):
    return {n: ({"name": n, "type": "length", **({"expr": v} if isinstance(v, str) else {"value": float(v)})}) for n, v in kw.items()}


def test_2_평가는_의존을_먼저_풀고_삽입_순서와_무관하게_결정적이다():
    r = rows(A=3000, B="A / 3", C="B + A", D="max(C, 5000) - A")
    v = GP.evaluate_all(r)
    assert v == {"A": 3000.0, "B": 1000.0, "C": 4000.0, "D": 2000.0}
    assert GP.evaluate_all(dict(reversed(list(r.items())))) == v and list(GP.evaluate_all(dict(reversed(list(r.items()))))) == list(v)
    assert GP.order_of(r) == ["A", "B", "C", "D"] and GP.used_by(r) == {"A": ["B", "C", "D"], "B": ["C"], "C": ["D"], "D": []}
    assert GP.evaluate_all(rows(A=3000, B="A * 1.1"))["B"] == 3300.0                       # 부동소수 잡음(3300.0000000000005)은 여섯째 자리 반올림으로 사라진다


def test_2_순환_없는_이름_형식_불일치는_오류_코드로_거절한다():
    with pytest.raises(DobimError) as ei:
        GP.evaluate_all(rows(A="B + 1", B="C + 1", C="A + 1"))
    assert ei.value.code == "GPARAM_CYCLE" and ei.value.details["cycle"] == ["A", "B", "C", "A"]
    with pytest.raises(DobimError) as ei:
        GP.evaluate_all(rows(A="A + 1"))
    assert ei.value.code == "GPARAM_CYCLE" and ei.value.details["cycle"] == ["A", "A"]
    with pytest.raises(DobimError) as ei:
        GP.evaluate_all(rows(A="Nope + 1"))
    assert ei.value.code == "GPARAM_EXPR" and ei.value.details["undefined"] == "Nope"
    r = rows(A=3000, B="A > 1")                                                              # 길이 글로벌의 식이 참·거짓을 낸다
    with pytest.raises(DobimError) as ei:
        GP.evaluate_all(r)
    assert ei.value.code == "GPARAM_TYPE"
    r = {"T": {"name": "T", "type": "text", "value": "x"}, "B": {"name": "B", "type": "length", "expr": "T + 1"}}   # 문자를 산술에 쓴다
    with pytest.raises(DobimError) as ei:
        GP.evaluate_all(r)
    assert ei.value.code == "GPARAM_TYPE" and ei.value.details["expr_code"] == "E_EXPR_TYPE"
    for expr in ("1 / 0", "__import__('os')", "A.real", "[1, 2]", "lambda: 1", "(x := 1)", "1 +", "open('f')", "A if", "abs()", "min()", "2 ** 9", "sqrt(-1)", "clamp(1, 5, 2)"):
        with pytest.raises(DobimError) as ei:
            GP.evaluate_all({"A": {"name": "A", "type": "length", "value": 1.0}, "B": {"name": "B", "type": "length", "expr": expr}})
        assert ei.value.code in ("GPARAM_EXPR", "GPARAM_TYPE"), expr
    assert GP.bad_names(rows(A="B + 1", B="A + 1", C=5, D="C + 1", E="A + 2", F="Nope")) == {"A", "B", "E", "F"}   # 풀 수 없는 것과 그것을 부르는 것


# ---------------------------------------------------------------- 3. 만들기·고치기·지우기·목록
def test_3_형식별_값을_만들고_저장_형태로_돌려준다(vs):
    assert create(vs, "L", "length", value=3000.1234567)["value"] == 3000.123457
    assert create(vs, "Ang", "angle", value=45)["value"] == 45.0
    assert create(vs, "Num", "number", value=2)["value"] == 2.0 and type(create(vs, "Num2", "number", value=2.5)["value"]) is float
    assert create(vs, "Cnt", "integer", value=3)["value"] == 3 and type(val(vs, "Cnt")) is int
    assert create(vs, "Tx", "text", value="가나다")["value"] == "가나다"
    assert create(vs, "Big", "bool", value=True)["value"] is True
    r = create(vs, "Gap", "length", expr="min(3000, 2400) + 600", group="층고", desc="합성 식")
    assert r["value"] == 3000.0 and r["expr"] == "min(3000, 2400) + 600"
    assert params(vs, r["id"]) == {"name": "Gap", "type": "length", "expr": "min(3000, 2400) + 600", "group": "층고", "desc": "합성 식"}
    assert params(vs, create(vs, "Plain")["id"]) == {"name": "Plain", "type": "length", "value": 3000.0}     # 선택 키는 쓸 때만 있다
    assert ok(vs.run("model.validate", {}))["errors"] == 0


def test_3_식은_다른_글로벌을_부르고_형식을_가로질러_쓸_수_있다(vs):
    create(vs, "FloorH")
    create(vs, "Floors", "integer", value=3)
    create(vs, "Tall", "bool", value=True)
    create(vs, "Rad", "angle", value=90)
    assert create(vs, "Total", "length", expr="FloorH * Floors")["value"] == 9000.0           # 정수 x 길이
    assert create(vs, "Pick", "length", expr="FloorH if Tall else 2400")["value"] == 3000.0   # 조건식(참·거짓 글로벌)
    assert create(vs, "Half", "integer", expr="Floors // 2")["value"] == 1
    assert create(vs, "Big2", "bool", expr="Total > FloorH and not (Floors < 2)")["value"] is True
    assert create(vs, "Ang2", "angle", expr="Rad / 2")["value"] == 45.0
    assert create(vs, "Cl", "length", expr="clamp(FloorH, 2400, 2800)")["value"] == 2800.0
    assert create(vs, "Lab", "text", expr="'높음' if Tall else '낮음'")["value"] == "높음"
    ok(vs.run("gparam.set", {"name": "Tall", "value": False}))                                 # 값을 바꾸면 부르는 식이 따라온다
    assert val(vs, "Pick") == 2400.0 and val(vs, "Lab") == "낮음"
    assert gp(vs, "FloorH")["used_by"] == ["Big2", "Cl", "Pick", "Total"] and gp(vs, "Total")["used_by"] == ["Big2"]


def test_3_만들기_거절_이름_중복_자기참조_없는_이름_형식_식_오류(vs):
    create(vs, "FloorH")
    assert err(vs.run("gparam.create", {"name": "FloorH", "type": "length", "value": 1}), "CONSTRAINT")        # 이름 중복
    for bad in ("1a", "a-b", "min", "_x"):
        assert err(vs.run("gparam.create", {"name": bad, "type": "length", "value": 1}), "CONSTRAINT")
    assert err(vs.run("gparam.create", {"name": "S", "type": "length", "expr": "S + 1"}), "GPARAM_CYCLE")      # 자기 참조
    assert err(vs.run("gparam.create", {"name": "U", "type": "length", "expr": "Nope * 2"}), "GPARAM_EXPR")
    assert err(vs.run("gparam.create", {"name": "B", "type": "length", "expr": "FloorH > 1"}), "GPARAM_TYPE")  # 형식 불일치
    assert err(vs.run("gparam.create", {"name": "I", "type": "integer", "expr": "FloorH / 7"}), "GPARAM_TYPE")  # 정수가 아닌 결과
    assert err(vs.run("gparam.create", {"name": "X", "type": "length", "value": "abc"}), "GPARAM_TYPE")
    assert err(vs.run("gparam.create", {"name": "X", "type": "bool", "value": 1}), "GPARAM_TYPE")
    assert err(vs.run("gparam.create", {"name": "X", "type": "length", "expr": "__import__('os').getcwd()"}), "GPARAM_EXPR")
    assert err(vs.run("gparam.create", {"name": "X", "type": "length", "expr": "1 / 0"}), "GPARAM_EXPR")
    assert err(vs.run("gparam.create", {"name": "X", "type": "length"}), "SCHEMA_INVALID")                      # value·expr 둘 다 없다
    assert err(vs.run("gparam.create", {"name": "X", "type": "length", "value": 1, "expr": "1"}), "SCHEMA_INVALID")
    assert err(vs.run("gparam.create", {"name": "X", "type": "length", "value": 1e10}), "GPARAM_TYPE")
    assert err(vs.run("gparam.create", {"name": "X", "type": "length", "expr": "x" * 301}), "SCHEMA_INVALID")
    assert [i["name"] for i in ok(vs.run("gparam.list", {}))["items"]] == ["FloorH"]                                # 거절은 아무것도 만들지 않았다


def test_3_개수_상한(vs, monkeypatch):
    monkeypatch.setattr(GP, "GPARAMS_MAX", 2)
    create(vs, "A")
    create(vs, "B")
    assert err(vs.run("gparam.create", {"name": "C", "type": "length", "value": 1}), "CONSTRAINT")


def test_3_고치기_값과_식을_서로_바꾸고_순환_형식_불일치는_전체_거절한다(vs):
    create(vs, "FloorH")
    create(vs, "Half", expr="FloorH / 2")
    create(vs, "Tall", "bool", value=True)
    create(vs, "Pick", expr="Half if Tall else 100")
    r = ok(vs.run("gparam.set", {"name": "FloorH", "value": 3300}))
    assert r["value"] == 3300.0 and r["changed"] == ["FloorH", "Half", "Pick"] and r["updated_count"] == 0
    h0 = hashes(vs)
    e = err(vs.run("gparam.set", {"name": "FloorH", "expr": "Half * 2 - 1"}), "GPARAM_CYCLE")   # Half 가 FloorH 를 부르는데 FloorH 가 Half 를 부른다
    assert e["details"]["cycle"] == ["FloorH", "Half", "FloorH"]
    err(vs.run("gparam.set", {"name": "Tall", "value": 5}), "GPARAM_TYPE")                    # 값 형식 불일치
    err(vs.run("gparam.set", {"name": "FloorH", "expr": "Nope + 1"}), "GPARAM_EXPR")
    err(vs.run("gparam.set", {"name": "Half", "expr": "FloorH > 1"}), "GPARAM_TYPE")          # 길이 글로벌에 참·거짓 식
    assert hashes(vs) == h0                                                                   # 거절은 아무것도 바꾸지 않았다
    # 값을 바꾸면 그 값을 부르는 다른 글로벌의 식이 깨지는 변경도 전체 거절한다
    create(vs, "Seven", "integer", value=14)
    create(vs, "Q", "integer", expr="Seven / 7")
    h1 = hashes(vs)
    assert err(vs.run("gparam.set", {"name": "Seven", "value": 15}), "GPARAM_TYPE")["details"]["name"] == "Q"   # 15 / 7 은 정수가 아니다
    create(vs, "Z", expr="100 / (FloorH - 3000)")
    h2 = hashes(vs)
    assert err(vs.run("gparam.set", {"name": "FloorH", "value": 3000}), "GPARAM_EXPR")["details"]["name"] == "Z"   # 0 으로 나눈다
    assert hashes(vs) == h2 and h2 != h1
    ok(vs.run("gparam.delete", {"name": "Z"}))
    ok(vs.run("gparam.set", {"name": "FloorH", "expr": "3300 + 0"}))                          # 값 -> 식
    assert "value" not in params(vs, C_ID(vs, "FloorH")) and params(vs, C_ID(vs, "FloorH"))["expr"] == "3300 + 0"
    ok(vs.run("gparam.set", {"name": "FloorH", "value": 3000}))                               # 식 -> 값
    assert "expr" not in params(vs, C_ID(vs, "FloorH")) and val(vs, "Half") == 1500.0
    r = ok(vs.run("gparam.set", {"name": "FloorH", "group": "층고", "desc": "표준"}))
    assert params(vs, C_ID(vs, "FloorH"))["group"] == "층고" and r["changed"] == []
    ok(vs.run("gparam.set", {"name": "FloorH", "group": "", "desc": ""}))                    # 빈 문자열이면 뗀다
    assert set(params(vs, C_ID(vs, "FloorH"))) == {"name", "type", "value"}
    assert err(vs.run("gparam.set", {"name": "Nope", "value": 1}), "NOT_FOUND")
    assert err(vs.run("gparam.set", {"name": "FloorH"}), "SCHEMA_INVALID") and err(vs.run("gparam.set", {"name": "FloorH", "value": 1, "expr": "1"}), "SCHEMA_INVALID")


def C_ID(s, name):
    return next(i for i in s.eng.st.by_kind["gparam"] if params(s, i)["name"] == name)


def test_3_목록은_이름_순으로_쪽을_나누고_묶음으로_거른다(vs):
    for n in ("D", "B", "E", "A", "C"):
        create(vs, n, group="g1" if n in ("A", "B") else "g2", value=1000)
    names = lambda r: [i["name"] for i in ok(r)["items"]]  # noqa: E731
    assert names(vs.run("gparam.list", {})) == ["A", "B", "C", "D", "E"]
    assert names(vs.run("gparam.list", {"group": "g1"})) == ["A", "B"] and names(vs.run("gparam.list", {"name": "C"})) == ["C"]
    got, cur = [], None
    for _ in range(5):
        r = vs.run("gparam.list", {"limit": 2, **({"cursor": cur} if cur else {})})
        got += names(r)
        cur = r["page"]["next_cursor"]
        if not cur:
            break
    assert got == ["A", "B", "C", "D", "E"] and ok(vs.run("gparam.list", {"limit": 2}))["items"][0]["bound"] == 0
    assert err(vs.run("gparam.list", {"cursor": "###"}), "SCHEMA_INVALID")
    it = gp(vs, "A")
    assert it == {"id": C_ID(vs, "A"), "name": "A", "type": "length", "value": 1000.0, "group": "g1", "used_by": [], "bound": 0}


def test_3_지우기는_식이_부르는_글로벌을_거절하고_부르지_않으면_지운다(vs):
    create(vs, "FloorH")
    create(vs, "Half", expr="FloorH / 2")
    e = err(vs.run("gparam.delete", {"name": "FloorH"}), "GPARAM_IN_USE")
    assert e["details"]["used_by"] == ["Half"]
    assert err(vs.run("gparam.delete", {"name": "FloorH", "unbind": True}), "GPARAM_IN_USE")        # unbind 로도 식 참조는 풀 수 없다
    gid = C_ID(vs, "Half")
    assert ok(vs.run("gparam.delete", {"name": "Half"})) == {"deleted": [gid], "name": "Half", "unbound": 0}
    assert ok(vs.run("gparam.delete", {"name": "FloorH"}))["deleted"]
    assert err(vs.run("gparam.delete", {"name": "FloorH"}), "NOT_FOUND") and not vs.eng.st.by_kind.get("gparam")
    create(vs, "X")
    assert err(vs.run("element.delete", {"id": C_ID(vs, "X")}), "CONSTRAINT")["hint"]               # 요소 삭제로는 규칙을 건너뛸 수 없다


# ---------------------------------------------------------------- 4. 연결
def test_4_연결하면_요소_값이_글로벌_값이_되고_바꾸면_연결된_요소가_모두_따라온다(vs):
    create(vs, "FloorH", value=3600)
    create(vs, "Base", value=200)
    create(vs, "Sill", value=150)
    create(vs, "Lv", value=3600)
    r = bind(vs, "FloorH", F.W1, "height")
    assert r["applied"] and r["from"] == 3000.0 and r["value"] == 3600.0 and params(vs, F.W1)["height"] == 3600.0
    bind(vs, "FloorH", F.W2, "height")
    bind(vs, "Base", F.W2, "base_offset")
    bind(vs, "Sill", F.D1, "sill")
    bind(vs, "FloorH", F.D1, "height")                                                              # 문 높이도 같은 글로벌에 연결할 수 있다(요소 종류가 달라 같은 매개변수 이름이어도 별개)
    bind(vs, "Lv", F.LV2, "elevation")
    p = params(vs, F.D1)
    assert p["sill"] == 150.0 and p["height"] == 3600.0 and params(vs, F.W2)["base_offset"] == 200.0 and params(vs, F.LV2)["elevation"] == 3600.0
    r = ok(vs.run("gparam.set", {"name": "FloorH", "value": 3300}))
    assert r["updated_count"] == 3 and {u["property"] for u in r["updated"]} == {"wall.height", "door.height"}
    assert params(vs, F.W1)["height"] == params(vs, F.W2)["height"] == params(vs, F.D1)["height"] == 3300.0
    it = gp(vs, "FloorH")
    assert it["bound"] == 3 and {b["status"] for b in it["binds"]} == {"ok"}
    assert gp(vs, "Sill")["binds"] == [{"id": F.D1, "property": "door.sill", "value": 150.0, "status": "ok"}]
    # 연결된 요소 행에는 연결 키가 없다(연결은 글로벌 행에 있다)
    assert set(params(vs, F.W1)) == {"name", "axis", "thickness", "height"} and "binds" in params(vs, C_ID(vs, "FloorH"))
    assert ok(vs.run("model.validate", {}))["errors"] == 0


def test_4_글로벌이_식이면_의존하는_값이_바뀔_때도_연결된_요소가_따라온다(vs):
    create(vs, "FloorH")
    create(vs, "Parapet", expr="FloorH / 3")
    create(vs, "Floors", "integer", value=2)
    create(vs, "Total", expr="FloorH * Floors")
    bind(vs, "Parapet", F.W2, "base_offset")
    bind(vs, "Total", F.W3, "height")
    assert params(vs, F.W2)["base_offset"] == 1000.0 and params(vs, F.W3)["height"] == 6000.0
    r = ok(vs.run("gparam.set", {"name": "FloorH", "value": 3300}))
    assert params(vs, F.W2)["base_offset"] == 1100.0 and params(vs, F.W3)["height"] == 6600.0 and r["updated_count"] == 2 and r["changed"] == ["FloorH", "Parapet", "Total"]
    ok(vs.run("gparam.set", {"name": "Floors", "value": 3}))
    assert params(vs, F.W3)["height"] == 9900.0 and params(vs, F.W2)["base_offset"] == 1100.0       # 영향이 없는 연결은 그대로
    ok(vs.run("gparam.set", {"name": "Total", "expr": "FloorH + 500"}))                              # 식을 바꿔도 연결은 유지된다
    assert params(vs, F.W3)["height"] == 3800.0 and gp(vs, "Total")["bound"] == 1


def test_4_연결_거절_지원하지_않는_매개변수_형식_이미_연결_상단_구속(vs):
    create(vs, "FloorH")
    create(vs, "Other")
    create(vs, "Cnt", "integer", value=2)
    h0 = hashes(vs)
    assert err(vs.run("gparam.bind", {"name": "FloorH", "id": F.W1, "property": "sill"}), "CONSTRAINT")["hint"]         # 벽에는 sill 이 없다
    assert err(vs.run("gparam.bind", {"name": "FloorH", "id": F.D1, "property": "base_offset"}), "CONSTRAINT")
    assert err(vs.run("gparam.bind", {"name": "FloorH", "id": F.LV1, "property": "height"}), "CONSTRAINT")
    assert err(vs.run("gparam.bind", {"name": "Cnt", "id": F.W1, "property": "height"}), "GPARAM_TYPE")               # 길이가 아닌 글로벌
    assert err(vs.run("gparam.bind", {"name": "Nope", "id": F.W1, "property": "height"}), "NOT_FOUND")
    assert err(vs.run("gparam.bind", {"name": "FloorH", "id": "9" * 22, "property": "height"}), "NOT_FOUND")
    assert err(vs.run("gparam.bind", {"name": "FloorH", "id": F.W1, "property": "axis"}), "SCHEMA_INVALID")
    assert hashes(vs) == h0
    bind(vs, "FloorH", F.W1, "height")
    again = bind(vs, "FloorH", F.W1, "height")                                                      # 같은 연결은 멱등
    assert again["changed"] is False and gp(vs, "FloorH")["bound"] == 1
    e = err(vs.run("gparam.bind", {"name": "Other", "id": F.W1, "property": "height"}), "GPARAM_BOUND")             # 다른 글로벌에 이미 연결
    assert e["details"] == {"global": "FloorH", "element": F.W1, "property": "wall.height"}
    ok(vs.run("wall.set", {"id": F.W2, "height": 3300}))
    ok(vs.run("wall.set", {"id": F.W2, "top_level": F.LV2}))                                         # 상단 레벨로 구속된 벽
    assert err(vs.run("gparam.bind", {"name": "FloorH", "id": F.W2, "property": "height"}), "CONSTRAINT")
    assert bind(vs, "FloorH", F.W2, "base_offset")["changed"]                                          # 상단 구속 벽도 바닥 오프셋은 연결할 수 있다(wall.set 이 높이를 다시 계산한다)


def test_4_외래_요소는_연결할_수_없다(vs):
    create(vs, "FloorH")
    r = vs.eng.st.el[F.W3]
    vs.eng._apply_effect(["el", F.W3, r, dict(r, origin="foreign")], persist=False)                   # 외래(IFC 가 정본) 요소: 코어가 값을 쓰지 않는다
    assert err(vs.run("gparam.bind", {"name": "FloorH", "id": F.W3, "property": "height"}), "ELEMENT_FROZEN")
    assert not vs.eng.st.gb


def test_4_연결_개수_상한(vs, monkeypatch):
    monkeypatch.setattr(GP, "BINDS_MAX", 2)
    create(vs, "FloorH")
    bind(vs, "FloorH", F.W1, "height")
    bind(vs, "FloorH", F.W2, "height")
    assert err(vs.run("gparam.bind", {"name": "FloorH", "id": F.W3, "property": "height"}), "CONSTRAINT")


def test_4_갱신이_하나라도_실패하면_아무것도_바꾸지_않는다(vs):
    create(vs, "G", value=3300)
    bind(vs, "G", F.LV2, "elevation")                                                               # 연결 참조 순서: level < wall (앞이 먼저 갱신된다)
    bind(vs, "G", F.W1, "height")
    h0 = hashes(vs)
    e = err(vs.run("gparam.set", {"name": "G", "value": 0}), "CONSTRAINT")                           # 벽 높이 0 은 쓸 수 없다(wall.set 의 검사)
    assert e["details"]["element"] == F.W1 and e["details"]["property"] == "wall.height" and e["details"]["global"] == "G"
    assert hashes(vs) == h0 and params(vs, F.LV2)["elevation"] == 3300.0 and val(vs, "G") == 3300.0   # 앞서 갱신한 레벨도 되돌아갔다
    r = vs.batch([{"command": "gparam.set", "args": {"name": "G", "value": 3400}}, {"command": "gparam.set", "args": {"name": "G", "value": 0}}])
    assert not r["ok"] and r["error"]["path"].startswith("/commands/1") and hashes(vs) == h0         # 배치도 전체가 되돌아간다
    r = vs.run("gparam.set", {"name": "G", "value": 3500}, dry_run=True)                              # 미리보기는 상태를 바꾸지 않는다
    assert r["ok"] and hashes(vs) == h0


def test_4_글로벌_값을_요소의_set_경로가_받지_못하면_이유를_알린다(vs):
    create(vs, "S", value=0)
    bind(vs, "S", F.D1, "sill")                                                                      # 문턱 0
    ok(vs.run("wall.set", {"id": F.W1, "base_offset": 0}))
    h0 = hashes(vs)
    e = err(vs.run("gparam.set", {"name": "S", "value": -50}), "CONSTRAINT")                          # 문턱은 0 이상(door.set 의 검사)
    assert e["details"]["property"] == "door.sill" and "-50" in e["message"] and hashes(vs) == h0
    create(vs, "B", value=0)
    bind(vs, "B", F.W1, "base_offset")                                                               # W1 에는 문 D1 이 있다
    h0 = hashes(vs)
    e = err(vs.run("gparam.set", {"name": "B", "value": 300}), "CONSTRAINT")                          # 호스팅된 문의 문턱이 새 벽 바닥 아래(wall.set 의 검사)
    assert e["details"]["property"] == "wall.base_offset" and hashes(vs) == h0


# ---------------------------------------------------------------- 5. 직접 편집 거절
def test_5_연결된_매개변수를_직접_바꾸면_GPARAM_BOUND_로_전체_거절한다(vs):
    create(vs, "FloorH")
    create(vs, "Lv", value=3300)
    create(vs, "Sill", value=100)
    bind(vs, "FloorH", F.W1, "height")
    bind(vs, "Lv", F.LV2, "elevation")
    bind(vs, "Sill", F.D1, "sill")
    h0 = hashes(vs)
    e = err(vs.run("wall.set", {"id": F.W1, "height": 2800}), "GPARAM_BOUND")
    assert e["details"] == {"global": "FloorH", "element": F.W1, "property": "wall.height", "value": 3000.0, "attempted": 2800.0} and "gparam.set" in e["hint"] and "gparam.unbind" in e["hint"]
    err(vs.run("wall.set", {"id": F.W1, "height": 2800, "thickness": 250}), "GPARAM_BOUND")        # 다른 필드를 함께 줘도 연결된 값이 바뀌면 거절
    err(vs.run("wall.set_many", {"ids": [F.W1, F.W2], "height": 2500}), "GPARAM_BOUND")             # 여러 벽을 한 번에 고쳐도(연결 안 된 W2 포함) 전체 거절
    err(vs.run("level.set", {"id": F.LV2, "elevation": 3000}), "GPARAM_BOUND")
    err(vs.run("door.set", {"id": F.D1, "sill": 300}), "GPARAM_BOUND")
    assert hashes(vs) == h0 and params(vs, F.W2)["height"] == 3000.0                                  # 아무것도 바뀌지 않았다
    r = vs.batch([{"command": "wall.set", "args": {"id": F.W2, "height": 2500}}, {"command": "wall.set", "args": {"id": F.W1, "height": 2800}}])
    assert not r["ok"] and r["error"]["code"] == "GPARAM_BOUND" and r["error"]["path"].startswith("/commands/1") and hashes(vs) == h0
    assert not vs.run("wall.set", {"id": F.W1, "height": 2800}, dry_run=True)["ok"]


def test_5_같은_값을_다시_쓰는_편집과_연결되지_않은_매개변수_편집은_통과한다(vs):
    create(vs, "FloorH")
    bind(vs, "FloorH", F.W1, "height")
    ok(vs.run("wall.set", {"id": F.W1, "height": 3000}))                                              # 같은 값(변경 없음)
    ok(vs.run("wall.set", {"id": F.W1, "thickness": 250}))                                            # 연결되지 않은 매개변수
    ok(vs.run("wall.set", {"id": F.W1, "base_offset": 0}))
    ok(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 100}))
    ok(vs.run("wall.set", {"id": F.W2, "height": 2500}))                                              # 같은 매개변수여도 연결되지 않은 요소
    ok(vs.run("door.set", {"id": F.D1, "height": 2200}))                                              # 같은 이름(height)이어도 문 높이는 연결되지 않았다
    ok(vs.run("element.mirror", {"ids": [F.W1], "axis": [0, 1000, 1, 1000]}))
    assert params(vs, F.W1)["thickness"] == 250.0 and params(vs, F.W2)["height"] == 2500.0
    assert gp(vs, "FloorH")["binds"][0]["status"] == "ok"


def test_5_연결을_풀면_다시_직접_바꿀_수_있고_값은_그대로다(vs):
    create(vs, "FloorH", value=3300)
    bind(vs, "FloorH", F.W1, "height")
    r = ok(vs.run("gparam.unbind", {"id": F.W1, "property": "height"}))
    assert r == {"id": F.W1, "property": "wall.height", "name": "FloorH", "changed": True} and params(vs, F.W1)["height"] == 3300.0
    assert "binds" not in params(vs, C_ID(vs, "FloorH")) and not vs.eng.st.gb                         # 연결이 없으면 색인도 비어 훅을 타지 않는다
    ok(vs.run("wall.set", {"id": F.W1, "height": 2800}))
    ok(vs.run("gparam.set", {"name": "FloorH", "value": 3600}))
    assert params(vs, F.W1)["height"] == 2800.0                                                       # 풀린 요소는 글로벌을 따르지 않는다
    assert ok(vs.run("gparam.unbind", {"id": F.W1, "property": "height"}))["changed"] is False       # 멱등
    assert err(vs.run("gparam.unbind", {"id": "9" * 22, "property": "height"}), "NOT_FOUND")


def test_5_다시_연결하면_값이_글로벌_값으로_돌아간다(vs):
    create(vs, "FloorH")
    bind(vs, "FloorH", F.W1, "height")
    ok(vs.run("gparam.unbind", {"id": F.W1, "property": "height"}))
    ok(vs.run("wall.set", {"id": F.W1, "height": 2800}))
    bind(vs, "FloorH", F.W1, "height")
    assert params(vs, F.W1)["height"] == 3000.0


def test_5_어긋난_연결은_목록이_알리고_sync_가_다시_맞추며_없어진_요소의_연결을_뺀다(vs):
    """병합·가져오기는 훅을 거치지 않고 이미 일관된 상태를 들인다(history.*·merge.*·ifc.* 는 풀지 않는다): 그 뒤의 어긋남을 시험하려고 메모리 상태를 직접 바꾼다."""
    create(vs, "FloorH")
    bind(vs, "FloorH", F.W1, "height")
    bind(vs, "FloorH", F.W3, "height")
    st = vs.eng.st
    r1 = st.el[F.W1]
    vs.eng._apply_effect(["el", F.W1, r1, dict(r1, params=dict(r1["params"], height=2800.0))], persist=False)
    gid = C_ID(vs, "FloorH")
    ghost = GP.ref_of("wall", "9" * 22, "height")                                                      # 가리키는 요소가 없다(병합이 지운 경우)
    g0 = st.el[gid]
    vs.eng._apply_effect(["el", gid, g0, dict(g0, params=dict(g0["params"], binds=sorted([*g0["params"]["binds"], ghost])))], persist=False)
    items = {b["id"]: b for b in gp(vs, "FloorH")["binds"]}
    assert items[F.W1]["status"] == "differs" and items[F.W1]["value"] == 2800.0 and items["9" * 22]["status"] == "orphan" and items[F.W3]["status"] == "ok"
    r = ok(vs.run("gparam.sync", {}))
    assert r["updated"] == [{"id": F.W1, "property": "wall.height", "global": "FloorH", "from": 2800.0, "to": 3000.0}] and r["pruned"] == [ghost]
    assert params(vs, F.W1)["height"] == 3000.0 and gp(vs, "FloorH")["bound"] == 2
    assert ok(vs.run("gparam.sync", {})) =={"updated": [], "updated_count": 0, "pruned": []}           # 맞으면 할 일이 없다
    vs.eng._apply_effect(["el", F.W1, st.el[F.W1], dict(st.el[F.W1], params=dict(st.el[F.W1]["params"], height=2700.0))], persist=False)
    r = ok(vs.run("gparam.set", {"name": "FloorH", "desc": "표준"}))                                    # gparam.set 도 연결을 다시 맞춘다(값이 같아도)
    assert r["updated_count"] == 1 and params(vs, F.W1)["height"] == 3000.0
    assert err(vs.run("gparam.sync", {"name": "Nope"}), "NOT_FOUND")


# ---------------------------------------------------------------- 6. 지우기 규칙·실행 취소·요소 삭제·복사·치수 구속
def test_6_연결된_글로벌은_unbind_없이는_지우지_못하고_unbind_로_지우면_값이_남는다(vs):
    create(vs, "FloorH", value=3300)
    bind(vs, "FloorH", F.W1, "height")
    bind(vs, "FloorH", F.W2, "height")
    h0 = hashes(vs)
    e = err(vs.run("gparam.delete", {"name": "FloorH"}), "GPARAM_IN_USE")
    assert e["details"]["bound"] == 2 and "unbind" in e["hint"] and hashes(vs) == h0
    r = ok(vs.run("gparam.delete", {"name": "FloorH", "unbind": True}))
    assert r["unbound"] == 2 and not vs.eng.st.by_kind.get("gparam") and not vs.eng.st.gb
    assert params(vs, F.W1)["height"] == 3300.0 and params(vs, F.W2)["height"] == 3300.0             # 요소는 지금 값을 그대로 유지
    ok(vs.run("wall.set", {"id": F.W1, "height": 2800}))                                              # 이제 직접 바꿀 수 있다
    ok(vs.run("history.undo", {}))
    ok(vs.run("history.undo", {}))                                                                    # 지운 것을 되돌리면 글로벌·연결이 함께 돌아온다
    assert val(vs, "FloorH") == 3300.0 and gp(vs, "FloorH")["bound"] == 2 and vs.eng.st.gb
    err(vs.run("wall.set", {"id": F.W1, "height": 2800}), "GPARAM_BOUND")


def test_6_실행_취소는_글로벌과_갱신된_요소를_함께_되돌린다(vs):
    create(vs, "FloorH", value=3300)
    bind(vs, "FloorH", F.W1, "height")
    h0 = hashes(vs)
    ok(vs.run("gparam.set", {"name": "FloorH", "value": 3600}))
    h1 = hashes(vs)
    assert params(vs, F.W1)["height"] == 3600.0
    ok(vs.run("history.undo", {}))
    assert hashes(vs) == h0 and params(vs, F.W1)["height"] == 3300.0 and val(vs, "FloorH") == 3300.0
    ok(vs.run("history.redo", {}))
    assert hashes(vs) == h1 and params(vs, F.W1)["height"] == 3600.0


def test_6_연결된_요소를_지우면_연결도_빠지고_지운_것을_되돌리면_함께_돌아온다(vs):
    create(vs, "FloorH")
    bind(vs, "FloorH", F.W2, "height")
    bind(vs, "FloorH", F.W3, "height")
    ok(vs.run("element.delete", {"id": F.W2}))
    assert gp(vs, "FloorH")["bound"] == 1 and gp(vs, "FloorH")["binds"][0]["id"] == F.W3
    ok(vs.run("gparam.set", {"name": "FloorH", "value": 3300}))
    assert params(vs, F.W3)["height"] == 3300.0
    ok(vs.run("history.undo", {}))
    ok(vs.run("history.undo", {}))
    assert gp(vs, "FloorH")["bound"] == 2 and params(vs, F.W2)["height"] == 3000.0
    ok(vs.run("element.delete", {"id": F.W3}))
    ok(vs.run("element.delete", {"id": F.W2}))
    assert gp(vs, "FloorH")["bound"] == 0 and not vs.eng.st.gb and "binds" not in params(vs, C_ID(vs, "FloorH"))   # 마지막 연결이 빠지면 키도 없다


def test_6_복사한_요소는_연결을_물려받지_않는다(vs):
    create(vs, "FloorH")
    bind(vs, "FloorH", F.W2, "height")
    r = ok(vs.run("element.copy", {"ids": [F.W2], "dx": 1000, "dy": 0}))
    new = [i for i in vs.eng.st.by_kind["wall"] if i not in (F.W1, F.W2, F.W3)]
    assert len(new) == 1 and gp(vs, "FloorH")["bound"] == 1 and r
    ok(vs.run("wall.set", {"id": new[0], "height": 2000}))                                            # 복사본은 자유롭다
    ok(vs.run("gparam.set", {"name": "FloorH", "value": 3300}))
    assert params(vs, new[0])["height"] == 2000.0 and params(vs, F.W2)["height"] == 3300.0


def test_6_치수_잠금과_함께_쓰면_따라_움직인_요소가_연결돼_있을_때_거절한다(vs):
    ok(vs.run("view.create", {"id": F.V2, "name": "B-B 단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))
    ok(vs.run("level.create", {"id": LV3, "name": "3F", "elevation": 6600}))
    ok(vs.run("annot.dim.chain", {"id": F.DC1, "view": F.V2, "at": [-500, 2000], "refs": [f"level:{F.LV2}#elevation", f"level:{LV3}#elevation"]}))
    ok(vs.run("annot.dim.lock", {"id": F.DC1}))                                                        # 2F-3F 사이 3300 고정
    create(vs, "L2", value=3300)
    bind(vs, "L2", F.LV2, "elevation")
    ok(vs.run("gparam.set", {"name": "L2", "value": 3500}))
    assert params(vs, F.LV2)["elevation"] == 3500.0 and params(vs, LV3)["elevation"] == 6800.0         # 잠금 치수가 3F 를 따라 움직인다(연결 안 된 요소)
    create(vs, "L3", value=6800)
    bind(vs, "L3", LV3, "elevation")                                                                    # 이제 3F 도 연결
    h0 = hashes(vs)
    e = err(vs.run("gparam.set", {"name": "L2", "value": 3600}), "GPARAM_BOUND")                         # 3F 를 옮겨야 하는데 3F 는 글로벌이 정한다
    assert e["details"]["element"] == LV3 and hashes(vs) == h0
    err(vs.run("gparam.set", {"name": "L3", "value": 6900}), "GPARAM_BOUND")                              # 3F 를 바꾸면 2F 가 따라야 하는데 2F 도 연결돼 있다 -> 거절
    assert hashes(vs) == h0


# ---------------------------------------------------------------- 7. 저장·IFC·정의 검사·가져오기·병합
def test_7_저장하고_다시_열어도_글로벌과_연결이_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        create(s, "FloorH")
        create(s, "Half", expr="FloorH / 2", group="g")
        bind(s, "FloorH", F.W1, "height")
        bind(s, "Half", F.W2, "base_offset")
        ok(s.run("gparam.set", {"name": "FloorH", "value": 3300}))
        h = hashes(s)
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and len(s.eng.st.gb) == 2                                              # 색인도 다시 만들어진다
        err(s.run("wall.set", {"id": F.W1, "height": 2800}), "GPARAM_BOUND")
        ok(s.run("gparam.set", {"name": "FloorH", "value": 3600}))
        assert params(s, F.W1)["height"] == 3600.0 and params(s, F.W2)["base_offset"] == 1800.0
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _rewrite_def(f, eid, edit):
    prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == eid)
    d = json.loads(prop.NominalValue.wrappedValue)
    edit(d["params"])
    d["check"] = VD.check_of(eid, d["kind"], d["params"])
    prop.NominalValue = f.createIfcText(VD.canon(d))


def _gp_defs(f):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == "gparam"}


def test_7_IFC_왕복은_글로벌과_연결을_되살리고_해시와_바이트가_같다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        out0 = b.export("t0.ifc")
        assert _gp_defs(ifcopenshell.open(str(out0))) == {}                                           # 글로벌이 없으면 IFC 에 글로벌 정의가 없다
        ok(b.run("gparam.create", {"name": "FloorH", "type": "length", "value": 3300, "group": "층고", "desc": "표준 층고"}))
        ok(b.run("gparam.create", {"name": "Half", "type": "length", "expr": "FloorH / 2"}))
        ok(b.run("gparam.create", {"name": "Floors", "type": "integer", "value": 3}))
        ok(b.run("gparam.create", {"name": "Tall", "type": "bool", "expr": "FloorH > 3000 and Floors >= 3"}))
        ok(b.run("gparam.create", {"name": "Label", "type": "text", "value": "표준 \"층\""}))
        ok(b.run("gparam.bind", {"name": "FloorH", "id": F.W1, "property": "height"}))
        ok(b.run("gparam.bind", {"name": "Half", "id": F.W2, "property": "base_offset"}))
        ok(b.run("gparam.bind", {"name": "FloorH", "id": F.D2, "property": "height"}))
        h = b.hashes()
        out = b.export("t.ifc")
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.run("gparam.list", {"binds_limit": 150}, project="imp.dobim")["result"] == b.run("gparam.list", {"binds_limit": 150})["result"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        assert _ifc_errors(ifcopenshell.open(str(out))) == []                                          # IFC4 검증 오류 0
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []             # IFC2X3 검증 오류 0
        defs = _gp_defs(ifcopenshell.open(str(out)))                                                    # 글로벌은 DoBIM_Defs 의 정의 JSON 으로 왕복한다(IFC 표준 표현 없음)
        assert sorted(d["params"]["name"] for d in defs.values()) == ["FloorH", "Floors", "Half", "Label", "Tall"] and {d["family_id"] for d in defs.values()} == {"global.param"}
        fh = next(d for d in defs.values() if d["params"]["name"] == "FloorH")
        assert fh["params"]["binds"] == sorted([GP.ref_of("door", F.D2, "height"), GP.ref_of("wall", F.W1, "height")]) and fh["params"]["value"] == 3300.0
        # 가져온 프로젝트에서도 연결이 그대로 동작한다
        err(b.run("wall.set", {"id": F.W1, "height": 2800}, project="imp.dobim"), "GPARAM_BOUND")
        ok(b.run("gparam.set", {"name": "FloorH", "value": 3600}, project="imp.dobim"))
        assert b.env.engine("imp.dobim").st.el[F.W2]["params"]["base_offset"] == 1800.0 and b.env.engine("imp.dobim").st.el[F.W1]["params"]["height"] == 3600.0
    finally:
        b.close()


def test_7_변조하거나_범위를_벗어난_글로벌_정의는_되살리지_않는다():
    eid = "9" * 22
    ref = GP.ref_of("wall", F.W1, "height")
    good = {"name": "FloorH", "type": "length", "value": 3000.0}

    def parse(p, fam="global.param"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": "gparam", "family_id": fam, "params": p}))
    assert parse(good)["params"] == good and parse({**good, "binds": [ref], "group": "g", "desc": "d"}) and parse({"name": "A", "type": "bool", "expr": "1 > 0"})
    for bad in ({**good, "value": 3000}, {**good, "value": 1e12}, {**good, "extra": 1}, {**good, "expr": "1"}, {**good, "type": "x"}, {**good, "name": "a-b"}, {**good, "name": "min"},
                {**good, "binds": ["wall:" + F.W1 + "#sill"]}, {**good, "binds": [ref, ref]}, {**good, "binds": []}, {**good, "type": "number", "value": 1.0, "binds": [ref]},
                {"name": "A", "type": "text", "value": "\ud800"}, {"name": "A", "type": "length", "expr": "__import__('os')"}, {"name": "A", "type": "length", "expr": "x" * 301},
                {**good, "group": "\ud800"}, {**good, "desc": ""}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(good, "browser.org")
    t = VD.def_text(eid, {"kind": "gparam", "family_id": "global.param", "params": good})
    with pytest.raises(ValueError):                                                                     # 변조(check 불일치)
        VD.parse_def(eid, t.replace("3000.0", "3001.0"))


def test_7_가장_큰_정의도_정의_텍스트_상한_안에_든다():
    eid = "9" * 22
    refs = sorted(GP.ref_of("wall", f"{i:022d}", "base_offset") for i in range(GP.BINDS_MAX))
    p = {"name": "가" * 40, "type": "length", "expr": " + ".join(["가" * 10] * 24)[:300].rstrip(" +"), "group": "나" * 64, "desc": "다" * 255, "binds": refs}
    assert K.row_params_error("gparam", p) is None and len(p["expr"]) <= 300
    t = VD.def_text(eid, {"kind": "gparam", "family_id": "global.param", "params": p})
    assert len(t) <= VD.MAX_DEF_CHARS and VD.parse_def(eid, t)["params"] == p


def test_7_가져올_때_풀_수_없는_정의와_가리키는_요소가_없는_연결은_되살리지_않는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        for n, v in (("A", 1000), ("B", 2000), ("C", 3000), ("D", 4000)):
            ok(b.run("gparam.create", {"name": n, "type": "length", "value": v}))
        ok(b.run("gparam.create", {"name": "E", "type": "length", "expr": "A + 1"}))                       # A 가 되살려지지 않으면 E 도 되살리지 않는다
        ok(b.run("gparam.bind", {"name": "C", "id": F.W1, "property": "height"}))
        ok(b.run("gparam.bind", {"name": "D", "id": F.W2, "property": "height"}))
        b.export("t.ifc")
        ids = {n: next(i for i in b.env.engine("p.dobim").st.by_kind["gparam"] if b.env.engine("p.dobim").st.el[i]["params"]["name"] == n) for n in "ABCDE"}
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        _rewrite_def(f, ids["A"], lambda p: (p.pop("value"), p.update(expr="B + 1")))                      # A <-> B 순환
        _rewrite_def(f, ids["B"], lambda p: (p.pop("value"), p.update(expr="A + 1")))
        ghost = GP.ref_of("wall", "9" * 22, "height")
        _rewrite_def(f, ids["C"], lambda p: p.update(binds=sorted([*p["binds"], ghost])))                  # 없는 요소의 연결
        _rewrite_def(f, ids["D"], lambda p: p.update(binds=sorted([*p["binds"], GP.ref_of("wall", F.W1, "height")])))   # W1 은 C 가 이미 연결(이름이 앞선 C 가 남는다)
        f.write(str(tmp_path / "t_bad.ifc"))
        r = b.import_ifc("t_bad.ifc", "bad.dobim")
        assert r["ok"], r
        w = r["result"]["warnings"]
        assert sum("글로벌 매개변수의 식을 풀 수 없다" in x for x in w) == 3                                    # A·B·E
        assert sum("연결된 요소 1개를 되살리지 못해 연결에서 뺀다" in x for x in w) == 2
        items = {i["name"]: i for i in ok(b.run("gparam.list", {"binds_limit": 150}, project="bad.dobim"))["items"]}
        assert sorted(items) == ["C", "D"] and [x["id"] for x in items["C"]["binds"]] == [F.W1] and [x["id"] for x in items["D"]["binds"]] == [F.W2]
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        _rewrite_def(f, ids["B"], lambda p: p.update(name="A"))                                             # 이름이 겹친다
        f.write(str(tmp_path / "t_dup.ifc"))
        r = b.import_ifc("t_dup.ifc", "dup.dobim")
        assert r["ok"] and sum("같은 이름의 글로벌 매개변수가 더 있다" in x for x in r["result"]["warnings"]) == 2, r
        assert sorted(i["name"] for i in ok(b.run("gparam.list", {}, project="dup.dobim"))["items"]) == ["C", "D"]   # A 가 사라져 E 도 되살리지 못한다
    finally:
        b.close()


def test_7_병합_참조_옮기기는_연결_참조의_id_를_바꾼다():
    ref_old, ref_new = GP.ref_of("wall", F.W1, "height"), GP.ref_of("wall", "7" * 22, "height")
    p = {"name": "G", "type": "length", "value": 1.0, "binds": sorted([ref_old, GP.ref_of("door", F.D1, "sill")])}
    q = K.remap_params("gparam", p, {F.W1: "7" * 22})
    assert q["binds"] == sorted([ref_new, GP.ref_of("door", F.D1, "sill")]) and q["name"] == "G" and K.remap_params("gparam", p, {"x" * 22: "y" * 22}) is p


def test_7_병합은_같은_이름의_글로벌과_합치면_풀_수_없는_식을_충돌로_알린다(tmp_path):
    import shutil
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        ok(b.run("gparam.create", {"name": "A", "type": "length", "value": 1000}, project="anc.dobim"))
        ok(b.run("gparam.create", {"name": "B", "type": "length", "value": 2000}, project="anc.dobim"))
    finally:
        b.close()
    for n in ("a.dobim", "b.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("gparam.set", {"name": "A", "expr": "B + 1"}, project="a.dobim"))                       # 한쪽은 A 가 B 를 부르고
        ok(b.run("gparam.set", {"name": "B", "expr": "A + 1"}, project="b.dobim"))                       # 다른 쪽은 B 가 A 를 부른다: 각자는 순환이 아니지만 합치면 순환
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and "GPARAM_UNSOLVABLE" in str(prev["result"]), prev
        ok(b.run("gparam.create", {"name": "Same", "type": "length", "value": 1}, project="a.dobim"))
        ok(b.run("gparam.delete", {"name": "Same"}, project="a.dobim"))
        ok(b.run("gparam.create", {"name": "N1", "type": "length", "value": 1}, project="a.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"], prev
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 하위호환
def test_8_연결이_없으면_연결_점검을_부르지_않고_이동_결과가_이전과_같다(vs, monkeypatch):
    called = []
    monkeypatch.setattr(GP, "enforce", lambda ctx, name: called.append(name))
    ok(vs.run("wall.set", {"id": F.W1, "height": 2800}))
    ok(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 100}))
    ok(vs.run("level.set", {"id": F.LV2, "elevation": 3400}))
    ok(vs.run("door.set", {"id": F.D1, "sill": 100}))
    ok(vs.run("element.delete", {"id": F.D2}))
    create(vs, "FloorH")                                                                             # 글로벌만 있고 연결이 없어도 점검을 부르지 않는다
    ok(vs.run("gparam.set", {"name": "FloorH", "value": 3300}))
    ok(vs.run("wall.set", {"id": F.W2, "height": 2500}))
    assert called == [] and not vs.eng.st.gb and params(vs, F.W1)["height"] == 2800.0
    bind(vs, "FloorH", F.W3, "height")                                                              # 연결이 생기면 부른다(gparam.bind 자신도 점검을 지난다)
    called.clear()
    ok(vs.run("wall.set", {"id": F.W2, "height": 2600}))
    assert called and called[-1] == "wall.set"


def test_8_글로벌을_만들고_연결했다_풀고_지우면_의도_IFC_파생값_해시와_IFC_바이트가_처음과_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        ok(b.run("gparam.create", {"name": "FloorH", "type": "length", "value": 3000}))                 # 벽 높이와 같은 값이라 연결해도 요소는 안 바뀐다
        ok(b.run("gparam.bind", {"name": "FloorH", "id": F.W1, "property": "height"}))
        ok(b.run("gparam.bind", {"name": "FloorH", "id": F.W2, "property": "height"}))
        assert b.hashes() != h0
        ok(b.run("gparam.unbind", {"id": F.W1, "property": "height"}))
        ok(b.run("gparam.delete", {"name": "FloorH", "unbind": True}))
        h1 = b.hashes()
        assert {k: v for k, v in h1.items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t1.ifc").read_bytes() == out0
    finally:
        b.close()


def test_8_연결된_요소_행에는_연결_키가_없고_글로벌을_쓰지_않은_행은_그대로다(vs):
    before = {e: json.dumps(vs.eng.st.el[e], sort_keys=True) for e in vs.eng.st.el}
    create(vs, "FloorH")
    bind(vs, "FloorH", F.W1, "height")
    ok(vs.run("gparam.set", {"name": "FloorH", "value": 3000}))
    after = {e: json.dumps(vs.eng.st.el[e], sort_keys=True) for e in vs.eng.st.el if e in before}
    assert after == before                                                                           # 기존 요소 행은 바이트까지 같다(연결은 글로벌 행에만 있다)
    assert [e for e in vs.eng.st.el if e not in before] == [C_ID(vs, "FloorH")]


def test_8_레지스트리_명령과_스키마_오류_코드(vs):
    from dobim_core import registry
    from dobim_core.errors import EXIT_CODES
    reg = registry.load()
    for n, kind, risk in (("gparam.create", "mutation", "write"), ("gparam.set", "mutation", "write"), ("gparam.delete", "mutation", "write"), ("gparam.list", "query", "read"),
                          ("gparam.bind", "mutation", "write"), ("gparam.unbind", "mutation", "write"), ("gparam.sync", "mutation", "write")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "model.gparam"
    for c in ("GPARAM_CYCLE", "GPARAM_EXPR", "GPARAM_TYPE", "GPARAM_BOUND", "GPARAM_IN_USE"):
        assert EXIT_CODES[c] == 1
    assert "gparam" in K.NON_IFC_KINDS and "gparam" in VD.DEF_KINDS and VD.FAMILY_ID["gparam"] == "global.param" and not K.ELEMENT_KINDS["gparam"].ifc
    assert err(vs.run("gparam.create", {"name": "A", "type": "length", "value": 1, "extra": 1}), "SCHEMA_INVALID")
    assert err(vs.run("gparam.create", {"name": "A", "type": "meters", "value": 1}), "SCHEMA_INVALID")
    assert err(vs.run("gparam.create", {"name": "A", "type": "length", "value": None}), "SCHEMA_INVALID")
    assert err(vs.run("gparam.bind", {"name": "A", "id": F.W1, "property": "height", "x": 1}), "SCHEMA_INVALID")
    assert err(vs.run("gparam.delete", {"name": "A", "unbind": "maybe"}), "SCHEMA_INVALID")
    assert not ok(vs.run("gparam.list", {}))["items"]
    assert ok(vs.run("commands.describe", {"name": "gparam.create"}))["name"] == "gparam.create"

