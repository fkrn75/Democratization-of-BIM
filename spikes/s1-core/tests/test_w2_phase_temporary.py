# SPDX-License-Identifier: MPL-2.0
"""W2 일흔한 번째 PR 기능 1(위상 phase_status 의 "임시" 상태, baseline.md 130절).

같은 위상에서 짓고 헐리는 요소(생성 위상 = 철거 위상 = 뷰 위상)는 이전에는 "철거"로 판정돼 철거 물량·철거 표시 필터·파선에 섞였다(129.8).
Revit 의 Temporary 처럼 별도 상태 "임시"(temporary)로 나눈다. 규약: 전체 보기(all)에서만 보이고(철거와 같은 파선) 신설만·기존+신설·철거 표시에서는 숨는다.
일람표는 phase_status 값 "임시", 철거만(demolished)은 임시를 세지 않고 임시만(temporary) 필터가 더해진다. phase.status 의 counts 는 임시가 있을 때만 temporary 키를 낸다.
1. 재현·판정  2. 위상 필터별 보임·그래픽  3. 일람표 값·필터·공사 전후 비교  4. 하위호환(임시가 없으면 이전과 같다)  5. 주석·증분 == 전체
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import annot as AN
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import viewvg as VG

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
WE, WN, WD, WT, WF, WO = (kit.mkid("1", n) for n in (991, 992, 993, 994, 995, 996))   # 기존(속성 없음) · 신설 · 철거(신설에서) · 임시(신설에서 짓고 헐림) · 미래 임시(추후) · 기존에서 짓고 헐림(신설에서는 이미 철거)
DT, DE = kit.mkid("2", 991), kit.mkid("2", 992)                                        # 임시 벽 WT 의 문(속성 없음: 호스트를 따른다) · 기존 벽 WE 의 문
VP, VE = kit.mkid("4", 991), kit.mkid("4", 992)
WALL = {"level": LV, "thickness": 200, "height": 3000}
FILTERS = ("all", "new", "existing_new", "demolition")
# 신설 위상에서 본 상태
WANT = {WE: "existing", WN: "new", WD: "demolished", WT: "temporary", WF: "future", WO: "gone"}


def ok(r):
    assert r["ok"], r
    return r["result"]


def mk(path, temp=True):
    """위상 [기존, 신설, 추후]. temp=False 면 임시 요소(WT·WF·WO)의 철거 위상을 지워 임시가 없는 프로젝트를 만든다."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, y in ((WE, 0), (WN, 4000), (WD, 8000), (WT, 12000), (WF, 16000), (WO, 20000)):
        ok(s.run("wall.create", {"id": w, "axis": [0, y, 6000, y], **WALL}))
    ok(s.run("door.place", {"id": DT, "host": WT, "offset": 1500, "width": 900, "height": 2100}))
    ok(s.run("door.place", {"id": DE, "host": WE, "offset": 1500, "width": 900, "height": 2100}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.add", {"name": P2}))
    ok(s.run("phase.set", {"ids": [WN], "created": P1}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [WT], "created": P1, "demolished": P1}))
    ok(s.run("phase.set", {"ids": [WF], "created": P2, "demolished": P2}))
    ok(s.run("phase.set", {"ids": [WO], "created": P0, "demolished": P0}))
    if not temp:
        ok(s.run("phase.set", {"ids": [WT], "unset": ["demolished"]}))
        ok(s.run("phase.set", {"ids": [WF], "unset": ["demolished"]}))
        ok(s.run("phase.set", {"ids": [WO], "demolished": P1}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.create", {"id": VE, "name": "북측", "type": "elevation", "dir": "N", "scale": 100}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "all"}))
    ok(s.run("view.phase.set", {"id": VE, "phase": P1, "filter": "all"}))
    s.eng.sync()
    return s


def flt(s, name):
    for v in (VP, VE):   # 평면·입면 두 뷰에 같은 필터를 건다
        ok(s.run("view.phase.set", {"id": v, "phase": P1, "filter": name}))
    s.eng.sync()


def status(s, ids=None, view=VP):
    return ok(s.run("phase.status", {"view": view, **({"ids": ids} if ids is not None else {})}))


def shown_walls(s, v=VP):
    s.eng.sync()
    return {t[1] for t in s.eng.g.q(VG.shown_scene, v) if t[0] == "wall"}


def table(s, **kw):
    return ok(s.run("schedule.table", {"category": "walls", "fields": ["id", "phase_status"], **kw}))


def ids_of(s, **kw):
    return {r[0] for r in table(s, **kw)["items"]}


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


# ---------------------------------------------------------------- 1. 재현·판정
def test_1_재현_같은_위상에서_짓고_헐린_벽은_임시로_판정된다(tmp_path):
    """이전: WT 는 철거(demolished)로 판정돼 WD(철거)와 섞였다."""
    s = mk(tmp_path / "a.dobim")
    items = {i["id"]: i for i in status(s, [WE, WN, WD, WT, WF, WO, DT, DE])["items"]}
    assert {w: items[w]["status"] for w in WANT} == WANT
    assert items[DT]["status"] == "temporary" and items[DT]["follows"] == WT                 # 위상 속성이 없는 문은 호스트(임시 벽)의 판정을 따른다
    assert items[DE]["status"] == "existing"
    s.close()


def test_1_판정표는_생성_철거_뷰_위상이_모두_같을_때만_임시다():
    for c in (0, 1, 2):
        assert PH.classify(c, c, c) == "temporary"
        assert PH.classify(c, c, c + 1) == "gone" and PH.classify(c + 1, c + 1, c) == "future"   # 같은 위상에서 지은 것도 다른 위상의 뷰에서는 미래·이미 철거
    assert PH.classify(0, 1, 1) == "demolished" and PH.classify(1, 2, 1) == "new" and PH.classify(0, 2, 1) == "existing"
    assert "temporary" in PH.STATUSES and PH.STYLE["temporary"] == PH.STYLE["demolished"] == {"dash": True}


def test_1_counts_에_임시가_있을_때만_temporary_키가_생긴다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = status(s)
    assert r["counts"]["temporary"] == 2 and r["counts"]["demolished"] == 1                    # WT·DT / WD
    assert r["counts"]["existing"] == 2 and r["counts"]["new"] == 1 and r["counts"]["future"] == 1 and r["counts"]["gone"] == 1   # WE·DE / WN / WF / WO
    assert r["shown"] == 6 and r["hidden"] == 2                                                # all: 기존 2 + 신설 1 + 철거 1 + 임시 2 = 6, 미래·이미 철거 2
    s.close()


def test_1_위상_이름_바꾸기와_순서_검사는_같다(tmp_path):
    """임시는 생성 = 철거 위상이 허용된 이전 규약(PHASE_ORDER 는 철거가 생성보다 앞일 때만) 위에서 나온다."""
    s = mk(tmp_path / "a.dobim")
    r = s.run("phase.set", {"ids": [WT], "created": P1, "demolished": P0})
    assert not r["ok"] and r["error"]["code"] == "PHASE_ORDER", r
    ok(s.run("phase.rename", {"name": P1, "new_name": "공사"}))
    assert status(s, [WT])["items"][0]["status"] == "temporary"                                  # 이름이 바뀌어도 같은 위상이라 그대로
    s.close()


# ---------------------------------------------------------------- 2. 필터별 보임·그래픽
@pytest.mark.parametrize("name,hidden_temp", [("all", False), ("new", True), ("existing_new", True), ("demolition", True)])
def test_2_임시는_전체_보기에서만_보인다(tmp_path, name, hidden_temp):
    s = mk(tmp_path / "a.dobim")
    flt(s, name)
    got = shown_walls(s)
    assert (WT not in got) == hidden_temp
    assert WF not in got and WO not in got                                                       # 미래·이미 철거는 어느 필터에서도 안 보인다
    items = {i["id"]: i for i in status(s, [WT, DT])["items"]}
    assert items[WT]["shown"] == (not hidden_temp) and items[DT]["shown"] == (not hidden_temp)
    s.close()


def test_2_필터마다_보이는_벽_전체(tmp_path):
    s = mk(tmp_path / "a.dobim")
    want = {"all": {WE, WN, WD, WT}, "new": {WN}, "existing_new": {WE, WN}, "demolition": {WE, WD}}
    for name, w in want.items():
        flt(s, name)
        assert shown_walls(s) == w, name
        assert shown_walls(s, VE) == w, name                                                       # 입면 뷰도 같다(같은 설정)
    s.close()


def test_2_전체_보기의_그래픽은_철거와_같은_파선이고_다른_필터는_숨긴다(tmp_path):
    """임시가 철거와 같은 파선이라 전체 보기의 그림은 이전(철거로 판정)과 같다."""
    s = mk(tmp_path / "a.dobim")
    g = s.eng.g
    assert g.q(VG.el_override, VP, "wall", WT) == g.q(VG.el_override, VP, "wall", WD) == (("dash", True),)
    assert g.q(VG.el_override, VP, "wall", WE) == (("color", "#808080"),) and g.q(VG.el_override, VP, "wall", WN) is None
    flt(s, "demolition")
    assert s.eng.g.q(VG.el_override, VP, "wall", WT) == (("hidden", True),) and s.eng.g.q(VG.el_override, VP, "wall", WD) == (("dash", True),)
    s.close()


# ---------------------------------------------------------------- 3. 일람표
def test_3_일람표_phase_status_값과_필터(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got = {r[0]: r[1] for r in table(s, phase=P1)["items"]}
    assert got == {WE: "기존", WN: "신설", WD: "철거", WT: "임시"}                                 # all: 미래·이미 철거는 빠진다
    want = {"all": {WE, WN, WD, WT}, "new": {WN}, "existing_new": {WE, WN}, "demolition": {WE, WD}, "existing": {WE}, "demolished": {WD}, "temporary": {WT}}
    for name, w in want.items():
        assert ids_of(s, phase=P1, phase_filter=name) == w, name
    t = table(s)                                                                                  # 위상 인자 없음: 기준 = 마지막 위상(추후), 아무것도 빼지 않는다
    assert {r[0]: r[1] for r in t["items"]} == {WE: "기존", WN: "기존", WD: "이전 철거", WT: "이전 철거", WF: "임시", WO: "이전 철거"}
    s.close()


def test_3_문은_호스트를_따라_임시로_센다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    t = ok(s.run("schedule.table", {"category": "doors", "fields": ["id", "phase_status"], "phase": P1}))
    assert {r[0]: r[1] for r in t["items"]} == {DT: "임시", DE: "기존"}
    t = ok(s.run("schedule.table", {"category": "doors", "fields": ["id"], "phase": P1, "phase_filter": "demolished"}))
    assert t["items"] == []                                                                       # 임시 벽의 문은 철거 물량이 아니다
    s.close()


def test_3_상태_열로_그룹_합계에_임시_소계가_따로_난다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    t = table(s, fields=["phase_status", "area", "count"], group_by=["phase_status"], itemize=False, phase=P1)
    assert {r[0]: r[2] for r in t["items"]} == {"기존": 1, "신설": 1, "철거": 1, "임시": 1}
    t = table(s, filters=[{"field": "phase_status", "op": "eq", "value": "임시"}], phase=P1)
    assert [r[0] for r in t["items"]] == [WT]
    s.close()


def test_3_뷰를_주면_그_뷰의_필터를_따른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    for name, w in (("all", {WE, WN, WD, WT}), ("demolition", {WE, WD}), ("new", {WN})):
        flt(s, name)
        assert ids_of(s, view=VP) == w, name
    s.close()


def test_3_공사_전후_비교는_임시를_전에도_후에도_세지_않는다(tmp_path):
    """before = 기존 + 철거(공사 전), after = 기존 + 신설(공사 후). 같은 위상에서 짓고 헐린 임시 벽은 어느 쪽에도 들지 않는다(이전에는 철거라 공사 전에 들었다)."""
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("schedule.compare", {"by": "phases", "phase": P1, "table": {"category": "walls", "fields": ["phase_status", "area", "count"], "group_by": ["phase_status"], "itemize": False, "units": "m"}}))
    assert r["before"]["totals"]["count"] == 2 and r["after"]["totals"]["count"] == 2                 # before = WE + WD, after = WE + WN
    assert [x["state"] for x in r["states"]] == ["existing", "demolished", "new", "temporary"]          # 임시가 있으면 상태 항목이 더해진다(W2 일흔두 번째 PR: 이전에는 세 개, 임시는 필터 temporary 로 따로 셌다)
    assert {x["state"]: x["matched"] for x in r["states"]} == {"existing": 1, "demolished": 1, "new": 1, "temporary": 1}
    s.close()


# ---------------------------------------------------------------- 4. 하위호환
def test_4_임시가_없는_프로젝트의_응답은_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", temp=False)
    r = status(s)
    assert list(r["counts"]) == ["existing", "new", "demolished", "future", "gone"]                  # temporary 키가 없다(이전 응답과 같다)
    assert "temporary" not in r["counts"]
    assert ids_of(s, phase=P1, phase_filter="demolished") == {WD, WO}                                # WO 는 이제 신설에서 철거(평범한 철거)
    got = {r[0]: r[1] for r in table(s, phase=P1)["items"]}
    assert "임시" not in got.values()
    s.close()


def test_4_임시가_없는_프로젝트의_필터별_보임은_이전_규약_그대로다(tmp_path):
    s = mk(tmp_path / "a.dobim", temp=False)
    want = {"all": {WE, WN, WD, WT, WO}, "new": {WN, WT}, "existing_new": {WE, WN, WT}, "demolition": {WE, WD, WO}}   # WT 는 철거 위상이 없어 신설, WO 는 신설에서 철거
    for name, w in want.items():
        flt(s, name)
        assert shown_walls(s) == w, name
    s.close()


def test_4_phase_list_의_필터_정의에_임시가_더해진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.list", {}))
    shows = {f["name"]: f["shows"] for f in r["filters"]}
    assert shows == {"all": ["existing", "new", "demolished", "temporary"], "new": ["new"], "existing_new": ["existing", "new"], "demolition": ["existing", "demolished"]}
    s.close()


def test_4_저장과_IFC_속성은_바뀌지_않는다(tmp_path):
    """임시는 판정만이다: 요소의 위상 속성(PhaseCreated·PhaseDemolished)은 이전 그대로다."""
    s = mk(tmp_path / "a.dobim")
    ps = s.eng.ifc.get_psets(WT).get(PH.PSET)
    assert ps == {PH.P_CREATED: P1, PH.P_DEMOLISHED: P1}
    s.close()


# ---------------------------------------------------------------- 5. 주석·증분
def test_5_임시_벽의_태그는_철거_표시에서_빠지고_전체_보기에서는_남는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    tid = ok(s.run("annot.tag.create", {"view": VP, "target": WT, "fields": ["name"]}))["id"]
    tid_d = ok(s.run("annot.tag.create", {"view": VP, "target": WD, "fields": ["name"]}))["id"]

    def drawn():
        s.eng.sync()
        return {it[1] for it in s.eng.g.q(AN.view_annots, VP)}
    assert {tid, tid_d} <= drawn()
    flt(s, "demolition")
    assert tid not in drawn() and tid_d in drawn()                                                # 임시는 철거 표시에서 숨는다, 철거는 남는다
    items = {i["id"]: i for i in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert items[tid]["hidden_by"] == "phase" and "hidden_by" not in items[tid_d]
    s.close()


def test_5_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    steps = (lambda: flt(s, "demolition"), lambda: flt(s, "all"), lambda: ok(s.run("phase.set", {"ids": [WN], "demolished": P1})), lambda: ok(s.run("history.undo", {})),
             lambda: ok(s.run("phase.set", {"ids": [WD], "created": P1})), lambda: ok(s.run("history.undo", {})))
    for st in steps:
        st()
        s.eng.sync()
        g, r = s.eng.g, ref(s)
        for v in (VP, VE):
            assert g.q(VG.shown_scene, v) == VG.shown_scene(r, v)
            assert g.q(VG.vg_view, v, False) == VG.vg_view(r, v, False)
    s.close()
