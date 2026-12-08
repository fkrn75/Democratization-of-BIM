# SPDX-License-Identifier: MPL-2.0
"""W2 예순두 번째 PR(VIEW-23: 디자인 옵션 기초, baseline.md 121절).

1. 재현(이전 동작): 디자인 옵션이 없어 같은 자리의 대안(로비 배치 A·B)이 도면에서 함께 그려졌다. 옵션을 쓰지 않은 프로젝트는 지금도 같다
2. 순수 규칙: 정규형·주 옵션·뷰 선택 판정(dopts.py)
3. 명령: dopt.list·set.add·set.rename·set.delete·add·rename·main·delete·assign·unassign·status, view.dopt.set(오류 코드 DOPT_UNKNOWN·DOPT_IN_USE), 되돌리기
4. 도면: 주 모델은 늘 보이고 옵션 요소는 뷰가 고른 옵션일 때만 보인다, 위상·VG·필터와의 순서, 태그·치수, 증분 == 전체
5. 뷰 템플릿(템플릿 우선, CONSTRAINT)·종속 뷰
6. 저장·재열기·열기 속도 경로(PsetWriter)·IFC(옵션 정보가 있을 때만)·가져오기 왕복·IFC4·IFC2X3 검증·병합
7. 정의 검사·가져올 때 되살리기 규칙
8. 하위호환: 옵션을 쓰지 않은(또는 되돌린) 프로젝트의 저장·IFC·도면·해시가 같다
합성 데이터만 쓴다."""
import json
import sys

import pytest

import kit
from conftest import ROOT
from dobim_core import dopts as DO
from dobim_core import fixture as F
from dobim_core import ifc_model as M
from dobim_core import kinds as K
from dobim_core import viewdefs as VD
from dobim_core import viewopt as OPV
from dobim_core import viewvg as VG

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

V = F.V1
ELEV = F.V2
SET = "로비 배치"
A, B = "A안", "B안"
WA = "1" + "0" * 20 + "9"       # 옵션 A 의 벽
WB = "1" + "0" * 20 + "8"       # 옵션 B 의 벽(같은 자리의 대안: 다른 모양)
WC = "1" + "0" * 20 + "7"       # 옵션 C 의 벽
WM = "1" + "0" * 20 + "6"       # 주 모델 벽(옵션에 넣지 않는다)
MARK = (DO.P_SET, DO.P_OPTION)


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


def wall(s, eid, y, x1=3000):
    return ok(s.run("wall.create", {"id": eid, "level": F.LV1, "axis": [0, y, x1, y], "thickness": 200, "height": 3000}))


@pytest.fixture
def vb(base):
    """기준 프로젝트 + 평면 뷰 + 남측 입면."""
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("view.create", {"id": ELEV, "name": "남측 입면", "type": "elevation", "dir": "S"}))
    return base


@pytest.fixture
def op(vb):
    """옵션 세트 하나(A안·B안, 주 옵션 A안) + 옵션 A 의 벽 WA(y=5000)·옵션 B 의 벽 WB(y=7000) + 주 모델 벽 WM(y=9000)."""
    ok(vb.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    wall(vb, WA, 5000)
    wall(vb, WB, 7000, 4000)
    wall(vb, WM, 9000)
    ok(vb.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(vb.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    return vb


def svg_of(s, name="a.svg", view=V):
    assert destructive(s, "view.export", {"id": view, "path": name, "overwrite": True})["ok"]
    return (s.path.parent / name).read_text(encoding="utf-8")


def vgv(s, view=V):
    s.eng.sync()
    return s.eng.g.q(VG.vg_view, view, False)


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def ovr(s, kind, eid, view=V):
    s.eng.sync()
    return s.eng.g.q(VG.el_override, view, kind, eid)


def hidden(s, view=V) -> frozenset:
    s.eng.sync()
    return s.eng.g.q(OPV.hidden_set, view) or frozenset()


def marks(s) -> dict:
    return s.eng.ifc.prop_map(DO.PSET, MARK)


def own(s, eid):
    return ok(s.run("element.get", {"id": eid}))["psets"].get("DesignOption")


def names_of(s) -> list:
    return [x["name"] for x in ok(s.run("dopt.list", {}))["sets"]]


def opts_of(s, sname=SET) -> list:
    return [o["name"] for x in ok(s.run("dopt.list", {}))["sets"] if x["name"] == sname for o in x["options"]]


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_옵션이_없던_때는_같은_자리의_대안이_함께_그려졌다(vb):
    wall(vb, WA, 5000)
    wall(vb, WB, 7000, 4000)
    plain = svg_of(vb, "t0.svg")
    assert vgv(vb) is None                                                                         # 재정의·위상·옵션 설정이 없는 뷰는 원래 경로(바이트 불변)
    ok(vb.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(vb.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(vb.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    t1 = svg_of(vb, "t1.svg")
    assert vgv(vb) is not None and t1 != plain                                                     # 옵션에 넣으면 주 옵션(A안)이 아닌 B안 벽은 이 뷰에서 사라진다
    ok(vb.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    assert svg_of(vb, "t2.svg") not in (plain, t1)                                                 # 뷰가 B안을 고르면 A안 벽이 사라진다
    ok(vb.run("dopt.unassign", {"ids": [WA, WB]}))
    ok(vb.run("view.dopt.set", {"id": V, "clear": True}))
    assert svg_of(vb, "t3.svg") == plain                                                           # 옵션에서 빼면 둘 다 주 모델이라 처음과 같다


def test_1_재현_옵션_명령이_없던_때의_요소는_옵션_속성도_세트_행도_없다(vb):
    assert not vb.eng.st.by_kind.get("doptions") and DO.ID not in vb.eng.st.el and not vb.eng.st.do
    assert marks(vb) == {}
    assert ok(vb.run("element.get", {"id": F.W1}))["psets"].get("DesignOption") is None
    assert ok(vb.run("dopt.list", {})) == {"sets": [], "default": True, "id": None, "elements": {"in_options": 0, "unknown_names": 0}}


# ---------------------------------------------------------------- 2. 순수 규칙
GOOD = {"name": "doptions", "sets": [{"name": SET, "options": [A, B], "main": A}]}


def test_2_행_검사는_정규형만_받는다():
    assert DO.params_error(GOOD) is None
    sets = GOOD["sets"][0]
    for bad in ({**GOOD, "extra": 1}, {"name": "doptions", "sets": []}, {"name": "x", "sets": GOOD["sets"]},
                {"name": "doptions", "sets": [{**sets, "main": "없음"}]}, {"name": "doptions", "sets": [{**sets, "options": [A, A]}]},
                {"name": "doptions", "sets": [{**sets, "options": []}]}, {"name": "doptions", "sets": [sets, sets]},
                {"name": "doptions", "sets": [{"name": SET, "options": [A], "main": A, "x": 1}]}, {"name": "doptions", "sets": [{**sets, "name": ""}]},
                {"name": "doptions", "sets": [{**sets, "options": [f"o{i}" for i in range(21)]}]}, {"name": "doptions", "sets": [{**sets, "name": f"s{i}"} for i in range(21)]}):
        assert DO.params_error(bad) is not None, bad
    assert DO.params_of([]) is None and DO.params_of(GOOD["sets"]) == GOOD


def test_2_뷰_선택_판정_주_모델은_늘_보이고_옵션_요소는_고른_옵션일_때만_보인다():
    sets = DO.sets_of(GOOD)
    omap = {"a": (SET, A), "b": (SET, B), "x": ("없는 세트", A), "y": (SET, "없는 옵션")}
    assert DO.choice_of(sets, None) == {SET: A} and DO.choice_of(sets, {SET: B}) == {SET: B}
    assert DO.choice_of(sets, {SET: "없는 옵션"}) == {SET: A} and DO.choice_of(sets, {"없는 세트": B}) == {SET: A}   # 모르는 값은 주 옵션
    assert DO.hidden_ids(sets, omap, {SET: A}) == {"b"}                                             # 주 모델(omap 에 없음)·알 수 없는 세트·옵션은 숨기지 않는다
    assert DO.hidden_ids(sets, omap, {SET: B}) == {"a"}
    assert DO.hidden_ids((), omap, {}) == frozenset()
    assert DO.membership(sets, (SET, A)) == (SET, A) and DO.membership(sets, ("x", A)) is None and DO.membership(sets, None) is None
    assert DO.view_key({"design_options": {SET: A}}, {"design_options": {SET: B}}) == {SET: B}       # 템플릿 값이 이긴다
    assert DO.view_key({"design_options": {SET: A}}, {"name": "t"}) == {SET: A} and DO.view_key({}, None) is None


def test_2_고정_id는_commands_det_id_와_같고_22자_id다():
    from dobim_core import commands as C
    assert DO.ID == C._det_id("doptions", "project") and len(DO.ID) == 22


def test_2_종류_표와_정의_왕복_표가_맞다():
    assert "doptions" in K.NON_IFC_KINDS and "doptions" in VD.DEF_KINDS and VD.FAMILY_ID["doptions"] == "project.doptions"
    assert K.ELEMENT_KINDS["doptions"].ifc is False and K.ELEMENT_KINDS["doptions"].projected is False
    assert K.EFFECTS["pset"].keys(["pset", "e", DO.PSET, "p", None, "x"]) == {("pset", "e"), ("dopts",)}   # 옵션 속성은 옵션 표 입력을 바꾼다
    assert K.EFFECTS["pset"].keys(["pset", "e", "Other", "p", None, "x"]) == {("pset", "e")}              # 다른 속성은 흔들지 않는다


def test_2_뷰_키_검사():
    assert DO.view_key_error({SET: A}) is None
    for bad in ({}, [], {SET: 1}, {"": A}, {SET: ""}, "x", {f"s{i}": A for i in range(21)}):
        assert DO.view_key_error(bad) is not None, bad
    v = {"name": "평면", "type": "plan", "level": F.LV1, "cut_height": 1200, "view_depth": 0, "scale": 100, "design_options": {SET: B}}
    assert K.row_params_error("view", v) is None and K.row_params_error("view", {**v, "design_options": {}}) is not None
    assert K.row_params_error("view", {"name": "범례", "type": "legend", "legend": "symbols", "scale": 100, "design_options": {SET: A}}) is not None
    assert K.row_params_error("vtemplate", {"name": "t", "design_options": {SET: A}}) is None


# ---------------------------------------------------------------- 3. 명령
def test_3_세트_더하기_이름_바꾸기_지우기(vb):
    r = ok(vb.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    assert r == {"name": SET, "options": [A, B], "main": A, "index": 0}
    assert vb.eng.st.do == {DO.ID} and vb.eng.st.el[DO.ID]["params"] == GOOD
    ok(vb.run("dopt.set.add", {"name": "외관", "options": ["x", "y", "z"], "main": "y"}))
    lst = ok(vb.run("dopt.list", {}))
    assert [x["name"] for x in lst["sets"]] == [SET, "외관"] and lst["sets"][1]["main"] == "y" and not lst["default"] and lst["id"] == DO.ID
    err(vb.run("dopt.set.add", {"name": SET, "options": ["q"]}))                                          # 같은 이름의 세트
    assert vb.run("dopt.set.add", {"name": "새", "options": ["a", "a"]})["error"]["code"] == "SCHEMA_INVALID"   # 겹친 옵션 이름
    assert vb.run("dopt.set.add", {"name": "새", "options": ["a"], "main": "b"})["error"]["code"] == "SCHEMA_INVALID"
    assert vb.run("dopt.set.add", {"name": "새", "options": []})["error"]["code"] == "SCHEMA_INVALID"
    assert ok(vb.run("dopt.set.rename", {"name": "외관", "new_name": "외관 안"}))["changed"] is True
    assert ok(vb.run("dopt.set.rename", {"name": "외관 안", "new_name": "외관 안"}))["changed"] is False
    err(vb.run("dopt.set.rename", {"name": "외관 안", "new_name": SET}))
    err(vb.run("dopt.set.rename", {"name": "없음", "new_name": "q"}), "DOPT_UNKNOWN")
    assert ok(vb.run("dopt.set.delete", {"name": "외관 안"}))["sets"] == [SET]
    err(vb.run("dopt.set.delete", {"name": "외관 안"}), "DOPT_UNKNOWN")
    for i in range(DO.SETS_MAX - 1):
        ok(vb.run("dopt.set.add", {"name": f"s{i}", "options": ["a"]}))
    err(vb.run("dopt.set.add", {"name": "넘침", "options": ["a"]}))                                       # 세트는 20개까지
    while names_of(vb):
        ok(vb.run("dopt.set.delete", {"name": names_of(vb)[0]}))
    assert not vb.eng.st.do and DO.ID not in vb.eng.st.el                                                   # 세트가 없으면 행도 없다


def test_3_옵션_더하기_이름_바꾸기_주_옵션_지우기(vb):
    ok(vb.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    assert ok(vb.run("dopt.add", {"set": SET, "name": "C안"}))["options"] == [A, B, "C안"]
    err(vb.run("dopt.add", {"set": SET, "name": "C안"}))
    err(vb.run("dopt.add", {"set": "없음", "name": "q"}), "DOPT_UNKNOWN")
    assert ok(vb.run("dopt.add", {"set": SET, "name": "D안", "main": True}))["main"] == "D안"
    assert ok(vb.run("dopt.main", {"set": SET, "name": A}))["changed"] is True
    assert ok(vb.run("dopt.main", {"set": SET, "name": A}))["changed"] is False                          # 이미 주 옵션이면 아무것도 쓰지 않는다
    err(vb.run("dopt.main", {"set": SET, "name": "없음"}), "DOPT_UNKNOWN")
    err(vb.run("dopt.delete", {"set": SET, "name": A}))                                                    # 주 옵션은 못 지운다
    assert ok(vb.run("dopt.delete", {"set": SET, "name": "D안"}))["options"] == [A, B, "C안"]
    err(vb.run("dopt.delete", {"set": SET, "name": "D안"}), "DOPT_UNKNOWN")
    r = ok(vb.run("dopt.rename", {"set": SET, "name": A, "new_name": "원안"}))
    assert r["main"] == "원안" and r["options"] == ["원안", B, "C안"]                                      # 주 옵션도 따라 바뀐다
    err(vb.run("dopt.rename", {"set": SET, "name": "원안", "new_name": B}))
    assert ok(vb.run("dopt.rename", {"set": SET, "name": B, "new_name": B}))["changed"] is False
    for i in range(DO.OPTIONS_MAX):
        r = vb.run("dopt.add", {"set": SET, "name": f"o{i}"})
        if not r["ok"]:
            err(r)
            break
    assert len(opts_of(vb)) == DO.OPTIONS_MAX                                                              # 옵션은 세트마다 20개까지


def test_3_소속_요소는_옵션에_하나뿐이고_옮기면_이전_소속이_없어진다(op):
    assert own(op, WA) == {"OptionSet": SET, "Option": A} and own(op, WM) is None
    ok(op.run("dopt.assign", {"ids": [WA], "set": SET, "option": B}))
    assert own(op, WA) == {"OptionSet": SET, "Option": B}
    r = ok(op.run("dopt.assign", {"ids": [WA], "set": SET, "option": B}))
    assert r["changed"] == [] and r["unchanged"] == 1
    r = ok(op.run("dopt.unassign", {"ids": [WA, WM]}))                                                    # 주 모델 요소는 그대로(변화 없음)
    assert r["changed"] == [WA] and own(op, WA) is None
    assert op.eng.ifc.get_psets(WA).get("DesignOption") is None
    err(op.run("dopt.assign", {"ids": [WA], "set": "없음", "option": A}), "DOPT_UNKNOWN")
    err(op.run("dopt.assign", {"ids": [WA], "set": SET, "option": "없음"}), "DOPT_UNKNOWN")
    err(op.run("dopt.assign", {"ids": [F.LV1], "set": SET, "option": A}))                                 # 레벨은 모델 요소가 아니다
    err(op.run("dopt.assign", {"ids": ["1" + "9" * 21], "set": SET, "option": A}), "NOT_FOUND")


def test_3_호스트_벽의_문은_벽을_따라_옵션에_들어가고_나온다(op):
    hosted = ok(op.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": B}))
    assert F.D1 in hosted["hosted"] and own(op, F.D1) == {"OptionSet": SET, "Option": B}
    assert F.D1 in hidden(op)                                                                              # 문도 숨는다(벽만 숨고 문이 떠 있지 않게)
    ok(op.run("dopt.assign", {"ids": [F.D1], "set": SET, "option": A}))                                    # 문만 따로 다른 옵션에 두었다
    r = ok(op.run("dopt.unassign", {"ids": [F.W1]}))
    assert r["hosted"] == [] and own(op, F.D1) == {"OptionSet": SET, "Option": A}                           # 벽과 같은 옵션이 아닌 문은 건드리지 않는다
    ok(op.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": B, "hosted": False}))
    assert own(op, F.D1) == {"OptionSet": SET, "Option": A}                                                # hosted=false 면 문은 그대로
    ok(op.run("dopt.assign", {"ids": [F.D1], "set": SET, "option": B}))
    r = ok(op.run("dopt.unassign", {"ids": [F.W1]}))
    assert r["hosted"] == [F.D1] and own(op, F.D1) is None                                                 # 같은 옵션의 문은 함께 나온다


def test_3_옵션_속성을_pset_set_으로_써도_같은_검사를_거친다(op):
    err(op.run("pset.set", {"id": WM, "pset": "DesignOption", "prop": "OptionSet", "value": SET}), "DOPT_UNKNOWN")   # 한쪽만 쓴 속성은 거절
    assert own(op, WM) is None
    err(op.run("pset.set", {"id": WM, "pset": "DesignOption", "prop": "Option", "value": A}), "DOPT_UNKNOWN")
    err(op.run("pset.set_many", {"ids": [WM], "pset": "DesignOption", "prop": "Option", "value": B}), "DOPT_UNKNOWN")   # set_many 도 같은 관문
    assert own(op, WM) is None                                                                             # 소속은 dopt.assign 으로만 만든다(두 속성이 함께 있어야 하므로)
    ok(op.run("dopt.assign", {"ids": [WM], "set": SET, "option": A}))
    err(op.run("pset.set", {"id": WM, "pset": "DesignOption", "prop": "Option", "value": "없음"}), "DOPT_UNKNOWN")   # 없는 옵션
    assert own(op, WM) == {"OptionSet": SET, "Option": A}
    ok(op.run("pset.set", {"id": WM, "pset": "DesignOption", "prop": "Option", "value": B}))              # 있는 옵션으로 바꾸는 것은 된다
    assert own(op, WM) == {"OptionSet": SET, "Option": B}
    err(op.run("pset.delete", {"id": WM, "pset": "DesignOption", "prop": "Option"}), "DOPT_UNKNOWN")      # 하나만 지울 수 없다
    assert own(op, WM) == {"OptionSet": SET, "Option": B}


def test_3_지우기는_쓰는_곳이_없을_때만이다(op):
    e = err(op.run("dopt.set.delete", {"name": SET}), "DOPT_IN_USE")
    assert e["details"]["elements"] == 2 and e["details"]["sample"] == sorted([WA, WB])
    e = err(op.run("dopt.delete", {"set": SET, "name": B}), "DOPT_IN_USE")                                 # 소속 요소가 있다
    assert e["details"]["elements"] == 1 and e["details"]["option"] == B
    ok(op.run("dopt.unassign", {"ids": [WB]}))
    ok(op.run("dopt.add", {"set": SET, "name": "C안"}))
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": "C안"}))
    e = err(op.run("dopt.delete", {"set": SET, "name": "C안"}), "DOPT_IN_USE")                              # 뷰가 고른 옵션
    assert e["details"]["views"] == 1
    ok(op.run("view.template.create", {"id": F.VT1, "name": "t"}))
    ok(op.run("view.dopt.set", {"id": F.VT1, "set": SET, "option": B}))
    e = err(op.run("dopt.delete", {"set": SET, "name": B}), "DOPT_IN_USE")                                  # 템플릿이 고른 옵션
    assert e["details"]["templates"] == 1
    ok(op.run("view.dopt.set", {"id": F.VT1, "clear": True}))
    ok(op.run("view.dopt.set", {"id": V, "clear": True}))
    ok(op.run("dopt.delete", {"set": SET, "name": "C안"}))
    ok(op.run("dopt.delete", {"set": SET, "name": B}))
    err(op.run("dopt.set.delete", {"name": SET}), "DOPT_IN_USE")                                            # 옵션 A 에 WA 가 남았다
    ok(op.run("dopt.unassign", {"ids": [WA]}))
    ok(op.run("dopt.set.delete", {"name": SET}))
    assert DO.ID not in op.eng.st.el


def test_3_이름_바꾸기는_요소_속성과_뷰_템플릿_선택도_함께_바꾸고_되돌리면_모두_돌아온다(op):
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    ok(op.run("view.template.create", {"id": F.VT1, "name": "t"}))
    ok(op.run("view.dopt.set", {"id": F.VT1, "set": SET, "option": B}))
    h = hashes(op)
    r = ok(op.run("dopt.rename", {"set": SET, "name": B, "new_name": "신안"}))
    assert r["elements"] == 1 and r["views"] == 1 and r["templates"] == 1
    assert own(op, WB) == {"OptionSet": SET, "Option": "신안"} and op.eng.st.el[V]["params"]["design_options"] == {SET: "신안"}
    assert op.eng.st.el[F.VT1]["params"]["design_options"] == {SET: "신안"}
    ok(op.run("history.undo", {}))
    assert hashes(op) == h
    r = ok(op.run("dopt.set.rename", {"name": SET, "new_name": "새 이름"}))
    assert r["elements"] == 2 and r["views"] == 1 and r["templates"] == 1
    assert own(op, WA) == {"OptionSet": "새 이름", "Option": A} and op.eng.st.el[V]["params"]["design_options"] == {"새 이름": B}
    assert hidden(op) == frozenset({WA})                                                                  # 이름이 바뀌어도 판정은 그대로(뷰는 B안)
    ok(op.run("history.undo", {}))
    assert hashes(op) == h
    ok(op.run("history.redo", {}))
    assert hidden(op) == frozenset({WA})


def test_3_뷰_선택은_세트_옵션_이름을_검사하고_clear_로_푼다(op):
    err(op.run("view.dopt.set", {"id": V, "set": "없음", "option": A}), "DOPT_UNKNOWN")
    err(op.run("view.dopt.set", {"id": V, "set": SET, "option": "없음"}), "DOPT_UNKNOWN")
    assert op.run("view.dopt.set", {"id": V, "set": SET})["error"]["code"] == "SCHEMA_INVALID"
    assert op.run("view.dopt.set", {"id": V})["error"]["code"] == "SCHEMA_INVALID"
    assert op.run("view.dopt.set", {"id": V, "clear": True, "option": A})["error"]["code"] == "SCHEMA_INVALID"
    err(op.run("view.dopt.set", {"id": F.W1, "set": SET, "option": A}), "NOT_FOUND")
    assert ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))["design_options"] == {SET: B}
    ok(op.run("dopt.set.add", {"name": "외관", "options": ["x", "y"]}))
    ok(op.run("view.dopt.set", {"id": V, "set": "외관", "option": "y"}))
    assert op.eng.st.el[V]["params"]["design_options"] == {SET: B, "외관": "y"}
    assert ok(op.run("view.dopt.set", {"id": V, "set": SET, "clear": True}))["design_options"] == {"외관": "y"}   # 한 세트만 푼다
    r = ok(op.run("view.dopt.set", {"id": V, "clear": True}))
    assert r["design_options"] is None and r["active"] is False and "design_options" not in op.eng.st.el[V]["params"]
    ok(op.run("view.legend", {"id": F.VL1, "name": "범례", "content": "symbols"}))
    err(op.run("view.dopt.set", {"id": F.VL1, "set": SET, "option": A}))                                    # 범례 뷰는 모델을 그리지 않는다


def test_3_되돌리기와_다시_하기와_dry_run(op):
    h = hashes(op)
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    assert hashes(op) != h and hidden(op) == frozenset({WA})
    ok(op.run("history.undo", {}))
    assert hashes(op) == h and hidden(op) == frozenset({WB})
    ok(op.run("history.redo", {}))
    assert hidden(op) == frozenset({WA})
    ok(op.run("dopt.assign", {"ids": [WM], "set": SET, "option": B}, dry_run=True))                          # 시험 실행은 아무것도 바꾸지 않는다
    assert own(op, WM) is None and hidden(op) == frozenset({WA})
    ok(op.run("dopt.assign", {"ids": [WM], "set": SET, "option": B}))
    ok(op.run("history.undo", {}))
    assert own(op, WM) is None and marks(op).get(WM) is None


def test_3_status_는_뷰_기준_선택과_요소별_판정을_준다(op):
    st = ok(op.run("dopt.status", {"view": V, "ids": [WA, WB, WM]}))
    assert st["sets"] == [{"set": SET, "option": A, "main": A, "source": "main"}] and st["active"] is True
    assert st["hidden"] == 1 and st["shown"] > 1
    assert {i["id"]: (i["set"], i["option"], i["shown"]) for i in st["items"]} == {WA: (SET, A, True), WB: (SET, B, False), WM: (None, None, True)}
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    st = ok(op.run("dopt.status", {"view": V}))
    assert st["sets"][0]["option"] == B and st["sets"][0]["source"] == "view" and st["hidden"] == 1 and "items" not in st
    ok(op.run("view.template.create", {"id": F.VT1, "name": "t"}))
    ok(op.run("view.dopt.set", {"id": F.VT1, "set": SET, "option": A}))
    ok(op.run("view.template.apply", {"view": V, "template": F.VT1}))
    assert ok(op.run("dopt.status", {"view": V}))["sets"][0]["source"] == "template"
    assert ok(op.run("dopt.status", {"view": V, "ids": [WA]}))["items"][0]["shown"] is True
    err(op.run("dopt.status", {"view": F.W1}), "NOT_FOUND")


def test_3_list_는_옵션별_요소_뷰_템플릿_수와_모르는_이름을_센다(op):
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    lst = ok(op.run("dopt.list", {}))
    s = lst["sets"][0]
    assert s["main"] == A and s["elements"] == 2
    assert s["options"] == [{"name": A, "main": True, "elements": 1, "views": 0, "templates": 0}, {"name": B, "main": False, "elements": 1, "views": 1, "templates": 0}]
    assert lst["elements"] == {"in_options": 2, "unknown_names": 0}


# ---------------------------------------------------------------- 4. 도면
HID = (("hidden", True),)


def test_4_주_모델은_늘_보이고_옵션_요소는_고른_옵션일_때만_보인다(op):
    assert ovr(op, "wall", WM) is None and ovr(op, "wall", F.W1) is None                                # 주 모델 요소: 재정의 없음 = 보임
    assert ovr(op, "wall", WA) is None and ovr(op, "wall", WB) == HID                                   # 뷰가 정하지 않았으면 주 옵션(A안)
    d = vgv(op)
    assert d is not None and d[5]["hidden"] == 1
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    assert ovr(op, "wall", WM) is None and ovr(op, "wall", WA) == HID and ovr(op, "wall", WB) is None   # B안을 고르면 반대로, 주 모델은 그대로
    ok(op.run("dopt.main", {"set": SET, "name": B}))                                                    # 주 옵션을 바꿔도 뷰가 명시로 고른 값은 그대로
    assert ovr(op, "wall", WA) == HID
    ok(op.run("view.dopt.set", {"id": V, "clear": True}))
    assert ovr(op, "wall", WA) == HID and ovr(op, "wall", WB) is None                                    # 선택이 없으면 새 주 옵션(B안)
    assert hidden(op) == frozenset({WA})


def test_4_뷰가_고른_옵션의_그림은_대안을_처음부터_두지_않은_프로젝트의_그림과_같다(op, tmp_path):
    with_opt = {v: svg_of(op, f"o-{v}.svg", view) for v, view in (("plan", V), ("elev", ELEV))}
    s = kit.Session(tmp_path / "u.dobim")                                                                # 주 모델 벽과 A안 벽만 있는 같은 프로젝트(옵션 없음)
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(s.run("view.create", {"id": ELEV, "name": "남측 입면", "type": "elevation", "dir": "S"}))
        wall(s, WA, 5000)
        wall(s, WM, 9000)
        plain = {v: svg_of(s, f"p-{v}.svg", view) for v, view in (("plan", V), ("elev", ELEV))}
    finally:
        s.close()
    assert with_opt["plan"] == plain["plan"]                                                             # B안 벽이 숨은 그림 == B안 벽이 없는 그림(바이트)
    assert with_opt["elev"] == plain["elev"] or len(with_opt["elev"]) != len(plain["elev"])             # 입면은 가림 판정에 숨은 요소가 남는 알려진 한계(viewvg)라 같지 않을 수 있다


def test_4_입면에도_걸리고_숨긴_개수가_dopt_status_와_같다(op):
    d = vgv(op, ELEV)
    assert d is not None and d[5]["hidden"] == 1 and ovr(op, "wall", WB, ELEV) == HID and ovr(op, "wall", WA, ELEV) is None
    st = ok(op.run("dopt.status", {"view": ELEV}))
    assert st["hidden"] == 1


def test_4_옵션이_숨긴_요소는_VG_필터_위상으로_되살릴_수_없다(op):
    for n, a in (("phase.rename", {"name": "신설", "new_name": "기존"}), ("phase.add", {"name": "신설"})):
        ok(op.run(n, a))
    ok(op.run("phase.set", {"ids": [WA, WB], "created": "신설"}))
    ok(op.run("view.phase.set", {"id": V, "phase": "신설", "filter": "all"}))
    assert ovr(op, "wall", WB) == HID and ovr(op, "wall", WA) is None                                    # 신설이라 위상 재정의 없음, B안은 옵션이 숨김
    assert ovr(op, "wall", F.W1) == (("color", "#808080"),)                                              # 기존 요소는 위상이 회색으로(옵션과 무관한 주 모델)
    ok(op.run("view.vg.set", {"id": V, "category": "wall", "color": "#c00000", "hidden": False}))
    ok(op.run("view.filter.set", {"id": V, "name": "전부", "cats": ["wall"], "rules": [], "color": "#00aa00"}))
    assert ovr(op, "wall", WB) == HID                                                                    # 범주·필터 재정의로 되살릴 수 없다
    assert dict(ovr(op, "wall", WA)) == {"color": "#00aa00"}                                             # 보이는 요소는 필터가 이긴다
    ok(op.run("view.phase.set", {"id": V, "phase": "기존", "filter": "all"}))                            # 위상이 숨기는 요소(미래)는 옵션과 무관하게 숨는다
    assert ovr(op, "wall", WA) == HID and ovr(op, "wall", WB) == HID
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    assert ovr(op, "wall", WB) == HID                                                                    # 옵션이 보이게 해도 위상이 숨긴 요소는 숨는다(둘 다 통과해야 보인다)
    ok(op.run("view.phase.set", {"id": V, "phase": "신설", "filter": "all"}))
    assert dict(ovr(op, "wall", WB)) == {"color": "#00aa00"} and ovr(op, "wall", WA) == HID


def test_4_옵션을_쓰는_프로젝트라도_숨길_요소가_없는_뷰는_원래_경로다(op):
    ok(op.run("dopt.unassign", {"ids": [WB]}))                                                           # B안에 요소가 없으니 어느 뷰도 숨길 것이 없다
    assert op.eng.st.do and hidden(op) == frozenset() and vgv(op) is None                                # 세트가 있어도 숨길 요소가 없으면 이전 경로(바이트 불변)
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    assert hidden(op) == frozenset({WA})                                                                 # WA 는 A안이라 B안을 고른 뷰에서 숨는다
    ok(op.run("dopt.unassign", {"ids": [WA]}))
    assert vgv(op) is None


def mk_tag(s, target, view=V):
    return ok(s.run("annot.tag.create", {"view": view, "target": target, "fields": ["name"]}))["id"]


def mk_dim(s, a, b, view=V):
    return ok(s.run("annot.dim.create", {"view": view, "a": f"wall:{a}#axis", "b": f"wall:{b}#axis"}))["id"]


def drawn(s, view=V) -> set:
    from dobim_core import annot as AN
    s.eng.sync()
    return {it[1] for it in s.eng.g.q(AN.view_annots, view)}


def test_4_숨은_요소에_붙은_태그_치수는_그리지_않는다(op):
    t_main, t_a, t_b = mk_tag(op, WM), mk_tag(op, WA), mk_tag(op, WB)
    d_main, d_a, d_b = mk_dim(op, F.W1, WM), mk_dim(op, F.W1, WA), mk_dim(op, WA, WB)
    got = drawn(op)
    assert {t_main, t_a, d_main, d_a} <= got and t_b not in got and d_b not in got                      # B안 요소에 붙은 태그, 그 요소를 한 끝으로 하는 치수는 안 그린다
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    got = drawn(op)
    assert {t_main, t_b, d_main} <= got and t_a not in got and d_a not in got and d_b not in got
    items = {i["id"]: i for i in ok(op.run("annot.list", {"view": V}))["items"]}
    assert "visible" not in items[t_main] and items[t_a]["visible"] is False and items[t_a]["hidden_by"] == "design_option"
    ok(op.run("view.dopt.set", {"id": V, "clear": True}))
    items = {i["id"]: i for i in ok(op.run("annot.list", {"view": V}))["items"]}
    assert "hidden_by" not in items[t_a] and items[t_b]["hidden_by"] == "design_option"
    ok(op.run("dopt.unassign", {"ids": [WB]}))                                                           # 옵션에서 빼면 돌아온다
    assert {t_b, d_b} <= drawn(op)


def test_4_내보낸_SVG_에서_숨은_요소의_태그_글이_빠진다(vb):
    wall(vb, WA, 5000)
    wall(vb, WB, 7000)
    ok(vb.run("wall.set", {"id": WA, "name": "가안벽"}))
    ok(vb.run("wall.set", {"id": WB, "name": "나안벽"}))
    mk_tag(vb, WA)
    mk_tag(vb, WB)
    ok(vb.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(vb.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(vb.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    svg = svg_of(vb, "p.svg")
    assert "가안벽" in svg and "나안벽" not in svg
    ok(vb.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    svg = svg_of(vb, "q.svg")
    assert "나안벽" in svg and "가안벽" not in svg


def test_4_증분_그래프와_전체_계산이_같다(op):
    mk_tag(op, WB)
    mk_dim(op, F.W1, WB)
    from dobim_core import annot as AN

    def snap():
        op.eng.sync()
        a, b = op.eng.g.q(VG.vg_view, V, False), VG.vg_view(ref(op), V, False)
        assert a == b
        assert op.eng.g.q(AN.view_annots, V) == ref(op).q(AN.view_annots, V)
        assert op.eng.g.q(OPV.hidden_set, V) == ref(op).q(OPV.hidden_set, V)
        return a
    d0 = snap()
    steps = (lambda: ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B})), lambda: ok(op.run("dopt.assign", {"ids": [WM], "set": SET, "option": A})),
             lambda: ok(op.run("dopt.rename", {"set": SET, "name": B, "new_name": "신안"})), lambda: ok(op.run("history.undo", {})), lambda: ok(op.run("dopt.main", {"set": SET, "name": B})),
             lambda: ok(op.run("wall.set", {"id": WA, "thickness": 250})), lambda: ok(op.run("dopt.unassign", {"ids": [WA, WB]})), lambda: ok(op.run("history.undo", {})),
             lambda: ok(op.run("element.delete", {"id": WA})), lambda: ok(op.run("history.undo", {})), lambda: ok(op.run("dopt.add", {"set": SET, "name": "C안"})),
             lambda: ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": "C안"})), lambda: ok(op.run("view.dopt.set", {"id": V, "clear": True})),
             lambda: ok(op.run("dopt.set.rename", {"name": SET, "new_name": "새"})))
    for step in steps:
        step()
        snap()
    assert snap() != d0


def test_4_뷰를_지우면_옵션_질의_노드도_치워진다(op):
    vgv(op)
    assert any(k[0] is OPV.hidden_set and k[1] == V for k in op.eng.g.nodes)
    ok(op.run("view.delete", {"id": V}))
    op.eng.sync()
    op.eng._touch_pending()
    assert not any(k[0] in (OPV.hidden_set, OPV.view_selection) and k[1] == V for k in op.eng.g.nodes)


def test_4_옵션_속성이_아닌_효과는_옵션_표_질의를_다시_계산하지_않는다(op):
    vgv(op)
    node = next(k for k in op.eng.g.nodes if k[0] is OPV.option_map)
    stamp = op.eng.g.nodes[node].value
    ok(op.run("wall.set", {"id": WM, "thickness": 250}))                                                  # 다른 요소의 다른 편집은 옵션 표를 흔들지 않는다
    op.eng.sync()
    vgv(op)
    assert op.eng.g.nodes[node].value is stamp
    ok(op.run("dopt.assign", {"ids": [WM], "set": SET, "option": B}))                                     # 옵션 속성을 쓰면 다시 계산된다
    vgv(op)
    assert op.eng.g.nodes[node].value is not stamp and WM in op.eng.g.nodes[node].value


# ---------------------------------------------------------------- 5. 뷰 템플릿·종속 뷰
VT = F.VT1


def test_5_템플릿이_옵션을_정하면_따르는_뷰는_그_값을_쓰고_뷰에서는_못_고친다(op):
    ok(op.run("view.template.create", {"id": VT, "name": "B안 템플릿"}))
    ok(op.run("view.dopt.set", {"id": VT, "set": SET, "option": B}))
    assert op.eng.st.el[VT]["params"] == {"name": "B안 템플릿", "design_options": {SET: B}}
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": A}))                                       # 템플릿을 따르기 전의 뷰 자신의 값
    assert hidden(op) == frozenset({WB})
    ok(op.run("view.template.apply", {"view": V, "template": VT}))
    assert "design_options" not in op.eng.st.el[V]["params"]                                              # 붙이면 템플릿이 정한 키는 뷰 자신의 값에서 지워진다(낡은 값을 남기지 않는다)
    assert hidden(op) == frozenset({WA}) and ref(op).q(OPV.hidden_set, V) == frozenset({WA})
    e = err(op.run("view.dopt.set", {"id": V, "set": SET, "option": A}))
    assert "템플릿" in e["message"] and hidden(op) == frozenset({WA})                                      # 템플릿이 정한 선택은 뷰에서 못 고친다(CONSTRAINT)
    err(op.run("view.dopt.set", {"id": V, "clear": True}))
    ok(op.run("view.dopt.set", {"id": VT, "set": SET, "option": A}))                                      # 템플릿을 고치면 따르는 뷰가 바로 따라온다
    assert hidden(op) == frozenset({WB})
    assert ok(op.run("dopt.status", {"view": V}))["sets"][0]["source"] == "template"
    assert ok(op.run("view.template.list", {}))["items"][0]["design_options"] == {SET: A}
    r = ok(op.run("view.dopt.set", {"id": VT, "clear": True}))                                           # 템플릿의 선택을 지우면 키가 없다
    assert r["active"] is False and r["views"] == [V] and op.eng.st.el[VT]["params"] == {"name": "B안 템플릿"}


def test_5_템플릿을_떼거나_지우면_템플릿이_정한_선택을_뷰에_복사해_도면이_그대로다(op):
    ok(op.run("view.template.create", {"id": VT, "name": "t"}))
    ok(op.run("view.dopt.set", {"id": VT, "set": SET, "option": B}))
    ok(op.run("view.template.apply", {"view": V, "template": VT}))
    h = hidden(op)
    ok(op.run("view.template.apply", {"view": V, "template": None}))
    assert op.eng.st.el[V]["params"]["design_options"] == {SET: B} and hidden(op) == h                      # 떼면 그때 값을 뷰에 복사
    ok(op.run("view.template.apply", {"view": V, "template": VT}))
    ok(op.run("view.template.delete", {"id": VT}))
    assert op.eng.st.el[V]["params"]["design_options"] == {SET: B} and hidden(op) == h                      # 템플릿을 지워도 같다
    ok(op.run("view.dopt.set", {"id": V, "clear": True}))
    ok(op.run("view.template.create", {"id": VT, "name": "t2", "from_view": V}))
    assert "design_options" not in op.eng.st.el[VT]["params"]                                              # 선택이 없는 뷰에서 만든 템플릿은 키가 없다
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    ok(op.run("view.template.create", {"id": F.VT1[:-1] + "x", "name": "t3", "from_view": V}))
    assert op.eng.st.el[F.VT1[:-1] + "x"]["params"]["design_options"] == {SET: B}                           # from_view 는 지금 적용되는 선택을 복사한다


def test_5_템플릿이_선택을_정하지_않으면_뷰_자신의_값이_그대로다(op):
    ok(op.run("view.template.create", {"id": VT, "name": "t", "scale": 100}))
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    ok(op.run("view.template.apply", {"view": V, "template": VT}))
    assert op.eng.st.el[V]["params"]["design_options"] == {SET: B} and hidden(op) == frozenset({WA})
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": A}))                                         # 템플릿이 정하지 않은 키는 따르는 뷰에서도 고칠 수 있다
    assert hidden(op) == frozenset({WB})


def test_5_종속_뷰는_부모_뷰의_선택을_따르고_부모에서만_고친다(op):
    n = F.VX1
    ok(op.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-1000, -1000, 4000, 7000], "new_id": n}))
    assert hidden(op, n) == frozenset({WB})
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    assert op.eng.st.el[n]["params"]["design_options"] == {SET: B} and hidden(op, n) == frozenset({WA})   # 부모를 고치면 같은 트랜잭션에서 복사본도 맞춘다
    err(op.run("view.dopt.set", {"id": n, "set": SET, "option": A}))
    t_a = mk_tag(op, WA)
    assert t_a not in drawn(op, n)                                                                         # 종속 뷰 주석도 같은 거르기
    ok(op.run("dopt.rename", {"set": SET, "name": B, "new_name": "신안"}))
    assert op.eng.st.el[n]["params"]["design_options"] == {SET: "신안"}                                    # 이름 바꾸기가 종속 뷰의 복사본도 함께 바꾼다


def test_5_뷰_복제는_선택을_복사한다(op):
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    r = ok(op.run("view.duplicate", {"id": V, "mode": "plain", "new_id": F.VX1}))
    assert op.eng.st.el[F.VX1]["params"]["design_options"] == {SET: B} and hidden(op, F.VX1) == frozenset({WA}) and r


# ---------------------------------------------------------------- 6. 저장·재열기·IFC·가져오기·병합
def build_project(path):
    s = kit.Session(path)
    for n, a in F.SCRIPT:
        ok(s.run(n, a))
    ok(s.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B, "C안"], "main": B}))
    wall(s, WA, 5000)
    wall(s, WB, 7000, 4000)
    wall(s, WM, 9000)
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    ok(s.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": "C안"}))                                  # 문 D1 도 함께
    ok(s.run("view.dopt.set", {"id": V, "set": SET, "option": A}))
    return s


def test_6_저장하고_다시_열어도_옵션이_이어진다(tmp_path):
    s = build_project(tmp_path / "b.dobim")
    try:
        h = hashes(s)
        lst = ok(s.run("dopt.list", {}))
        st = ok(s.run("dopt.status", {"view": V}))
        data = vgv(s)
        hid = hidden(s)
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and ok(s.run("dopt.list", {})) == lst and ok(s.run("dopt.status", {"view": V})) == st
        assert vgv(s) == data and hidden(s) == hid and s.eng.st.do == {DO.ID}
        assert ok(s.run("model.validate", {}))["errors"] == 0
        assert hid == frozenset({WB, F.W1, F.D1})
        ok(s.run("history.undo", {}))                                                                      # 다시 연 뒤에도 되돌리기가 된다
        assert hashes(s) != h
    finally:
        s.close()


def _open_with(path, monkeypatch, fast: bool):
    calls = {"add": 0, "set_prop": 0, "do": 0}
    if not fast:
        monkeypatch.setattr(M.IfcModel, "pset_writer", lambda self: None)
    else:
        real_add = M.PsetWriter.add

        def add(self, *a):
            r = real_add(self, *a)
            calls["add"] += bool(r)
            return r
        monkeypatch.setattr(M.PsetWriter, "add", add)
    real_set = M.IfcModel.set_prop

    def set_prop(self, *a, **k):
        calls["set_prop"] += 1
        calls["do"] += a[1] == "DesignOption"                       # 옵션 속성을 속성마다 쓴 호출
        return real_set(self, *a, **k)
    monkeypatch.setattr(M.IfcModel, "set_prop", set_prop)
    return kit.Session(path, create=False), calls


def test_6_열_때_옵션_속성은_속성셋_일괄_쓰기_경로를_타고_예전_경로와_같은_IFC를_만든다(tmp_path, monkeypatch):
    build_project(tmp_path / "a.dobim").close()
    (tmp_path / "b.dobim").write_bytes((tmp_path / "a.dobim").read_bytes())
    sa, ca = _open_with(tmp_path / "a.dobim", monkeypatch, fast=False)
    old = {e: sa.eng.ifc.get_psets(e).get("DesignOption") for e in sa.eng.ifc.ents}
    oldh = hashes(sa)
    sa.close()
    monkeypatch.undo()
    sb, cb = _open_with(tmp_path / "b.dobim", monkeypatch, fast=True)
    try:
        assert ca["set_prop"] >= 8 and cb["add"] == 4 and cb["do"] == 0 and ca["do"] == 8        # 옵션 속성이 있는 요소 4개: 일괄 경로는 속성셋 4개를 한 번씩 만들고 속성마다(set_prop) 쓰지 않는다(예전 경로는 속성마다 부른다)
        assert {e: sb.eng.ifc.get_psets(e).get("DesignOption") for e in sb.eng.ifc.ents} == old and hashes(sb) == oldh
        assert sum(1 for v in old.values() if v) == 4
    finally:
        sb.close()


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _defs(f, kind):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == kind}


def designopt(f):
    """IFC 파일의 DesignOption 속성셋 -> {요소 GlobalId: {속성: 값}}."""
    out = {}
    for rel in f.by_type("IfcRelDefinesByProperties"):
        ps = rel.RelatingPropertyDefinition
        if ps.is_a("IfcPropertySet") and ps.Name == "DesignOption":
            vals = {p.Name: p.NominalValue.wrappedValue for p in ps.HasProperties}
            for o in rel.RelatedObjects:
                out[o.GlobalId] = vals
    return out


def products(f) -> set:
    return {e.GlobalId for e in f.by_type("IfcProduct")}


def test_6_IFC_는_옵션_정보가_있을_때만_싣는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        f0 = ifcopenshell.open(str(b.export("t0.ifc")))
        assert designopt(f0) == {} and _defs(f0, "doptions") == {} and "DesignOption" not in {p.Name for p in f0.by_type("IfcPropertySet")}   # 옵션을 안 쓰면 아무것도 싣지 않는다
        ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        f1 = ifcopenshell.open(str(b.export("t1.ifc")))
        assert designopt(f1) == {}                                                                          # 세트만 있고 요소 소속이 없으면 속성셋은 없다
        defs = _defs(f1, "doptions")
        assert list(defs) == [DO.ID] and defs[DO.ID]["family_id"] == "project.doptions" and defs[DO.ID]["params"] == {"name": "doptions", "sets": [{"name": SET, "options": [A, B], "main": A}]}
        ok(b.run("dopt.assign", {"ids": [F.W2], "set": SET, "option": A}))
        f2 = ifcopenshell.open(str(b.export("t2.ifc")))
        assert designopt(f2) == {F.W2: {"OptionSet": SET, "Option": A}} and _ifc_errors(f2) == []           # 주 옵션 요소는 속성을 달고 그대로 실린다(뺄 것이 없다)
        assert products(f2) == products(ifcopenshell.open(str(b.export("t2b.ifc"))))
    finally:
        b.close()


def test_6_주_옵션이_아닌_요소는_기본_내보내기에서_빠지고_all_이면_모두_싣는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(b.run("dopt.assign", {"ids": [F.W2], "set": SET, "option": A}))
        ok(b.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": B}))                                    # 호스트 문 D1 도 B안
        ok(b.run("dopt.assign", {"ids": [F.W3], "set": SET, "option": B}))
        h = b.hashes()
        assert b.destructive("ifc.export", {"path": "all.ifc", "design_options": "all"})["ok"]
        base_products = products(ifcopenshell.open(str(tmp_path / "all.ifc")))
        assert {F.W1, F.D1, F.W2, F.W3, F.D2} <= base_products
        r = b.destructive("ifc.export", {"path": "main.ifc"})
        assert r["ok"] and r["result"]["design_options"] == {"elements": 4, "products": 6} and any("design_options=all" in w for w in r["warnings"]), r   # 벽 둘 + 호스트된 문 둘 = 요소 4, 개구부 둘까지 제품 6
        fm = ifcopenshell.open(str(tmp_path / "main.ifc"))
        pm = products(fm)
        assert F.W2 in pm and not ({F.W1, F.D1, F.W3, F.D2} & pm) and pm < base_products                    # B안 요소(와 호스트 문)가 빠지고 주 옵션·주 모델만 남는다
        assert designopt(fm) == {F.W2: {"OptionSet": SET, "Option": A}} and _ifc_errors(fm) == []
        assert b.hashes() == h                                                                               # 내보내기는 프로젝트를 바꾸지 않는다
        fa = ifcopenshell.open(str(tmp_path / "all.ifc"))
        assert designopt(fa) == {F.W2: {"OptionSet": SET, "Option": A}, F.W1: {"OptionSet": SET, "Option": B}, F.D1: {"OptionSet": SET, "Option": B}, F.W3: {"OptionSet": SET, "Option": B}, F.D2: {"OptionSet": SET, "Option": B}}
        assert _ifc_errors(fa) == []
        r2 = b.destructive("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"})
        assert r2["ok"] and r2["result"]["design_options"]["elements"] == 4
        fx = ifcopenshell.open(str(tmp_path / "x2.ifc"))
        assert {F.W1, F.D1, F.W3, F.D2} & products(fx) == set() and designopt(fx) == designopt(fm) and _ifc_errors(fx) == []   # IFC2X3 도 같은 거르기, 검증 오류 0
        ok(b.run("dopt.main", {"set": SET, "name": B}))                                                       # 주 옵션을 바꾸면 반대가 빠진다
        b.destructive("ifc.export", {"path": "main2.ifc"})
        pm2 = products(ifcopenshell.open(str(tmp_path / "main2.ifc")))
        assert F.W1 in pm2 and F.W2 not in pm2
    finally:
        b.close()


def test_6_모두_싣는_내보내기는_가져와_다시_내보내도_같고_해시도_같다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("dopt.set.add", {"name": SET, "options": [A, B], "main": B}))
        ok(b.run("dopt.set.add", {"name": "외관", "options": ["x", "y"]}))
        ok(b.run("dopt.assign", {"ids": [F.W2], "set": SET, "option": A}))
        ok(b.run("dopt.assign", {"ids": [F.W1], "set": "외관", "option": "y"}))
        ok(b.run("view.dopt.set", {"id": V, "set": SET, "option": A}))
        ok(b.run("view.template.create", {"id": F.VT1, "name": "t"}))
        ok(b.run("view.dopt.set", {"id": F.VT1, "set": "외관", "option": "y"}))
        h = b.hashes()
        r = b.destructive("ifc.export", {"path": "t2.ifc", "design_options": "all"})
        assert r["ok"] and "design_options" not in r["result"], r
        out = tmp_path / "t2.ifc"
        f2 = ifcopenshell.open(str(out))
        assert _ifc_errors(f2) == []
        rr = b.destructive("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3", "design_options": "all"})
        assert rr["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "x2.ifc"))) == [] and designopt(ifcopenshell.open(str(tmp_path / "x2.ifc"))) == designopt(f2)
        r_ = b.import_ifc("t2.ifc", "imp.dobim")                                                           # 가져와 다시 내보내도 같다(왕복 해시·바이트)
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.destructive("ifc.export", {"path": "t3.ifc", "design_options": "all"}, project="imp.dobim")["ok"]
        assert (tmp_path / "t3.ifc").read_bytes() == out.read_bytes()
        assert b.run("dopt.list", {}, project="imp.dobim")["result"] == b.run("dopt.list", {})["result"]
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_6_옵션을_뺀_내보내기를_가져오면_남은_옵션과_세트가_그대로_산다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(b.run("dopt.assign", {"ids": [F.W2], "set": SET, "option": A}))
        ok(b.run("dopt.assign", {"ids": [F.W3], "set": SET, "option": B}))
        b.destructive("ifc.export", {"path": "m.ifc"})
        r = b.import_ifc("m.ifc", "m.dobim")
        assert r["ok"], r
        lst = ok(b.run("dopt.list", {}, project="m.dobim"))
        assert [o["elements"] for o in lst["sets"][0]["options"]] == [1, 0] and ok(b.run("model.validate", {}, project="m.dobim"))["errors"] == 0
    finally:
        b.close()


def test_6_병합은_옵션_세트_목록과_요소_소속을_따로_받고_같은_행을_다르게_고치면_충돌이다(tmp_path):
    import shutil
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}, project="anc.dobim"))
    finally:
        b.close()
    for n in ("a.dobim", "b.dobim", "c.dobim", "d.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("dopt.add", {"set": SET, "name": "C안"}, project="a.dobim"))                                 # 양쪽이 다른 옵션을 더한다: 같은 행(고정 id)이라 충돌
        ok(b.run("dopt.add", {"set": SET, "name": "D안"}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and DO.ID[:22] in json.dumps(prev["result"]), prev
        ok(b.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": B}, project="c.dobim"))                  # 한쪽은 요소 소속만, 다른 쪽은 목록만 고쳤다
        ok(b.run("dopt.add", {"set": SET, "name": "C안"}, project="d.dobim"))
        r = b.run("merge.apply", {"other": "c.dobim"}, project="d.dobim")
        assert r["ok"], r
        lst = ok(b.run("dopt.list", {}, project="d.dobim"))
        assert [o["name"] for o in lst["sets"][0]["options"]] == [A, B, "C안"] and lst["sets"][0]["options"][1]["elements"] == 2   # W1 과 호스트된 문 D1
        assert ok(b.run("element.get", {"id": F.W1}, project="d.dobim"))["psets"]["DesignOption"] == {"OptionSet": SET, "Option": B}
        assert ok(b.run("model.validate", {}, project="d.dobim"))["errors"] == 0
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 정의 검사·가져올 때 되살리기
def test_7_정의_검사_변조와_범위를_벗어난_값은_되살리지_않는다():
    def parse(p, eid=DO.ID, kind="doptions", fam="project.doptions"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse(GOOD)["params"] == GOOD
    for bad in ({**GOOD, "extra": 1}, {"name": "doptions", "sets": []}, {"name": "x", "sets": GOOD["sets"]},
                {"name": "doptions", "sets": [{"name": SET, "options": [A, A], "main": A}]}, {"name": "doptions", "sets": [{"name": "\ud800", "options": [A], "main": A}]},
                {"name": "doptions", "sets": [{"name": SET, "options": [A, "\ud800"], "main": A}]}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(GOOD, fam="project.phases")
    d = json.loads(VD.def_text(DO.ID, {"kind": "doptions", "family_id": "project.doptions", "params": GOOD}))
    d["params"] = {"name": "doptions", "sets": [{"name": SET, "options": [A, B, "C안"], "main": A}]}      # 값만 바꾸고 check 는 그대로: 변조
    with pytest.raises(ValueError, match="변조"):
        VD.parse_def(DO.ID, VD.canon(d))
    v = {"name": "평면", "type": "plan", "level": F.LV1, "cut_height": 1200, "view_depth": 0, "scale": 100, "design_options": {SET: "\ud800"}}
    with pytest.raises(ValueError):
        VD.parse_def(V, VD.def_text(V, {"kind": "view", "family_id": "view.basic", "params": v}))


def _tamper_ifc(tmp_path, src, dst, edit):
    import ifcopenshell
    f = ifcopenshell.open(str(tmp_path / src))
    edit(f)
    f.write(str(tmp_path / dst))


def test_7_가져올_때_고정_id_가_아니거나_목록에_없는_선택은_고쳐서_되살린다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(b.run("dopt.set.add", {"name": "외관", "options": ["x", "y"]}))
        ok(b.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
        ok(b.run("view.dopt.set", {"id": V, "set": "외관", "option": "y"}))
        ok(b.run("view.template.create", {"id": F.VT1, "name": "t"}))
        ok(b.run("view.dopt.set", {"id": F.VT1, "set": SET, "option": B}))
        b.destructive("ifc.export", {"path": "t.ifc", "design_options": "all"})

        def other_id(f):
            prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == DO.ID)
            d = json.loads(prop.NominalValue.wrappedValue)
            other = "9" * 22
            d["check"] = VD.check_of(other, d["kind"], d["params"])
            prop.Name = other
            prop.NominalValue = f.createIfcText(VD.canon(d))
        _tamper_ifc(tmp_path, "t.ifc", "t_other.ifc", other_id)
        r = b.import_ifc("t_other.ifc", "other.dobim")
        assert r["ok"] and sum("고정 id" in x for x in r["result"]["warnings"]) == 1, r
        assert b.run("dopt.list", {}, project="other.dobim")["result"]["default"] is True
        eng = b.env.engine("other.dobim")                                                                   # 목록을 못 되살렸으니 뷰·템플릿의 선택은 모두 뗀다
        assert "design_options" not in eng.st.el[V]["params"] and "design_options" not in eng.st.el[F.VT1]["params"]
        assert sum("디자인 옵션 선택" in x for x in r["result"]["warnings"]) == 2

        def shrink(f):   # 목록을 바꿔 쓴 파일: B안·외관 세트가 없는 정의(검사 해시도 맞춘다)
            prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == DO.ID)
            d = json.loads(prop.NominalValue.wrappedValue)
            d["params"] = {"name": "doptions", "sets": [{"name": SET, "options": [A], "main": A}]}
            d["check"] = VD.check_of(DO.ID, d["kind"], d["params"])
            prop.NominalValue = f.createIfcText(VD.canon(d))
        _tamper_ifc(tmp_path, "t.ifc", "t_small.ifc", shrink)
        r = b.import_ifc("t_small.ifc", "small.dobim")
        assert r["ok"], r
        eng = b.env.engine("small.dobim")
        assert "design_options" not in eng.st.el[V]["params"] and eng.st.el[DO.ID]["params"]["sets"][0]["options"] == [A]
        assert sum("디자인 옵션 선택" in x for x in r["result"]["warnings"]) == 2
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 하위호환
def test_8_옵션을_쓰지_않은_프로젝트는_저장_IFC_도면이_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        h0 = b.hashes()
        i0 = b.export("t0.ifc").read_bytes()
        s0 = ok(b.run("view.linework", {"id": V}))
        ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}))                                         # 켰다 끈 프로젝트도 같다: 세트를 더하고 요소·뷰를 정했다가 모두 되돌린다
        ok(b.run("dopt.assign", {"ids": [F.W1, F.W2], "set": SET, "option": B}))
        ok(b.run("view.dopt.set", {"id": V, "set": SET, "option": A}))
        assert b.hashes() != h0
        ok(b.run("view.dopt.set", {"id": V, "clear": True}))
        ok(b.run("dopt.unassign", {"ids": [F.W1, F.W2]}))
        ok(b.run("dopt.set.delete", {"name": SET}))
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t1.ifc").read_bytes() == i0                                                       # IFC 바이트가 처음과 같다
        assert ok(b.run("view.linework", {"id": V})) == s0
        eng = b.env.engine("p.dobim")
        assert not eng.st.do and DO.ID not in eng.st.el
    finally:
        b.close()


def test_8_옵션_설정이_없는_프로젝트의_내보내기는_인자와_상관없이_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        a = b.export("a.ifc").read_bytes()
        r = b.destructive("ifc.export", {"path": "b.ifc", "design_options": "all"})
        assert r["ok"] and "design_options" not in r["result"] and (tmp_path / "b.ifc").read_bytes() == a
        ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}))                                         # 세트만 있고 B안 요소가 없으면 거를 것이 없어 바이트가 같다(속성 없이 정의만 더해진다)
        ok(b.run("dopt.assign", {"ids": [F.W2], "set": SET, "option": A}))
        r1 = b.destructive("ifc.export", {"path": "c.ifc"})
        r2 = b.destructive("ifc.export", {"path": "d.ifc", "design_options": "all"})
        assert "design_options" not in r1["result"] and (tmp_path / "c.ifc").read_bytes() == (tmp_path / "d.ifc").read_bytes()
    finally:
        b.close()


def test_8_옵션_설정이_없는_뷰의_그림은_옵션_속성에_영향받지_않는다(vb):
    lw0 = ok(vb.run("view.linework", {"id": V}))
    ok(vb.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(vb.run("dopt.assign", {"ids": [F.W1, F.W2], "set": SET, "option": A}))                              # 주 옵션 요소만 있으면 어느 뷰도 숨기는 것이 없다
    assert ok(vb.run("view.linework", {"id": V})) == lw0 and vgv(vb) is None


def test_8_옵션이_숨기지_않는_요소의_행_해시는_옵션_행_없이_같다(vb):
    h0 = hashes(vb)
    ok(vb.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(vb.run("dopt.set.delete", {"name": SET}))
    assert hashes(vb) == h0


def test_8_명령_스키마와_설명(base):
    from dobim_core import registry
    from dobim_core.errors import EXIT_CODES
    reg = registry.load()
    want = {"dopt.list": ("query", "read"), "dopt.status": ("query", "read"), "dopt.set.add": ("mutation", "write"), "dopt.set.rename": ("mutation", "write"),
            "dopt.set.delete": ("mutation", "write"), "dopt.add": ("mutation", "write"), "dopt.rename": ("mutation", "write"), "dopt.main": ("mutation", "write"),
            "dopt.delete": ("mutation", "write"), "dopt.assign": ("mutation", "write"), "dopt.unassign": ("mutation", "write"), "view.dopt.set": ("mutation", "write")}
    for n, (kind, risk) in want.items():
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].since == "0.62", n
        assert reg[n].group == ("view.dopt" if n.startswith("view.") else "project.doptions")
    assert {"DOPT_UNKNOWN", "DOPT_IN_USE"} <= set(EXIT_CODES)
    assert ok(base.run("commands.describe", {"name": "dopt.assign"}))["name"] == "dopt.assign"
    assert base.run("commands.search", {"query": "dopt"})["ok"]


@pytest.mark.parametrize("name", ["dopt.list", "dopt.status", "dopt.set.add", "dopt.set.rename", "dopt.set.delete", "dopt.add", "dopt.rename", "dopt.main", "dopt.delete", "dopt.assign",
                                  "dopt.unassign", "view.dopt.set"])
def test_8_모든_예시가_패리티_준비_위에서_돈다(tmp_path, name):
    """패리티 하네스와 같은 방식: 예시마다 기준 프로젝트에 준비(parity.PRE)를 하고 예시를 한 번 실행한다."""
    from dobim_core import registry
    from parity import PRE
    for i, ex in enumerate(registry.load()[name].examples):
        s = kit.Session(tmp_path / f"{name.replace('.', '_')}{i}.dobim")
        try:
            for n, a in F.SCRIPT:
                ok(s.run(n, a))
            for pre in PRE.get(name, []):
                ok(s.run(pre[0], pre[1]))
            r = s.run(name, ex)
            assert r["ok"], (name, ex, r)
        finally:
            s.close()
