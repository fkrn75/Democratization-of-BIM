# SPDX-License-Identifier: MPL-2.0
"""W2 예순여섯 번째 PR 기능 1(위상을 아는 일람표·수량, baseline.md 125절).

리모델링 실무는 철거 물량과 신설 물량을 따로 뽑는다. 일람표는 위상을 view 인자로만 알았고(뷰의 위상·필터), 철거 상태만 세는 길이 없었다
(뷰의 "철거 표시" 필터는 기존 + 철거를 함께 보인다).
1. 재현: 기존·철거·신설 벽을 둔 프로젝트의 일람표·물량표가 위상 구분 없이 모두 센다
2. 위상 인자: phase(기준 위상)·phase_filter(전체·신설만·기존+신설·철거 표시 + 기존만·철거만), view 와의 규약, 옵션과의 조합
3. 위상 상태 열(phase_status): 그룹·정렬·필터·합계, 뷰를 주면 그 뷰의 위상이 기준
4. 기준 요소·호스트 따르기 규약, 하위호환
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import fixture as F
from dobim_core import schedopt as SOP

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
WE, WD, WN, WF, WG = (kit.mkid("1", n) for n in (911, 912, 913, 914, 915))   # 기존 · 철거 · 신설 · 미래(추후 위상) · 이미 철거
DD, DN = kit.mkid("2", 911), kit.mkid("2", 912)
VP, VP2 = kit.mkid("4", 911), kit.mkid("4", 912)
WALL = {"level": LV, "thickness": 200, "height": 3000}
AREA = {WE: 18.0, WD: 12.0, WN: 6.0, WF: 3.0, WG: 9.0}   # 길이(m) x 높이 3m 에서 문 구멍을 뺀 면적(문 없는 프로젝트)


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def mk(path):
    """위상 [기존, 신설, 추후]. 기준 위상 '신설'에서: 기존 벽 WE(속성 없음) 6m·철거 벽 WD(신설에서 철거) 4m·신설 벽 WN 2m·미래 벽 WF(추후에 신설) 1m·
    이미 철거한 벽 WG(기존에서 철거) 3m."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, ax in ((WE, [0, 0, 6000, 0]), (WD, [0, 5000, 4000, 5000]), (WN, [0, 8000, 2000, 8000]), (WF, [0, 10000, 1000, 10000]), (WG, [0, 12000, 3000, 12000])):
        ok(s.run("wall.create", {"id": w, "axis": ax, **WALL}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.add", {"name": P2}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [WN], "created": P1}))
    ok(s.run("phase.set", {"ids": [WF], "created": P2}))
    ok(s.run("phase.set", {"ids": [WG], "demolished": P0}))
    return s


def export(s, args):
    r = s.run("schedule.export", args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return ok(s.run("schedule.export", args, confirm=r["error"]["details"]["confirm_token"]))


def table(s, **kw):
    a = {"category": "walls", "fields": ["id", "area"], "units": "m"}
    a.update(kw)
    return ok(s.run("schedule.table", a))


def ids_of(s, **kw):
    return {r[0] for r in table(s, **kw)["items"]}


def area(s, **kw):
    return table(s, **kw)["totals"]["area"]


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_위상_구분_없이_모든_벽을_센다(tmp_path):
    """위상 인자가 없던 때(그리고 지금도 인자를 주지 않으면)의 일람표는 기존·철거·신설·미래·이미 철거 벽을 모두 센다: 철거 물량을 뽑을 길이 없었다."""
    s = mk(tmp_path / "a.dobim")
    t = table(s)
    assert t["totals"]["count"] == 5 and t["totals"]["area"] == sum(AREA.values()), t["totals"]
    assert ids_of(s) == {WE, WD, WN, WF, WG}
    assert "design_options" not in t                                       # 위상 인자를 주지 않으면 응답에 새 키가 없다
    k = ok(s.run("schedule.takeoff", {"categories": ["walls"], "units": "m"}))
    assert k["totals"]["area"] == sum(AREA.values()) and "design_options" not in k
    s.close()


def test_1_재현_철거만_신설만_합계(tmp_path):
    s = mk(tmp_path / "a.dobim")
    assert area(s, phase=P1, phase_filter="demolished") == 12.0            # 철거 물량: WD 4m
    assert area(s, phase=P1, phase_filter="new") == 6.0                    # 신설 물량: WN 2m
    k = ok(s.run("schedule.takeoff", {"categories": ["walls"], "units": "m", "phase": P1, "phase_filter": "demolished"}))
    assert k["totals"]["area"] == 12.0
    k = ok(s.run("schedule.takeoff", {"categories": ["walls"], "units": "m", "phase": P1, "phase_filter": "new"}))
    assert k["totals"]["area"] == 6.0
    s.close()


# ---------------------------------------------------------------- 2. 위상 인자
@pytest.mark.parametrize("flt,want", [
    ("all", {WE, WD, WN}),                 # 전체 보기: 기존·신설·철거(미래·이미 철거는 아직·이미 없다)
    ("new", {WN}),
    ("existing_new", {WE, WN}),
    ("demolition", {WE, WD}),              # 뷰의 "철거 표시": 기존 + 철거
    ("existing", {WE}),                    # 일람표에만 더한 필터
    ("demolished", {WD}),
])
def test_2_필터마다_센_벽(tmp_path, flt, want):
    s = mk(tmp_path / "a.dobim")
    assert ids_of(s, phase=P1, phase_filter=flt) == want
    assert table(s, phase=P1, phase_filter=flt)["totals"]["area"] == sum(AREA[w] for w in want)
    s.close()


def test_2_위상만_주면_전체_보기_필터만_주면_마지막_위상이_기준(tmp_path):
    s = mk(tmp_path / "a.dobim")
    assert ids_of(s, phase=P1) == ids_of(s, phase=P1, phase_filter="all") == {WE, WD, WN}
    # 필터만: 기준은 마지막 위상(추후). 거기서 WD·WG 는 이미 철거, WE·WN 은 기존, WF 는 신설
    assert ids_of(s, phase_filter="new") == {WF}
    assert ids_of(s, phase_filter="existing") == {WE, WN}
    assert ids_of(s, phase=P2, phase_filter="existing") == {WE, WN}
    s.close()


def test_2_기준_위상마다_판정이_달라진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    assert ids_of(s, phase=P0, phase_filter="demolished") == set()         # WG 는 기존 위상에서 짓고(표시 없음 = 첫 위상) 같은 위상에서 헐려 임시다(W2 일흔한 번째 PR 전에는 철거로 셌다)
    assert ids_of(s, phase=P0, phase_filter="temporary") == {WG}
    assert ids_of(s, phase=P0, phase_filter="all") == {WE, WD, WG}         # 기존 위상에서는 WN·WF 가 아직 없다. 전체 보기는 임시도 센다
    assert ids_of(s, phase=P2, phase_filter="demolished") == set()
    s.close()


def test_2_모르는_위상은_거절한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    e = err(s.run("schedule.table", {"category": "walls", "phase": "없는위상"}), "PHASE_UNKNOWN")
    assert e["details"]["phases"] == [P0, P1, P2]
    err(s.run("schedule.takeoff", {"categories": ["walls"], "phase": "없는위상", "phase_filter": "new"}), "PHASE_UNKNOWN")
    r = s.run("schedule.table", {"category": "walls", "phase_filter": "철거"})   # 필터 이름은 목록에 있어야 한다
    assert not r["ok"], r
    s.close()


def test_2_뷰와_위상_인자는_함께_못_쓴다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    for extra in ({"phase": P1}, {"phase_filter": "new"}, {"phase": P1, "phase_filter": "new"}):
        r = s.run("schedule.table", {"category": "walls", "view": VP, **extra})
        assert not r["ok"], r
    s.close()


def test_2_응답에_어느_위상_기준인지와_뺀_요소_수가_나온다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    d = table(s, phase=P1, phase_filter="demolished")["design_options"]
    assert d["phase"] == {"phase": P1, "filter": "demolished"} and d["excluded"] == 4 and d["mode"] == "main" and d["choice"] == {}
    d = table(s, phase_filter="new")["design_options"]
    assert d["phase"] == {"phase": P2, "filter": "new"}                   # 기준 위상을 생략하면 마지막 위상 이름이 응답에 밝혀진다
    k = ok(s.run("schedule.takeoff", {"categories": ["walls"], "phase": P1, "phase_filter": "new"}))
    assert k["design_options"]["phase"] == {"phase": P1, "filter": "new"}
    s.close()


def test_2_범주_목록_rows_summary_도_같은_기준이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    c = ok(s.run("schedule.categories", {"phase": P1, "phase_filter": "demolished"}))
    assert {i["category"]: i["count"] for i in c["items"]}["walls"] == 1 and c["design_options"]["phase"]["filter"] == "demolished"
    r = ok(s.run("schedule.rows", {"kind": "wall", "phase": P1, "phase_filter": "new"}))
    assert len(r["items"]) == 1 and r["design_options"]["excluded"] == 4
    sm = ok(s.run("schedule.summary", {"kind": "wall", "phase": P1, "phase_filter": "existing"}))
    assert sm["count"] == 1 and sm["total_length"] == 6000.0 and sm["design_options"]["excluded"] == 4
    assert ok(s.run("schedule.summary", {"kind": "wall"}))["count"] == 5      # 인자가 없으면 이전과 같다
    s.close()


def test_2_다중_범주_일람표도_위상을_따른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    t = ok(s.run("schedule.table", {"category": "multi", "categories": ["walls", "doors"], "fields": ["category", "count"], "group_by": ["category"], "itemize": False,
                                    "phase": P1, "phase_filter": "demolished"}))
    assert {tuple(r) for r in t["items"]} == {("walls", 1)}
    s.close()


def test_2_옵션과_위상은_함께_쓴다(tmp_path):
    """옵션(A·B안)이 거르고 위상이 또 거른다: 두 판정을 모두 통과한 요소만 센다."""
    s = mk(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": "배치", "options": ["A안", "B안"]}))
    ok(s.run("dopt.assign", {"ids": [WN], "set": "배치", "option": "B안"}))     # 신설 벽 WN 은 B안(주 옵션 A안이면 빠진다)
    assert ids_of(s, phase=P1, phase_filter="new") == set()
    assert ids_of(s, phase=P1, phase_filter="new", options={"배치": "B안"}) == {WN}
    assert ids_of(s, phase=P1, phase_filter="new", options="all") == {WN}
    assert ids_of(s, phase=P1, phase_filter="existing_new") == {WE}
    d = table(s, phase=P1, phase_filter="new", options={"배치": "B안"})["design_options"]
    assert d["mode"] == "select" and d["choice"] == {"배치": "B안"} and d["phase"]["filter"] == "new"
    s.close()


def test_2_내보내기는_위상_기준을_제목과_응답에_밝힌다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = export(s, {"path": "dem.csv", "table": {"category": "walls", "fields": ["name", "area"], "units": "m", "phase": P1, "phase_filter": "demolished"}})
    assert r["rows"] == 1 and r["design_options"]["phase"] == {"phase": P1, "filter": "demolished"}
    r = export(s, {"path": "dem.svg", "takeoff": {"categories": ["walls"], "phase": P1, "phase_filter": "demolished"}, "date": "2026-01-01"})
    assert r["design_options"]["phase"]["filter"] == "demolished"
    assert "위상 신설: 철거만" in (tmp_path / "dem.svg").read_text(encoding="utf-8")
    s.close()


# ---------------------------------------------------------------- 3. 위상 상태 열
def test_3_상태_열_값은_기준_위상에서_본_상태이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    t = table(s, fields=["id", "phase_status"], phase=P1)
    got = {r[0]: r[1] for r in t["items"]}
    assert got == {WE: "기존", WD: "철거", WN: "신설"}                     # all 필터가 미래·이미 철거를 뺀다
    t = table(s, fields=["id", "phase_status"])                              # 위상 인자 없음: 기준은 마지막 위상(추후), 아무것도 빼지 않는다
    assert {r[0]: r[1] for r in t["items"]} == {WE: "기존", WD: "이전 철거", WN: "기존", WF: "신설", WG: "이전 철거"}
    t = table(s, fields=["id", "phase_status"], phase=P0)
    assert {r[0]: r[1] for r in t["items"]} == {WE: "신설", WD: "신설", WG: "임시"}   # 기준 위상에서 지은 것은 신설(첫 위상 요소는 첫 위상에서 신설), 같은 위상에서 짓고 헐리는 WG 는 임시(W2 일흔한 번째 PR 전에는 철거), 아직 안 지은 것은 빠진다
    s.close()


def test_3_상태_열로_그룹_합계(tmp_path):
    """철거 물량·신설 물량·기존 유지 물량을 한 표에 상태별 소계로: 리모델링 물량 일람표."""
    s = mk(tmp_path / "a.dobim")
    t = table(s, fields=["phase_status", "area", "count"], group_by=["phase_status"], itemize=False, phase=P1)
    got = {r[0]: (r[1], r[2]) for r in t["items"]}
    assert got == {"기존": (18.0, 1), "철거": (12.0, 1), "신설": (6.0, 1)}
    assert [g["totals"]["area"] for g in t["groups"]] and t["totals"]["area"] == 36.0
    s.close()


def test_3_상태_열로_필터_정렬(tmp_path):
    s = mk(tmp_path / "a.dobim")
    t = table(s, fields=["id", "phase_status"], filters=[{"field": "phase_status", "op": "eq", "value": "철거"}], phase=P1)
    assert [r[0] for r in t["items"]] == [WD] and t["totals"]["count"] == 1
    t = table(s, fields=["id", "phase_status"], filters=[{"field": "phase_status", "op": "ne", "value": "철거"}], phase=P1)
    assert {r[0] for r in t["items"]} == {WE, WN}
    t = table(s, fields=["id", "phase_status"], sort=[{"field": "phase_status", "desc": True}], phase=P1)
    assert [r[1] for r in t["items"]] == sorted((r[1] for r in t["items"]), reverse=True)
    s.close()


def test_3_상태_열은_위상을_쓰지_않아도_쓴다(tmp_path):
    """위상 목록이 기본(하나)인 프로젝트는 모든 요소가 그 위상에서 신설이다."""
    s = kit.Session(tmp_path / "a.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WE, "axis": [0, 0, 6000, 0], **WALL}))
    assert [r[1] for r in table(s, fields=["id", "phase_status"])["items"]] == ["신설"]
    s.close()


def test_3_뷰를_주면_그_뷰의_위상이_기준이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "all"}))
    t = table(s, fields=["id", "phase_status"], view=VP)
    assert {r[0]: r[1] for r in t["items"]} == {WE: "기존", WD: "철거", WN: "신설"}
    assert t["design_options"]["phase"] == {"phase": P1, "filter": "all"}
    ok(s.run("view.create", {"id": VP2, "name": "2", "type": "plan", "level": LV}))   # 위상 설정이 없는 뷰는 아무것도 거르지 않고 기준은 마지막 위상
    t = table(s, fields=["id", "phase_status"], view=VP2)
    assert {r[0]: r[1] for r in t["items"]} == {WE: "기존", WD: "이전 철거", WN: "기존", WF: "신설", WG: "이전 철거"}
    s.close()


def test_3_상태_열은_계산_필드_산식에_쓸_수_없다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = s.run("schedule.table", {"category": "walls", "calc": [{"name": "x", "expr": "phase_status * 2"}]})
    assert not r["ok"], r
    s.close()


# ---------------------------------------------------------------- 3b. 위상별 비교 schedule.compare by=phases
def test_3b_위상별_비교는_공사_전_후와_순증감을_낸다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("schedule.compare", {"by": "phases", "phase": P1, "table": {"category": "walls", "fields": ["name", "area"], "units": "m"}}))
    assert r["by"] == "phases" and r["phase"] == P1
    st = {x["state"]: x for x in r["states"]}
    assert [x["state"] for x in r["states"]] == ["existing", "demolished", "new"]
    assert (st["existing"]["totals"]["area"], st["demolished"]["totals"]["area"], st["new"]["totals"]["area"]) == (18.0, 12.0, 6.0)
    assert st["new"]["label"] == "신설" and st["demolished"]["label"] == "철거"
    assert r["before"]["totals"]["area"] == 30.0 and r["after"]["totals"]["area"] == 24.0     # 공사 전 = 기존 + 철거, 공사 후 = 기존 + 신설
    assert r["net_change"]["area"] == -6.0 and r["net_change"]["count"] == 0
    s.close()


def test_3b_물량표도_위상별로_비교한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("schedule.compare", {"by": "phases", "phase": P1, "takeoff": {"categories": ["walls"], "units": "m"}}))
    st = {x["state"]: x["totals"]["area"] for x in r["states"]}
    assert st == {"existing": 18.0, "demolished": 12.0, "new": 6.0} and r["net_change"]["area"] == -6.0
    r = ok(s.run("schedule.compare", {"by": "phases", "takeoff": {"categories": ["walls"], "units": "m"}}))   # 기준 위상을 생략하면 마지막 위상(추후)
    st = {x["state"]: x["totals"]["area"] for x in r["states"]}
    assert st == {"existing": 24.0, "demolished": 0.0, "new": 3.0}
    s.close()


def test_3b_위상별_비교의_상태_열은_같은_기준_위상을_쓴다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("schedule.compare", {"by": "phases", "phase": P1, "table": {"category": "walls", "fields": ["phase_status", "area"], "group_by": ["phase_status"], "itemize": False, "units": "m"}}))
    got = {x["state"]: [g["key"]["phase_status"] for g in x["groups"]] for x in r["states"]}
    assert got == {"existing": ["기존"], "demolished": ["철거"], "new": ["신설"]}
    s.close()


def test_3b_비교_인자_규약(tmp_path):
    s = mk(tmp_path / "a.dobim")
    for bad in ({"by": "phases", "set": "x", "takeoff": {"categories": ["walls"]}},
                {"by": "phases", "takeoff": {"categories": ["walls"], "phase": P1}},
                {"by": "phases", "table": {"category": "walls", "phase_filter": "new"}},
                {"phase": P1, "takeoff": {"categories": ["walls"]}}):
        assert not s.run("schedule.compare", bad)["ok"], bad
    err(s.run("schedule.compare", {"by": "phases", "phase": "없는위상", "takeoff": {"categories": ["walls"]}}), "PHASE_UNKNOWN")
    s.close()


def test_3b_옵션별_비교에_위상_필터를_함께_건다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": "배치", "options": ["A안", "B안"]}))
    ok(s.run("dopt.assign", {"ids": [WN], "set": "배치", "option": "B안"}))
    r = ok(s.run("schedule.compare", {"table": {"category": "walls", "fields": ["name", "area"], "units": "m", "phase": P1, "phase_filter": "new"}}))
    got = {x["option"]: x["totals"]["area"] for x in r["options"]}
    assert got == {"A안": 0.0, "B안": 6.0} or got == {"A안": None, "B안": 6.0}   # 신설 벽 WN 은 B안에만 있다
    assert r["phase"] == {"phase": P1, "filter": "new"}
    s.close()


# ---------------------------------------------------------------- 4. 기준 요소·호스트 따르기·문
def test_4_일람표_행에는_없는_종류도_판정_함수가_규약을_따른다(tmp_path):
    """phase_hidden 은 위상 속성이 없는 요소가 필터에 걸릴 때 종류를 본다: 기준 요소(통심선)는 거르지 않고 스윕은 호스트 벽의 판정을 따른다."""
    s = mk(tmp_path / "a.dobim")
    ok(s.run("grid.create", {"id": "g" + "0" * 21, "name": "G0", "line": [-1000, -2000, -1000, 6000]}))
    sw = kit.mkid("7", 911)
    ok(s.run("wall.sweep.create", {"id": sw, "host": WN, "face": "interior", "depth": 20, "height": 120, "use": "skirting"}))
    s.eng.sync()
    g = s.eng.g
    hid, _info = SOP.phase_hidden(g, P1, "demolished")
    assert hid("g" + "0" * 21) is False                                    # 통심선: 기준 요소라 거르지 않는다
    assert hid(WN) is True and hid(WD) is False
    assert hid(sw) is True                                                 # 신설 벽 WN 의 스윕: 호스트(신설)가 철거만 필터에 걸려 빠진다
    hid, _info = SOP.phase_hidden(g, P1, "new")
    assert hid(sw) is False and hid("g" + "0" * 21) is False
    s.close()


def test_4_벽_행의_스윕_수량은_벽을_따라_함께_빠진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("wall.sweep.create", {"id": kit.mkid("7", 912), "host": WN, "face": "interior", "depth": 20, "height": 120, "use": "skirting"}))
    t = table(s, fields=["id", "sweep_length"], phase=P1, phase_filter="new")
    assert [r[0] for r in t["items"]] == [WN] and t["items"][0][1] > 0
    t = table(s, fields=["id", "sweep_length"], phase=P1, phase_filter="demolished")
    assert t["items"][0][0] == WD and t["items"][0][1] is None
    s.close()


def test_4_문은_자기_위상으로_센다_호스트_벽을_따르지_않는다(tmp_path):
    """124.4 의 규약 그대로: 문·창은 호스트 벽이 아니라 자기 위상 속성으로 판정한다. 새로 놓은 문은 마지막 위상(추후)에서 지은 것으로 표시된다(위상이 둘 이상일 때)."""
    s = mk(tmp_path / "a.dobim")
    ok(s.run("door.place", {"id": DN, "host": WN, "offset": 1000, "width": 900, "height": 2100}))
    doors = lambda **kw: {r[0] for r in ok(s.run("schedule.table", {"category": "doors", "fields": ["id"], **kw}))["items"]}   # noqa: E731
    assert doors() == {DN}
    assert doors(phase=P1, phase_filter="new") == set()                    # 호스트 벽 WN 은 신설인데 문은 추후에 지어 신설 기준에서는 아직 없다
    assert doors(phase=P2, phase_filter="new") == {DN}
    ok(s.run("phase.set", {"ids": [DN], "created": P1}))
    assert doors(phase=P1, phase_filter="new") == {DN}
    s.close()


def test_4_위상_속성이_없는_문은_철거_호스트를_따라_철거로_판정된다(tmp_path):
    """W2 예순일곱 번째 PR(baseline 126절)에서 바뀐 규약: 이전(125.4)에는 철거 벽에 놓인 문에 위상 속성이 없으면(첫 위상에서 놓았다) 도면(phase.status)도
    일람표도 문을 기존으로 셌다(호스트는 철거, 문은 기존). 지금은 위상 속성이 없는 문·창이 호스트 벽의 판정을 따라 철거로 센다(자세한 시험은 test_w2_opening_host_follow.py)."""
    s = kit.Session(tmp_path / "a.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WD, "axis": [0, 0, 4000, 0], **WALL}))
    ok(s.run("door.place", {"id": DD, "host": WD, "offset": 1500, "width": 900, "height": 2100}))   # 위상이 하나일 때 놓아 속성이 없다
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "demolition"}))
    st = {i["id"]: i["status"] for i in ok(s.run("phase.status", {"view": VP, "ids": [WD, DD]}))["items"]}
    assert st == {WD: "demolished", DD: "demolished"}                       # 이전: DD 는 existing
    doors = lambda **kw: {r[0] for r in ok(s.run("schedule.table", {"category": "doors", "fields": ["id"], **kw}))["items"]}   # noqa: E731
    assert doors(phase=P1, phase_filter="demolished") == {DD} and doors(phase=P1, phase_filter="existing") == set()   # 이전: 철거 물량에 문이 빠지고 기존 물량에 셌다
    s.close()


# ---------------------------------------------------------------- 5. 하위호환
def test_5_위상_인자를_주지_않으면_응답이_같다(tmp_path):
    """위상을 쓰는 프로젝트라도 인자를 주지 않으면 키·값이 이전과 같다(새 키 없음): 같은 질의를 인자 있는 것과 없는 것으로 견준다."""
    s = mk(tmp_path / "a.dobim")
    base = table(s)
    assert "design_options" not in base and set(base) >= {"category", "columns", "units", "totals", "groups", "items"}
    assert "design_options" not in ok(s.run("schedule.takeoff", {"categories": ["walls"]}))
    cats = ok(s.run("schedule.categories", {}))
    assert "design_options" not in cats and "phase" not in cats
    assert all(SOP.PHASE_FIELD not in i["fields"] for i in cats["items"])
    # 모든 위상을 보이는 필터는 미래·이미 철거만 뺀다: 아무것도 안 빼는 인자 없음과 다르다는 것을 고정
    assert area(s, phase=P1) == 36.0 and area(s) == 48.0
    s.close()


def test_5_필터_이름은_뷰의_위상_필터를_포함한다():
    from dobim_core import phases as PH
    from dobim_core.commands import SchedPhaseFilter
    assert set(PH.FILTERS) <= set(SOP.SCHED_FILTERS) and set(SchedPhaseFilter.__args__) == set(SOP.SCHED_FILTERS)
    assert set(SOP.SCHED_SHOWS) == set(SOP.SCHED_FILTERS) == set(SOP.SCHED_FILTER_LABEL)
    assert set(SOP.STATUS_LABEL) == set(PH.STATUSES)


def test_5_증분_그래프와_전체_계산이_같다(tmp_path):
    """위상을 바꾼 뒤(편집·실행 취소) 일람표가 기준 그래프(캐시 없음)와 같다."""
    s = mk(tmp_path / "a.dobim")
    before = ids_of(s, phase=P1, phase_filter="demolished")
    ok(s.run("phase.set", {"ids": [WE], "demolished": P1}))
    assert ids_of(s, phase=P1, phase_filter="demolished") == before | {WE}
    ok(s.run("history.undo", {}))
    assert ids_of(s, phase=P1, phase_filter="demolished") == before
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    s.close()
