# SPDX-License-Identifier: MPL-2.0
"""W2 마흔다섯 번째 PR(COL-06: 공유 좌표·기준점).

1. 재현(이전 동작): 공유 좌표 명령·종류·IFC 표현이 없었다. 설정하지 않은 출력이 그대로임을 고정한다
2. 순수 규칙: 정규형·값 검사·내부 <-> 공유 좌표 변환(회전 방향은 대지 정북 각과 같다)·고정 id
3. 명령: coords.get·coords.set(만들기·바꾸기·같은 값·되돌리기·오류), 되돌리기·다시 하기·dry_run·행 삭제
4. coords.transform: 내부 <-> 공유 좌표, 요소의 내부 좌표는 바뀌지 않는다
5. 좌표 기호(spot_coord): 대지 측량점 > 프로젝트 공유 좌표 > 내부 좌표, 증분 == 전체
6. IFC4(IfcMapConversion·IfcProjectedCRS·TrueNorth·RefElevation)·IFC2X3(TrueNorth·RefElevation)·왕복·기본으로 돌리면 바이트가 처음과 같음·DXF 불변
7. 외래 IFC 의 공유 좌표(IfcMapConversion·TrueNorth)는 건드리지 않는다
8. 정의 검사(변조·고정 id 아님)·병합·저장 재열기, 하위호환·스키마
합성 데이터만 쓴다."""
import json
import math
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import commands as C
from dobim_core import coords as PC
from dobim_core import drafting as DR
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewdefs as VD

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import scenarios as S  # noqa: E402

V = F.V1
SETV = {"east": 210000000.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": 30.0, "crs": "EPSG:5186"}
MARK = "DoBIM shared coordinates"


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


def coords(s, **kw):
    return ok(s.run("coords.set", kw))


def ref(s):
    """캐시 없는 기준 그래프(지금 메모리 상태를 바로 읽는다)."""
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def rows_without(s, eid=PC.ID):
    return json.dumps({k: v for k, v in s.eng.st.el.items() if k != eid}, sort_keys=True)


def texts(s, eid, graph=None):
    s.eng.sync()
    return [it[7] for it in (graph or s.eng.g).q(DR.draft_items, eid) if it[0] == "text"]


@pytest.fixture
def vb(base):
    """기준 프로젝트 + 평면 뷰 + 좌표 기호 하나."""
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def spot(s):
    return ok(s.run("draft.create", {"view": V, "shape": "spot_coord", "pts": [[1200, -3400], [2000, -2000]]}))["id"]


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_이전에는_공유_좌표_명령_종류_IFC_표현이_없었다(tmp_path):
    import ifcopenshell
    from dobim_core import registry
    reg = registry.load()
    assert {"coords.get", "coords.set", "coords.transform"} <= set(reg)                                              # 이전 origin/main 에는 이 명령이 없었다
    assert "pcoords" in K.ELEMENT_KINDS and not K.ELEMENT_KINDS["pcoords"].ifc                                       # 이전에는 공유 좌표를 저장할 종류가 없었다
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        b.export("t0.ifc")
        f = ifcopenshell.open(str(tmp_path / "t0.ifc"))
        assert not f.by_type("IfcMapConversion") and not f.by_type("IfcProjectedCRS")                               # 이전 IFC 에는 공유 좌표가 없다
        assert _model_ctx(f).TrueNorth is None
        assert all(s.RefElevation is None for s in f.by_type("IfcSite"))
        g = ok(b.run("coords.get", {}))
        assert g["default"] is True and (g["east"], g["north"], g["elevation"], g["north_angle"], g["crs"]) == (0.0, 0.0, 0.0, 0.0, None)
        assert g["true_north"] == [0.0, 1.0] and g["east_axis"] == [1.0, 0.0] and g["id"] is None and g["external"] is False
    finally:
        b.close()


def test_1_재현_대지의_측량점은_이전처럼_좌표_기호에_쓰인다(vb):
    c = spot(vb)
    assert texts(vb, c) == ["N -3,400", "E 1,200"]                                                                  # 설정이 없으면 내부 좌표 그대로
    ok(vb.run("site.create", {"id": F.SI1, "boundary": [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]], "north_angle": 90, "survey": [200000000, 450000000]}))
    assert texts(vb, c) == ["N 450,001,200", "E 200,003,400"]                                                       # ANN-04(W1 1-B 3차)의 값 그대로


# ---------------------------------------------------------------- 2. 순수 규칙
def test_2_정규형은_기본과_다른_값만_실수형으로_담는다():
    assert PC.params_of({}) is None and PC.params_of(dict(PC.DEFAULT)) is None
    assert PC.params_of({"east": -0.0, "north": 0, "crs": None}) is None                                            # -0.0 도 0 이다
    p = PC.params_of({"north_angle": 30, "east": 5, "crs": "EPSG:5186"})
    assert p == {"name": "coords", "east": 5.0, "north_angle": 30.0, "crs": "EPSG:5186"} and list(p) == ["name", "east", "north_angle", "crs"]   # 키 순서가 정해져 있다
    assert all(type(p[k]) is float for k in ("east", "north_angle"))
    assert PC.params_of({"crs": "X"}) == {"name": "coords", "crs": "X"}
    assert PC.effective(p) == {"east": 5.0, "north": 0.0, "elevation": 0.0, "north_angle": 30.0, "crs": "EPSG:5186"} and PC.effective(None) == PC.DEFAULT


@pytest.mark.parametrize("bad", [
    {"name": "x", "east": 1.0}, {"name": "coords"}, {"name": "coords", "extra": 1.0}, {"name": "coords", "east": 1},                 # 이름·빈 행·알 수 없는 키·정수형
    {"name": "coords", "east": float("nan")}, {"name": "coords", "east": float("inf")}, {"name": "coords", "east": 2e12},
    {"name": "coords", "north_angle": 361.0}, {"name": "coords", "east": 0.0}, {"name": "coords", "elevation": -0.0},          # 범위·기본 값과 같음(정규형 아님)
    {"name": "coords", "crs": ""}, {"name": "coords", "crs": " X"}, {"name": "coords", "crs": "a\nb"}, {"name": "coords", "crs": "x" * 101},
    {"name": "coords", "crs": "\ud800"}, {"name": "coords", "crs": 5}, {"name": "coords", "east": True}, "x", None, {"name": "coords", "east": "1.0"},
])
def test_2_값_검사는_정규형이_아닌_행을_거절한다(bad):
    assert PC.params_error(bad) is not None
    assert K.row_params_error("pcoords", bad) is not None


def test_2_값_검사는_정상_행을_받는다():
    for good in ({"name": "coords", "east": 1.5}, {"name": "coords", "crs": "EPSG:5186"}, {"name": "coords", "north_angle": -360.0, "elevation": -35000.0, "crs": "x" * 100},
                 {"name": "coords", "east": 1e12, "north": -1e12}):
        assert PC.params_error(good) is None and K.row_params_error("pcoords", good) is None


@pytest.mark.parametrize("angle", [0.0, 30.0, -45.0, 90.0, 180.0, 359.5, -360.0, 360.0, 12.5])
def test_2_내부_좌표와_공유_좌표는_서로_역이다(angle):
    e = PC.effective(PC.params_of({"east": 210000000.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": angle}))
    for p in ((0.0, 0.0, 0.0), (6000.0, 4000.0, 3000.0), (-1234.5, 987.25, -50.0), (1e6, -2e6, 1e5)):
        sh = PC.to_shared(e, *p)
        back = PC.to_internal(e, *sh)
        assert all(abs(a - b) < 1e-6 for a, b in zip(back, p)), (angle, p, sh, back)
    assert PC.to_shared(e, 1.0, 2.0)[2] is None and PC.to_internal(e, 1.0, 2.0)[2] is None                           # z 를 주지 않으면 높이도 없다


def test_2_알려진_값과_회전_방향():
    e = PC.effective({"name": "coords", "east": 1000.0, "north": 2000.0, "elevation": 300.0, "north_angle": 90.0})
    x, y, z = PC.to_shared(e, 10.0, 0.0, 5.0)                                                                       # 진북이 내부 +x: 내부 +x 가 공유 N
    assert (round(x, 9), round(y, 9), z) == (1000.0, 2010.0, 305.0)
    x, y, _ = PC.to_shared(e, 0.0, 10.0)                                                                            # 내부 +y 는 공유 -E(서쪽)
    assert (round(x, 9), round(y, 9)) == (990.0, 2000.0)
    assert tuple(round(v, 9) for v in PC.true_north(90.0)) == (1.0, 0.0) and PC.true_north(0.0) == (0.0, 1.0)
    assert PC.axes(0.0) == (1.0, 0.0)
    assert PC.survey(None) is None and PC.survey({"name": "coords", "crs": "X"}) is None and PC.survey({"name": "coords", "elevation": 5.0}) is None   # 이동·회전이 없으면 내부 좌표 그대로
    assert PC.survey({"name": "coords", "east": 5.0})[:2] == (5.0, 0.0)


def test_2_회전_방향은_대지의_정북_각과_같다():
    """대지 site.north_angle·survey(ANN-04)와 같은 규약: 같은 값이면 같은 좌표 기호 값이다."""
    p = PC.params_of({"east": 200000000.0, "north": 450000000.0, "north_angle": 90.0})
    for x, y in ((1200.0, -3400.0), (0.0, 0.0), (-50.0, 77.0)):
        assert DR.survey_en(PC.survey(p), x, y) == PC.to_shared(PC.effective(p), x, y)[:2]
    assert tuple(round(v, 3) for v in DR.survey_en(PC.survey(p), 1200.0, -3400.0)) == (200003400.0, 450001200.0)    # test_annotation_w1b3 의 대지 값과 같다


def test_2_고정_id_는_commands_의_결정적_id_와_같다():
    assert PC.ID == C._det_id("pcoords", "project") and len(PC.ID) == 22 and PC.ID != C._det_id("punits", "project")


# ---------------------------------------------------------------- 3. 명령
def test_3_get_기본_설정_바꾸기_같은_값은_쓰지_않는다(vb):
    h0 = hashes(vb)
    assert ok(vb.run("coords.get", {}))["default"] is True and PC.ID not in vb.eng.st.el
    r = coords(vb, **SETV)
    assert r["changed"] is True and r["default"] is False and r["id"] == PC.ID
    assert vb.eng.st.el[PC.ID]["params"] == {"name": "coords", **SETV} and vb.eng.st.el[PC.ID]["kind"] == "pcoords" and vb.eng.st.el[PC.ID]["family_id"] == "project.coords"
    g = ok(vb.run("coords.get", {}))
    assert (g["east"], g["north"], g["elevation"], g["north_angle"], g["crs"], g["default"]) == (210000000.0, 450000000.0, 35000.0, 30.0, "EPSG:5186", False)
    assert [round(v, 9) for v in g["true_north"]] == [0.5, 0.866025404] and [round(v, 9) for v in g["east_axis"]] == [0.866025404, -0.5]
    h1 = hashes(vb)
    assert h1 != h0
    assert coords(vb, **SETV)["changed"] is False and hashes(vb) == h1                                              # 같은 설정은 아무것도 쓰지 않는다
    r = coords(vb, east=5.0)                                                                                        # 나머지는 그대로
    assert r["changed"] and (r["east"], r["north"], r["elevation"], r["north_angle"], r["crs"]) == (5.0, 450000000.0, 35000.0, 30.0, "EPSG:5186")
    assert vb.eng.st.el[PC.ID]["params"] == {"name": "coords", "east": 5.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": 30.0, "crs": "EPSG:5186"}


def test_3_값을_0_으로_돌리면_키가_빠지고_모두_기본이면_행이_지워진다(vb):
    h0 = hashes(vb)
    coords(vb, **SETV)
    r = coords(vb, east=0.0, north=0.0, elevation=0.0)
    assert vb.eng.st.el[PC.ID]["params"] == {"name": "coords", "north_angle": 30.0, "crs": "EPSG:5186"} and r["east"] == 0.0
    r = coords(vb, crs="")                                                                                          # 빈 글자는 이름을 지운다
    assert vb.eng.st.el[PC.ID]["params"] == {"name": "coords", "north_angle": 30.0} and r["crs"] is None
    r = coords(vb, north_angle=0.0)                                                                                 # 모두 기본: 행이 지워진다
    assert PC.ID not in vb.eng.st.el and r["default"] is True and r["id"] is None and hashes(vb) == h0               # 설정하지 않은 프로젝트와 같다
    coords(vb, **SETV)
    assert coords(vb, reset=True)["default"] is True and PC.ID not in vb.eng.st.el and hashes(vb) == h0
    assert coords(vb, reset=True)["changed"] is False                                                               # 이미 기본이면 쓰지 않는다


@pytest.mark.parametrize("args", [
    {}, {"reset": True, "east": 1.0}, {"north_angle": 361.0}, {"north_angle": -360.5}, {"east": 2e12}, {"east": "abc"}, {"east": None}, {"crs": " X"}, {"crs": "x" * 101},
    {"crs": "a\nb"}, {"foo": 1.0}, {"east": float("nan")},
])
def test_3_잘못된_입력은_거절하고_아무것도_쓰지_않는다(vb, args):
    h0 = hashes(vb)
    r = vb.run("coords.set", args)
    assert not r["ok"], r
    assert PC.ID not in vb.eng.st.el and hashes(vb) == h0


def test_3_되돌리기_다시_하기_dry_run_행_삭제(vb):
    h0 = hashes(vb)
    r = vb.run("coords.set", SETV, dry_run=True)
    assert r["ok"] and PC.ID not in vb.eng.st.el and hashes(vb) == h0
    coords(vb, **SETV)
    h1 = hashes(vb)
    assert h1 != h0
    ok(vb.run("history.undo", {}))
    assert PC.ID not in vb.eng.st.el and hashes(vb) == h0
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h1 and vb.eng.st.el[PC.ID]["params"]["crs"] == "EPSG:5186"
    ok(vb.run("element.delete", {"id": PC.ID}))                                                                     # 행을 지워도 기본으로 돌아간다
    assert ok(vb.run("coords.get", {}))["default"] is True and hashes(vb) == h0


# ---------------------------------------------------------------- 4. coords.transform
def test_4_변환_질의는_점_목록을_내부_공유로_바꾼다(vb):
    d = ok(vb.run("coords.transform", {"points": [[0, 0], [6000, 4000, 3000]]}))
    assert d["default"] is True and d["to"] == "shared" and d["points"] == [[0.0, 0.0], [6000.0, 4000.0, 3000.0]]    # 설정하지 않으면 같은 값
    coords(vb, east=1000.0, north=2000.0, elevation=300.0, north_angle=90.0)
    d = ok(vb.run("coords.transform", {"points": [[10, 0, 5], [0, 10]]}))
    assert d["default"] is False and d["points"] == [[1000.0, 2010.0, 305.0], [990.0, 2000.0]]
    back = ok(vb.run("coords.transform", {"points": d["points"], "to": "internal"}))
    assert back["to"] == "internal" and back["points"] == [[10.0, 0.0, 5.0], [0.0, 10.0]]
    coords(vb, **SETV)
    pts = [[0, 0, 0], [6000, 4000, 3000], [-250.5, 1e5, -7]]
    sh = ok(vb.run("coords.transform", {"points": pts}))["points"]
    assert sh[0] == [210000000.0, 450000000.0, 35000.0]
    back = ok(vb.run("coords.transform", {"points": sh, "to": "internal"}))["points"]
    assert [v for p in back for v in p] == pytest.approx([float(v) for p in pts for v in p], abs=1e-5)                                  # 소수 6자리로 맞춰 돌려주므로 1e-5 mm 안에서 같다


@pytest.mark.parametrize("args", [{}, {"points": []}, {"points": [[1]]}, {"points": [[1, 2, 3, 4]]}, {"points": [["a", 1]]}, {"points": [[1e13, 0]]},
                                  {"points": [[0, 0]] * 1001}, {"points": [[0, 0]], "to": "x"}, {"points": [[0, 0]], "extra": 1}])
def test_4_변환_질의의_잘못된_입력은_거절한다(vb, args):
    assert not vb.run("coords.transform", args)["ok"]


def test_4_공유_좌표를_바꿔도_요소의_내부_좌표와_출력은_그대로다(vb):
    ok(vb.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200}))
    rows0 = rows_without(vb)
    sch0 = ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length", "area", "volume"]}))
    svg0 = destructive(vb, "view.export", {"id": V, "path": "a.svg", "overwrite": True})["ok"] and (vb.path.parent / "a.svg").read_text(encoding="utf-8")
    dxf0 = destructive(vb, "view.export", {"id": V, "path": "a.dxf", "overwrite": True})["ok"] and (vb.path.parent / "a.dxf").read_bytes()
    coords(vb, **SETV)
    assert rows_without(vb) == rows0                                                                                # 요소 행(내부 좌표)은 바이트까지 같다
    assert ok(vb.run("schedule.table", {"category": "walls", "fields": ["name", "length", "area", "volume"]})) == sch0
    assert destructive(vb, "view.export", {"id": V, "path": "b.svg", "overwrite": True})["ok"] and (vb.path.parent / "b.svg").read_text(encoding="utf-8") == svg0
    assert destructive(vb, "view.export", {"id": V, "path": "b.dxf", "overwrite": True})["ok"] and (vb.path.parent / "b.dxf").read_bytes() == dxf0   # DXF 도 내부 좌표·$INSUNITS 그대로


# ---------------------------------------------------------------- 5. 좌표 기호(spot_coord)
def test_5_좌표_기호는_대지_측량점_다음에_프로젝트_공유_좌표를_따른다(vb):
    c = spot(vb)
    assert texts(vb, c) == ["N -3,400", "E 1,200"]
    coords(vb, elevation=35000.0, crs="EPSG:5186")                                                                  # 이동·회전이 없으면 내부 좌표 그대로(고도·이름은 좌표 기호에 쓰지 않는다)
    assert texts(vb, c) == ["N -3,400", "E 1,200"]
    coords(vb, east=210000000.0, north=450000000.0)
    assert texts(vb, c) == ["N 449,996,600", "E 210,001,200"]
    coords(vb, north_angle=90.0)                                                                                    # 진북이 내부 +x: 내부 +x 가 N, -y 가 E
    assert texts(vb, c) == ["N 450,001,200", "E 210,003,400"]
    ok(vb.run("site.create", {"id": F.SI1, "boundary": [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]], "north_angle": 0, "survey": [100, 200]}))
    assert texts(vb, c) == ["N -3,200", "E 1,300"]                                                                  # 대지의 측량점이 먼저다
    ok(vb.run("site.set", {"id": F.SI1, "clear": ["survey"]}))
    assert texts(vb, c) == ["N 450,001,200", "E 210,003,400"]                                                       # 대지에 측량점이 없으면 프로젝트 공유 좌표
    coords(vb, reset=True)
    assert texts(vb, c) == ["N -3,400", "E 1,200"]


def test_5_좌표_기호는_증분_그래프와_전체_계산이_같다(vb):
    c = spot(vb)
    steps = [dict(east=5000.0), dict(north_angle=33.0), dict(north=-700.0, crs="X"), dict(reset=True)]
    for st in steps:
        coords(vb, **st)
        assert vb.eng.g.q(DR.draft_items, c) == ref(vb).q(DR.draft_items, c)
    for _ in steps:
        ok(vb.run("history.undo", {}))
        assert vb.eng.g.q(DR.draft_items, c) == ref(vb).q(DR.draft_items, c)


# ---------------------------------------------------------------- 6. IFC
def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _model_ctx(f):
    return next(c for c in f.by_type("IfcGeometricRepresentationContext") if not c.is_a("IfcGeometricRepresentationSubContext"))


def _defs(f, kind):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == kind}


def _export2x3(b, name, project=None):
    args = {"path": name, "schema": "IFC2X3"}
    kw = {} if project is None else {"project": project}
    r = b.run("ifc.export", args, **kw)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return b.run("ifc.export", args, confirm=r["error"]["details"]["confirm_token"], **kw)


def test_6_IFC4_는_MapConversion_ProjectedCRS_TrueNorth_RefElevation_을_싣고_왕복한다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        ok(b.run("coords.set", SETV))
        h = b.hashes()
        assert {k: v for k, v in h.items() if k != "rev"} != {k: v for k, v in h0.items() if k != "rev"}
        out = b.export("t1.ifc")
        f = ifcopenshell.open(str(out))
        (m,) = f.by_type("IfcMapConversion")
        (crs,) = f.by_type("IfcProjectedCRS")
        ctx = _model_ctx(f)
        assert m.SourceCRS == ctx and m.TargetCRS == crs                                                            # 하위 문맥이 아니라 Model 문맥이 원본 좌표계다
        assert (m.Eastings, m.Northings, m.OrthogonalHeight) == (210000000.0, 450000000.0, 35000.0)
        assert (round(m.XAxisAbscissa, 9), round(m.XAxisOrdinate, 9)) == (0.866025404, 0.5) and m.Scale is None      # X 축 = (cos θ, sin θ), 척도 없음(1)
        assert crs.Name == "EPSG:5186" and crs.Description == MARK and crs.MapUnit is None                          # MapUnit 없음 = 프로젝트 길이 단위(mm)
        assert [round(v, 9) for v in ctx.TrueNorth.DirectionRatios] == [0.5, 0.866025404]                           # 진북 = (sin θ, cos θ)
        assert [s.RefElevation for s in f.by_type("IfcSite")] == [35000.0]                                          # 뼈대 대지의 RefElevation = 고도
        assert _ifc_errors(f) == []                                                                                  # IFC4 검증 오류 0
        assert _defs(f, "pcoords")[PC.ID]["params"] == {"name": "coords", **SETV}                                   # 정의로도 왕복한다
        r_ = b.import_ifc("t1.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_                                                        # 진북이 실려 있다는 이유로 요소가 분리되지 않는다
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}   # 가져오기 왕복 해시
        g = ok(b.run("coords.get", {}, project="imp.dobim"))
        assert (g["east"], g["north"], g["elevation"], g["north_angle"], g["crs"], g["external"]) == (210000000.0, 450000000.0, 35000.0, 30.0, "EPSG:5186", False)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()                                     # 가져와 다시 내보내도 바이트가 같다
        ok(b.run("coords.set", {"reset": True}, project="imp.dobim"))                                               # 가져온 프로젝트에서 되돌려도 처음 IFC 가 된다
        assert b.export("t3.ifc", "imp.dobim").read_bytes() == out0
        ok(b.run("coords.set", {"reset": True}))                                                                    # 설정 -> 기본으로 되돌리면 해시·IFC 바이트가 처음과 같다
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t4.ifc").read_bytes() == out0
    finally:
        b.close()


def test_6_일부만_설정하면_필요한_항목만_싣는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        out0 = b.export("t0.ifc").read_bytes()
        ok(b.run("coords.set", {"east": 1500.5}))                                                                   # 진북 각·고도가 0 이면 TrueNorth·RefElevation 은 쓰지 않는다
        f = ifcopenshell.open(str(b.export("t1.ifc")))
        (m,) = f.by_type("IfcMapConversion")
        assert (m.Eastings, m.Northings, m.OrthogonalHeight, m.XAxisAbscissa, m.XAxisOrdinate) == (1500.5, 0.0, 0.0, 1.0, 0.0)
        assert f.by_type("IfcProjectedCRS")[0].Name == "UNSPECIFIED"                                                # 이름이 없으면 필수 Name 은 UNSPECIFIED
        assert _model_ctx(f).TrueNorth is None and all(s.RefElevation is None for s in f.by_type("IfcSite")) and _ifc_errors(f) == []
        ok(b.run("coords.set", {"north_angle": 90.0, "elevation": -12.5, "crs": "EPSG:5186"}))                     # 값을 바꾸면 같은 개체를 고친다(개체가 늘지 않는다)
        f = ifcopenshell.open(str(b.export("t2.ifc")))
        (m,) = f.by_type("IfcMapConversion")
        assert (m.Eastings, m.OrthogonalHeight, m.XAxisAbscissa, m.XAxisOrdinate) == (1500.5, -12.5, 0.0, 1.0)      # 정확히 90°: 잡음 없이 0·1
        assert f.by_type("IfcProjectedCRS")[0].Name == "EPSG:5186" and len(f.by_type("IfcProjectedCRS")) == 1
        assert list(_model_ctx(f).TrueNorth.DirectionRatios) == [1.0, 0.0] and len(f.by_type("IfcDirection")) == len(ifcopenshell.open(str(tmp_path / "t1.ifc")).by_type("IfcDirection")) + 1
        ok(b.run("coords.set", {"crs": "", "north_angle": 0.0, "elevation": 0.0}))                                  # 진북·고도를 0 으로 돌리면 TrueNorth·RefElevation 이 없어진다
        f = ifcopenshell.open(str(b.export("t3.ifc")))
        assert _model_ctx(f).TrueNorth is None and all(s.RefElevation is None for s in f.by_type("IfcSite")) and len(f.by_type("IfcDirection")) == len(
            ifcopenshell.open(str(tmp_path / "t0.ifc")).by_type("IfcDirection"))
        ok(b.run("coords.set", {"reset": True}))
        assert b.export("t4.ifc").read_bytes() == out0
        ok(b.run("coords.set", {"crs": "EPSG:5186"}))                                                               # 이름만 설정해도 변환 개체가 생긴다(이동 0)
        f = ifcopenshell.open(str(b.export("t5.ifc")))
        assert [(m.Eastings, m.Northings) for m in f.by_type("IfcMapConversion")] == [(0.0, 0.0)] and f.by_type("IfcProjectedCRS")[0].Name == "EPSG:5186"
    finally:
        b.close()


def test_6_되돌리기와_다시_하기는_IFC_를_따라간다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        out0 = b.export("t0.ifc").read_bytes()
        h0 = {k: v for k, v in b.hashes().items() if k != "rev"}
        ok(b.run("coords.set", SETV))
        h1 = {k: v for k, v in b.hashes().items() if k != "rev"}
        out1 = b.export("t1.ifc").read_bytes()
        assert out1 != out0
        ok(b.run("history.undo", {}))
        assert b.export("t2.ifc").read_bytes() == out0 and {k: v for k, v in b.hashes().items() if k != "rev"} == h0   # 되돌리면 처음 IFC 와 바이트·해시가 같다
        ok(b.run("history.redo", {}))
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == h1                                            # 다시 하면 같은 해시(STEP 번호는 이력에 따라 다를 수 있다)
        out3 = b.export("t3.ifc").read_bytes()
        ok(b.run("coords.set", {"north_angle": 45.0}))
        assert b.export("t4.ifc").read_bytes() != out3
        ok(b.run("history.undo", {}))
        assert b.export("t5.ifc").read_bytes() == out3                                                              # 값만 바꾼 것(제자리 고침)도 되돌리면 바이트가 같다
    finally:
        b.close()


def test_6_IFC2X3_는_TrueNorth_와_RefElevation_만_남고_검증_오류가_없다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        h = None
        ok(b.run("coords.set", SETV))
        h = b.hashes()
        r = ok(_export2x3(b, "x1.ifc"))
        assert r["schema"] == "IFC2X3" and any(x["class"] == "IfcMapConversion" and x["count"] == 1 for x in r["losses"])   # 손실로 알린다
        fx = ifcopenshell.open(str(tmp_path / "x1.ifc"))
        assert fx.schema == "IFC2X3"
        assert [round(v, 9) for v in _model_ctx(fx).TrueNorth.DirectionRatios] == [0.5, 0.866025404]                # IFC2X3 에도 같은 이름의 속성이 있다
        assert [s.RefElevation for s in fx.by_type("IfcSite")] == [35000.0]
        assert _defs(fx, "pcoords")[PC.ID]["params"] == {"name": "coords", **SETV}                                  # 동·북 이동·좌표계 이름은 정의로 왕복한다
        assert _ifc_errors(fx) == []                                                                                 # IFC2X3 검증 오류 0
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}    # 내보내도 모델은 그대로다
        ok(b.run("coords.set", {"reset": True}))                                                                    # 기본이면 IFC2X3 에 손실 항목도 없다
        r = ok(_export2x3(b, "x2.ifc"))
        assert r["losses_total"] == 0 or all(x["class"] != "IfcMapConversion" for x in r["losses"])
        fx = ifcopenshell.open(str(tmp_path / "x2.ifc"))
        assert _model_ctx(fx).TrueNorth is None and all(s.RefElevation is None for s in fx.by_type("IfcSite")) and _ifc_errors(fx) == []
    finally:
        b.close()


def test_6_IFC2X3_로_내보낸_파일을_가져와도_설정이_이어지고_되돌리면_진북과_고도가_없어진다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("coords.set", SETV))
        _export2x3(b, "x1.ifc")
        r = b.import_ifc("x1.ifc", "x.dobim")
        assert r["ok"], r
        g = ok(b.run("coords.get", {}, project="x.dobim"))
        assert (g["east"], g["north"], g["elevation"], g["north_angle"], g["crs"], g["external"]) == (210000000.0, 450000000.0, 35000.0, 30.0, "EPSG:5186", False)
        f = ifcopenshell.open(str(b.export("x2.ifc", "x.dobim")))                                                    # 가져온 프로젝트의 IFC4: 정의로 IfcMapConversion 을 다시 쓴다
        (m,) = f.by_type("IfcMapConversion")
        assert (m.Eastings, m.Northings, m.OrthogonalHeight) == (210000000.0, 450000000.0, 35000.0) and m.TargetCRS.Name == "EPSG:5186"
        assert [round(v, 9) for v in _model_ctx(f).TrueNorth.DirectionRatios] == [0.5, 0.866025404] and [s.RefElevation for s in f.by_type("IfcSite")] == [35000.0]
        assert _ifc_errors(f) == []
        ok(b.run("coords.set", {"reset": True}, project="x.dobim"))                                                  # 되돌리면 DoBIM 이 쓴 진북·고도도 없어진다(경로와 무관)
        f = ifcopenshell.open(str(b.export("x3.ifc", "x.dobim")))
        assert not f.by_type("IfcMapConversion") and _model_ctx(f).TrueNorth is None and all(s.RefElevation is None for s in f.by_type("IfcSite"))
    finally:
        b.close()


def test_6_공유_좌표를_쓰지_않으면_IFC4_IFC2X3_바이트가_켰다_끈_프로젝트와_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        a4 = b.export("a4.ifc").read_bytes()
        _export2x3(b, "a2.ifc")
        a2 = (tmp_path / "a2.ifc").read_bytes()
        ok(b.run("coords.set", SETV))
        b.export("m4.ifc")
        _export2x3(b, "m2.ifc")
        assert (tmp_path / "m2.ifc").read_bytes() != a2                                                             # 설정하면 달라진다(의도한 변화)
        ok(b.run("coords.set", {"reset": True}))
        assert b.export("c4.ifc").read_bytes() == a4
        _export2x3(b, "c2.ifc")
        assert (tmp_path / "c2.ifc").read_bytes() == a2
        assert b"IfcMapConversion" not in a4 and b"IfcProjectedCRS" not in a4 and b"IfcMapConversion" not in a2
    finally:
        b.close()


def _dxf_entities(text):
    """DXF 텍스트 -> {"LINE": [(x0, y0, x1, y1)], "TEXT": [(x, y, 회전각)], "LWPOLYLINE": [점 목록], "CIRCLE": [(x, y, r)]}(엔티티 순서 그대로)."""
    p = text.splitlines()
    pairs = [(int(p[i]), p[i + 1].strip()) for i in range(0, len(p) - 1, 2)]
    out = {"LINE": [], "TEXT": [], "LWPOLYLINE": [], "CIRCLE": []}
    cur = None
    for c, v in pairs:
        if c == 0:
            cur = {"k": v, "g": []} if v in out else None
            if cur is not None:
                out[v].append(cur)
        elif cur is not None:
            cur["g"].append((c, v))
    res = {}
    for k, ents in out.items():
        rows = []
        for e in ents:
            g = e["g"]
            f = lambda code, g=g: [float(v) for c, v in g if c == code]   # noqa: E731
            if k == "LINE":
                rows.append((f(10)[0], f(20)[0], f(11)[0], f(21)[0]))
            elif k == "TEXT":
                rows.append((f(10)[0], f(20)[0], (f(50) or [0.0])[0]))
            elif k == "CIRCLE":
                rows.append((f(10)[0], f(20)[0], f(40)[0]))
            else:
                rows.append(list(zip(f(10), f(20))))
        res[k] = rows
    return res


def test_6_DXF_는_옵션을_줄_때만_공유_좌표로_옮겨_쓴다(vb):
    ok(vb.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200}))
    ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [6000, 0]]}))
    ok(vb.run("draft.create", {"view": V, "shape": "text", "pts": [[1000, 1000]], "text": "글", "size": 3.5}))
    ok(vb.run("draft.create", {"view": V, "shape": "circle", "pts": [[2000, 1500]], "r": 300}))

    def export(name, **kw):
        assert destructive(vb, "view.export", {"id": V, "path": name, "overwrite": True, **kw})["ok"]
        return (vb.path.parent / name).read_text(encoding="utf-8")
    d0 = export("a.dxf")
    assert export("b.dxf", coords="internal") == d0 and export("c.dxf", coords="shared") == d0                       # 설정이 없으면 옵션을 줘도 같다
    coords(vb, east=1000.0, north=2000.0, elevation=300.0, north_angle=90.0)
    assert export("d.dxf") == d0 and export("e.dxf", coords="internal") == d0                                        # 기본(옵션 없음)은 내부 좌표 그대로(설정이 있어도)
    sh = export("f.dxf", coords="shared")
    assert sh != d0 and "$INSUNITS\n 70\n4\n" in sh                                                                  # 파일 단위(mm)는 그대로
    a, b = _dxf_entities(d0), _dxf_entities(sh)
    e = PC.effective(vb.eng.st.el[PC.ID]["params"])
    assert len(a["LINE"]) == len(b["LINE"]) > 4 and len(a["TEXT"]) == len(b["TEXT"]) > 0 and len(a["CIRCLE"]) == len(b["CIRCLE"]) >= 1
    for (x0, y0, x1, y1), (X0, Y0, X1, Y1) in zip(a["LINE"], b["LINE"]):
        assert (X0, Y0) == pytest.approx(PC.to_shared(e, x0, y0)[:2], abs=1e-3) and (X1, Y1) == pytest.approx(PC.to_shared(e, x1, y1)[:2], abs=1e-3)
    for (x, y, rot), (X, Y, ROT) in zip(a["TEXT"], b["TEXT"]):
        assert (X, Y) == pytest.approx(PC.to_shared(e, x, y)[:2], abs=1e-3)
        assert ((ROT - rot - 90.0 + 180.0) % 360.0) - 180.0 == pytest.approx(0.0, abs=1e-6)                           # 문자 회전각에 진북 각을 더한다
    for (x, y, r), (X, Y, R) in zip(a["CIRCLE"], b["CIRCLE"]):
        assert (X, Y) == pytest.approx(PC.to_shared(e, x, y)[:2], abs=1e-3) and R == r                               # 반지름은 그대로
    for pa, pb in zip(a["LWPOLYLINE"], b["LWPOLYLINE"]):
        assert [q for p in pb for q in p] == pytest.approx([v for p in pa for v in PC.to_shared(e, p[0], p[1])[:2]], abs=1e-3)
    assert export("g.dxf") == d0                                                                                    # 옵션 없는 내보내기는 그대로(결정적)
    r = vb.run("view.export", {"id": V, "path": "x.svg", "overwrite": True, "coords": "shared"})                     # DXF 가 아닌 형식은 거절한다
    err(r)
    assert not vb.run("view.export", {"id": V, "path": "x.dxf", "overwrite": True, "coords": "x"})["ok"]


# ---------------------------------------------------------------- 7. 외래 IFC 의 공유 좌표
def _foreign_file(tmp_path, with_map: bool, true_north=None):
    import ifcopenshell
    f = ifcopenshell.open(str(tmp_path / "t0.ifc"))
    ctx = _model_ctx(f)
    if with_map:
        crs = f.create_entity("IfcProjectedCRS", Name="EPSG:2056", Description="외부 도구")
        f.create_entity("IfcMapConversion", SourceCRS=ctx, TargetCRS=crs, Eastings=2600000.0, Northings=1200000.0, OrthogonalHeight=400.0, XAxisAbscissa=0.8, XAxisOrdinate=0.6, Scale=1.0)
    if true_north is not None:
        ctx.TrueNorth = f.create_entity("IfcDirection", DirectionRatios=true_north)
    f.write(str(tmp_path / "foreign.ifc"))


def test_7_외래_IfcMapConversion_은_건드리지_않고_설정은_거절한다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        b.export("t0.ifc")
        _foreign_file(tmp_path, True)
        r = b.import_ifc("foreign.ifc", "f.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        g = ok(b.run("coords.get", {}, project="f.dobim"))
        assert g["external"] is True and g["default"] is True                                                       # 외부 값은 읽지 않는다(내보내기에서 그대로 남는다)
        e = err(b.run("coords.set", SETV, project="f.dobim"))
        assert "외부" in e["message"] and not b.run("element.get", {"id": PC.ID}, project="f.dobim")["ok"]            # 행도 만들지 않는다
        out = b.export("f1.ifc", "f.dobim")
        f = ifcopenshell.open(str(out))
        (m,) = f.by_type("IfcMapConversion")
        assert (m.Eastings, m.Northings, m.OrthogonalHeight, m.XAxisAbscissa, m.XAxisOrdinate, m.Scale) == (2600000.0, 1200000.0, 400.0, 0.8, 0.6, 1.0)   # 그대로 보존
        assert f.by_type("IfcProjectedCRS")[0].Name == "EPSG:2056" and f.by_type("IfcProjectedCRS")[0].Description == "외부 도구" and _ifc_errors(f) == []
        assert _model_ctx(f).TrueNorth is None and all(s.RefElevation is None for s in f.by_type("IfcSite"))
        assert b.export("f2.ifc", "f.dobim").read_bytes() == out.read_bytes()
        _export2x3(b, "fx.ifc", "f.dobim")                                                                          # IFC2X3 는 IfcMapConversion 이 없어 뺀다(손실로 알린다)
        fx = ifcopenshell.open(str(tmp_path / "fx.ifc"))
        assert _ifc_errors(fx) == []
    finally:
        b.close()


def test_7_DoBIM_이_쓴_IfcMapConversion_을_외부에서_고치면_가져올_때_알리고_정의를_따른다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("coords.set", SETV))
        b.export("t1.ifc")
        f = ifcopenshell.open(str(tmp_path / "t1.ifc"))
        f.by_type("IfcMapConversion")[0].Eastings = 1.0                                                             # 외부 도구가 IfcMapConversion 만 고쳤다
        f.write(str(tmp_path / "t_edit.ifc"))
        r = b.import_ifc("t_edit.ifc", "e.dobim")
        assert r["ok"] and [x for x in r["result"]["warnings"] if "IfcMapConversion" in x] != [] and len(r["result"]["warnings"]) == 1, r
        assert ok(b.run("coords.get", {}, project="e.dobim"))["east"] == 210000000.0                                # 정의를 따른다
        m = ifcopenshell.open(str(b.export("t2.ifc", "e.dobim"))).by_type("IfcMapConversion")[0]
        assert m.Eastings == 210000000.0                                                                            # 내보낼 때 정의 값으로 다시 쓴다
        assert not [x for x in b.import_ifc("t2.ifc", "e2.dobim")["result"]["warnings"] if "IfcMapConversion" in x]
    finally:
        b.close()


def test_7_외래_TrueNorth_는_설정하면_덮어쓰고_되돌리면_그_값으로_돌아간다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        b.export("t0.ifc")
        _foreign_file(tmp_path, False, true_north=(0.6, 0.8))
        r = b.import_ifc("foreign.ifc", "f.dobim")
        assert r["ok"] and not r["result"]["warnings"], r                                                           # 외래 TrueNorth 때문에 요소가 분리되지 않는다
        assert ok(b.run("coords.get", {}, project="f.dobim"))["external"] is False
        base = b.export("f0.ifc", "f.dobim").read_bytes()
        assert list(_model_ctx(ifcopenshell.open(str(tmp_path / "f0.ifc"))).TrueNorth.DirectionRatios) == [0.6, 0.8]   # 설정하지 않으면 그대로
        ok(b.run("coords.set", {"north_angle": 30.0, "crs": "X"}, project="f.dobim"))
        f = ifcopenshell.open(str(b.export("f1.ifc", "f.dobim")))
        assert [round(v, 9) for v in _model_ctx(f).TrueNorth.DirectionRatios] == [0.5, 0.866025404] and len(f.by_type("IfcMapConversion")) == 1
        ok(b.run("coords.set", {"reset": True}, project="f.dobim"))
        assert b.export("f2.ifc", "f.dobim").read_bytes() == base                                                   # 되돌리면 외래 값으로 돌아간다(경로와 무관)
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 정의·병합·저장·하위호환
def test_8_정의_검사_변조와_정규형이_아닌_값은_되살리지_않는다():
    good = {"name": "coords", "east": 5.0, "crs": "EPSG:5186"}

    def parse(p, eid=PC.ID, kind="pcoords", fam="project.coords"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse(good)["params"] == good
    for bad in ({**good, "extra": 1.0}, {"name": "coords"}, {**good, "east": 0.0}, {**good, "east": 1}, {**good, "north_angle": 400.0}, {**good, "crs": " x"}, {"name": "x", "east": 5.0}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(good, fam="project.units")
    t = VD.def_text(PC.ID, {"kind": "pcoords", "family_id": "project.coords", "params": good})
    with pytest.raises(ValueError):
        VD.parse_def(PC.ID, t.replace('"east":5.0', '"east":6.0'))                                                  # 변조(check 불일치)


def test_8_가져올_때_고정_id_가_아닌_정의는_되살리지_않는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("coords.set", SETV))
        b.export("t.ifc")
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == PC.ID)
        d = json.loads(prop.NominalValue.wrappedValue)
        other = "9" * 22
        d["check"] = VD.check_of(other, d["kind"], d["params"])
        prop.Name = other
        prop.NominalValue = f.createIfcText(VD.canon(d))                                                            # 다른 id 로 옮긴 정의(검사 해시도 맞춘다)
        f.write(str(tmp_path / "t_other.ifc"))
        r = b.import_ifc("t_other.ifc", "other.dobim")
        assert r["ok"] and sum("고정 id" in x for x in r["result"]["warnings"]) == 1, r
        assert ok(b.run("coords.get", {}, project="other.dobim"))["default"] is True
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))                                                              # 변조한 정의(check 불일치)
        prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == PC.ID)
        prop.NominalValue = f.createIfcText(prop.NominalValue.wrappedValue.replace('"east":210000000.0', '"east":210000001.0'))
        f.write(str(tmp_path / "t_bad.ifc"))
        r = b.import_ifc("t_bad.ifc", "bad.dobim")
        assert r["ok"] and ok(b.run("coords.get", {}, project="bad.dobim"))["default"] is True
    finally:
        b.close()


def test_8_병합은_같은_행을_양쪽이_다르게_고치면_충돌이고_한쪽만_고치면_받아들인다(tmp_path):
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
        ok(b.run("coords.set", {"east": 1000.0}, project="a.dobim"))                                                # 양쪽이 각자 다른 값을 새로 만든다
        ok(b.run("coords.set", {"east": 2000.0}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and PC.ID[:22] in json.dumps(prev["result"]), prev                                        # 같은 고정 id 의 행이 충돌로 나온다
        ok(b.run("coords.set", {"east": 1000.0}, project="c.dobim"))                                                # 한쪽만 고쳤다
        prev = b.run("merge.preview", {"other": "c.dobim"}, project="d.dobim")
        assert prev["ok"], prev
        r = b.run("merge.apply", {"other": "c.dobim"}, project="d.dobim")
        assert r["ok"], r
        assert ok(b.run("coords.get", {}, project="d.dobim"))["east"] == 1000.0
    finally:
        b.close()


def test_8_저장하고_다시_열어도_설정과_IFC_가_이어진다(tmp_path):
    import ifcopenshell
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        coords(s, **SETV)
        h = hashes(s)
        g = ok(s.run("coords.get", {}))
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and ok(s.run("coords.get", {})) == g
        assert ok(s.run("model.validate", {}))["errors"] == 0
        assert destructive(s, "ifc.export", {"path": "e2.ifc"})["ok"]
        f = ifcopenshell.open(str(tmp_path / "e2.ifc"))
        assert len(f.by_type("IfcMapConversion")) == 1 and f.by_type("IfcMapConversion")[0].Eastings == 210000000.0
        coords(s, reset=True)
        assert destructive(s, "ifc.export", {"path": "e3.ifc"})["ok"]
        assert not ifcopenshell.open(str(tmp_path / "e3.ifc")).by_type("IfcMapConversion")
    finally:
        s.close()


def test_8_쓰지_않은_프로젝트와_켰다_끈_프로젝트의_출력은_같다(vb):
    c = spot(vb)
    ok(vb.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200}))
    h0 = hashes(vb)
    before = (texts(vb, c), rows_without(vb), json.dumps(vb.eng.st.el, sort_keys=True))
    coords(vb, **SETV)
    coords(vb, reset=True)
    assert hashes(vb) == h0
    assert (texts(vb, c), rows_without(vb), json.dumps(vb.eng.st.el, sort_keys=True)) == before


def test_8_명령_스키마와_예시(vb):
    from dobim_core import registry
    reg = registry.load()
    for n, kind, risk in (("coords.get", "query", "read"), ("coords.set", "mutation", "write"), ("coords.transform", "query", "read")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "project.coords"
    assert "pcoords" in K.NON_IFC_KINDS and "pcoords" in VD.DEF_KINDS and VD.FAMILY_ID["pcoords"] == "project.coords"
    for ex in reg["coords.set"].examples:
        assert ok(vb.run("coords.set", ex)) is not None
    for n in ("coords.get", "coords.transform"):
        for ex in reg[n].examples:
            assert ok(vb.run(n, ex)) is not None
    assert ok(vb.run("commands.describe", {"name": "coords.set"}))["name"] == "coords.set"
    assert any(a["id"] == "project.coords" and a["commands"][:3] == ["coords.get", "coords.set", "coords.transform"] for a in json.loads(
        (ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"])
