# SPDX-License-Identifier: MPL-2.0
"""W2 마흔네 번째 PR(DATA-07 후속: 피트-인치·분수 인치 길이 단위와 치수별 형식 덮어쓰기).

1. 재현(이전 동작): 길이 단위는 mm·cm·m·in·ft(소수)뿐이었고 치수 하나가 자기 형식을 가질 수 없었다. 기본 출력은 그대로임을 고정한다
2. 순수 규칙: 피트-인치·분수 인치 표기(약분·0 피트·0 인치·1 미만 인치·음수·12" 올림·분모·기호 끔), 면적·체적은 소수 그대로
3. 값 검사(분수 단위는 denom 만, 소수 단위는 decimals 만)·units.set(분수 단위로 바꾸면 소수 자릿수를 버리고 기호를 켠다)
4. 프로젝트 단위로 피트-인치를 쓰면 치수·태그가 따르고 일람표 숫자 열은 소수 피트·인치
5. 치수별 덮어쓰기(annot.dim.format.set·get): 모델 치수 7종·2D 작도 치수 7종, 우선순위, 그 치수 문자에만 영향, 증분 == 전체
6. 저장·재열기·IFC4·IFC2X3 왕복·DXF·SVG, 덮어쓰기를 지우면 해시·IFC 바이트가 처음과 같음
7. 하위호환(쓰지 않은 프로젝트), 명령 스키마·예시
합성 데이터만 쓴다."""
import json
import sys
from xml.etree import ElementTree

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import drafting as DR
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import punits as PU
from dobim_core import viewdefs as VD

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import scenarios as S  # noqa: E402

V = F.V1
G2 = "g" + "0" * 20 + "2"
COL = "0" * 21 + "3"
FT = {"measure": "length", "unit": "ft-in"}
MM = 25.4


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"])


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


@pytest.fixture
def vb(base):
    """기준 프로젝트 + 평면 뷰 + 사선 통심선 + 둥근 기둥 + 슬래브·공간."""
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("grid.create", {"id": G2, "name": "A", "line": [-2000, -2000, 8000, 8000]}))
    ok(base.run("family.place", {"id": COL, "family": "column.section", "type_values": {"section": "round", "width": 500, "depth": 500}, "level": F.LV1, "position": [3000, 2000]}))
    ok(base.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200}))
    ok(base.run("space.create", {"id": F.SP1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "name": "사무실", "category": "사무실"}))
    return base


def units(s, **kw):
    return ok(s.run("units.set", kw))


def fmt(s, did, **kw):
    return ok(s.run("annot.dim.format.set", {"id": did, **kw}))


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def annots(s, graph=None):
    s.eng.sync()
    return {it[1]: it for it in AN.view_annots(graph or s.eng.g, V)}


def text_of(it):
    return it[5] if it[0] == "dim" else it[4]


def dim(s, **kw):
    return ok(s.run("annot.dim.create", {"view": V, **kw}))["id"]


def tag(s, target, fields):
    return ok(s.run("annot.tag.create", {"view": V, "target": target, "fields": fields}))["id"]


def draft_texts(s, eid):
    s.eng.sync()
    return [it[7] for it in s.eng.g.q(DR.draft_items, eid) if it[0] == "text"]


def lin(s):
    return dim(s, a=f"wall:{F.W1}#axis.start", b=f"wall:{F.W1}#axis.end")


def ftin(mm, denom=16, symbol=True):
    return PU.fraction_text(mm / MM, "ft-in", denom, symbol)


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_이전에는_분수_단위와_치수별_형식이_없었다(vb):
    from dobim_core import registry
    reg = registry.load()
    assert {"annot.dim.format.get", "annot.dim.format.set"} <= set(reg)                                          # 이전 origin/main 에는 이 명령이 없었다
    assert tuple(PU.UNITS["length"]) == ("mm", "cm", "m", "in", "ft", "ft-in", "in-frac")                       # 이전에는 앞의 다섯 개뿐이었다
    d = lin(vb)
    assert text_of(annots(vb)[d]) == "6000"
    assert "fmt" not in vb.eng.st.el[d]["params"]                                                              # 덮어쓰기 키가 없다
    e = err(vb.run("units.set", {"measure": "length", "unit": "ft-in", "decimals": 2}))                          # 분수 단위에는 소수 자릿수가 없다
    assert e["path"] == "/decimals"
    # 기본(설정하지 않은) 출력은 이전 고정 형식과 같다
    for v in (0.0, 1.0, 1234.5, 3000.04, 3000.06, 6000.0, -250.0, 5.55):
        assert PU.format_value("length", PU.DEFAULT["length"], v) == AN.fmt_num(v)
    for v in (0.0, 45.0, 37.5, 359.999):
        assert PU.format_value("angle", PU.DEFAULT["angle"], v) == AN.fmt_deg(v)


# ---------------------------------------------------------------- 2. 순수 규칙
@pytest.mark.parametrize("inch,denom,unit,symbol,want", [
    (76.5, 16, "ft-in", True, "6' - 4 1/2\""),                  # 설명 예: 6' - 4 1/2"
    (4.5, 16, "ft-in", True, "0' - 4 1/2\""),                   # 0 피트도 쓴다(Revit 기본)
    (0.5, 16, "ft-in", True, "0' - 1/2\""),                     # 인치가 1 미만이면 정수부 없이 분수만
    (0.0, 16, "ft-in", True, "0' - 0\""),                       # 인치 0 은 0"
    (12.0, 16, "ft-in", True, "1' - 0\""),
    (24.0, 16, "ft-in", True, "2' - 0\""),
    (76.0, 16, "ft-in", True, "6' - 4\""),
    (76.5, 8, "ft-in", False, "6 - 4 1/2"),                     # 기호 끔: 숫자만
    (1 / 16, 16, "ft-in", True, "0' - 1/16\""),
    (8 / 16, 16, "ft-in", True, "0' - 1/2\""),                  # 약분: 8/16 -> 1/2
    (4 / 16 + 3, 16, "ft-in", True, "0' - 3 1/4\""),
    (6 / 16 + 3, 16, "ft-in", True, "0' - 3 3/8\""),
    (6 / 64 + 3, 64, "ft-in", True, "0' - 3 3/32\""),           # 분모 64 에서 6/64 -> 3/32
    (3 + 1 / 256, 256, "ft-in", True, "0' - 3 1/256\""),
    (11 + 63 / 64, 64, "ft-in", True, "0' - 11 63/64\""),       # 분모가 충분하면 그대로
    (11 + 63 / 64, 32, "ft-in", True, "1' - 0\""),              # 12" 올림: 1/32" 로 반올림하면 11 63/64" 가 12" 가 되어 1' - 0"
    (5 * 12 + 11 + 63 / 64, 32, "ft-in", True, "6' - 0\""),     # 5' - 11 63/64" -> 6' - 0"
    (5 * 12 + 11 + 63 / 64, 64, "ft-in", True, "5' - 11 63/64\""),
    (11.99, 16, "ft-in", True, "1' - 0\""),
    (11.96, 16, "ft-in", True, "0' - 11 15/16\""),
    (-76.5, 16, "ft-in", True, "-6' - 4 1/2\""),                # 음수는 맨 앞 - 하나
    (-0.5, 16, "ft-in", True, "-0' - 1/2\""),
    (-0.01, 16, "ft-in", True, "0' - 0\""),                     # 반올림해서 0 이 되면 - 를 붙이지 않는다
    (0.5 / 16, 16, "ft-in", True, "0' - 1/16\""),               # 절반은 크기가 커지는 쪽(1/32" -> 1/16")
    (-0.5 / 16, 16, "ft-in", True, "-0' - 1/16\""),
    (0.49 / 16, 16, "ft-in", True, "0' - 0\""),
    (3.5, 1, "ft-in", True, "0' - 4\""),                        # 분모 1: 정수 인치(3.5 는 4 로)
    (3.49, 1, "ft-in", True, "0' - 3\""),
    (76.5, 1, "ft-in", True, "6' - 5\""),
    (76.5, 16, "in-frac", True, "76 1/2\""),                    # 분수 인치는 12 를 넘어도 피트로 나누지 않는다
    (4.5, 16, "in-frac", True, "4 1/2\""),
    (0.25, 16, "in-frac", True, "1/4\""),
    (0.0, 16, "in-frac", True, "0\""),
    (12.0, 16, "in-frac", True, "12\""),
    (11 + 63 / 64, 32, "in-frac", True, "12\""),                # 올림은 정수 인치로 넘어간다
    (-4.5, 16, "in-frac", True, "-4 1/2\""),
    (-0.01, 16, "in-frac", True, "0\""),
    (76.5, 16, "in-frac", False, "76 1/2"),
    (1000.25, 4, "in-frac", True, "1000 1/4\""),
])
def test_2_분수_표기_규칙(inch, denom, unit, symbol, want):
    assert PU.fraction_text(inch, unit, denom, symbol) == want


def test_2_mm_값은_정의값_25_4로_환산해_분수로_쓴다():
    s = {"unit": "ft-in", "symbol": True}
    assert PU.format_value("length", s, 6000.0) == "19' - 8 1/4\""                                              # 6000 mm = 236.2205 in -> 236 4/16 = 236 1/4
    assert PU.format_value("length", {**s, "denom": 8}, 1234.5) == "4' - 5/8\""
    assert PU.format_value("length", {**s, "denom": 256}, 25.4) == "0' - 1\""                                    # 25.4 mm = 정확히 1 in
    assert PU.format_value("length", {**s, "denom": 256}, 304.8) == "1' - 0\""                                   # 정확히 1 ft
    assert PU.format_value("length", {**s, "denom": 256}, 304.8 * 5 + 25.4 * 11 + 25.4 * 63 / 64) == "5' - 11 63/64\""
    assert PU.format_value("length", {**s, "denom": 32}, 304.8 * 5 + 25.4 * 11 + 25.4 * 63 / 64) == "6' - 0\""   # 12" 올림
    assert PU.format_value("length", {"unit": "in-frac", "symbol": True, "denom": 2}, 1000.0) == "39 1/2\""     # 39.37 in 을 1/2 로
    for v in (float("inf"), float("nan")):
        assert PU.format_value("length", s, v) == "-"


def test_2_면적과_체적은_분수가_아니고_소수_그대로다():
    assert PU.format_value("area", {"unit": "ft2", "symbol": True, "decimals": 1}, 24e6) == "258.3 ft²"
    assert PU.format_value("volume", {"unit": "ft3", "symbol": True}, 28316846.592) == "1.000 ft³"
    for m, u in (("area", "ft-in"), ("volume", "ft-in"), ("angle", "in-frac"), ("area", "in-frac")):
        assert PU.fields_error(m, {"unit": u, "symbol": True}, "x") is not None                                 # 분수 단위는 길이에만 있다
    assert set(PU.SYMBOL) == {u for m in PU.MEASURES for u in PU.UNITS[m]}


def test_2_값_검사는_분수_단위에_denom만_소수_단위에_decimals만_허용한다():
    ok_ = [{"unit": "ft-in", "symbol": True}, {"unit": "ft-in", "symbol": False, "denom": 8}, {"unit": "in-frac", "symbol": True, "denom": 256},
           {"unit": "in-frac", "symbol": True, "denom": 1}, {"unit": "m", "symbol": True, "decimals": 2}]
    for s in ok_:
        assert PU.fields_error("length", s, "x") is None and PU.override_error("length", s) is None, s
        assert PU.spec_error("length", s) is None
    bad = [{"unit": "ft-in", "symbol": True, "decimals": 2}, {"unit": "m", "symbol": True, "denom": 8}, {"unit": "ft-in", "symbol": True, "denom": 3},
           {"unit": "ft-in", "symbol": True, "denom": 512}, {"unit": "ft-in", "symbol": True, "denom": 0}, {"unit": "ft-in", "symbol": True, "denom": True},
           {"unit": "ft-in", "symbol": True, "denom": 8.0}, {"unit": "ft-in", "symbol": True, "denom": "8"}, {"unit": "ft-in"}, {"unit": ["ft-in"], "symbol": True},
           {"unit": "ft-in", "symbol": 1}, {"unit": "ft-in", "symbol": True, "extra": 1}]
    for s in bad:
        assert PU.fields_error("length", s, "x") is not None, s
    assert PU.spec_error("length", PU.DEFAULT["length"]) is not None                                           # 기본과 같은 설정은 정규형이 아니다
    assert PU.override_error("length", PU.DEFAULT["length"]) is None                                           # 덮어쓰기는 기본과 같아도 된다
    assert PU.denom_of({"unit": "ft-in", "symbol": True}) == 16 and PU.denom_of({"unit": "ft-in", "symbol": True, "denom": 4}) == 4


def test_2_덮어쓰기를_얹은_params_는_그_종류만_바꾼다():
    proj = {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": 2}, "angle": {"unit": "rad", "symbol": True}}
    ov = {"unit": "ft-in", "symbol": True}
    w = PU.with_override(proj, "length", ov)
    assert w["length"] == ov and w["angle"] == proj["angle"] and proj["length"]["unit"] == "m"                    # 원본은 그대로
    assert PU.with_override(proj, "length", None) is proj and PU.with_override(None, "length", None) is None
    assert PU.with_override(None, "length", ov) == {"length": ov}
    assert PU.text("length", PU.with_override(proj, "length", ov), 6000.0, AN.fmt_num) == "19' - 8 1/4\""


# ---------------------------------------------------------------- 3. units.set
def test_3_분수_단위로_바꾸면_소수_자릿수를_버리고_기호를_켠다(vb):
    units(vb, measure="length", unit="m", decimals=2, symbol=False)
    r = units(vb, **FT)
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "ft-in", "symbol": True}                           # decimals 버림, 기호 켬
    it = r["items"][0]
    assert it["unit"] == "ft-in" and it["decimals"] is None and it["auto"] is False and it["denom"] == 16 and it["sample"] == "4' - 5/8\"" and "ft-in" in it["units"]
    units(vb, measure="length", denom=8)
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "ft-in", "symbol": True, "denom": 8}
    units(vb, measure="length", unit="in-frac")                                                                 # 분수끼리 바꾸면 분모·기호를 유지한다
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "in-frac", "symbol": True, "denom": 8}
    units(vb, measure="length", symbol=False)
    assert vb.eng.st.el[PU.ID]["params"]["length"]["symbol"] is False
    units(vb, measure="length", unit="ft-in")                                                                   # 분수 단위끼리는 기호를 건드리지 않는다
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "ft-in", "symbol": False, "denom": 8}
    units(vb, measure="length", auto_decimals=True)
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "ft-in", "symbol": False}                         # 분모도 기본으로
    units(vb, measure="length", denom=4)
    units(vb, measure="length", unit="cm")                                                                      # 소수 단위로 바꾸면 분모를 버린다
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "cm", "symbol": False}
    units(vb, measure="length", unit="in-frac", symbol=False, denom=2)                                          # 기호를 직접 주면 따른다
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "in-frac", "symbol": False, "denom": 2}
    assert units(vb, reset=True)["default"] is True and PU.ID not in vb.eng.st.el


def test_3_오류는_분수_단위와_소수_자릿수의_짝을_알린다(vb):
    e = err(vb.run("units.set", {"measure": "length", "unit": "ft-in", "decimals": 2}))
    assert e["path"] == "/decimals" and "denom" in e["hint"]
    units(vb, **FT)
    err(vb.run("units.set", {"measure": "length", "decimals": 2}))                                              # 이미 분수 단위
    e = err(vb.run("units.set", {"measure": "length", "unit": "m", "denom": 8}))
    assert e["path"] == "/denom"
    err(vb.run("units.set", {"measure": "length", "denom": 8, "unit": "mm"}))
    for bad in ({"measure": "length", "denom": 3}, {"measure": "length", "denom": 512}, {"measure": "length", "denom": 8, "decimals": 2},
                {"measure": "length", "denom": 8, "auto_decimals": True}, {"reset": True, "denom": 8}, {"measure": "length", "denom": True}):
        err(vb.run("units.set", bad), "SCHEMA_INVALID")
    err(vb.run("units.set", {"measure": "area", "unit": "ft-in"}))                                               # 면적에는 분수 단위가 없다(스키마는 통과, 단위 검사가 거절)
    err(vb.run("units.set", {"measure": "angle", "unit": "in-frac"}))
    assert vb.eng.st.el[PU.ID]["params"] == {"name": "units", "length": {"unit": "ft-in", "symbol": True}}      # 거절한 입력은 아무것도 바꾸지 않았다


def test_3_같은_설정은_쓰지_않고_되돌리기와_dry_run을_탄다(vb):
    h0 = hashes(vb)
    assert vb.run("units.set", {**FT, "denom": 8}, dry_run=True)["ok"] and hashes(vb) == h0
    units(vb, **FT, denom=8)
    h1 = hashes(vb)
    rev = vb.eng.rev
    assert units(vb, **FT, denom=8)["changed"] is False and vb.eng.rev == rev
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h1


# ---------------------------------------------------------------- 4. 프로젝트 단위로 피트-인치
def test_4_프로젝트_단위가_피트_인치면_치수_태그가_따르고_내부_값은_그대로다(vb):
    d = lin(vb)
    ang = dim(vb, a=f"wall:{F.W1}#axis", b=f"grid:{G2}#line", measure="angle", offset=1000)
    rad = dim(vb, a=f"finst:{COL}#circle", measure="radius")
    dia = dim(vb, a=f"finst:{COL}#circle", b=f"finst:{COL}#circle", measure="diameter")
    t1 = tag(vb, F.W1, ["length", "thickness", "height"])
    t2 = tag(vb, F.S1, ["area"])
    rows0 = {e: json.dumps(r, sort_keys=True) for e, r in vb.eng.st.el.items()}
    base = {i: text_of(it) for i, it in annots(vb).items()}
    assert base[d] == "6000" and base[rad] == "R250" and base[dia] == "Ø500" and base[ang] == "45°"
    vals = {i["id"]: i.get("value") for i in ok(vb.run("annot.list", {"limit": 100}))["items"]}
    units(vb, **FT)
    now = {i: text_of(it) for i, it in annots(vb).items()}
    assert now[d] == "19' - 8 1/4\"" and now[rad] == "R0' - 9 13/16\"" and now[dia] == "Ø1' - 7 11/16\"" and now[ang] == "45°"   # 각도는 길이 설정과 무관
    assert now[t1] == "19' - 8 1/4\" 0' - 7 7/8\" 9' - 10 1/8\"" and now[t2] == "24.00㎡"                              # 면적은 설정하지 않아 이전 문자
    assert {i["id"]: i.get("value") for i in ok(vb.run("annot.list", {"limit": 100}))["items"]} == vals                       # 재는 값(mm)은 같다
    units(vb, measure="length", unit="in-frac", denom=2)
    assert text_of(annots(vb)[d]) == "236\"" and text_of(annots(vb)[rad]) == "R10\""
    units(vb, measure="length", unit="ft-in", denom=1, symbol=False)
    assert text_of(annots(vb)[d]) == "19 - 8" and text_of(annots(vb)[rad]) == "R0 - 10"
    assert {e: json.dumps(r, sort_keys=True) for e, r in vb.eng.st.el.items() if e != PU.ID} == rows0                   # 요소 행은 하나도 바뀌지 않는다
    units(vb, reset=True)
    assert {i: text_of(it) for i, it in annots(vb).items()} == base


def test_4_2D_작도_치수도_프로젝트_피트_인치를_따른다(vb):
    d1 = ok(vb.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]]}))["id"]
    d2 = ok(vb.run("draft.create", {"view": V, "shape": "dim_chain", "pts": [[0, 0], [1000, 0], [3000, 0]], "a0": 0}))["id"]
    d3 = ok(vb.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]], "text": "3,000"}))["id"]
    units(vb, **FT, denom=4)
    assert draft_texts(vb, d1) == [ftin(3000, 4)] == ["9' - 10\""]                                               # 3000 mm = 118.11 in 은 1/4" 칸으로 118 in(분수 없음)
    assert draft_texts(vb, d2) == [ftin(1000, 4), ftin(2000, 4)] and draft_texts(vb, d3) == ["3,000"]             # 직접 쓴 글은 그대로


def test_4_일람표_숫자_열은_소수_피트_인치로_보인다(vb):
    legacy = ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length", "area", "volume"]}))
    units(vb, **FT)
    t = ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length", "area", "volume"]}))
    assert t["units"] == "project" and t["unit_of"] == {"length": "ft"}                                          # ft-in -> 소수 피트(문자를 합칠 수 없다)
    assert t["items"][0][1] == round(6000 / 304.8, 4) and t["items"][0][2] == legacy["items"][0][2]              # 면적은 설정하지 않아 이전 값(mm²)
    units(vb, measure="length", unit="in-frac")
    t = ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length"]}))
    assert t["unit_of"] == {"length": "in"} and t["items"][0][1] == round(6000 / 25.4, 3)                        # in-frac -> 소수 인치
    t = ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length"], "units": "mm"}))         # 자체 units 가 우선
    assert t["items"][0][1] == 6000.0
    ok(vb.run("schedule.takeoff", {}))
    assert destructive(vb, "schedule.export", {"table": {"category": "walls", "fields": ["name", "length"]}, "path": "w.csv", "overwrite": True})["ok"]
    assert "236.22" in (vb.path.parent / "w.csv").read_text(encoding="utf-8")                                    # CSV 는 소수 인치 숫자(분수 문자 없음)


# ---------------------------------------------------------------- 5. 치수별 덮어쓰기
def test_5_덮어쓰기는_그_치수_문자에만_영향을_주고_우선순위는_치수_프로젝트_기본이다(vb):
    d1 = lin(vb)
    d2 = dim(vb, a=f"wall:{F.W1}#axis.start", b=f"wall:{F.W1}#axis.end", offset=900)
    t1 = tag(vb, F.W1, ["length"])
    sched = lambda: (ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length", "area"]})), ok(vb.run("schedule.takeoff", {})))  # noqa: E731
    base = {i: text_of(it) for i, it in annots(vb).items()}
    s0 = sched()
    g = ok(vb.run("annot.dim.format.get", {"id": d1}))
    assert g["override"] is False and g["source"] == "default" and g["measure"] == "length" and g["kind"] == "dim" and g["format"]["unit"] == "mm"
    r = fmt(vb, d1, unit="ft-in", denom=8)
    assert r["changed"] is True and r["override"] is True and r["source"] == "dimension" and r["format"]["unit"] == "ft-in" and r["format"]["denom"] == 8
    assert vb.eng.st.el[d1]["params"]["fmt"] == {"unit": "ft-in", "symbol": True, "denom": 8}                      # 처음 켤 때 분수 단위면 기호를 켠다
    now = {i: text_of(it) for i, it in annots(vb).items()}
    assert now[d1] == "19' - 8 1/4\"" and now[d2] == base[d2] == "6000" and now[t1] == base[t1] == "6000"           # 다른 치수·태그는 그대로
    assert sched() == s0                                                                                         # 일람표·물량표도 그대로
    units(vb, measure="length", unit="m", decimals=2, symbol=True)                                              # 프로젝트 단위는 m 로
    now = {i: text_of(it) for i, it in annots(vb).items()}
    assert now[d1] == "19' - 8 1/4\"" and now[d2] == "6.00 m" and now[t1] == "6.00 m"                              # 덮어쓴 치수는 프로젝트를 따르지 않는다(덮어쓰기 > 프로젝트)
    g = ok(vb.run("annot.dim.format.get", {"id": d2}))
    assert g["override"] is False and g["source"] == "project" and g["format"]["unit"] == "m"
    r = fmt(vb, d1, use_project=True)                                                                            # 프로젝트 설정 사용
    assert r["changed"] is True and r["override"] is False and r["source"] == "project" and "fmt" not in vb.eng.st.el[d1]["params"]
    assert text_of(annots(vb)[d1]) == "6.00 m"
    assert fmt(vb, d1, use_project=True)["changed"] is False
    units(vb, reset=True)
    assert {i: text_of(it) for i, it in annots(vb).items()} == base                                              # 기본(덮어쓰기 없음)은 처음 문자


def test_5_덮어쓰기를_처음_켜면_지금_쓰는_프로젝트_형식에서_시작한다(vb):
    d = lin(vb)
    units(vb, measure="length", unit="m", decimals=2, symbol=True)
    r = fmt(vb, d, use_project=False)                                                                            # 다른 필드 없이 켜면 지금 형식을 고정한다
    assert vb.eng.st.el[d]["params"]["fmt"] == {"unit": "m", "symbol": True, "decimals": 2} and r["changed"] is True
    units(vb, measure="length", unit="ft", decimals=1)                                                          # 프로젝트가 바뀌어도 이 치수는 그대로
    assert text_of(annots(vb)[d]) == "6.00 m"
    assert fmt(vb, d, use_project=False)["changed"] is False                                                     # 이미 켜져 있다
    fmt(vb, d, decimals=0)
    assert text_of(annots(vb)[d]) == "6 m" and vb.eng.st.el[d]["params"]["fmt"] == {"unit": "m", "symbol": True, "decimals": 0}
    fmt(vb, d, unit="in-frac", denom=2)                                                                          # 소수 단위 -> 분수 단위(자릿수 버림)
    assert vb.eng.st.el[d]["params"]["fmt"] == {"unit": "in-frac", "symbol": True, "denom": 2} and text_of(annots(vb)[d]) == "236\""
    fmt(vb, d, unit="mm", auto_decimals=True)
    assert vb.eng.st.el[d]["params"]["fmt"] == {"unit": "mm", "symbol": True} and text_of(annots(vb)[d]) == "6000 mm"
    assert fmt(vb, d, unit="mm")["changed"] is False


def test_5_모델_치수_종류별_덮어쓰기(vb):
    lin_ = lin(vb)
    ang = dim(vb, a=f"wall:{F.W1}#axis", b=f"grid:{G2}#line", measure="angle", offset=1000)
    rad = dim(vb, a=f"finst:{COL}#circle", measure="radius")
    dia = dim(vb, a=f"finst:{COL}#circle", b=f"finst:{COL}#circle", measure="diameter")
    base = {i: text_of(it) for i, it in annots(vb).items()}
    fmt(vb, lin_, unit="ft-in", denom=2)
    fmt(vb, rad, unit="in-frac", denom=4)
    fmt(vb, dia, unit="m", decimals=3, symbol=True)
    r = fmt(vb, ang, unit="rad", decimals=2)
    assert r["measure"] == "angle" and vb.eng.st.el[ang]["params"]["fmt"] == {"unit": "rad", "symbol": True, "decimals": 2}   # 각도 기본 설정에서 시작해 기호(°에 해당)를 유지한다
    now = {i: text_of(it) for i, it in annots(vb).items()}
    assert now == {lin_: "19' - 8\"", rad: "R9 3/4\"", dia: "Ø0.500 m", ang: "0.79 rad"}
    # 길이 치수에 각도 단위, 각도 치수에 길이 단위는 거절한다
    err(vb.run("annot.dim.format.set", {"id": lin_, "unit": "deg"}))
    err(vb.run("annot.dim.format.set", {"id": ang, "unit": "ft-in"}))
    err(vb.run("annot.dim.format.set", {"id": ang, "unit": "m"}))
    assert base[ang] == "45°"
    for e in (lin_, rad, dia, ang):
        fmt(vb, e, use_project=True)
    assert {i: text_of(it) for i, it in annots(vb).items()} == base


def test_5_증분_그래프와_전체_계산이_같다(vb):
    d = lin(vb)
    a = dim(vb, a=f"wall:{F.W1}#axis", b=f"grid:{G2}#line", measure="angle", offset=1000)
    for step in ({"id": d, "unit": "ft-in", "denom": 8}, {"id": d, "denom": 64}, {"id": a, "unit": "rad", "decimals": 3}, {"id": d, "unit": "m", "decimals": 2}):
        ok(vb.run("annot.dim.format.set", step))
        assert annots(vb) == annots(vb, ref(vb))
    units(vb, **FT)                                                                                             # 프로젝트 단위 변경도 덮어쓴 치수는 그대로
    assert annots(vb) == annots(vb, ref(vb)) and text_of(annots(vb)[d]) == "6.00 m"
    for _ in range(6):
        ok(vb.run("history.undo", {}))
        assert annots(vb) == annots(vb, ref(vb))


def test_5_2D_작도_치수_7종도_덮어쓴다(vb):
    d1 = ok(vb.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]]}))["id"]
    d2 = ok(vb.run("draft.create", {"view": V, "shape": "dim_angle", "pts": [[0, 0], [1000, 0], [0, 1000]], "r": 500}))["id"]
    d3 = ok(vb.run("draft.create", {"view": V, "shape": "dim_radius", "pts": [[0, 0]], "r": 250}))["id"]
    d4 = ok(vb.run("draft.create", {"view": V, "shape": "dim_diameter", "pts": [[0, 0]], "r": 250}))["id"]
    d5 = ok(vb.run("draft.create", {"view": V, "shape": "dim_arc", "pts": [[0, 0]], "r": 1000, "a0": 0, "a1": 90}))["id"]
    d6 = ok(vb.run("draft.create", {"view": V, "shape": "dim_chain", "pts": [[0, 0], [1000, 0], [3000, 0]], "a0": 0}))["id"]
    d7 = ok(vb.run("draft.create", {"view": V, "shape": "dim_base", "pts": [[0, 0], [1000, 0], [3000, 0]], "a0": 0}))["id"]
    d8 = ok(vb.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]], "text": "3,000"}))["id"]
    ids = (d1, d2, d3, d4, d5, d6, d7, d8)
    base = {e: draft_texts(vb, e) for e in ids}
    for e in ids:
        if e != d2:
            fmt(vb, e, unit="ft-in", denom=4)
    fmt(vb, d2, unit="rad", decimals=2, symbol=True)
    g = ok(vb.run("annot.dim.format.get", {"id": d2}))
    assert g["kind"] == "draft" and g["measure"] == "angle" and g["override"] is True
    now = {e: draft_texts(vb, e) for e in ids}
    assert now == {d1: [ftin(3000, 4)], d2: ["1.57 rad"], d3: ["R" + ftin(250, 4)], d4: ["Ø" + ftin(500, 4)], d5: [ftin(1570.796, 4)],
                   d6: [ftin(1000, 4), ftin(2000, 4)], d7: [ftin(1000, 4), ftin(3000, 4)], d8: ["3,000"]}            # 직접 쓴 글은 그대로
    assert base == {d1: ["3000"], d2: ["90°"], d3: ["R250"], d4: ["Ø500"], d5: ["1571"], d6: ["1000", "2000"], d7: ["1000", "3000"], d8: ["3,000"]}
    inc = {e: list(vb.eng.g.q(DR.draft_items, e)) for e in ids}
    assert inc == {e: list(DR.draft_items(ref(vb), e)) for e in ids}                                              # 증분 == 전체
    for e in ids:
        fmt(vb, e, use_project=True)
    assert {e: draft_texts(vb, e) for e in ids} == base


def test_5_덮어쓰기는_복사하면_따라가고_옮겨도_유지된다(vb):
    d = ok(vb.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]]}))["id"]
    fmt(vb, d, unit="ft-in", denom=4)
    ok(vb.run("draft.move", {"ids": [d], "dx": 100, "dy": 0}))
    assert vb.eng.st.el[d]["params"]["fmt"]["unit"] == "ft-in" and draft_texts(vb, d) == [ftin(3000, 4)]
    r = ok(vb.run("draft.copy", {"ids": [d], "dx": 0, "dy": 500}))
    new = [i for i in vb.eng.st.el if vb.eng.st.el[i]["kind"] == "draft" and i != d]
    assert new and all(vb.eng.st.el[i]["params"].get("fmt") == vb.eng.st.el[d]["params"]["fmt"] for i in new), r


def test_5_명령_오류(vb):
    d = lin(vb)
    t = tag(vb, F.W1, ["length"])
    line = ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [3000, 0]]}))["id"]
    for bad in (t, line, F.W1, V):                                                                               # 치수가 아닌 요소
        e = err(vb.run("annot.dim.format.set", {"id": bad, "unit": "m"}))
        assert e["path"] == "/id", e
        err(vb.run("annot.dim.format.get", {"id": bad}))
    err(vb.run("annot.dim.format.get", {"id": "9" * 22}), "NOT_FOUND")
    for bad in ({"id": d}, {"id": d, "use_project": True, "unit": "m"}, {"id": d, "denom": 3}, {"id": d, "decimals": 9}, {"id": d, "unit": "ft2"}, {"id": d, "unit": "yd"},
                {"id": d, "denom": 8, "decimals": 2}, {"id": d, "auto_decimals": True, "decimals": 1}, {"id": d, "unit": "m", "extra": 1}, {"id": d, "symbol": None}):
        err(vb.run("annot.dim.format.set", bad), "SCHEMA_INVALID")                                              # 입력 모양이 틀렸다
    assert err(vb.run("annot.dim.format.set", {"id": d, "unit": "m", "denom": 8}))["path"] == "/denom"             # 소수 단위에 분모
    assert err(vb.run("annot.dim.format.set", {"id": d, "unit": "ft-in", "decimals": 2}))["path"] == "/decimals"   # 분수 단위에 소수 자릿수
    assert err(vb.run("annot.dim.format.set", {"id": d, "unit": "deg"}))["path"] == "/unit"                        # 길이 치수에 각도 단위
    assert "fmt" not in vb.eng.st.el[d]["params"]                                                               # 거절한 입력은 아무것도 바꾸지 않았다


def test_5_되돌리기와_다시_하기와_dry_run(vb):
    d = lin(vb)
    h0 = hashes(vb)
    assert vb.run("annot.dim.format.set", {"id": d, "unit": "ft-in"}, dry_run=True)["ok"] and hashes(vb) == h0
    fmt(vb, d, unit="ft-in")
    h1 = hashes(vb)
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and "fmt" not in vb.eng.st.el[d]["params"]
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h1 and text_of(annots(vb)[d]) == "19' - 8 1/4\""
    fmt(vb, d, use_project=True)
    assert hashes(vb) == h0                                                                                      # 덮어쓰기를 지우면 처음과 같다


def test_5_치수가_지워지면_덮어쓰기도_함께_사라진다(vb):
    d = lin(vb)
    fmt(vb, d, unit="ft-in")
    ok(vb.run("annot.delete", {"id": d}))
    assert d not in vb.eng.st.el


# ---------------------------------------------------------------- 6. 저장·IFC·DXF·SVG
def test_6_행_검사는_치수_종류에_맞는_덮어쓰기만_받는다(vb):
    d = lin(vb)
    a = dim(vb, a=f"wall:{F.W1}#axis", b=f"grid:{G2}#line", measure="angle", offset=1000)
    pl = dict(vb.eng.st.el[d]["params"])
    pa = dict(vb.eng.st.el[a]["params"])
    good = {"unit": "ft-in", "symbol": True, "denom": 8}
    assert K.row_params_error("dim", dict(pl, fmt=good)) is None and K.row_params_error("dim", dict(pa, fmt={"unit": "rad", "symbol": True})) is None
    assert K.row_params_error("dim", dict(pl, fmt=PU.DEFAULT["length"])) is None                                  # 기본과 같아도 덮어쓰기다
    for bad in ({"unit": "rad", "symbol": True}, {"unit": "ft-in", "symbol": True, "decimals": 2}, {"unit": "m", "symbol": True, "denom": 8}, {"unit": "m"}, "m", [], None, {}):
        assert K.row_params_error("dim", dict(pl, fmt=bad)) is not None, bad
    assert K.row_params_error("dim", dict(pa, fmt=good)) is not None                                              # 각도 치수에 길이 단위
    dr = ok(vb.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]]}))["id"]
    pd = dict(vb.eng.st.el[dr]["params"])
    assert K.row_params_error("draft", dict(pd, fmt=good)) is None
    pline = dict(pd, shape="line", pts=[[0, 0], [3000, 0]], off=0.0)
    assert K.row_params_error("draft", dict(pline, fmt=good)) is not None                                         # 치수가 아닌 모양
    assert K.row_params_error("draft", dict(pd, fmt={"unit": "rad", "symbol": True})) is not None


def test_6_저장하고_다시_열어도_덮어쓰기가_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        d = ok(s.run("annot.dim.create", {"view": V, "a": f"wall:{F.W1}#axis.start", "b": f"wall:{F.W1}#axis.end"}))["id"]
        dr = ok(s.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]]}))["id"]
        fmt(s, d, unit="ft-in", denom=8)
        fmt(s, dr, unit="in-frac", denom=2)
        h = hashes(s)
        g = (ok(s.run("annot.dim.format.get", {"id": d})), ok(s.run("annot.dim.format.get", {"id": dr})))
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and (ok(s.run("annot.dim.format.get", {"id": d})), ok(s.run("annot.dim.format.get", {"id": dr}))) == g
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _defs(f, kind):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == kind}


def _si_units(f):
    return sorted((u.UnitType, str(u.Prefix), u.Name) for ua in f.by_type("IfcUnitAssignment") for u in ua.Units if u.is_a("IfcSIUnit"))


def test_6_IFC는_정의로_왕복하고_IfcUnitAssignment_는_그대로다_IFC4_IFC2X3(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        d = ok(b.run("annot.dim.create", {"view": V, "a": f"wall:{F.W1}#axis.start", "b": f"wall:{F.W1}#axis.end"}))["id"]
        dr = ok(b.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]]}))["id"]
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        f0 = ifcopenshell.open(str(tmp_path / "t0.ifc"))
        si0 = _si_units(f0)
        assert ("LENGTHUNIT", "MILLI", "METRE") in si0
        assert all("fmt" not in json.dumps(x["params"]) for k in ("dim", "draft") for x in _defs(f0, k).values())   # 쓰지 않으면 IFC 에 fmt 가 없다
        ok(b.run("units.set", {**FT, "denom": 8}))
        ok(b.run("annot.dim.format.set", {"id": d, "unit": "in-frac", "denom": 4}))
        ok(b.run("annot.dim.format.set", {"id": dr, "unit": "ft-in", "denom": 32}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert _si_units(f) == si0                                                                                  # 표시 단위를 IfcUnitAssignment 에 섞지 않는다
        assert _defs(f, "punits")[PU.ID]["params"] == {"name": "units", "length": {"unit": "ft-in", "symbol": True, "denom": 8}}
        assert _defs(f, "dim")[d]["params"]["fmt"] == {"unit": "in-frac", "symbol": True, "denom": 4} and _defs(f, "draft")[dr]["params"]["fmt"]["denom"] == 32
        assert _ifc_errors(f) == []                                                                                 # IFC4 검증 오류 0
        r3 = b.run("ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])["ok"]
        fx = ifcopenshell.open(str(tmp_path / "x1.ifc"))
        assert _ifc_errors(fx) == [] and ("LENGTHUNIT", "MILLI", "METRE") in _si_units(fx)                          # IFC2X3 검증 오류 0, 길이 단위 그대로
        assert _defs(fx, "dim")[d]["params"]["fmt"]["unit"] == "in-frac"
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.run("annot.dim.format.get", {"id": d}, project="imp.dobim")["result"] == b.run("annot.dim.format.get", {"id": d})["result"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()                                     # 가져와 다시 내보내도 바이트가 같다
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        ok(b.run("units.set", {"measure": "length", "unit": "mm", "symbol": False, "auto_decimals": True}))         # 설정을 기본 값으로 직접 돌린다
        ok(b.run("annot.dim.format.set", {"id": d, "use_project": True}))
        ok(b.run("annot.dim.format.set", {"id": dr, "use_project": True}))
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}   # 해시가 처음과 같다
        assert b.export("t3.ifc").read_bytes() == out0                                                              # IFC 바이트가 처음과 같다
    finally:
        b.close()


def test_6_DXF와_SVG는_덮어쓴_글을_싣고_파일_단위는_그대로다(vb):
    d = lin(vb)

    def export(name):
        assert destructive(vb, "view.export", {"id": V, "path": name, "overwrite": True})["ok"]
        return (vb.path.parent / name).read_bytes().decode("utf-8", "replace")
    d0, s0 = export("a.dxf"), export("a.svg")
    fmt(vb, d, unit="ft-in", denom=8)
    d1, s1 = export("b.dxf"), export("b.svg")
    ins = "$INSUNITS\n 70\n4\n"
    assert ins in d0 and ins in d1 and "19' - 8 1/4\"" in d1                                                        # 도면 파일 단위(mm)는 그대로, 치수 글만 바뀐다
    l0, l1 = d0.splitlines(), d1.splitlines()
    assert len(l0) == len(l1) and [(a, b) for a, b in zip(l0, l1) if a != b] == [("6000", "19' - 8 1/4\"")]
    ElementTree.fromstring(s1.encode("utf-8"))                                                                      # 따옴표가 든 글도 올바른 XML 이다
    assert "19' - 8 1/4" in s1 and s0 != s1
    fmt(vb, d, use_project=True)
    assert export("c.dxf") == d0 and export("c.svg") == s0


# ---------------------------------------------------------------- 7. 하위호환·스키마
def test_7_쓰지_않은_프로젝트의_출력은_이전과_같고_켰다_끈_프로젝트도_같다(vb):
    d = lin(vb)
    t = tag(vb, F.W1, ["length"])
    dr = ok(vb.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [3000, 0]]}))["id"]
    legacy_table = ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length", "area", "volume"]}))
    legacy_take = ok(vb.run("schedule.takeoff", {}))
    h0 = hashes(vb)
    before = (text_of(annots(vb)[d]), text_of(annots(vb)[t]), draft_texts(vb, dr), json.dumps(vb.eng.st.el, sort_keys=True))
    units(vb, **FT)
    fmt(vb, d, unit="ft-in")
    fmt(vb, dr, unit="in-frac")
    units(vb, reset=True)
    fmt(vb, d, use_project=True)
    fmt(vb, dr, use_project=True)
    assert hashes(vb) == h0
    after = (text_of(annots(vb)[d]), text_of(annots(vb)[t]), draft_texts(vb, dr), json.dumps(vb.eng.st.el, sort_keys=True))
    assert after == before
    assert ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length", "area", "volume"]})) == legacy_table and ok(vb.run("schedule.takeoff", {})) == legacy_take


def test_7_명령_스키마와_예시(vb):
    from dobim_core import registry
    reg = registry.load()
    for n, kind, risk in (("annot.dim.format.get", "query", "read"), ("annot.dim.format.set", "mutation", "write")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "annot.dim"
    sch = json.dumps(reg["units.set"].args_model.model_json_schema())
    assert '"ft-in"' in sch and '"in-frac"' in sch and '"denom"' in sch
    d = ok(vb.run("annot.dim.create", {"id": F.DL1, "view": V, "a": f"wall:{F.W1}#axis", "b": f"wall:{F.W3}#axis"}))["id"]
    for ex in reg["annot.dim.format.set"].examples:
        assert ok(vb.run("annot.dim.format.set", ex)) is not None and d == F.DL1
    for ex in reg["annot.dim.format.get"].examples:
        assert ok(vb.run("annot.dim.format.get", ex))["id"] == F.DL1
    for ex in reg["units.set"].examples:
        assert ok(vb.run("units.set", ex)) is not None
    assert ok(vb.run("commands.describe", {"name": "annot.dim.format.set"}))["name"] == "annot.dim.format.set"
    assert any(a["id"] == "dimension.format" and a["commands"] == ["annot.dim.format.get", "annot.dim.format.set"] for a in json.loads(
        (ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"])


def test_7_viewdefs_는_fmt_가_든_치수_정의를_되살린다():
    good = {"name": "D1", "view": "0" * 22, "a": f"wall:{F.W1}#axis.start", "b": f"wall:{F.W1}#axis.end", "off": 600.0, "home": [0.0, 0.0], "dirs": {}, "fmt": {"unit": "ft-in", "symbol": True, "denom": 8}}
    fam = VD.FAMILY_ID["dim"]
    t = VD.def_text("5" * 22, {"kind": "dim", "family_id": fam, "params": good})
    assert VD.parse_def("5" * 22, t)["params"]["fmt"] == good["fmt"]
    bad = dict(good, fmt={"unit": "ft-in", "symbol": True, "decimals": 2})
    with pytest.raises(ValueError):
        VD.parse_def("5" * 22, VD.def_text("5" * 22, {"kind": "dim", "family_id": fam, "params": bad}))
