# SPDX-License-Identifier: MPL-2.0
"""W2 예순 번째 PR(VIEW-22: 위상(단계) 기초, baseline.md 119절).

1. 재현(이전 동작): 위상이 없어 철거할 요소와 새로 지을 요소가 도면에서 같은 선으로 그려졌다. 위상 설정이 없는 뷰는 지금도 위상 속성을 무시하고 이전과 같다
2. 순수 규칙: 판정표(기존·신설·철거·미래·이미 철거)·위상 필터·정규형·고정 id(phases.py)
3. 명령: phase.list·add·rename·delete·set·work.set·status, view.phase.set(오류 코드 PHASE_ORDER·PHASE_UNKNOWN·PHASE_IN_USE), 되돌리기·다시 하기
4. 새 요소의 생성 위상: 위상이 둘 이상일 때 *.create·*.place 가 마지막(또는 기준) 위상을 표시하고 첫 위상·기본 프로젝트는 표시하지 않는다
5. 도면: 기존 회색·철거 파선·신설 그대로·필터로 숨김, 기존 VG·필터 재정의와의 우선순위, 평면·입면, 증분 == 전체
6. 저장·재열기·IFC(속성셋 Phasing 은 위상 정보가 있을 때만)·가져오기 왕복·IFC4·IFC2X3 검증·외래 요소
7. 정의 검사·가져올 때 되살리기 규칙·병합
8. 하위호환: 위상을 건드리지 않은(또는 되돌린) 프로젝트의 저장·IFC·도면·해시가 같다
합성 데이터만 쓴다."""
import json
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import phases as PH
from dobim_core import viewdefs as VD
from dobim_core import viewphase as PHV
from dobim_core import viewvg as VG

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

V = F.V1
NW = "1" + "0" * 20 + "9"      # 새로 짓는 벽
NW2 = "1" + "0" * 20 + "8"
NW3 = "1" + "0" * 20 + "7"
ELEV = F.V2
RED = "#c00000"
MARK = (PH.P_CREATED, PH.P_DEMOLISHED)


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


def wall(s, eid, y):
    """y 높이의 가로 벽 하나(기준 건물 밖)."""
    return ok(s.run("wall.create", {"id": eid, "level": F.LV1, "axis": [0, y, 3000, y], "thickness": 200, "height": 3000}))


@pytest.fixture
def vb(base):
    """기준 프로젝트 + 평면 뷰 + 남측 입면."""
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("view.create", {"id": ELEV, "name": "남측 입면", "type": "elevation", "dir": "S"}))
    return base


def three(s):
    """위상 목록 [기존, 신설, 철거]: 기본 위상의 이름을 바꾸고 둘을 더한다(이전 요소는 모두 첫 위상 = 기존)."""
    ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(s.run("phase.add", {"name": "신설"}))
    ok(s.run("phase.add", {"name": "철거"}))


@pytest.fixture
def ph(vb):
    """위상 3개 + 새 벽 NW 는 신설 위상에서 신설 + W2 는 신설 위상에서 철거 + 평면 뷰는 신설 위상·전체 보기."""
    three(vb)
    ok(vb.run("phase.work.set", {"phase": "신설"}))
    wall(vb, NW, 5000)
    ok(vb.run("phase.set", {"ids": [F.W2], "demolished": "신설"}))
    ok(vb.run("view.phase.set", {"id": V, "phase": "신설", "filter": "all"}))
    return vb


def vgv(s, view=V):
    s.eng.sync()
    return s.eng.g.q(VG.vg_view, view, False)


def ref(s):
    """캐시 없는 기준 그래프(지금 메모리 상태를 바로 읽는다)."""
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def ovr(s, kind, eid, view=V):
    s.eng.sync()
    return s.eng.g.q(VG.el_override, view, kind, eid)


def item_ids(vgd) -> set:
    return {it[1] for it in vgd[3]}


def length(it) -> float:
    return ((it[7] - it[5]) ** 2 + (it[8] - it[6]) ** 2) ** 0.5


def svg_of(s, name="a.svg", view=V):
    assert destructive(s, "view.export", {"id": view, "path": name, "overwrite": True})["ok"]
    return (s.path.parent / name).read_text(encoding="utf-8")


def marks(s) -> dict:
    return s.eng.ifc.prop_map(PH.PSET, MARK)


def created_of(s, eid):
    return ok(s.run("element.get", {"id": eid}))["psets"].get("Phasing", {}).get("PhaseCreated")


def phasing(f):
    """IFC 파일의 Phasing 속성셋 -> {요소 GlobalId: {속성: 값}}."""
    out = {}
    for rel in f.by_type("IfcRelDefinesByProperties"):
        ps = rel.RelatingPropertyDefinition
        if ps.is_a("IfcPropertySet") and ps.Name == "Phasing":
            vals = {p.Name: p.NominalValue.wrappedValue for p in ps.HasProperties}
            for o in rel.RelatedObjects:
                out[o.GlobalId] = vals
    return out


def names_of(s) -> list:
    return [p["name"] for p in ok(s.run("phase.list", {}))["phases"]]


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_위상이_없던_때는_철거할_벽과_새_벽이_같은_선으로_그려졌다(vb):
    base_svg = svg_of(vb, "t0.svg")
    assert vgv(vb) is None                                                                          # 위상·재정의 설정이 없는 뷰는 원래 경로(바이트 불변)
    three(vb)
    ok(vb.run("phase.set", {"ids": [F.W2], "demolished": "신설"}))
    assert svg_of(vb, "t1.svg") == base_svg                                                         # 위상 속성이 있어도 위상 설정이 없는 뷰는 이전과 같이 그린다
    ok(vb.run("view.phase.set", {"id": V, "phase": "신설"}))
    assert svg_of(vb, "t2.svg") != base_svg and vgv(vb) is not None                                 # 뷰에 위상을 정해야 기존·철거가 달라 보인다
    ok(vb.run("view.phase.set", {"id": V, "clear": True}))
    assert svg_of(vb, "t3.svg") == base_svg                                                         # 지우면 처음과 같다


def test_1_재현_위상_명령이_없던_때의_요소는_위상_속성도_위상_행도_없다(vb):
    assert not vb.eng.st.by_kind.get("phases") and PH.ID not in vb.eng.st.el and not vb.eng.st.ph
    assert marks(vb) == {}
    assert ok(vb.run("element.get", {"id": F.W1}))["psets"].get("Phasing") is None


# ---------------------------------------------------------------- 2. 순수 규칙
@pytest.mark.parametrize("c,d,v,want", [
    (0, None, 0, "new"), (0, None, 1, "existing"), (0, None, 2, "existing"),                         # 첫 위상에서 짓고 철거 없음
    (1, None, 0, "future"), (1, None, 1, "new"), (1, None, 2, "existing"),                          # 둘째 위상에서 지음
    (0, 1, 0, "new"), (0, 1, 1, "demolished"), (0, 1, 2, "gone"),                                   # 둘째 위상에서 철거
    (1, 1, 0, "future"), (1, 1, 1, "temporary"), (1, 1, 2, "gone"),                                # 같은 위상에서 짓고 헐면 임시(W2 일흔한 번째 PR 전에는 철거로 보았다)
    (0, 0, 0, "temporary"), (0, 0, 1, "gone"), (2, 2, 2, "temporary"), (2, None, 1, "future"),
])
def test_2_판정표(c, d, v, want):
    assert PH.classify(c, d, v) == want


def test_2_이름으로_판정하고_모르는_이름은_첫_위상과_철거_없음이다():
    n = ("기존", "신설", "철거")
    assert PH.status(n, None, None, 1) == "existing" and PH.status(n, "신설", None, 1) == "new" and PH.status(n, "신설", "신설", 1) == "temporary"
    assert PH.status(n, "없는 이름", "없는 이름", 1) == "existing"                                       # 외래 파일의 모르는 이름
    assert PH.status(n, 7, 3, 2) == "existing"                                                       # 글이 아닌 값도 모르는 이름이다
    assert PH.view_index(n, None) == 2 and PH.view_index(n, "기존") == 0 and PH.view_index(n, "없음") == 2


def test_2_위상_필터는_네_가지이고_미래와_이미_철거는_어디서도_안_보인다():
    assert PH.FILTERS == ("all", "new", "existing_new", "demolition")
    assert PH.FILTER_SHOWS["all"] == {"existing", "new", "demolished", "temporary"} and PH.FILTER_SHOWS["new"] == {"new"}   # 임시는 전체 보기에서만 보인다(W2 일흔한 번째 PR)
    assert PH.FILTER_SHOWS["existing_new"] == {"existing", "new"} and PH.FILTER_SHOWS["demolition"] == {"existing", "demolished"}
    assert all(not ({"future", "gone"} & s) for s in PH.FILTER_SHOWS.values())
    assert set(PH.STATUSES) == {"existing", "new", "demolished", "temporary", "future", "gone"}
    assert PH.STYLE == {"existing": {"color": "#808080"}, "demolished": {"dash": True}, "temporary": {"dash": True}}


def test_2_행_검사는_정규형만_받는다():
    good = {"name": "phases", "names": ["기존", "신설"]}
    assert PH.params_error(good) is None and K.row_params_error("phases", good) is None
    for bad in ({**good, "extra": 1}, {"name": "x", "names": ["a"]}, {"name": "phases"}, {"name": "phases", "names": []}, {"name": "phases", "names": ["a", "a"]},
                {"name": "phases", "names": [""]}, {"name": "phases", "names": [PH.DEFAULT]},                                                    # 기본 목록은 저장하지 않는다
                {**good, "work_view": "x"}, {**good, "work_phase": "없음"}, {**good, "work_view": F.V1, "work_phase": "기존"},
                {"name": "phases", "names": [f"p{i}" for i in range(PH.NAMES_MAX + 1)]}, {"name": "phases", "names": ["x" * 65]}, {"name": "phases", "names": "기존"}):
        assert PH.params_error(bad) is not None, bad
    assert PH.params_error({**good, "work_phase": "신설"}) is None and PH.params_error({**good, "work_view": F.V1}) is None
    assert PH.params_error({"name": "phases", "names": [PH.DEFAULT], "work_phase": PH.DEFAULT}) is None   # 기본 목록이어도 기준이 있으면 행이 있다
    assert PH.params_of([PH.DEFAULT]) is None and PH.params_of(["기존"]) == {"name": "phases", "names": ["기존"]}
    assert PH.params_of(["a", "b"], work_phase="b") == {"name": "phases", "names": ["a", "b"], "work_phase": "b"}
    assert PH.params_of(["a", "b"], work_view=F.V1, work_phase="b") == {"name": "phases", "names": ["a", "b"], "work_view": F.V1}   # 둘 다 주면 뷰가 이긴다


def test_2_고정_id는_commands_det_id_와_같고_22자_id다():
    assert PH.ID == C._det_id("phases", "project") and K.id_ok(PH.ID)
    assert PH.view_keys_error({"phase": "x", "phase_filter": "new"}) is None
    # 뷰의 phase_filter 는 내장 필터 이름이거나 프로젝트의 사용자 필터 이름이라(W2 일흔두 번째 PR) 행 검사는 글인지만 본다(없는 이름은 명령이 PHASE_FILTER_UNKNOWN 으로 거절한다)
    assert PH.view_keys_error({"phase": ""}) is not None and PH.view_keys_error({"phase_filter": ""}) is not None and PH.view_keys_error({"phase_filter": 3}) is not None


def test_2_종류_표와_정의_왕복_표가_맞다():
    assert "phases" in K.NON_IFC_KINDS and "phases" in VD.DEF_KINDS and VD.FAMILY_ID["phases"] == "project.phases" and not K.ELEMENT_KINDS["phases"].ifc
    assert K.ELEMENT_KINDS["phases"].refs == (("work_view", "id", None),) and K.ELEMENT_KINDS["phases"].ref_kinds == (("work_view", ("view",)),)
    for t in ("plan", "section", "elevation", "site"):
        assert {"phase", "phase_filter"} <= set(K.VIEW_OPTIONAL[t])
    assert not ({"phase", "phase_filter"} & (set(K.VIEW_OPTIONAL["legend"]) | set(K.VIEW_OPTIONAL["drafting"])))   # 모델을 그리지 않는 뷰에는 없다
    assert K.EFFECTS["pset"].keys(["pset", "x", "Phasing", "PhaseCreated", None, "a"]) == {("pset", "x"), ("phasing",)}
    assert K.EFFECTS["pset"].keys(["pset", "x", "Pset_WallCommon", "FireRating", None, "a"]) == {("pset", "x")}


# ---------------------------------------------------------------- 3. 명령
def test_3_기본_목록과_더하기_이름_바꾸기(vb):
    r = ok(vb.run("phase.list", {}))
    assert r["default"] is True and r["id"] is None and [p["name"] for p in r["phases"]] == ["신설"] and r["new"] == {"phase": "신설", "source": "last", "view": None}
    assert r["elements"] == {"phaseable": 5, "marked_created": 0, "first_phase_implicit": 5, "unknown_names": 0}
    assert [f["name"] for f in r["filters"]] == ["all", "new", "existing_new", "demolition"] and r["filters"][3]["shows"] == ["existing", "demolished"]
    h0 = hashes(vb)
    a = ok(vb.run("phase.add", {"name": "증축"}))
    assert a == {"name": "증축", "index": 1, "phases": ["신설", "증축"]} and vb.eng.st.ph == {PH.ID}
    assert hashes(vb) != h0
    err(vb.run("phase.add", {"name": "증축"}))                                                       # 이미 있는 이름
    r2 = ok(vb.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    assert r2 == {"changed": True, "phases": ["기존", "증축"], "elements": 0, "views": 0}
    assert ok(vb.run("phase.rename", {"name": "기존", "new_name": "기존"}))["changed"] is False
    err(vb.run("phase.rename", {"name": "기존", "new_name": "증축"}))                                  # 다른 위상과 같은 이름
    e = err(vb.run("phase.rename", {"name": "없음", "new_name": "x"}), "PHASE_UNKNOWN")
    assert e["details"]["phases"] == ["기존", "증축"] and e["details"]["phase"] == "없음"
    for i in range(PH.NAMES_MAX - 2):
        ok(vb.run("phase.add", {"name": f"p{i}"}))
    err(vb.run("phase.add", {"name": "넘침"}))                                                       # 20개까지


def test_3_지우기는_쓰는_곳이_없을_때만이고_첫_위상은_못_지운다(vb):
    h0 = hashes(vb)
    three(vb)
    err(vb.run("phase.delete", {"name": "기존"}), "PHASE_IN_USE")                                    # 첫 위상: 위상 속성이 없는 요소가 모두 속한다
    err(vb.run("phase.delete", {"name": "없음"}), "PHASE_UNKNOWN")
    ok(vb.run("phase.set", {"ids": [F.W1], "created": "신설"}))
    e = err(vb.run("phase.delete", {"name": "신설"}), "PHASE_IN_USE")                                # 생성 위상으로 쓰는 요소가 있다
    assert e["details"]["created"] == 1 and e["details"]["demolished"] == 0 and e["details"]["sample"] == [F.W1]
    ok(vb.run("phase.set", {"ids": [F.W1], "unset": ["created"]}))
    ok(vb.run("phase.set", {"ids": [F.W2], "demolished": "철거"}))
    assert err(vb.run("phase.delete", {"name": "철거"}), "PHASE_IN_USE")["details"]["demolished"] == 1   # 철거 위상으로 쓴다
    ok(vb.run("phase.set", {"ids": [F.W2], "unset": ["demolished"]}))
    ok(vb.run("view.phase.set", {"id": V, "phase": "철거"}))
    assert err(vb.run("phase.delete", {"name": "철거"}), "PHASE_IN_USE")["details"]["views"] == 1      # 뷰가 쓴다
    ok(vb.run("view.phase.set", {"id": V, "clear": True}))
    ok(vb.run("phase.work.set", {"phase": "철거"}))
    assert err(vb.run("phase.delete", {"name": "철거"}), "PHASE_IN_USE")["details"]["work"] is True   # 새 요소 기준이 쓴다
    ok(vb.run("phase.work.set", {"reset": True}))
    assert ok(vb.run("phase.delete", {"name": "철거"}))["phases"] == ["기존", "신설"]
    ok(vb.run("phase.delete", {"name": "신설"}))
    ok(vb.run("phase.rename", {"name": "기존", "new_name": "신설"}))                                  # 기본 이름의 위상 하나로 돌아오면 행이 없다
    assert PH.ID not in vb.eng.st.el and hashes(vb) == h0                                           # 저장 해시가 처음과 같다


def test_3_요소_위상_정하기와_순서_검사(vb):
    three(vb)
    r = ok(vb.run("phase.set", {"ids": [F.W1, F.W2, F.W1], "created": "신설"}))                       # 같은 id 는 한 번만
    assert r == {"changed": [F.W1, F.W2], "unchanged": 0}
    assert ok(vb.run("phase.set", {"ids": [F.W1], "created": "신설"})) == {"changed": [], "unchanged": 1}   # 같은 값
    ok(vb.run("phase.set", {"ids": [F.W1], "demolished": "신설"}))                                    # 같은 위상에서 짓고 헐기: 허용
    e = err(vb.run("phase.set", {"ids": [F.W1], "demolished": "기존"}), "PHASE_ORDER")                # 철거가 생성보다 앞
    assert e["details"] == {"element": F.W1, "created": "신설", "demolished": "기존"}
    err(vb.run("phase.set", {"ids": [F.W3], "created": "철거", "demolished": "신설"}), "PHASE_ORDER")  # 둘을 함께 줘도 검사한다
    assert ok(vb.run("phase.set", {"ids": [F.W3], "created": "철거", "demolished": "철거"}))["changed"] == [F.W3]
    err(vb.run("phase.set", {"ids": [F.W1], "created": "철거"}), "PHASE_ORDER")                        # 생성만 늦춰도 기존 철거보다 뒤가 되면 거절
    assert ok(vb.run("phase.set", {"ids": [F.W3], "created": "신설"}))["changed"] == [F.W3]            # 앞당기는 것은 된다
    err(vb.run("phase.set", {"ids": [F.D1], "created": "없는 위상"}), "PHASE_UNKNOWN")
    err(vb.run("phase.set", {"ids": [F.D1], "demolished": "없는 위상"}), "PHASE_UNKNOWN")
    err(vb.run("phase.set", {"ids": [F.LV1], "created": "신설"}))                                     # 레벨은 위상이 없다
    err(vb.run("phase.set", {"ids": ["9" * 22], "created": "신설"}), "NOT_FOUND")
    for bad in ({"ids": [F.W1]}, {"ids": [F.W1], "created": "신설", "unset": ["created"]}, {"ids": []}, {"ids": [F.W1], "created": None}):
        assert vb.run("phase.set", bad)["error"]["code"] == "SCHEMA_INVALID"
    assert ok(vb.run("element.get", {"id": F.W1}))["psets"]["Phasing"] == {"PhaseCreated": "신설", "PhaseDemolished": "신설"}
    ok(vb.run("phase.set", {"ids": [F.W1], "unset": ["created", "demolished"]}))
    assert ok(vb.run("element.get", {"id": F.W1}))["psets"].get("Phasing") is None                  # 둘 다 지우면 속성셋도 없다
    h = hashes(vb)
    assert ok(vb.run("phase.set", {"ids": [F.W1], "unset": ["created"]}))["changed"] == []          # 이미 없다
    assert hashes(vb) == h


def test_3_위상_속성은_pset_set_으로_써도_같은_검사를_거친다(vb):
    three(vb)
    ok(vb.run("pset.set", {"id": F.W1, "pset": "Phasing", "prop": "PhaseCreated", "value": "신설"}))
    err(vb.run("pset.set", {"id": F.W1, "pset": "Phasing", "prop": "PhaseDemolished", "value": "기존"}), "PHASE_ORDER")
    err(vb.run("pset.set", {"id": F.W1, "pset": "Phasing", "prop": "PhaseDemolished", "value": "엉뚱"}), "PHASE_UNKNOWN")
    err(vb.run("pset.set", {"id": F.W1, "pset": "Phasing", "prop": "PhaseCreated", "value": 3}), "PHASE_UNKNOWN")   # 글이 아닌 값
    assert ok(vb.run("element.get", {"id": F.W1}))["psets"]["Phasing"] == {"PhaseCreated": "신설"}             # 거절한 쓰기는 아무것도 바꾸지 않았다
    r = vb.run("pset.set_many", {"ids": [F.W2, F.W3], "pset": "Phasing", "prop": "PhaseDemolished", "value": "철거"})
    assert r["ok"], r
    ok(vb.run("pset.set", {"id": F.W2, "pset": "Phasing", "prop": "PhaseCreated", "value": "철거"}))        # 철거 위상과 같은 생성 위상은 된다
    err(vb.run("pset.set", {"id": F.W2, "pset": "Phasing", "prop": "PhaseDemolished", "value": "신설"}), "PHASE_ORDER")   # 생성(철거)이 철거(신설)보다 뒤가 된다
    ok(vb.run("pset.delete", {"id": F.W2, "pset": "Phasing", "prop": "PhaseCreated"}))                      # 지우면 첫 위상으로 돌아간다(검사 통과)
    ok(vb.run("pset.delete", {"id": F.W2, "pset": "Phasing", "prop": "PhaseDemolished"}))
    assert ok(vb.run("element.get", {"id": F.W2}))["psets"].get("Phasing") is None


def test_3_뷰_위상_설정과_종속_뷰(vb):
    three(vb)
    r = ok(vb.run("view.phase.set", {"id": V, "phase": "신설"}))
    assert r == {"id": V, "phase": "신설", "filter": None, "active": True}
    assert ok(vb.run("view.phase.set", {"id": V, "filter": "demolition"})) == {"id": V, "phase": "신설", "filter": "demolition", "active": True}
    assert vb.eng.st.el[V]["params"]["phase"] == "신설" and vb.eng.st.el[V]["params"]["phase_filter"] == "demolition"
    err(vb.run("view.phase.set", {"id": V, "phase": "없는 위상"}), "PHASE_UNKNOWN")
    err(vb.run("view.phase.set", {"id": F.W1, "phase": "신설"}), "NOT_FOUND")
    for bad in ({"id": V}, {"id": V, "clear": True, "phase": "신설"}):
        assert vb.run("view.phase.set", bad)["error"]["code"] == "SCHEMA_INVALID"
    err(vb.run("view.phase.set", {"id": V, "filter": "bad"}), "PHASE_FILTER_UNKNOWN")   # 내장 필터도 사용자 필터도 아닌 이름(W2 일흔두 번째 PR: 이전에는 스키마 오류)
    assert vb.eng.st.el[V]["params"]["phase_filter"] == "demolition"                    # 거절한 호출은 아무것도 바꾸지 않았다
    ok(vb.run("view.legend", {"id": F.VL1, "name": "창호 범례", "content": "symbols"}))
    err(vb.run("view.phase.set", {"id": F.VL1, "phase": "신설"}))                                       # 모델을 그리지 않는 뷰
    # 종속 뷰는 부모의 위상 설정을 따른다(부모에서만 고친다)
    ok(vb.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-1000, -1000, 3500, 5000], "new_id": F.VX1}))
    assert vb.eng.st.el[F.VX1]["params"]["phase"] == "신설"
    ok(vb.run("view.phase.set", {"id": V, "phase": "철거", "filter": "new"}))
    assert (vb.eng.st.el[F.VX1]["params"]["phase"], vb.eng.st.el[F.VX1]["params"]["phase_filter"]) == ("철거", "new")
    err(vb.run("view.phase.set", {"id": F.VX1, "phase": "기존"}))
    ok(vb.run("view.phase.set", {"id": V, "clear": True}))
    assert "phase" not in vb.eng.st.el[F.VX1]["params"] and "phase_filter" not in vb.eng.st.el[F.VX1]["params"]
    ok(vb.run("view.phase.set", {"id": V, "phase": "철거"}))
    ok(vb.run("phase.rename", {"name": "철거", "new_name": "해체"}))                                   # 이름을 바꾸면 부모·종속 뷰의 이름이 함께 바뀐다
    assert vb.eng.st.el[V]["params"]["phase"] == "해체" and vb.eng.st.el[F.VX1]["params"]["phase"] == "해체"
    assert ok(vb.run("phase.list", {}))["phases"][2]["views"] == 2


def test_3_이름_바꾸기는_요소_속성과_기준도_함께_바꾸고_되돌리면_모두_돌아온다(vb):
    three(vb)
    ok(vb.run("phase.set", {"ids": [F.W1, F.D1], "created": "신설"}))
    ok(vb.run("phase.set", {"ids": [F.W2], "created": "신설", "demolished": "철거"}))
    ok(vb.run("phase.work.set", {"phase": "신설"}))
    ok(vb.run("view.phase.set", {"id": V, "phase": "신설"}))
    h = hashes(vb)
    r = ok(vb.run("phase.rename", {"name": "신설", "new_name": "증축"}))
    assert r["elements"] == 3 and r["views"] == 1
    assert ok(vb.run("element.get", {"id": F.W2}))["psets"]["Phasing"] == {"PhaseCreated": "증축", "PhaseDemolished": "철거"}
    assert vb.eng.st.el[PH.ID]["params"]["work_phase"] == "증축" and vb.eng.st.el[V]["params"]["phase"] == "증축"
    assert ok(vb.run("phase.list", {}))["new"] == {"phase": "증축", "source": "phase", "view": None}
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h and ok(vb.run("element.get", {"id": F.W2}))["psets"]["Phasing"]["PhaseCreated"] == "신설"
    ok(vb.run("history.redo", {}))
    assert vb.eng.st.el[V]["params"]["phase"] == "증축"


def test_3_작업_기준은_뷰_이름_기본_중_하나이다(vb):
    three(vb)
    assert ok(vb.run("phase.work.set", {"phase": "신설"})) == {"phase": "신설", "source": "phase", "view": None}
    assert ok(vb.run("phase.work.set", {"view": V})) == {"phase": "철거", "source": "view", "view": V}      # 위상을 정하지 않은 뷰는 마지막 위상
    ok(vb.run("view.phase.set", {"id": V, "phase": "기존"}))
    assert ok(vb.run("phase.list", {}))["new"] == {"phase": "기존", "source": "view", "view": V}
    assert vb.eng.st.el[PH.ID]["params"]["work_view"] == V and "work_phase" not in vb.eng.st.el[PH.ID]["params"]    # 둘 중 하나만 저장한다
    assert ok(vb.run("phase.work.set", {"reset": True})) == {"phase": "철거", "source": "last", "view": None}
    assert "work_view" not in vb.eng.st.el[PH.ID]["params"]
    err(vb.run("phase.work.set", {"phase": "없음"}), "PHASE_UNKNOWN")
    err(vb.run("phase.work.set", {"view": F.W1}), "NOT_FOUND")
    for bad in ({}, {"view": V, "phase": "신설"}, {"reset": True, "phase": "신설"}):
        assert vb.run("phase.work.set", bad)["error"]["code"] == "SCHEMA_INVALID"
    ok(vb.run("view.legend", {"id": F.VL1, "name": "창호 범례", "content": "symbols"}))
    err(vb.run("phase.work.set", {"view": F.VL1}))
    ok(vb.run("phase.work.set", {"phase": "기존"}))
    ok(vb.run("phase.work.set", {"reset": True}))
    h0 = hashes(vb)
    ok(vb.run("history.undo", {}))
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h0


def test_3_기준_뷰를_지우면_없는_것으로_보고_마지막_위상을_쓴다(vb):
    three(vb)
    ok(vb.run("phase.work.set", {"view": V}))
    ok(vb.run("view.phase.set", {"id": V, "phase": "신설"}))
    ok(vb.run("view.delete", {"id": V}))
    assert ok(vb.run("phase.list", {}))["new"] == {"phase": "철거", "source": "last", "view": None}
    wall(vb, NW, 5000)
    assert created_of(vb, NW) == "철거"


def test_3_되돌리기와_다시_하기와_dry_run(vb):
    h0 = hashes(vb)
    ok(vb.run("phase.add", {"name": "증축"}))
    h1 = hashes(vb)
    ok(vb.run("phase.set", {"ids": [F.W1], "created": "증축"}))
    h2 = hashes(vb)
    assert h2 != h1
    assert vb.run("phase.set", {"ids": [F.W2], "created": "증축"}, dry_run=True)["ok"] and hashes(vb) == h2   # dry-run 은 아무것도 남기지 않는다
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h1 and marks(vb) == {}
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and not vb.eng.st.ph and PH.ID not in vb.eng.st.el
    ok(vb.run("history.redo", {}))
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h2 and vb.eng.st.ph == {PH.ID}


def test_3_status_는_뷰_기준_개수와_요소별_판정을_준다(ph):
    r = ok(ph.run("phase.status", {"view": V, "ids": [F.W1, F.W2, NW, F.D1]}))
    assert (r["phase"], r["phase_index"], r["phase_source"], r["filter"], r["filter_source"], r["active"]) == ("신설", 1, "view", "all", "view", True)
    assert r["counts"] == {"existing": 4, "new": 1, "demolished": 1, "future": 0, "gone": 0} and r["shown"] == 6 and r["hidden"] == 0
    got = {i["id"]: (i["status"], i["created"], i["demolished"], i["shown"]) for i in r["items"]}
    assert got == {F.W1: ("existing", None, None, True), F.W2: ("demolished", None, "신설", True), NW: ("new", "신설", None, True), F.D1: ("existing", None, None, True)}
    ok(ph.run("view.phase.set", {"id": V, "phase": "철거", "filter": "new"}))                         # 철거 위상의 뷰: 신설이던 NW 도 기존, W2 는 이미 철거
    r = ok(ph.run("phase.status", {"view": V}))
    assert r["counts"] == {"existing": 5, "new": 0, "demolished": 0, "future": 0, "gone": 1} and r["shown"] == 0 and r["hidden"] == 6 and "items" not in r
    ok(ph.run("view.phase.set", {"id": V, "phase": "기존"}))                                           # 첫 위상의 뷰: 신설에서 지은 NW 는 미래
    r = ok(ph.run("phase.status", {"view": V}))
    assert r["counts"] == {"existing": 0, "new": 5, "demolished": 0, "future": 1, "gone": 0}
    ok(ph.run("view.phase.set", {"id": V, "clear": True}))
    r = ok(ph.run("phase.status", {"view": V}))                                                       # 설정 없는 뷰: 판정만 해 본다(마지막 위상·전체 보기)
    assert r["active"] is False and r["phase"] == "철거" and r["filter"] == "all" and r["phase_source"] == "last" and r["filter_source"] == "default"
    err(ph.run("phase.status", {"view": F.W1}), "NOT_FOUND")
    err(ph.run("phase.status", {"view": V, "ids": ["9" * 22]}), "NOT_FOUND")


# ---------------------------------------------------------------- 4. 새 요소의 생성 위상
def test_4_위상이_둘_이상이면_새_요소는_마지막_위상을_받는다(vb):
    three(vb)
    wall(vb, NW, 5000)
    assert created_of(vb, NW) == "철거" and created_of(vb, F.W1) is None                              # 이전 요소는 표시 없음 = 첫 위상
    door = "2" + "0" * 20 + "9"
    ok(vb.run("door.place", {"id": door, "host": NW, "offset": 500, "width": 900, "height": 2100}))
    assert created_of(vb, door) == "철거"
    ok(vb.run("phase.work.set", {"phase": "신설"}))
    ok(vb.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200}))
    assert created_of(vb, F.S1) == "신설"
    ok(vb.run("view.phase.set", {"id": V, "phase": "기존"}))
    ok(vb.run("phase.work.set", {"view": V}))
    wall(vb, NW2, 6000)
    assert created_of(vb, NW2) is None                                                                # 뷰의 위상이 첫 위상이면 표시하지 않는다(첫 위상 = 표시 없음)
    ok(vb.run("view.phase.set", {"id": V, "phase": "신설"}))
    wall(vb, NW3, 7000)
    assert created_of(vb, NW3) == "신설"                                                              # 뷰가 가진 위상을 따라간다
    ok(vb.run("view.phase.set", {"id": V, "clear": True}))
    wall(vb, "1" + "0" * 20 + "6", 8000)
    assert created_of(vb, "1" + "0" * 20 + "6") == "철거"                                              # 뷰에 위상이 없으면 마지막 위상


def test_4_기본_프로젝트와_위상이_하나뿐인_프로젝트와_첫_위상_기준은_표시하지_않는다(vb):
    wall(vb, NW, 5000)
    assert created_of(vb, NW) is None and marks(vb) == {}
    ok(vb.run("phase.rename", {"name": "신설", "new_name": "기존"}))                                    # 위상 하나(이름만 다르다)
    wall(vb, NW2, 6000)
    assert created_of(vb, NW2) is None
    ok(vb.run("phase.add", {"name": "신설"}))
    ok(vb.run("phase.work.set", {"phase": "기존"}))                                                    # 기준이 첫 위상이면 표시 없음
    wall(vb, NW3, 7000)
    assert created_of(vb, NW3) is None and marks(vb) == {}


def test_4_새_요소_표시는_되돌리기와_함께_사라지고_복사와_분할_같은_파생_요소는_표시하지_않는다(vb):
    three(vb)
    h0 = hashes(vb)
    wall(vb, NW, 5000)
    assert hashes(vb) != h0
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and marks(vb) == {}                                                       # 표시도 같은 트랜잭션이라 함께 되돌아간다
    ok(vb.run("history.redo", {}))
    assert created_of(vb, NW) == "철거"
    assert vb.run("wall.create", {"id": NW2, "level": F.LV1, "axis": [0, 6000, 3000, 6000], "thickness": 200, "height": 3000}, dry_run=True)["ok"]
    assert NW2 not in vb.eng.st.el and marks(vb).keys() == {NW}
    ok(vb.run("wall.split", {"id": F.W3, "at": 1000, "new_id": NW2}))                                  # 분할로 생긴 조각은 원본을 따른다(표시 없음 = 첫 위상)
    assert created_of(vb, NW2) is None and created_of(vb, F.W3) is None
    ok(vb.run("phase.set", {"ids": [NW], "created": "신설"}))
    ok(vb.run("element.copy", {"ids": [NW], "dx": 0, "dy": 2000, "new_ids": [NW3]}))                   # 복사는 원본의 속성(위상)을 그대로 가져온다
    assert created_of(vb, NW3) == "신설"


def test_4_패밀리_인스턴스도_새_요소_표시를_받고_위상이_없는_종류는_받지_않는다(vb):
    three(vb)
    ok(vb.run("phase.work.set", {"phase": "신설"}))
    fam = "0" * 21 + "1"
    ok(vb.run("family.place", {"id": fam, "family": "door.single", "values": {"swing": "R"}, "host": F.W3, "offset": 1500}))
    assert created_of(vb, fam) == "신설"
    ok(vb.run("level.create", {"id": "3" + "0" * 20 + "7", "name": "3F", "elevation": 6600}))         # 레벨은 위상이 없다
    assert marks(vb).keys() == {fam}


# ---------------------------------------------------------------- 5. 도면
def test_5_기존은_회색_철거는_파선_신설은_그대로(ph):
    d = vgv(ph)
    assert d is not None and d[5] == {"hidden": 0, "styled": 5}                                         # 기존 4 + 철거 1 이 재정의를 받는다(신설은 아니다)
    assert ovr(ph, "wall", F.W1) == (("color", "#808080"),) and ovr(ph, "door", F.D1) == (("color", "#808080"),)
    assert ovr(ph, "wall", F.W2) == (("dash", True),) and ovr(ph, "wall", NW) is None
    assert item_ids(d) == {F.W1, F.W3, F.D1, F.D2, F.W2}                                                # 신설 벽은 재정의 항목이 없고 보통 선으로 남는다
    gray = [it for it in d[3] if it[1] == F.W1 and it[0] == "line"]
    assert gray and all(it[4] == "#808080" for it in gray)
    fills = [it for it in d[3] if it[0] == "fill" and it[1] == F.W1]                                     # 절단면 채움도 회색으로 옮겨진다
    assert fills and all(it[3] == "#808080" for it in fills)
    sc = ph.eng.st.el[V]["params"]["scale"]
    dash = [it for it in d[3] if it[1] == F.W2]
    assert len(dash) > 5 and all(it[0] == "line" and it[2] == "VG" for it in dash)                       # 파선 마디로 나뉜 실선 조각(채움 항목이 없다)
    assert all(length(it) <= 3.0 * sc + 1e-6 for it in dash)                                             # 마디 길이는 용지 3mm × 축척
    assert {it[4] for it in dash} <= {"#000000", "#333333", "#555555"} and len(d[0]) > 0                 # 철거 요소는 색을 바꾸지 않고, 신설 벽 선분은 보통 선분에 남는다


def test_5_파선_마디는_원래_외곽선_위에_있고_서로_겹치지_않으며_사이가_비어_있다(ph):
    d = vgv(ph)
    dash = [it for it in d[3] if it[1] == F.W2 and it[0] == "line"]
    assert all(5900 - 1e-6 <= min(it[5], it[7]) and max(it[5], it[7]) <= 6100 + 1e-6 for it in dash)     # W2(x=6000, 두께 200)의 윤곽 안에만 있다
    side = sorted((min(it[6], it[8]), max(it[6], it[8])) for it in dash if abs(it[5] - 5900) < 1e-6 and abs(it[7] - 5900) < 1e-6)   # 안쪽 변(x=5900)의 마디
    assert len(side) >= 3 and all(side[i + 1][0] >= side[i][1] - 1e-6 for i in range(len(side) - 1))
    assert all(side[i + 1][0] - side[i][1] > 1.0 for i in range(len(side) - 1))                            # 마디 사이는 빈틈이다(이어 그리지 않는다)


@pytest.mark.parametrize("flt,hidden_ids,shown_ids", [
    ("all", set(), {F.W1, F.W2, F.W3, F.D1, F.D2, NW}),
    ("new", {F.W1, F.W2, F.W3, F.D1, F.D2}, {NW}),
    ("existing_new", {F.W2}, {F.W1, F.W3, F.D1, F.D2, NW}),
    ("demolition", {NW}, {F.W1, F.W2, F.W3, F.D1, F.D2}),
])
def test_5_위상_필터가_거른다(ph, flt, hidden_ids, shown_ids):
    ok(ph.run("view.phase.set", {"id": V, "filter": flt}))

    def kind(e):
        return "door" if e in (F.D1, F.D2) else "wall"
    for e in hidden_ids:
        assert ovr(ph, kind(e), e) == (("hidden", True),), e
    for e in shown_ids:
        assert not dict(ovr(ph, kind(e), e) or ()).get("hidden"), e
    d = vgv(ph)
    assert d[5]["hidden"] == len(hidden_ids) and not (item_ids(d) & hidden_ids)
    r = ok(ph.run("phase.status", {"view": V}))
    assert r["hidden"] == len(hidden_ids) and r["shown"] == len(shown_ids)


def test_5_미래_요소와_이미_철거한_요소는_필터와_상관없이_숨긴다(ph):
    ok(ph.run("view.phase.set", {"id": V, "phase": "기존", "filter": "all"}))                          # 첫 위상: NW(신설에서 지음)는 미래
    assert ovr(ph, "wall", NW) == (("hidden", True),)
    ok(ph.run("view.phase.set", {"id": V, "phase": "철거", "filter": "all"}))                          # 철거 위상: W2(신설에서 철거)는 이미 철거했다
    assert ovr(ph, "wall", F.W2) == (("hidden", True),) and ovr(ph, "wall", NW) == (("color", "#808080"),)
    assert vgv(ph)[5]["hidden"] == 1


def test_5_우선순위는_위상_기본_재정의_범주_재정의_필터_재정의_순이고_위상_숨김은_되살릴_수_없다(ph):
    assert ovr(ph, "wall", F.W1) == (("color", "#808080"),)
    ok(ph.run("view.vg.set", {"id": V, "category": "wall", "color": RED}))                              # 범주 재정의가 위상의 회색을 이긴다
    assert ovr(ph, "wall", F.W1) == (("color", RED),) and ovr(ph, "wall", NW) == (("color", RED),)
    assert ovr(ph, "wall", F.W2) == (("color", RED), ("dash", True))                                   # 파선은 위상만 만든다: 색만 사용자 재정의를 따른다
    ok(ph.run("view.filter.set", {"id": V, "name": "두꺼운 벽", "cats": ["wall"], "rules": [{"field": "thickness", "op": "ge", "value": "100"}], "color": "#0050c0", "cut_weight": 0.7}))
    assert ovr(ph, "wall", F.W1) == (("color", "#0050c0"), ("cut_weight", 0.7))                         # 필터 재정의가 범주·위상을 이긴다
    ok(ph.run("view.vg.set", {"id": V, "category": "door", "hidden": True}))
    assert dict(ovr(ph, "door", F.D1)).get("hidden") is True                                            # 사용자가 숨긴 범주는 위상이 보여도 숨는다
    ok(ph.run("view.filter.delete", {"id": V, "name": "두꺼운 벽"}))
    ok(ph.run("view.vg.set", {"id": V, "category": "wall", "clear": True}))
    ok(ph.run("view.vg.set", {"id": V, "category": "door", "clear": True}))
    ok(ph.run("view.phase.set", {"id": V, "filter": "new"}))
    ok(ph.run("view.vg.set", {"id": V, "category": "wall", "color": RED, "halftone": True}))
    assert ovr(ph, "wall", F.W1) == (("hidden", True),)                                                 # 위상 필터가 숨긴 요소는 어떤 재정의로도 되살릴 수 없다
    ok(ph.run("view.filter.set", {"id": V, "name": "전부", "cats": ["wall"], "rules": [], "color": "#00aa00"}))
    assert ovr(ph, "wall", F.W1) == (("hidden", True),) and ovr(ph, "wall", NW) == (("color", "#00aa00"), ("halftone", True))


def test_5_위상_설정만_있는_뷰도_재정의가_걸린_뷰이고_템플릿과_무관하다(ph):
    assert vgv(ph) is not None and "vg" not in ph.eng.st.el[V]["params"]
    ok(ph.run("view.template.create", {"id": F.VT1, "name": "평면 템플릿", "scale": 100}))
    ok(ph.run("view.template.apply", {"view": V, "template": F.VT1}))                                  # 템플릿을 따라도 뷰 자신의 위상 설정은 그대로다
    assert ph.eng.st.el[V]["params"]["phase"] == "신설" and vgv(ph) is not None and ovr(ph, "wall", F.W2) == (("dash", True),)
    ok(ph.run("view.template.apply", {"view": V, "template": None}))
    assert ph.eng.st.el[V]["params"]["phase"] == "신설"


def test_5_입면에도_걸린다(ph):
    ok(ph.run("view.phase.set", {"id": ELEV, "phase": "신설", "filter": "existing_new"}))
    d = vgv(ph, ELEV)
    assert d is not None and d[5]["hidden"] >= 1                                                       # 철거 벽이 숨는다
    assert ovr(ph, "wall", F.W2, ELEV) == (("hidden", True),) and ovr(ph, "wall", F.W1, ELEV) == (("color", "#808080"),)
    ok(ph.run("view.phase.set", {"id": ELEV, "filter": "demolition"}))
    d = vgv(ph, ELEV)
    dash = [it for it in d[3] if it[1] == F.W2 and it[0] == "line"]
    sc = ph.eng.st.el[ELEV]["params"]["scale"]
    assert dash and all(length(it) <= 3.0 * sc + 1e-6 for it in dash)
    assert "<svg" in svg_of(ph, "e.svg", ELEV)


def test_5_내보내기는_같은_입력이면_같은_바이트이고_모든_형식이_위상을_따른다(ph):
    a = svg_of(ph, "a.svg")
    assert a == svg_of(ph, "b.svg")
    ok(ph.run("view.phase.set", {"id": V, "filter": "new"}))
    assert len(svg_of(ph, "n.svg")) < len(a)                                                            # 신설만 보면 선이 줄어든다
    for ext in ("dxf", "pdf", "png"):
        assert destructive(ph, "view.export", {"id": V, "path": f"x.{ext}", "overwrite": True})["ok"], ext
    ok(ph.run("view.phase.set", {"id": V, "filter": "all"}))
    assert destructive(ph, "view.export", {"id": V, "path": "y.dxf", "overwrite": True})["ok"]
    y = (ph.path.parent / "y.dxf").read_bytes().decode("utf-8", "replace")
    x = (ph.path.parent / "x.dxf").read_bytes().decode("utf-8", "replace")
    assert y.count("VG") > x.count("VG")                                                                # 재정의 항목은 VG 층으로 나간다(신설만 보면 줄어든다)


def test_5_증분_그래프와_전체_계산이_같다(ph):
    def snap(s):
        s.eng.sync()
        a, b = s.eng.g.q(VG.vg_view, V, False), VG.vg_view(ref(s), V, False)
        assert a == b
        return a
    snap(ph)
    ok(ph.run("phase.set", {"ids": [F.W1], "demolished": "철거"}))
    d1 = snap(ph)
    ok(ph.run("phase.set", {"ids": [F.W3], "created": "철거"}))
    snap(ph)
    ok(ph.run("view.phase.set", {"id": V, "filter": "existing_new"}))
    snap(ph)
    ok(ph.run("phase.rename", {"name": "신설", "new_name": "증축"}))
    snap(ph)
    ok(ph.run("history.undo", {}))
    snap(ph)
    ok(ph.run("wall.set", {"id": F.W1, "thickness": 250}))
    assert snap(ph) != d1
    ok(ph.run("element.delete", {"id": NW}))
    snap(ph)
    ok(ph.run("phase.add", {"name": "끝"}))                                                             # 목록이 바뀌면 마지막 위상에 기대는 값도 바뀐다
    snap(ph)
    assert PHV.phase_names(ref(ph)) == tuple(names_of(ph))


def test_5_뷰를_지우면_위상_질의_노드도_치워진다(ph):
    vgv(ph)
    assert any(k[0] is PHV.view_phase and k[1] == V for k in ph.eng.g.nodes)
    ok(ph.run("view.delete", {"id": V}))
    ph.eng.sync()
    ph.eng._touch_pending()
    assert not any(k[0] is PHV.view_phase and k[1] == V for k in ph.eng.g.nodes)


# ---------------------------------------------------------------- 6. 저장·IFC·가져오기
def test_6_저장하고_다시_열어도_위상이_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        three(s)
        ok(s.run("phase.work.set", {"phase": "신설"}))
        wall(s, NW, 5000)
        ok(s.run("phase.set", {"ids": [F.W2], "demolished": "신설"}))
        ok(s.run("view.phase.set", {"id": V, "phase": "신설", "filter": "existing_new"}))
        h = hashes(s)
        lst = ok(s.run("phase.list", {}))
        st = ok(s.run("phase.status", {"view": V}))
        data = vgv(s)
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and ok(s.run("phase.list", {})) == lst and ok(s.run("phase.status", {"view": V})) == st
        assert vgv(s) == data and s.eng.st.ph == {PH.ID}
        assert ok(s.run("model.validate", {}))["errors"] == 0
        ok(s.run("history.undo", {}))                                                                      # 다시 연 뒤에도 되돌리기가 된다
        assert hashes(s) != h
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


def test_6_IFC_는_위상_정보가_있을_때만_속성셋을_싣는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        f0 = ifcopenshell.open(str(b.export("t0.ifc")))
        assert phasing(f0) == {} and not [p for p in f0.by_type("IfcPropertySet") if p.Name == "Phasing"] and _defs(f0, "phases") == {}   # 위상을 안 쓰면 아무것도 싣지 않는다
        ok(b.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(b.run("phase.add", {"name": "신설"}))
        f1 = ifcopenshell.open(str(b.export("t1.ifc")))
        assert phasing(f1) == {}                                                                          # 목록만 있고 요소 위상이 없으면 속성셋은 없다
        defs = _defs(f1, "phases")
        assert list(defs) == [PH.ID] and defs[PH.ID]["family_id"] == "project.phases" and defs[PH.ID]["params"] == {"name": "phases", "names": ["기존", "신설"]}
        ok(b.run("phase.set", {"ids": [F.W2], "created": "기존", "demolished": "신설"}))
        ok(b.run("phase.set", {"ids": [F.D1], "created": "신설"}))
        h = b.hashes()
        out = b.export("t2.ifc")
        f2 = ifcopenshell.open(str(out))
        assert phasing(f2) == {F.W2: {"PhaseCreated": "기존", "PhaseDemolished": "신설"}, F.D1: {"PhaseCreated": "신설"}}   # 위상이 있는 요소만
        assert _ifc_errors(f2) == []                                                                       # IFC4 검증 오류 0
        r = b.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"}, confirm=r["error"]["details"]["confirm_token"])["ok"]
        fx = ifcopenshell.open(str(tmp_path / "x2.ifc"))
        assert phasing(fx) == phasing(f2) and _ifc_errors(fx) == []                                        # IFC2X3 도 같은 속성셋, 검증 오류 0
        r_ = b.import_ifc("t2.ifc", "imp.dobim")                                                           # 가져와 다시 내보내도 같다(왕복 해시·바이트)
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.export("t3.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert b.run("phase.list", {}, project="imp.dobim")["result"] == b.run("phase.list", {})["result"]
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_6_외래_요소도_위상을_가진다(tmp_path):
    import ifcopenshell
    import ifc2x3_samples as S23
    S23.write(tmp_path / "ext.ifc", "mm")
    b = S.Bench(tmp_path)
    try:
        r = b.import_ifc("ext.ifc", "q.dobim")
        assert r["ok"], r
        walls = [i for i in b.ids_of("foreign", "q.dobim") if b.run("element.get", {"id": i}, project="q.dobim")["result"]["ifc_class"].startswith("IfcWall")]
        assert walls
        w = walls[0]
        ok(b.run("phase.add", {"name": "증축"}, project="q.dobim"))
        ok(b.run("phase.set", {"ids": [w], "demolished": "증축"}, project="q.dobim"))                       # 외래 요소의 속성(위상)은 편집할 수 있다
        assert ok(b.run("element.get", {"id": w}, project="q.dobim"))["psets"]["Phasing"] == {"PhaseDemolished": "증축"}
        ok(b.run("phase.set", {"ids": [w], "created": "신설"}, project="q.dobim"))
        h = b.hashes("q.dobim")
        f = ifcopenshell.open(str(b.export("e.ifc", "q.dobim")))
        assert phasing(f)[w] == {"PhaseCreated": "신설", "PhaseDemolished": "증축"}                          # 외래 요소의 속성셋도 내보낸다
        ok(b.run("history.undo", {}, project="q.dobim"))
        assert b.hashes("q.dobim") != h
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 정의 검사·가져오기·병합
def test_7_정의_검사_변조와_범위를_벗어난_값은_되살리지_않는다():
    good = {"name": "phases", "names": ["기존", "신설"]}

    def parse(p, eid=PH.ID, kind="phases", fam="project.phases"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse(good)["params"] == good
    for bad in ({**good, "extra": 1}, {"name": "phases", "names": ["x"] * 2}, {"name": "phases", "names": [PH.DEFAULT]}, {**good, "work_phase": "없음"}, {"name": "x", "names": ["a", "b"]},
                {"name": "phases", "names": ["\ud800", "b"]}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(good, fam="project.units")
    d = json.loads(VD.def_text(PH.ID, {"kind": "phases", "family_id": "project.phases", "params": good}))
    d["params"] = {"name": "phases", "names": ["기존", "증축"]}                                              # 값만 바꾸고 check 는 그대로: 변조
    with pytest.raises(ValueError, match="변조"):
        VD.parse_def(PH.ID, VD.canon(d))
    v = {"name": "평면", "type": "plan", "level": F.LV1, "cut_height": 1200, "view_depth": 0, "scale": 100, "phase": "신설", "phase_filter": "new"}
    assert K.row_params_error("view", v) is None
    assert K.row_params_error("view", {**v, "phase_filter": ""}) is not None and K.row_params_error("view", {**v, "phase": ""}) is not None   # 필터 이름은 글이기만 하면 된다(사용자 필터, W2 일흔두 번째 PR): 없는 이름은 명령·가져오기가 거른다
    assert K.row_params_error("view", {"name": "범례", "type": "legend", "legend": "symbols", "scale": 100, "phase": "신설"}) is not None


def _tamper_ifc(tmp_path, src, dst, edit):
    import ifcopenshell
    f = ifcopenshell.open(str(tmp_path / src))
    edit(f)
    f.write(str(tmp_path / dst))


def test_7_가져올_때_고정_id_가_아니거나_기준_뷰가_없으면_고쳐서_되살린다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        three(b)
        ok(b.run("phase.work.set", {"view": V}))
        ok(b.run("view.phase.set", {"id": V, "phase": "철거", "filter": "new"}))
        b.export("t.ifc")

        def other_id(f):
            prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == PH.ID)
            d = json.loads(prop.NominalValue.wrappedValue)
            other = "9" * 22
            d["check"] = VD.check_of(other, d["kind"], d["params"])
            prop.Name = other
            prop.NominalValue = f.createIfcText(VD.canon(d))
        _tamper_ifc(tmp_path, "t.ifc", "t_other.ifc", other_id)
        r = b.import_ifc("t_other.ifc", "other.dobim")
        assert r["ok"] and sum("고정 id" in x for x in r["result"]["warnings"]) == 1, r
        assert b.run("phase.list", {}, project="other.dobim")["result"]["default"] is True
        eng = b.env.engine("other.dobim")                                                                   # 뷰의 phase 이름은 되살린 목록(기본)에 없으므로 그 키만 떼고(경고) 뷰는 그대로 되살린다
        assert "phase" not in eng.st.el[V]["params"] and eng.st.el[V]["params"]["phase_filter"] == "new"
        assert any("위상 이름이 위상 목록에 없어" in x for x in r["result"]["warnings"])

        def drop_view(f):   # 기준 뷰 정의를 못 읽게 한 파일(속성 이름이 정의 id 와 달라 검사 해시가 맞지 않는다)
            next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == V).Name = "8" * 22
        _tamper_ifc(tmp_path, "t.ifc", "t_noview.ifc", drop_view)
        r = b.import_ifc("t_noview.ifc", "noview.dobim")
        assert r["ok"], r
        eng = b.env.engine("noview.dobim")
        assert eng.st.el[PH.ID]["params"] == {"name": "phases", "names": ["기존", "신설", "철거"]} and any("기준 뷰를 되살리지 못해" in x for x in r["result"]["warnings"])
        assert b.run("phase.list", {}, project="noview.dobim")["result"]["new"]["source"] == "last"
    finally:
        b.close()


def test_7_병합은_위상_목록과_요소_위상을_따로_받고_같은_행을_다르게_고치면_충돌이다(tmp_path):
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
        ok(b.run("phase.add", {"name": "철거"}, project="a.dobim"))                                         # 양쪽이 다른 위상을 더한다: 같은 행(고정 id)이라 충돌
        ok(b.run("phase.add", {"name": "증축"}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and PH.ID[:22] in json.dumps(prev["result"]), prev
        ok(b.run("phase.set", {"ids": [F.W1], "demolished": "신설"}, project="c.dobim"))                    # 한쪽은 요소 위상만, 다른 쪽은 목록만 고쳤다
        ok(b.run("phase.add", {"name": "철거"}, project="d.dobim"))
        r = b.run("merge.apply", {"other": "c.dobim"}, project="d.dobim")
        assert r["ok"], r
        lst = ok(b.run("phase.list", {}, project="d.dobim"))
        assert [p["name"] for p in lst["phases"]] == ["신설", "철거"] and lst["phases"][0]["demolished"] == 1
        assert ok(b.run("element.get", {"id": F.W1}, project="d.dobim"))["psets"]["Phasing"] == {"PhaseDemolished": "신설"}
        assert ok(b.run("model.validate", {}, project="d.dobim"))["errors"] == 0
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 하위호환
def test_8_위상을_쓰지_않은_프로젝트는_저장_IFC_도면이_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        h0 = b.hashes()
        i0 = b.export("t0.ifc").read_bytes()
        s0 = ok(b.run("view.linework", {"id": V}))
        ok(b.run("phase.rename", {"name": "신설", "new_name": "기존"}))                                     # 켰다 끈 프로젝트도 같다: 위상을 더하고 요소 위상을 정했다가 모두 되돌린다
        ok(b.run("phase.add", {"name": "신설"}))
        ok(b.run("phase.set", {"ids": [F.W1, F.W2], "created": "신설", "demolished": "신설"}))
        ok(b.run("view.phase.set", {"id": V, "phase": "신설", "filter": "new"}))
        assert b.hashes() != h0
        ok(b.run("view.phase.set", {"id": V, "clear": True}))
        ok(b.run("phase.set", {"ids": [F.W1, F.W2], "unset": ["created", "demolished"]}))
        ok(b.run("phase.delete", {"name": "신설"}))
        ok(b.run("phase.rename", {"name": "기존", "new_name": "신설"}))
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t1.ifc").read_bytes() == i0                                                       # IFC 바이트가 처음과 같다
        assert ok(b.run("view.linework", {"id": V})) == s0
        eng = b.env.engine("p.dobim")
        assert not eng.st.ph and PH.ID not in eng.st.el
    finally:
        b.close()


def test_8_위상_설정이_없는_뷰의_그림은_위상_속성에_영향받지_않는다(vb):
    lw0 = ok(vb.run("view.linework", {"id": V}))
    three(vb)
    ok(vb.run("phase.set", {"ids": [F.W1], "demolished": "신설"}))
    ok(vb.run("phase.set", {"ids": [F.W2, F.D1], "created": "신설"}))
    assert ok(vb.run("view.linework", {"id": V})) == lw0 and vgv(vb) is None


def test_8_명령_스키마와_설명(base):
    from dobim_core import registry
    from dobim_core.errors import EXIT_CODES
    reg = registry.load()
    want = {"phase.list": ("query", "read"), "phase.status": ("query", "read"), "phase.add": ("mutation", "write"), "phase.rename": ("mutation", "write"),
            "phase.delete": ("mutation", "write"), "phase.set": ("mutation", "write"), "phase.work.set": ("mutation", "write"), "view.phase.set": ("mutation", "write")}
    for n, (kind, risk) in want.items():
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].since == "0.60", n
        assert reg[n].group == ("view.phase" if n.startswith("view.") else "project.phases")
    assert {"PHASE_ORDER", "PHASE_UNKNOWN", "PHASE_IN_USE"} <= set(EXIT_CODES)
    assert ok(base.run("commands.describe", {"name": "phase.set"}))["name"] == "phase.set"
    assert base.run("commands.search", {"query": "phase"})["ok"]


@pytest.mark.parametrize("name", ["phase.list", "phase.status", "phase.add", "phase.rename", "phase.delete", "phase.set", "phase.work.set", "view.phase.set"])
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
