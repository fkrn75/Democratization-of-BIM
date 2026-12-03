# SPDX-License-Identifier: MPL-2.0
"""W2 마흔한 번째 PR(DATA-07: 프로젝트 단위·정밀도 설정).

1. 재현(이전 동작): 단위 명령이 없었고 치수·태그·일람표 문자가 mm·m²·m³·도 고정 형식이었다. 기본 설정의 형식이 그 이전 형식과 같음을 고정한다
2. 순수 규칙: 단위 환산·자릿수·기호·값 검사·정규형(punits.py)
3. 명령: units.get·units.set(만들기·바꾸기·같은 값·기본으로 되돌리기·오류), 되돌리기·다시 하기
4. 치수 문자(모델 치수·2D 작도 치수), 태그 문자(길이·면적·체적·각도), 방 문자: 설정한 종류만 따르고 증분 == 전체
5. 일람표 값(schedule.table·takeoff·export): 자체 units 가 프로젝트 단위보다 우선, 합계는 반올림 전 값의 합
6. 저장·재열기, 기본으로 돌리면 해시·IFC 바이트가 처음과 같음, IFC4·IFC2X3(IfcUnitAssignment 불변·검증 오류 0)·가져오기 왕복·DXF($INSUNITS 불변)
7. 정의 검사(변조·고정 id 아님)·병합
8. 하위호환: 설정하지 않은 프로젝트의 출력이 이전과 같다
합성 데이터만 쓴다."""
import json
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import commands as C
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
FD = "9" * 21 + "7"
LEN_M = {"measure": "length", "unit": "m", "decimals": 2, "symbol": True}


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


def ref(s):
    """캐시 없는 기준 그래프(지금 메모리 상태를 바로 읽는다)."""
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


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_이전에는_단위_명령이_없었고_문자_형식은_고정이었다(vb):
    from dobim_core import registry
    reg = registry.load()
    assert {"units.get", "units.set"} <= set(reg) and "punits" in K.ELEMENT_KINDS      # 이전 origin/main 에는 이 명령·요소 종류가 없었다
    # 기본 설정의 형식이 이전 고정 형식(annot.fmt_num·fmt_deg, 기초 태그 면적·체적 자릿수)과 같다
    for v in (0.0, 1.0, 1234.5, 3000.04, 3000.06, 2999.96, 3000.95, 6000.0, -250.0, -0.01, 0.049, 1e6 + 0.5, 5.55, 12345.678):
        assert PU.format_value("length", PU.DEFAULT["length"], v) == AN.fmt_num(v), v
    for v in (0.0, 45.0, 37.5, 90.0, 359.999, 0.004, 12.345, 100.0):
        assert PU.format_value("angle", PU.DEFAULT["angle"], v) == AN.fmt_deg(v) == DR.fmt_deg(v), v
    for a in (0.0, 24e6, 12345678.9, 5.0e5):
        assert PU.format_value("area", PU.DEFAULT["area"], a) == f"{a / 1e6:.2f}"
        assert PU.format_value("volume", PU.DEFAULT["volume"], a * 1000) == f"{a * 1000 / 1e9:.3f}"
    for v in (0.0, 49.6, 3000.0, 3000.5):
        assert PU.text("length", None, v, AN.fmt_num) == AN.fmt_num(v) and PU.text("angle", {"name": "units"}, v, AN.fmt_deg) == AN.fmt_deg(v)   # 설정이 없으면 이전 문자
    assert ok(vb.run("units.get", {}))["default"] is True and vb.eng.st.el.get(PU.ID) is None                 # 기본이면 행이 없다
    d = dim(vb, a=f"wall:{F.W1}#axis.start", b=f"wall:{F.W1}#axis.end")
    a = dim(vb, a=f"wall:{F.W1}#axis", b=f"grid:{G2}#line", measure="angle", offset=1000)
    assert text_of(annots(vb)[d]) == "6000" and annots(vb)[a][4] == "45°"


# ---------------------------------------------------------------- 2. 순수 규칙
@pytest.mark.parametrize("measure,spec,v,want", [
    ("length", {"unit": "mm", "symbol": True}, 3000.04, "3000 mm"),
    ("length", {"unit": "mm", "symbol": True}, 3000.5, "3000.5 mm"),
    ("length", {"unit": "mm", "symbol": False, "decimals": 0}, 3000.5, "3000"),
    ("length", {"unit": "mm", "symbol": False, "decimals": 2}, 3000.0, "3000.00"),
    ("length", {"unit": "cm", "symbol": False}, 1234.0, "123.4"),
    ("length", {"unit": "cm", "symbol": True, "decimals": 0}, 1234.0, "123 cm"),
    ("length", {"unit": "m", "symbol": True, "decimals": 2}, 6000.0, "6.00 m"),
    ("length", {"unit": "m", "symbol": False}, 6000.0, "6.000"),
    ("length", {"unit": "m", "symbol": True, "decimals": 2}, -0.4, "0.00 m"),                  # -0.00 은 0.00
    ("length", {"unit": "in", "symbol": True, "decimals": 1}, 25.4, "1.0 in"),
    ("length", {"unit": "ft", "symbol": True, "decimals": 2}, 6000.0, "19.69 ft"),
    ("length", {"unit": "ft", "symbol": False}, 304.8, "1.0000"),
    ("area", {"unit": "m2", "symbol": True, "decimals": 1}, 24e6, "24.0 m²"),
    ("area", {"unit": "ft2", "symbol": True, "decimals": 1}, 24e6, "258.3 ft²"),
    ("area", {"unit": "cm2", "symbol": False}, 50000.0, "500.0"),
    ("area", {"unit": "mm2", "symbol": True}, 12.4, "12 mm²"),
    ("volume", {"unit": "m3", "symbol": True, "decimals": 2}, 1.5e9, "1.50 m³"),
    ("volume", {"unit": "ft3", "symbol": True}, 28316846.592, "1.000 ft³"),
    ("volume", {"unit": "in3", "symbol": False}, 16387.064, "1.0"),
    ("angle", {"unit": "deg", "symbol": True, "decimals": 1}, 45.0, "45.0°"),
    ("angle", {"unit": "deg", "symbol": False}, 37.5, "37.5"),
    ("angle", {"unit": "rad", "symbol": True}, 180.0, "3.1416 rad"),
    ("angle", {"unit": "rad", "symbol": False, "decimals": 3}, 45.0, "0.785"),
])
def test_2_단위_환산과_자릿수_기호(measure, spec, v, want):
    assert PU.format_value(measure, spec, v) == want
    assert PU.spec_error(measure, spec) is None or spec == PU.DEFAULT[measure]


def test_2_유한하지_않은_값은_하이픈이고_환산_상수는_정의값이다():
    for v in (float("inf"), float("nan")):
        assert PU.format_value("length", {"unit": "m", "symbol": True}, v) == "-"
    assert PU.UNITS["length"]["in"] == 25.4 and PU.UNITS["length"]["ft"] == pytest.approx(12 * 25.4) and PU.UNITS["length"]["ft"] == 304.8
    assert PU.UNITS["area"]["ft2"] == pytest.approx(PU.UNITS["length"]["ft"] ** 2) and PU.UNITS["area"]["in2"] == pytest.approx(25.4 ** 2)
    assert PU.UNITS["volume"]["ft3"] == pytest.approx(PU.UNITS["length"]["ft"] ** 3) and PU.UNITS["volume"]["m3"] == 1e9
    assert set(PU.SYMBOL) == {u for m in PU.MEASURES for u in PU.UNITS[m]}


def test_2_고정_id는_commands_det_id_와_같고_22자_id다():
    assert PU.ID == C._det_id("punits", "project") and K.id_ok(PU.ID)


def test_2_행_검사는_정규형만_받는다():
    good = {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": 2}}
    assert PU.params_error(good) is None and K.row_params_error("punits", good) is None
    for bad in ({"name": "units"},                                                                           # 기본과 다른 종류가 없다
                {"name": "x", "length": {"unit": "m", "symbol": True}},                                      # 이름
                {"name": "units", "length": PU.DEFAULT["length"]},                                           # 기본과 같은 종류는 저장하지 않는다
                {"name": "units", "angle": PU.DEFAULT["angle"]},
                {"name": "units", "length": {"unit": "rad", "symbol": True}},                                # 그 종류에 없는 단위
                {"name": "units", "length": {"unit": "yd", "symbol": True}},
                {"name": "units", "length": {"unit": "m"}},                                                  # symbol 없음
                {"name": "units", "length": {"unit": "m", "symbol": 1}},                                     # 참거짓이 아님
                {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": 9}},
                {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": -1}},
                {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": True}},
                {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": 2.0}},
                {"name": "units", "length": {"unit": "m", "symbol": True, "extra": 1}},
                {"name": "units", "speed": {"unit": "m", "symbol": True}},
                {"name": "units", "length": "m"}, [], None):
        assert PU.params_error(bad) is not None, bad
    assert PU.params_error({"name": "units", "length": {"unit": "mm", "symbol": False, "decimals": 0}}) is None   # 단위가 기본이어도 자릿수가 다르면 설정이다


def test_2_정규형_만들기는_기본과_같은_종류를_뺀다():
    allm = {m: dict(PU.DEFAULT[m]) for m in PU.MEASURES}
    assert PU.params_of(allm) is None
    allm["length"] = {"unit": "m", "symbol": True, "decimals": 2}
    assert PU.params_of(allm) == {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": 2}}
    allm["angle"] = {"unit": "deg", "symbol": True, "decimals": 1}
    assert list(PU.params_of(allm)) == ["name", "length", "angle"]                                            # 종류 순서가 정해져 있다(저장 바이트가 결정적)
    assert PU.effective(None, "area") == PU.DEFAULT["area"] and PU.effective(PU.params_of(allm), "length")["unit"] == "m"


# ---------------------------------------------------------------- 3. 명령
def test_3_기본_get과_설정_바꾸기_같은_값_되돌리기(vb):
    g = ok(vb.run("units.get", {}))
    assert g["default"] is True and g["id"] is None and [i["measure"] for i in g["items"]] == ["length", "area", "volume", "angle"]
    assert all(i["default"] for i in g["items"]) and g["items"][0]["sample"] == "1234.5" and g["items"][1]["sample"] == "12.35" and g["items"][3]["sample"] == "37.5°"
    r = units(vb, **LEN_M)
    assert r["changed"] is True and r["default"] is False and r["id"] == PU.ID
    assert vb.eng.st.el[PU.ID]["params"] == {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": 2}}   # 정규형
    assert vb.eng.st.el[PU.ID]["kind"] == "punits" and vb.eng.st.el[PU.ID]["family_id"] == "project.units" and vb.eng.st.el[PU.ID]["origin"] == "authored"
    assert ok(vb.run("units.get", {}))["items"][0]["sample"] == "1.23 m"
    rev = vb.eng.rev
    assert units(vb, **LEN_M)["changed"] is False and vb.eng.rev == rev                                         # 같은 설정은 아무것도 쓰지 않는다
    units(vb, measure="length", symbol=False)
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "m", "symbol": False, "decimals": 2}
    units(vb, measure="length", auto_decimals=True)
    assert vb.eng.st.el[PU.ID]["params"]["length"] == {"unit": "m", "symbol": False}                           # 자동 자릿수는 키가 없다
    units(vb, measure="area", unit="ft2", decimals=0)
    units(vb, measure="angle", unit="rad")
    assert list(vb.eng.st.el[PU.ID]["params"]) == ["name", "length", "area", "angle"]
    units(vb, measure="length", unit="mm")                                                                      # 길이가 기본 설정과 같아지면 그 종류만 빠진다
    assert list(vb.eng.st.el[PU.ID]["params"]) == ["name", "area", "angle"]
    assert units(vb, reset=True, measure="area")["changed"] is True and list(vb.eng.st.el[PU.ID]["params"]) == ["name", "angle"]
    assert units(vb, reset=True)["default"] is True and PU.ID not in vb.eng.st.el                              # 모두 기본이면 행이 없다
    assert units(vb, reset=True)["changed"] is False


def test_3_오류는_범위와_종류를_알린다(vb):
    e = err(vb.run("units.set", {"measure": "length", "unit": "rad"}))
    assert e["path"] == "/unit" and "mm" in e["hint"] and e["details"]["measure"] == "length"
    err(vb.run("units.set", {"measure": "angle", "unit": "m"}))
    err(vb.run("units.set", {"measure": "area", "unit": "m"}))
    for bad in ({}, {"measure": "length"}, {"reset": True, "unit": "m"}, {"reset": True, "measure": "length", "decimals": 1},
                {"measure": "length", "decimals": 1, "auto_decimals": True}, {"measure": "length", "unit": "m", "decimals": 9},
                {"measure": "length", "unit": "m", "decimals": -1}, {"measure": "length", "unit": "yd"}, {"measure": "speed", "unit": "m"},
                {"measure": "length", "unit": "m", "symbol": None}, {"measure": "length", "unit": "m", "extra": 1}):
        err(vb.run("units.set", bad), "SCHEMA_INVALID")
    assert PU.ID not in vb.eng.st.el                                                                            # 거절한 입력은 아무것도 바꾸지 않았다


def test_3_되돌리기와_다시_하기와_dry_run(vb):
    h0 = hashes(vb)
    r = vb.run("units.set", LEN_M, dry_run=True)
    assert r["ok"] and PU.ID not in vb.eng.st.el and hashes(vb) == h0
    units(vb, **LEN_M)
    h1 = hashes(vb)
    assert h1 != h0
    ok(vb.run("history.undo", {}))
    assert PU.ID not in vb.eng.st.el and hashes(vb) == h0
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h1 and vb.eng.st.el[PU.ID]["params"]["length"]["unit"] == "m"


def test_3_행을_element_delete_로_지워도_기본으로_돌아간다(vb):
    units(vb, **LEN_M)
    ok(vb.run("element.delete", {"id": PU.ID}))
    assert ok(vb.run("units.get", {}))["default"] is True


# ---------------------------------------------------------------- 4. 표시 경로
def test_4_모델_치수_문자는_설정한_종류만_따르고_내부_값은_그대로다(vb):
    lin = dim(vb, a=f"wall:{F.W1}#axis.start", b=f"wall:{F.W1}#axis.end")
    ang = dim(vb, a=f"wall:{F.W1}#axis", b=f"grid:{G2}#line", measure="angle", offset=1000)
    rad = dim(vb, a=f"finst:{COL}#circle", measure="radius")
    dia = dim(vb, a=f"finst:{COL}#circle", b=f"finst:{COL}#circle", measure="diameter")
    rows0 = {e: json.dumps(r, sort_keys=True) for e, r in vb.eng.st.el.items()}
    base = {i: text_of(it) for i, it in annots(vb).items()}
    assert base == {lin: "6000", ang: "45°", rad: "R250", dia: "Ø500"}
    vals = {i["id"]: i["value"] for i in ok(vb.run("annot.list", {"limit": 100}))["items"]}
    units(vb, **LEN_M)
    assert {i: text_of(it) for i, it in annots(vb).items()} == {lin: "6.00 m", ang: "45°", rad: "R0.25 m", dia: "Ø0.50 m"}   # 길이만 바뀌고 각도는 그대로
    assert {i["id"]: i["value"] for i in ok(vb.run("annot.list", {"limit": 100}))["items"]} == vals          # 재는 값(mm·도)은 같다
    units(vb, measure="length", unit="ft", decimals=2, symbol=False)
    assert text_of(annots(vb)[lin]) == "19.69" and text_of(annots(vb)[rad]) == "R0.82"
    units(vb, measure="angle", unit="rad", decimals=3)
    assert text_of(annots(vb)[ang]) == "0.785 rad"
    units(vb, measure="angle", unit="deg", decimals=1, symbol=False)
    assert text_of(annots(vb)[ang]) == "45.0"
    assert {e: json.dumps(r, sort_keys=True) for e, r in vb.eng.st.el.items() if e != PU.ID} == rows0       # 요소 행은 하나도 바뀌지 않는다
    units(vb, reset=True)
    assert {i: text_of(it) for i, it in annots(vb).items()} == base                                           # 기본으로 돌리면 처음 문자


def test_4_설정을_바꾸면_증분_그래프와_전체_계산이_같다(vb):
    dim(vb, a=f"wall:{F.W1}#axis.start", b=f"wall:{F.W1}#axis.end")
    dim(vb, a=f"wall:{F.W1}#axis", b=f"grid:{G2}#line", measure="angle", offset=1000)
    dim(vb, a=f"finst:{COL}#circle", measure="radius")
    tag(vb, F.W1, ["length", "thickness"])
    tag(vb, F.S1, ["area"])
    for step in (LEN_M, {"measure": "area", "unit": "ft2", "decimals": 1, "symbol": True}, {"measure": "angle", "unit": "rad", "decimals": 3}, {"measure": "length", "unit": "cm"}):
        units(vb, **step)
        inc = annots(vb)
        assert inc == annots(vb, ref(vb))                                                                # 기준(캐시 없는) 그래프와 같다
        assert vb.eng.g.q(D.view_labels, V) == D.view_labels(ref(vb), V)
    for _ in range(4):
        ok(vb.run("history.undo", {}))
        assert annots(vb) == annots(vb, ref(vb))


def test_4_태그_문자는_길이_면적_체적_각도_단위를_따른다(vb):
    t1 = tag(vb, F.W1, ["length", "thickness", "height"])
    t2 = tag(vb, F.S1, ["area"])
    t3 = tag(vb, F.SP1, ["area"])
    ok(vb.run("family.place", {"id": "0" * 21 + "9", "family": "column.section", "type_values": {"section": "round", "width": 500, "depth": 500}, "level": F.LV1, "position": [500, 500]}))
    base = {t: text_of(annots(vb)[t]) for t in (t1, t2, t3)}
    assert base == {t1: "6000 200 3000", t2: "24.00㎡", t3: "24.00㎡"}                                          # 이전 형식(방·슬래브 면적은 ㎡ 가 붙는다)
    units(vb, **LEN_M)
    assert text_of(annots(vb)[t1]) == "6.00 m 0.20 m 3.00 m" and text_of(annots(vb)[t2]) == "24.00㎡"        # 면적은 설정하지 않아 이전 문자
    units(vb, measure="area", unit="ft2", decimals=1, symbol=True)
    assert text_of(annots(vb)[t2]) == text_of(annots(vb)[t3]) == "258.3 ft²"
    units(vb, measure="area", unit="m2", decimals=3, symbol=False)
    assert text_of(annots(vb)[t2]) == "24.000"
    units(vb, reset=True)
    assert {t: text_of(annots(vb)[t]) for t in (t1, t2, t3)} == base


def test_4_기초_태그의_면적과_체적과_트러스_각도(vb):
    ok(vb.run("foundation.isolated.create", {"id": FD, "host": COL, "width": 2000, "length": 2000, "thickness": 600}))
    t = tag(vb, FD, ["area", "volume", "width"])
    base = text_of(annots(vb)[t])
    assert base == "4.00 2.400 2000"                                                                          # 이전 형식: 기초 태그의 면적·체적은 기호 없는 m²·m³
    units(vb, measure="area", unit="ft2", decimals=1, symbol=True)
    assert text_of(annots(vb)[t]) == "43.1 ft² 2.400 2000"
    units(vb, measure="volume", unit="ft3", decimals=1, symbol=True)
    assert text_of(annots(vb)[t]) == "43.1 ft² 84.8 ft³ 2000"
    units(vb, reset=True)
    assert text_of(annots(vb)[t]) == base


def test_4_공간_면적_문자도_따른다(vb):
    def labels():
        vb.eng.sync()
        return [l[2] for l in vb.eng.g.q(D.view_labels, V) if "㎡" in l[2] or "m²" in l[2] or "ft²" in l[2]]
    assert labels() == ["24.00㎡"]
    units(vb, measure="area", unit="m2", decimals=1, symbol=True)
    assert labels() == ["24.0 m²"]
    units(vb, reset=True)
    assert labels() == ["24.00㎡"]


def test_4_2D_작도_치수는_길이와_각도_단위를_따른다(vb):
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
    assert base == {d1: ["3000"], d2: ["90°"], d3: ["R250"], d4: ["Ø500"], d5: ["1571"], d6: ["1000", "2000"], d7: ["1000", "3000"], d8: ["3,000"]}
    units(vb, **LEN_M)
    assert {e: draft_texts(vb, e) for e in ids} == {d1: ["3.00 m"], d2: ["90°"], d3: ["R0.25 m"], d4: ["Ø0.50 m"], d5: ["1.57 m"], d6: ["1.00 m", "2.00 m"],
                                                    d7: ["1.00 m", "3.00 m"], d8: ["3,000"]}                    # 직접 쓴 글(text)은 그대로
    units(vb, measure="angle", unit="rad", decimals=2, symbol=True)
    assert draft_texts(vb, d2) == ["1.57 rad"]
    inc = {e: list(vb.eng.g.q(DR.draft_items, e)) for e in ids}
    assert inc == {e: list(DR.draft_items(ref(vb), e)) for e in ids}
    units(vb, reset=True)
    assert {e: draft_texts(vb, e) for e in ids} == base


def test_4_표고_좌표_경사_기호와_고정_글은_이번에_따르지_않는다(vb):
    e = ok(vb.run("draft.create", {"view": V, "shape": "spot_elev", "pts": [[0, 0], [500, 500]]}))["id"]
    before = draft_texts(vb, e)
    units(vb, **LEN_M)
    assert draft_texts(vb, e) == before and before[0].startswith("EL")


# ---------------------------------------------------------------- 5. 일람표
def table(s, **kw):
    return ok(s.run("schedule.table", {"category": "walls", "fields": ["name", "length", "area", "volume"], **kw}))


def test_5_일람표_자체_units_가_프로젝트_단위보다_우선하고_생략하면_프로젝트를_따른다(vb):
    legacy = table(vb)
    assert legacy["units"] == "mm" and "unit_of" not in legacy and legacy["items"][0][1:] == [6000.0, 16110000.0, 3222000000.0]
    assert table(vb, units="m")["items"][0][1:] == [6.0, 16.11, 3.222]
    units(vb, measure="length", unit="ft", decimals=2, symbol=True)
    proj = table(vb)
    assert proj["units"] == "project" and proj["unit_of"] == {"length": "ft"}
    assert proj["items"][0][1:] == [19.69, 16110000.0, 3222000000.0]                                        # 길이만 설정: 면적·체적은 mm 계열 이전 값
    assert table(vb, units="project") == proj
    assert table(vb, units="mm") == legacy                                                                  # 자체 설정(mm)이 프로젝트 단위를 덮어쓴다
    assert table(vb, units="m")["items"][0][1:] == [6.0, 16.11, 3.222]                                      # 자체 설정(m)도 덮어쓴다
    units(vb, measure="area", unit="m2", decimals=2)
    assert table(vb)["items"][0][1:] == [19.69, 16.11, 3222000000.0] and table(vb)["unit_of"] == {"length": "ft", "area": "m2"}
    flt = [{"field": "length", "op": "gt", "value": 15}]                                                       # 필터 값은 보이는 단위(ft)다: W1·W3 는 19.69 ft, W2 는 13.12 ft
    assert [r[0] for r in table(vb, filters=flt)["items"]] == ["W-000001", "W-000003"]
    assert len(table(vb, filters=flt, units="mm")["items"]) == 3                                              # 자체 설정(mm)이면 값이 mm 라 6000·4000 > 15
    units(vb, reset=True)
    assert table(vb) == legacy


def test_5_합계는_반올림_전_값의_합을_반올림한다(vb):
    units(vb, measure="area", unit="ft2", decimals=0)
    t = table(vb)
    raw = [16110000.0, 12000000.0, 15900000.0]
    assert [r[2] for r in t["items"]] == [round(a / 92903.04) for a in raw] == [173, 129, 171]
    assert t["totals"]["area"] == round(sum(raw) / 92903.04) == 474 and sum(r[2] for r in t["items"]) == 473   # 반올림한 값의 합(473)이 아니다
    g = table(vb, group_by=["level"])
    assert g["groups"][0]["totals"]["area"] == 474 and g["totals"]["area"] == 474
    c = table(vb, calc=[{"name": "dbl", "expr": "area * 2"}], fields=["name", "area", "dbl"])                  # 계산 필드는 보이는 단위의 값을 쓴다
    assert c["items"][0][2] == pytest.approx(346.82, abs=0.01)


def test_5_재료_물량표도_프로젝트_단위를_따르고_자체_units_가_우선한다(vb):
    legacy = ok(vb.run("schedule.takeoff", {}))
    assert legacy["units"] == "m" and "unit_of" not in legacy
    units(vb, measure="area", unit="ft2", decimals=1)
    p = ok(vb.run("schedule.takeoff", {}))
    assert p["units"] == "project" and p["unit_of"] == {"area": "ft2"}
    assert p["columns"] == legacy["columns"] and len(p["items"]) == len(legacy["items"])
    a_ix, v_ix = p["columns"].index("area"), p["columns"].index("volume")
    for pr, lr in zip(p["items"], legacy["items"]):
        assert pr[a_ix] == round(lr[a_ix] * 1e6 / 92903.04, 1) and pr[v_ix] == lr[v_ix]                       # 면적만 ft², 체적은 물량표 이전 단위(m³)
    assert p["totals"]["area"] == round(legacy["totals"]["area"] * 1e6 / 92903.04, 1)
    assert ok(vb.run("schedule.takeoff", {"units": "m"})) == legacy
    mm = ok(vb.run("schedule.takeoff", {"units": "mm"}))
    assert mm["units"] == "mm" and mm["items"][0][a_ix] == pytest.approx(legacy["items"][0][a_ix] * 1e6)


def test_5_내보내기는_프로젝트_단위의_값과_기호를_쓴다(vb):
    spec = {"category": "walls", "fields": ["name", "length", "area"]}

    def exp(name, **kw):
        assert destructive(vb, "schedule.export", {"path": name, "table": {**spec, **kw}, "date": "2026-01-01", "overwrite": True})["ok"]
        return (vb.path.parent / name).read_bytes()
    csv0, svg0 = exp("a.csv"), exp("a.svg")
    units(vb, measure="length", unit="m", decimals=2, symbol=True)
    csv1, svg1 = exp("b.csv"), exp("b.svg")
    assert csv1 != csv0
    t1 = csv1.decode("utf-8-sig").splitlines()
    assert t1[1].split(",")[1] == "6" and t1[2].split(",")[1] == "4"                                           # CSV 는 숫자 값(6 m, 4 m)이고 기호는 붙이지 않는다
    s1 = svg1.decode("utf-8")
    assert "6.00 m" in s1 and "4.00 m" in s1 and "6.00 m" not in svg0.decode("utf-8")                          # 시트 문자는 자릿수·기호를 따른다
    assert exp("c.svg", units="mm") == svg0 and exp("c.csv", units="mm") == csv0                                # 자체 설정이 우선: 바이트까지 이전과 같다
    units(vb, reset=True)
    assert exp("d.svg") == svg0 and exp("d.csv") == csv0


# ---------------------------------------------------------------- 6. 저장·IFC·DXF
def test_6_저장하고_다시_열어도_설정이_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        units(s, **LEN_M)
        units(s, measure="angle", unit="rad", decimals=3)
        h = hashes(s)
        g = ok(s.run("units.get", {}))
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and ok(s.run("units.get", {})) == g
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


def test_6_기본으로_돌리면_해시와_IFC_바이트가_처음과_같고_설정하지_않은_프로젝트는_정의가_없다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        assert _defs(ifcopenshell.open(str(tmp_path / "t0.ifc")), "punits") == {}                               # 쓰지 않으면 IFC 에 정의가 없다
        ok(b.run("units.set", LEN_M))
        assert b.hashes() != h0
        ok(b.run("units.set", {"measure": "length", "unit": "mm", "symbol": False, "auto_decimals": True}))      # 설정을 기본 값으로 직접 돌린다
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t1.ifc").read_bytes() == out0                                                          # 저장·IFC 바이트가 처음과 같다
    finally:
        b.close()


def test_6_IFC는_정의로_왕복하고_IfcUnitAssignment_는_그대로다_IFC4_IFC2X3(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        f0 = ifcopenshell.open(str(b.export("t0.ifc")))
        si0 = _si_units(f0)
        assert ("LENGTHUNIT", "MILLI", "METRE") in si0                                                          # IFC 의 내부 길이 단위는 mm 다
        r0 = b.run("ifc.export", {"path": "x0.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x0.ifc", "schema": "IFC2X3"}, confirm=r0["error"]["details"]["confirm_token"])["ok"]
        si0x = _si_units(ifcopenshell.open(str(tmp_path / "x0.ifc")))
        ok(b.run("units.set", LEN_M))
        ok(b.run("units.set", {"measure": "area", "unit": "ft2", "decimals": 1, "symbol": True}))
        ok(b.run("units.set", {"measure": "angle", "unit": "rad", "decimals": 3}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert _si_units(f) == si0                                                                              # 표시 단위를 IfcUnitAssignment 에 섞지 않는다
        defs = _defs(f, "punits")
        assert list(defs) == [PU.ID] and defs[PU.ID]["family_id"] == "project.units"
        assert defs[PU.ID]["params"] == {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": 2}, "area": {"unit": "ft2", "symbol": True, "decimals": 1},
                                         "angle": {"unit": "rad", "symbol": True, "decimals": 3}}
        assert _ifc_errors(f) == []                                                                             # IFC4 검증 오류 0
        r3 = b.run("ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])["ok"]
        fx = ifcopenshell.open(str(tmp_path / "x1.ifc"))
        assert _ifc_errors(fx) == [] and _si_units(fx) == si0x                                                  # IFC2X3 검증 오류 0, 길이 단위 그대로
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.run("units.get", {}, project="imp.dobim")["result"] == b.run("units.get", {})["result"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()                                 # 가져와 다시 내보내도 바이트가 같다
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_6_DXF_INSUNITS_는_내부_단위라_바뀌지_않는다(vb):
    ok(vb.run("annot.dim.create", {"view": V, "a": f"wall:{F.W1}#axis.start", "b": f"wall:{F.W1}#axis.end"}))

    def dxf(name):
        assert destructive(vb, "view.export", {"id": V, "path": name, "overwrite": True})["ok"]
        return (vb.path.parent / name).read_bytes().decode("utf-8", "replace")
    d0 = dxf("a.dxf")
    units(vb, **LEN_M)
    d1 = dxf("b.dxf")
    ins = "$INSUNITS\n 70\n4\n"
    assert ins in d0 and ins in d1 and d0 != d1 and "6.00 m" in d1 and "6.00 m" not in d0                      # 도면 파일 단위(mm)는 그대로, 치수 글만 따른다
    l0, l1 = d0.splitlines(), d1.splitlines()
    assert len(l0) == len(l1) and [(a, b) for a, b in zip(l0, l1) if a != b] == [("6000", "6.00 m")]           # 다른 줄은 치수 글 한 줄뿐이다
    units(vb, reset=True)
    assert dxf("c.dxf") == d0


# ---------------------------------------------------------------- 7. 정의 검사·가져오기·병합
def test_7_정의_검사_변조와_범위를_벗어난_값은_되살리지_않는다():
    good = {"name": "units", "length": {"unit": "m", "symbol": True, "decimals": 2}}

    def parse(p, eid=PU.ID, kind="punits", fam="project.units"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse(good)["params"] == good
    for bad in ({**good, "extra": 1}, {"name": "units"}, {**good, "length": PU.DEFAULT["length"]}, {**good, "length": {"unit": "rad", "symbol": True}}, {"name": "x", "length": good["length"]}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(good, fam="group.type")
    t = VD.def_text(PU.ID, {"kind": "punits", "family_id": "project.units", "params": good})
    with pytest.raises(ValueError):
        VD.parse_def(PU.ID, t.replace('"decimals":2', '"decimals":3'))                                          # 변조(check 불일치)


def test_7_가져올_때_고정_id_가_아닌_정의는_되살리지_않는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("units.set", LEN_M))
        b.export("t.ifc")
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == PU.ID)
        d = json.loads(prop.NominalValue.wrappedValue)
        other = "9" * 22
        d["check"] = VD.check_of(other, d["kind"], d["params"])
        prop.Name = other
        prop.NominalValue = f.createIfcText(VD.canon(d))                                                       # 다른 id 로 옮긴 정의(검사 해시도 맞춘다)
        f.write(str(tmp_path / "t_other.ifc"))
        r = b.import_ifc("t_other.ifc", "other.dobim")
        assert r["ok"] and sum("고정 id" in x for x in r["result"]["warnings"]) == 1, r
        assert b.run("units.get", {}, project="other.dobim")["result"]["default"] is True
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))                                                         # 변조한 정의(check 불일치)
        prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == PU.ID)
        prop.NominalValue = f.createIfcText(prop.NominalValue.wrappedValue.replace('"decimals":2', '"decimals":5'))
        f.write(str(tmp_path / "t_bad.ifc"))
        r = b.import_ifc("t_bad.ifc", "bad.dobim")
        assert r["ok"] and b.run("units.get", {}, project="bad.dobim")["result"]["default"] is True
    finally:
        b.close()


def test_7_병합은_같은_행을_양쪽이_다르게_고치면_충돌이고_한쪽만_고치면_받아들인다(tmp_path):
    import shutil
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
    finally:
        b.close()
    for n in ("a.dobim", "b.dobim", "c.dobim", "d.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("units.set", LEN_M, project="a.dobim"))                                                       # 양쪽이 각자 다른 길이 설정을 새로 만든다
        ok(b.run("units.set", {"measure": "length", "unit": "ft", "decimals": 2, "symbol": True}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and PU.ID[:22] in json.dumps(prev["result"]), prev                                  # 같은 고정 id 의 행이 충돌로 나온다
        ok(b.run("units.set", LEN_M, project="c.dobim"))                                                       # 한쪽만 고쳤다
        prev = b.run("merge.preview", {"other": "c.dobim"}, project="d.dobim")
        assert prev["ok"], prev
        r = b.run("merge.apply", {"other": "c.dobim"}, project="d.dobim")
        assert r["ok"], r
        assert b.run("units.get", {}, project="d.dobim")["result"]["items"][0]["unit"] == "m"
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 하위호환
def test_8_설정하지_않은_프로젝트는_일람표와_문자_결과가_이전_기본과_같다(vb):
    legacy_table = table(vb)
    legacy_take = ok(vb.run("schedule.takeoff", {}))
    d = dim(vb, a=f"wall:{F.W1}#axis.start", b=f"wall:{F.W1}#axis.end")
    t = tag(vb, F.W1, ["length"])
    before = (text_of(annots(vb)[d]), text_of(annots(vb)[t]))
    units(vb, **LEN_M)
    units(vb, reset=True)                                                                                     # 켰다 끈 프로젝트도 같다
    assert table(vb) == legacy_table and ok(vb.run("schedule.takeoff", {})) == legacy_take and (text_of(annots(vb)[d]), text_of(annots(vb)[t])) == before
    assert table(vb, units="mm") == legacy_table and table(vb, units="m")["units"] == "m"
    assert ok(vb.run("schedule.takeoff", {"units": "m"})) == legacy_take


def test_8_명령_스키마와_예시(vb):
    from dobim_core import registry
    reg = registry.load()
    for n, kind, risk in (("units.get", "query", "read"), ("units.set", "mutation", "write")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "project.units"
    assert "punits" in K.NON_IFC_KINDS and "punits" in VD.DEF_KINDS and VD.FAMILY_ID["punits"] == "project.units" and not K.ELEMENT_KINDS["punits"].ifc
    for n in ("schedule.table", "schedule.takeoff"):
        u = reg[n].args_model.model_json_schema()["properties"]["units"]
        assert all(f'"{x}"' in json.dumps(u) for x in ("mm", "m", "project")) and u["default"] is None                  # 생략 = 프로젝트 단위(설정이 있을 때)·이전 기본
    for ex in reg["units.set"].examples:
        assert ok(vb.run("units.set", ex)) is not None
    assert ok(vb.run("commands.describe", {"name": "units.set"}))["name"] == "units.set"
