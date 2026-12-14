# SPDX-License-Identifier: MPL-2.0
"""W2 일흔두 번째 PR(프로젝트 단위 위상 필터·위상 그래픽 사용자 설정, `schedule.compare by=phases` 의 임시 상태, baseline.md 131절).

130.9 는 "위상 필터·위상 그래픽 재정의를 사용자가 정하는 길이 없어 임시를 철거 표시에서도 보이기를 고를 수 없다"고 남겼다. Revit 의 위상 필터 표(필터마다 상태별 표시·재정의·숨김)와
위상 그래픽 재정의 표(상태별 선 그래픽)를 프로젝트가 정한다: 사용자 필터는 phase.filter.set, 상태별 그래픽은 phase.graphic.set, 뷰는 view.phase.set filter 로 건다.
판정은 한 곳(phases.rule · viewphase.filter_rule)을 거쳐 그림·장면(집기·스냅)·일람표·주석·phase.status 가 같은 결과를 낸다.
1. 재현·기본값(설정이 없으면 이전과 같다)  2. 필터 명령(이름 규칙·만들기·고치기·이름 바꾸기·지우기)  3. 필터별 보임·재정의  4. 그래픽 표
5. 지우기·이름 바꾸기와 뷰  6. 저장·IFC 왕복·가져오기  7. 값 검사·다른 위상 명령과의 상호작용  8. 일람표 비교의 임시 상태·증분 == 전체·명령 등록
합성 데이터만 쓴다."""
import json
import sys

import pytest

import kit
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import phases as PH
from dobim_core import viewdefs as VD
from dobim_core import viewphase as PHV
from dobim_core import viewvg as VG

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
WE, WN, WD, WT, WF, WO = (kit.mkid("1", n) for n in (991, 992, 993, 994, 995, 996))   # 기존 · 신설 · 철거(신설에서) · 임시(신설에서 짓고 헐림) · 미래 · 이미 철거
DT, DE = kit.mkid("2", 991), kit.mkid("2", 992)
VP, VE = kit.mkid("4", 991), kit.mkid("4", 992)
VT = kit.mkid("4", 993)   # 뷰 템플릿
WALL = {"level": LV, "thickness": 200, "height": 3000}
YS = {WE: 0, WN: 4000, WD: 8000, WT: 12000, WF: 16000, WO: 20000}
GRAY = "#808080"
BLUE = "#3366aa"
# 이름 -> 네 상태(기존·신설·철거·임시)의 방식
ALL_SHOW = {"existing": "show", "new": "show", "demolished": "show", "temporary": "show"}
REVIEW = {"existing": "override", "new": "hide", "demolished": "override", "temporary": "override"}   # 철거 표시에서도 임시를 보고 싶은 검토용


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


def mk(path, temp=True):
    """위상 [기존, 신설, 추후]와 여섯 벽. temp=False 면 임시 요소가 없다. 뷰 VP(평면)·VE(입면)는 신설 위상·전체 보기."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, y in YS.items():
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


def setf(s, name, modes, **kw):
    return ok(s.run("phase.filter.set", {"name": name, "shows": modes, **kw}))


def use(s, name, views=(VP, VE)):
    for v in views:
        ok(s.run("view.phase.set", {"id": v, "phase": P1, "filter": name}))
    s.eng.sync()


def G(s):
    s.eng.sync()
    return s.eng.g


def shown_walls(s, v=VP):
    return {t[1] for t in G(s).q(VG.shown_scene, v) if t[0] == "wall"}


def ovr(s, w, v=VP):
    return G(s).q(VG.el_override, v, "wall", w)


def status(s, ids=None, view=VP):
    return ok(s.run("phase.status", {"view": view, **({"ids": ids} if ids is not None else {})}))


def ids_of(s, **kw):
    return {r[0] for r in ok(s.run("schedule.table", {"category": "walls", "fields": ["id", "phase_status"], **kw}))["items"]}


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


# ---------------------------------------------------------------- 1. 재현·기본값
def test_1_재현_철거_표시에서_임시를_보이게_하는_길이_사용자_필터다(tmp_path):
    """이전: 임시는 전체 보기에서만 보이고(130절) 철거 표시에서 보일 수 없었다. 사용자 필터는 상태마다 보임·재정의·숨김을 고른다."""
    s = mk(tmp_path / "a.dobim")
    use(s, "demolition")
    assert shown_walls(s) == {WE, WD}                                   # 내장 철거 표시: 임시(WT)는 숨는다
    setf(s, "철거+임시", REVIEW)
    use(s, "철거+임시")
    assert shown_walls(s) == {WE, WD, WT}                               # 임시가 보이고 신설은 숨는다
    assert ovr(s, WT) == (("dash", True),) and ovr(s, WD) == (("dash", True),) and ovr(s, WE) == (("color", GRAY),) and ovr(s, WN) == (("hidden", True),)
    s.close()


def test_1_내장_규칙은_이전과_같은_객체다():
    """설정이 없으면 규칙은 (FILTER_SHOWS[이름], STYLE) 그 객체라 이전 판정과 같다. 모르는 이름은 전체 보기."""
    assert PH.cfg_of(None) is None and PH.cfg_of({"name": "phases", "names": ["a", "b"]}) is None
    for n in PH.FILTERS:
        shows, style = PH.rule(None, n)
        assert shows is PH.FILTER_SHOWS[n] and style is PH.STYLE
    assert PH.rule(None, "없는 이름")[0] is PH.FILTER_SHOWS["all"]
    assert PH.params_of([PH.DEFAULT]) is None and PH.params_of([PH.DEFAULT], filters=[], graphics={}) is None
    assert PH.filter_known(None, "all") and not PH.filter_known(None, "검토용")


def test_1_설정이_없는_프로젝트의_응답과_저장은_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h0 = hashes(s)
    lst = ok(s.run("phase.list", {}))
    assert set(lst) == {"phases", "default", "id", "new", "elements", "filters"}                    # filters·graphics 사용자 키가 없다
    assert [set(f) for f in lst["filters"]] == [{"name", "label", "shows"}] * 4
    assert "filter_missing" not in status(s) and status(s)["filter"] == "all"
    assert PH.cfg_of(PH.row_params(s.eng.st)) is None
    setf(s, "임시", REVIEW)                                               # 만들었다 지우면 저장 바이트가 같다
    assert hashes(s) != h0
    ok(s.run("phase.filter.set", {"name": "임시", "delete": True}))
    assert hashes(s) == h0
    ok(s.run("phase.graphic.set", {"status": "existing", "color": BLUE}))
    ok(s.run("phase.graphic.set", {"status": "existing", "reset": True}))
    assert hashes(s) == h0
    s.close()


def test_1_기본_프로젝트도_설정을_지우면_행이_없어진다(tmp_path):
    s = kit.Session(tmp_path / "d.dobim")
    h0 = hashes(s)
    setf(s, "검토", {"temporary": "hide"})
    assert PH.ID in s.eng.st.el and ok(s.run("phase.list", {}))["default"] is False            # 위상 목록은 기본이어도 행이 있다(설정이 있다)
    ok(s.run("phase.filter.set", {"name": "검토", "delete": True}))
    assert PH.ID not in s.eng.st.el and hashes(s) == h0
    s.close()


# ---------------------------------------------------------------- 2. 필터 명령
def test_2_내장_필터_이름은_만들거나_고치거나_지우거나_덮을_수_없다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h0 = hashes(s)
    for n in ("all", "new", "existing_new", "demolition", "existing", "demolished", "temporary", "전체 보기", "기존+신설", "철거 표시", "기존만", "철거만", "임시만"):
        err(s.run("phase.filter.set", {"name": n, "shows": {"temporary": "hide"}}))
        err(s.run("phase.filter.set", {"name": n, "delete": True}))
        err(s.run("phase.filter.set", {"name": n, "rename_to": "다른 이름"}))
    setf(s, "내 필터", ALL_SHOW)
    for n in ("all", "철거 표시", "임시만"):
        err(s.run("phase.filter.set", {"name": "내 필터", "rename_to": n}))                # 내장 이름으로 바꿀 수도 없다
    assert [f["name"] for f in ok(s.run("phase.list", {}))["filters"]][:4] == list(PH.FILTERS)
    ok(s.run("phase.filter.set", {"name": "내 필터", "delete": True}))
    assert hashes(s) == h0                                                  # 거절한 호출은 아무것도 바꾸지 않았다
    s.close()


def test_2_만들기_고치기_이름_바꾸기_지우기(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = setf(s, "검토용", {"existing": "override", "temporary": "hide"})
    assert r["created"] and r["changed"] and not r["renamed"]
    assert r["modes"] == {"existing": "override", "new": "show", "demolished": "show", "temporary": "hide"}   # 적지 않은 상태는 show
    assert r["shows"] == ["existing", "new", "demolished"]
    r = setf(s, "검토용", {"temporary": "hide"})
    assert not r["created"] and not r["changed"]                                                                 # 같은 값: 바뀐 것이 없다
    h = hashes(s)
    r = setf(s, "검토용", {"new": "hide"})
    assert not r["created"] and r["changed"] and r["modes"]["existing"] == "override" and r["modes"]["new"] == "hide"   # 적지 않은 상태는 그대로
    assert hashes(s) != h
    r = ok(s.run("phase.filter.set", {"name": "검토용", "rename_to": "철거 검토", "shows": {"temporary": "override"}}))   # 고치면서 이름도 바꾼다
    assert r["renamed"] and r["name"] == "철거 검토" and r["modes"]["temporary"] == "override"
    lst = ok(s.run("phase.list", {}))
    cust = [f for f in lst["filters"] if f.get("custom")]
    assert [f["name"] for f in cust] == ["철거 검토"] and cust[0]["modes"]["new"] == "hide" and cust[0]["shows"] == ["existing", "demolished", "temporary"]
    assert cust[0]["views"] == 0
    err(s.run("phase.filter.set", {"name": "검토용", "delete": True}), "PHASE_FILTER_UNKNOWN")                    # 이름을 바꿔 없다
    err(s.run("phase.filter.set", {"name": "없는 필터", "rename_to": "x"}), "PHASE_FILTER_UNKNOWN")
    setf(s, "둘째", ALL_SHOW)
    err(s.run("phase.filter.set", {"name": "둘째", "rename_to": "철거 검토"}))                                      # 이미 있는 이름
    assert ok(s.run("phase.filter.set", {"name": "철거 검토", "delete": True})) == {"deleted": "철거 검토", "filters": ["둘째"]}
    s.close()


def test_2_필터_개수_상한과_스키마_오류(tmp_path):
    s = mk(tmp_path / "a.dobim")
    for i in range(PH.FILTERS_MAX):
        setf(s, f"f{i}", {"temporary": "hide"})
    err(s.run("phase.filter.set", {"name": "넘침", "shows": {"temporary": "hide"}}))
    for bad in ({"name": "x"}, {"name": "x", "shows": {}}, {"name": "x", "shows": {"future": "hide"}}, {"name": "x", "shows": {"existing": "gone"}},
                {"name": "x", "shows": {"existing": "hide"}, "delete": True}, {"name": "x", "delete": True, "rename_to": "y"}, {"name": "", "shows": {"existing": "hide"}}):
        assert s.run("phase.filter.set", bad)["error"]["code"] == "SCHEMA_INVALID", bad
    for bad in ({"status": "existing"}, {"status": "existing", "reset": True, "color": BLUE}, {"status": "future", "color": BLUE}, {"status": "existing", "color": "red"},
                {"status": "existing", "cut_weight": 5.0}, {"status": "existing", "color": BLUE, "unset": ["color"]}):
        assert s.run("phase.graphic.set", bad)["error"]["code"] == "SCHEMA_INVALID", bad
    s.close()


# ---------------------------------------------------------------- 3. 필터별 보임·재정의
CASES = [
    # (이름, 방식, 보이는 벽, 벽별 재정의)
    ("전부 원래", ALL_SHOW, {WE, WN, WD, WT}, {WE: None, WN: None, WD: None, WT: None}),
    ("검토", REVIEW, {WE, WD, WT}, {WE: (("color", GRAY),), WN: (("hidden", True),), WD: (("dash", True),), WT: (("dash", True),)}),
    ("신설+임시", {"existing": "hide", "new": "override", "demolished": "hide", "temporary": "override"}, {WN, WT},
     {WE: (("hidden", True),), WN: None, WD: (("hidden", True),), WT: (("dash", True),)}),
    ("철거만 재정의", {"existing": "show", "new": "show", "demolished": "override", "temporary": "show"}, {WE, WN, WD, WT},
     {WE: None, WN: None, WD: (("dash", True),), WT: None}),
    ("전부 숨김", {"existing": "hide", "new": "hide", "demolished": "hide", "temporary": "hide"}, set(),
     {WE: (("hidden", True),), WN: (("hidden", True),), WD: (("hidden", True),), WT: (("hidden", True),)}),
]


@pytest.mark.parametrize("name,modes,want_shown,want_ovr", CASES, ids=[c[0] for c in CASES])
def test_3_사용자_필터는_상태마다_보임_재정의_숨김을_따른다(tmp_path, name, modes, want_shown, want_ovr):
    s = mk(tmp_path / "a.dobim")
    setf(s, name, modes)
    use(s, name)
    for v in (VP, VE):                                                       # 평면·입면 모두
        assert shown_walls(s, v) == want_shown, (name, v)
    for w, o in want_ovr.items():
        assert ovr(s, w) == o, (name, w)
    assert ovr(s, WF) == (("hidden", True),) and ovr(s, WO) == (("hidden", True),)   # 미래·이미 철거는 어느 필터에서도 숨는다
    assert WF not in shown_walls(s) and WO not in shown_walls(s)
    s.close()


def test_3_숨김_상태의_재정의는_VG_로_되살릴_수_없다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    setf(s, "임시숨김", {"temporary": "hide"})
    use(s, "임시숨김")
    ok(s.run("view.vg.set", {"id": VP, "category": "wall", "color": "#c00000"}))
    s.eng.sync()
    assert ovr(s, WT) == (("hidden", True),) and ovr(s, WN) == (("color", "#c00000"),)    # 위상 숨김이 이기고, 보이는 벽은 사용자 VG 가 이긴다
    assert ovr(s, WE) == (("color", "#c00000"),)                                           # 기존 상태가 override 이어도 같은 키(색)는 사용자 재정의가 이긴다
    s.close()


def test_3_장면_집기_일람표_주석_상태가_같은_필터를_따른다(tmp_path):
    """판정이 한 곳이라 그림·장면·집기·일람표(view 인자)·주석·phase.status 가 같은 결과다."""
    s = mk(tmp_path / "a.dobim")
    tid = ok(s.run("annot.tag.create", {"view": VP, "target": WD, "fields": ["name"]}))["id"]
    tid_t = ok(s.run("annot.tag.create", {"view": VP, "target": WT, "fields": ["name"]}))["id"]
    setf(s, "철거 숨김", {"demolished": "hide", "temporary": "override"})
    use(s, "철거 숨김")
    want = {WE, WN, WT}
    assert shown_walls(s) == want
    assert ids_of(s, view=VP) == want                                                           # 일람표
    sc = ok(s.run("view.scene", {"id": VP, "kinds": ["wall"], "limit": 100}))
    assert {x["id"] for x in sc["items"]} == want                                               # GUI 장면
    for w, y in YS.items():                                                                     # 집기: 숨은 벽은 집히지 않는다
        hit = {x["id"] for x in ok(s.run("view.pick", {"id": VP, "x": 3000, "y": y, "tol": 50}))["items"]}
        assert (w in hit) == (w in want), w
    st = status(s, [WE, WN, WD, WT, WF, WO])
    assert {i["id"]: i["shown"] for i in st["items"]} == {WE: True, WN: True, WD: False, WT: True, WF: False, WO: False}
    assert st["filter"] == "철거 숨김" and st["filter_label"] == "철거 숨김" and st["shown"] == 5 and st["hidden"] == 3     # 보임: 기존 벽·문(WE·DE)·신설 WN·임시 벽·문(WT·DT) / 숨김: 철거 WD·미래 WF·이미 철거 WO
    drawn = {it[1] for it in G(s).q(AN.view_annots, VP)}
    assert tid not in drawn and tid_t in drawn                                                  # 숨은 벽의 태그는 그리지 않는다
    items = {i["id"]: i for i in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert items[tid]["hidden_by"] == "phase" and "hidden_by" not in items[tid_t]
    s.close()


def test_3_뷰_템플릿에_정해도_사용자_필터를_따른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    setf(s, "임시숨김", {"temporary": "hide"})
    ok(s.run("view.template.create", {"id": VT, "name": "위상 템플릿"}))
    ok(s.run("view.phase.set", {"id": VT, "phase": P1, "filter": "임시숨김"}))
    ok(s.run("view.template.apply", {"view": VP, "template": VT}))
    s.eng.sync()
    assert WT not in shown_walls(s) and status(s)["filter"] == "임시숨김" and status(s)["filter_source"] == "template"
    h = hashes(s)
    e = err(s.run("phase.filter.set", {"name": "임시숨김", "delete": True}), "PHASE_FILTER_IN_USE")   # 템플릿이 쓰는 필터도 지울 수 없다
    assert e["details"]["templates"] == 1 and hashes(s) == h
    ok(s.run("phase.filter.set", {"name": "임시숨김", "rename_to": "임시 숨김"}))                          # 템플릿의 필터 이름도 함께 바뀐다
    assert s.eng.st.el[VT]["params"]["phase_filter"] == "임시 숨김" and status(s)["filter"] == "임시 숨김"
    s.close()


# ---------------------------------------------------------------- 4. 그래픽 표
def test_4_상태별_위상_그래픽을_고치면_내장_필터도_따른다(tmp_path):
    """기존을 다른 색으로 그리기: 전체 보기(내장)가 표를 쓴다. 표시(show) 상태는 요소 원래 그래픽이다."""
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.graphic.set", {"status": "existing", "color": BLUE, "cut_weight": 0.35}))
    assert r == {"status": "existing", "graphic": {"color": BLUE, "cut_weight": 0.35}, "default": False, "changed": True, "custom": ["existing"]}
    assert ovr(s, WE) == (("color", BLUE), ("cut_weight", 0.35))
    assert ovr(s, WD) == (("dash", True),)                                                      # 다른 상태는 기본 그대로
    items = [it for it in G(s).q(VG.vg_view, VP)[3] if it[1] == WE and it[0] == "line"]
    assert items and {it[4] for it in items} == {BLUE} and 0.35 in {it[3] for it in items}     # 실제 그려지는 선의 색·굵기
    fills = [it for it in G(s).q(VG.vg_view, VP)[3] if it[1] == WE and it[0] == "fill"]
    assert fills and {it[3] for it in fills} == {BLUE}                                           # 절단면 채움도 같은 색
    setf(s, "기존 원래", {"existing": "show"})
    use(s, "기존 원래")
    assert ovr(s, WE) is None                                                                   # show: 위상 그래픽을 쓰지 않는다
    setf(s, "기존 재정의", {"existing": "override"})
    use(s, "기존 재정의")
    assert ovr(s, WE) == (("color", BLUE), ("cut_weight", 0.35))                              # override: 표를 따른다
    lst = ok(s.run("phase.list", {}))
    assert lst["graphics"]["existing"] == {"color": BLUE, "cut_weight": 0.35} and lst["graphics_custom"] == ["existing"] and lst["graphics"]["demolished"] == {"dash": True}
    s.close()


def test_4_철거_파선을_끄고_신설에_그래픽을_줄_수_있다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    n0 = len([it for it in G(s).q(VG.vg_view, VP)[3] if it[1] == WD])
    assert n0 > 0                                                                               # 기본: 철거는 파선 조각으로 그려진다
    ok(s.run("phase.graphic.set", {"status": "demolished", "dash": False}))
    assert ovr(s, WD) is None and [it for it in G(s).q(VG.vg_view, VP)[3] if it[1] == WD] == []   # 파선을 뗐다: 원래 선(재정의 없음)
    r = ok(s.run("phase.graphic.set", {"status": "demolished", "color": "#cc0000", "dash": True}))
    assert r["graphic"] == {"dash": True, "color": "#cc0000"} and ovr(s, WD) == (("color", "#cc0000"), ("dash", True))
    ok(s.run("phase.graphic.set", {"status": "new", "halftone": True, "cut_weight": 0.5}))
    assert ovr(s, WN) == (("cut_weight", 0.5), ("halftone", True))
    ok(s.run("phase.graphic.set", {"status": "existing", "unset": ["color"]}))                  # 기본(회색)을 떼면 "원래 그래픽으로 보기"
    assert ovr(s, WE) is None and ok(s.run("phase.list", {}))["graphics_custom"] == ["existing", "new", "demolished"]
    s.close()


def test_4_기본과_같아지면_저장하지_않고_초기화한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h0 = hashes(s)
    r = ok(s.run("phase.graphic.set", {"status": "existing", "color": GRAY}))                   # 기본과 같은 값
    assert r["changed"] is False and r["default"] is True and hashes(s) == h0
    ok(s.run("phase.graphic.set", {"status": "temporary", "color": BLUE}))
    r = ok(s.run("phase.graphic.set", {"status": "temporary", "color": BLUE}))
    assert r["changed"] is False                                                                # 같은 값: 바뀐 것이 없다
    r = ok(s.run("phase.graphic.set", {"status": "temporary", "color": "#3366AA", "dash": True}))   # 대문자는 소문자로 저장한다
    assert r["default"] is False and r["graphic"] == {"dash": True, "color": BLUE}
    r = ok(s.run("phase.graphic.set", {"status": "temporary", "unset": ["color"]}))              # 기본으로 돌아왔다: 행이 없어진다
    assert r["default"] is True and r["custom"] == [] and hashes(s) == h0 and PH.cfg_of(PH.row_params(s.eng.st)) is None
    ok(s.run("phase.graphic.set", {"status": "demolished", "dash": False}))
    ok(s.run("phase.graphic.set", {"status": "demolished", "reset": True}))
    assert hashes(s) == h0
    s.close()


def test_4_한_번에_실행_취소된다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h0 = hashes(s)
    setf(s, "검토", REVIEW)
    h1 = hashes(s)
    ok(s.run("phase.graphic.set", {"status": "existing", "color": BLUE}))
    ok(s.run("history.undo", {}))
    assert hashes(s) == h1 and ovr(s, WE) == (("color", GRAY),)
    ok(s.run("history.undo", {}))
    assert hashes(s) == h0
    ok(s.run("history.redo", {}))
    assert hashes(s) == h1
    ok(s.run("phase.filter.set", {"name": "검토", "rename_to": "검토2", "shows": {"new": "show"}}))
    ok(s.run("history.undo", {}))
    assert hashes(s) == h1
    s.close()


# ---------------------------------------------------------------- 5. 지우기·이름 바꾸기와 뷰
def test_5_쓰는_뷰가_있는_필터는_지울_수_없다(tmp_path):
    """결정: 거부(PHASE_FILTER_IN_USE). 기본 필터로 몰래 되돌리면 그림이 바뀌므로 뷰를 먼저 바꾸게 한다(phase.delete 와 같은 규약)."""
    s = mk(tmp_path / "a.dobim")
    setf(s, "검토", REVIEW)
    use(s, "검토")
    h = hashes(s)
    e = err(s.run("phase.filter.set", {"name": "검토", "delete": True}), "PHASE_FILTER_IN_USE")
    assert e["details"]["views"] == 2 and sorted(e["details"]["sample"]) == sorted([VP, VE]) and hashes(s) == h
    assert [f["views"] for f in ok(s.run("phase.list", {}))["filters"] if f.get("custom")] == [2]
    use(s, "all", (VP,))
    err(s.run("phase.filter.set", {"name": "검토", "delete": True}), "PHASE_FILTER_IN_USE")     # 하나가 남았다
    use(s, "all", (VE,))
    ok(s.run("phase.filter.set", {"name": "검토", "delete": True}))
    assert shown_walls(s) == {WE, WN, WD, WT}
    s.close()


def test_5_이름을_바꾸면_쓰는_뷰와_종속_뷰가_함께_바뀐다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    setf(s, "검토", REVIEW)
    use(s, "검토", (VP,))
    ok(s.run("view.duplicate", {"id": VP, "mode": "dependent", "crop": [-1000, -1000, 3500, 5000], "new_id": F.VX1}))
    assert s.eng.st.el[F.VX1]["params"]["phase_filter"] == "검토"
    r = ok(s.run("phase.filter.set", {"name": "검토", "rename_to": "검토 새"}))
    assert r["views"] == 2
    assert s.eng.st.el[VP]["params"]["phase_filter"] == "검토 새" and s.eng.st.el[F.VX1]["params"]["phase_filter"] == "검토 새"
    assert shown_walls(s) == {WE, WD, WT} and status(s)["filter"] == "검토 새"
    ok(s.run("history.undo", {}))                                                               # 한 번에 돌아온다
    assert s.eng.st.el[VP]["params"]["phase_filter"] == "검토" and s.eng.st.el[F.VX1]["params"]["phase_filter"] == "검토"
    s.close()


def test_5_없는_필터는_뷰에_걸_수_없고_모르는_이름은_전체_보기로_본다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h = hashes(s)
    e = err(s.run("view.phase.set", {"id": VP, "filter": "없는 필터"}), "PHASE_FILTER_UNKNOWN")
    assert e["details"]["filter"] == "없는 필터" and e["details"]["filters"] == list(PH.FILTERS) and hashes(s) == h
    setf(s, "있는 필터", ALL_SHOW)
    assert err(s.run("view.phase.set", {"id": VP, "filter": "없는 필터"}), "PHASE_FILTER_UNKNOWN")["details"]["filters"] == list(PH.FILTERS) + ["있는 필터"]
    # 지운 필터를 쥔 뷰(가져온 파일 등)는 예외 없이 전체 보기로 그린다(규칙 조회는 늘 성공한다)
    cfg = PH.cfg_of({"name": "phases", "names": [P0], "filters": [{"name": "있는 필터", "shows": ALL_SHOW}]})
    assert PH.rule(cfg, "지운 필터")[0] is PH.FILTER_SHOWS["all"] and not PH.filter_known(cfg, "지운 필터")
    s.close()


# ---------------------------------------------------------------- 6. 저장·IFC 왕복·가져오기
def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _snapshot(s):
    return {"hashes": hashes(s), "list": ok(s.run("phase.list", {})), "status": status(s), "shown": shown_walls(s), "ovr": {w: ovr(s, w) for w in YS}}


def test_6_저장하고_다시_열어도_설정이_유지된다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    setf(s, "검토", REVIEW)
    ok(s.run("phase.graphic.set", {"status": "existing", "color": BLUE, "proj_weight": 0.25}))
    ok(s.run("phase.graphic.set", {"status": "temporary", "color": "#aa5500", "dash": True}))
    use(s, "검토")
    snap = _snapshot(s)
    s.close()
    s = kit.Session(tmp_path / "a.dobim", create=False)
    assert _snapshot(s) == snap and s.eng.st.ph == {PH.ID}
    assert ovr(s, WE) == (("color", BLUE), ("proj_weight", 0.25)) and ovr(s, WT) == (("color", "#aa5500"), ("dash", True))
    assert ok(s.run("model.validate", {}))["errors"] == 0
    ok(s.run("history.undo", {}))                                                                      # 다시 연 뒤에도 되돌리기가 된다
    assert hashes(s) != snap["hashes"]
    s.close()


def test_6_IFC_왕복에서_설정과_뷰의_필터_이름이_유지된다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": VP, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(b.run("phase.add", {"name": P1}))
        ok(b.run("phase.set", {"ids": [F.W2], "created": P0, "demolished": P1}))
        ok(b.run("phase.filter.set", {"name": "검토", "shows": REVIEW}))
        ok(b.run("phase.graphic.set", {"status": "demolished", "color": "#cc0000", "cut_weight": 0.5, "dash": True}))
        ok(b.run("view.phase.set", {"id": VP, "phase": P1, "filter": "검토"}))
        h = {k: v for k, v in b.hashes().items() if k != "rev"}
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        defs = {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.Name == PH.ID}
        assert defs[PH.ID]["params"]["filters"] == [{"name": "검토", "shows": REVIEW}] and defs[PH.ID]["params"]["graphics"] == {"demolished": {"color": "#cc0000", "cut_weight": 0.5, "dash": True}}
        assert _ifc_errors(f) == []                                                                # IFC4 검증 오류 0
        r = b.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"}, confirm=r["error"]["details"]["confirm_token"])["ok"]
        assert _ifc_errors(ifcopenshell.open(str(tmp_path / "x2.ifc"))) == []                       # IFC2X3 도 오류 0
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == h                  # 왕복 해시
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()                      # 왕복 바이트
        assert b.run("phase.list", {}, project="imp.dobim")["result"] == b.run("phase.list", {})["result"]
        assert b.env.engine("imp.dobim").st.el[VP]["params"]["phase_filter"] == "검토"
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_6_설정이_없으면_IFC_는_이전과_같다(tmp_path):
    """사용자 필터·그래픽을 쓰지 않은(또는 지운) 프로젝트의 IFC 에는 아무것도 더해지지 않는다."""
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        i0 = b.export("t0.ifc").read_bytes()
        ok(b.run("phase.filter.set", {"name": "검토", "shows": REVIEW}))
        ok(b.run("phase.graphic.set", {"status": "existing", "color": BLUE}))
        assert b.export("t1.ifc").read_bytes() != i0
        ok(b.run("phase.filter.set", {"name": "검토", "delete": True}))
        ok(b.run("phase.graphic.set", {"status": "existing", "reset": True}))
        assert b.export("t2.ifc").read_bytes() == i0
    finally:
        b.close()


def _tamper_ifc(tmp_path, src, dst, edit):
    import ifcopenshell
    f = ifcopenshell.open(str(tmp_path / src))
    edit(f)
    f.write(str(tmp_path / dst))


def test_6_가져올_때_목록에_없는_필터_이름은_그_키만_뗀다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": VP, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(b.run("phase.add", {"name": P1}))
        ok(b.run("phase.filter.set", {"name": "검토", "shows": REVIEW}))
        ok(b.run("view.phase.set", {"id": VP, "phase": P1, "filter": "검토"}))
        b.export("t.ifc")

        def drop_filters(f):   # 위상 목록 정의에서 사용자 필터를 뺀 파일(검사 해시는 다시 맞춘다)
            prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == PH.ID)
            d = json.loads(prop.NominalValue.wrappedValue)
            d["params"] = {k: v for k, v in d["params"].items() if k != "filters"}
            d["check"] = VD.check_of(PH.ID, d["kind"], d["params"])
            prop.NominalValue = f.createIfcText(VD.canon(d))
        _tamper_ifc(tmp_path, "t.ifc", "t_nofilter.ifc", drop_filters)
        r = b.import_ifc("t_nofilter.ifc", "nf.dobim")
        assert r["ok"], r
        assert any("위상 필터 이름이 위상 필터 목록에 없어" in x for x in r["result"]["warnings"])
        p = b.env.engine("nf.dobim").st.el[VP]["params"]
        assert "phase_filter" not in p and p["phase"] == P1                                       # 필터 키만 떼고 뷰와 위상은 그대로
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 값 검사·다른 위상 명령과의 상호작용
def test_7_행_값_검사는_정규형만_받는다():
    base = {"name": "phases", "names": ["기존", "신설"]}
    f1 = {"name": "검토", "shows": dict(REVIEW)}
    assert PH.params_error({**base, "filters": [f1]}) is None and PH.params_error({**base, "graphics": {"existing": {"color": BLUE}}}) is None
    assert PH.params_error({"name": "phases", "names": [PH.DEFAULT], "filters": [f1]}) is None                         # 기본 목록이어도 설정이 있으면 행이 있다
    assert K.row_params_error("phases", {**base, "filters": [f1], "graphics": {"existing": {"color": BLUE}, "demolished": {"dash": True, "color": "#cc0000"}}}) is None
    for bad in ({**base, "filters": []}, {**base, "filters": [f1, f1]}, {**base, "filters": [{"name": "all", "shows": dict(REVIEW)}]},                       # 비었다·이름 겹침·내장 이름
                {**base, "filters": [{"name": "임시만", "shows": dict(REVIEW)}]}, {**base, "filters": [{"name": "x", "shows": {"existing": "hide"}}]},       # 일람표 이름·상태 일부만
                {**base, "filters": [{"name": "x", "shows": {**REVIEW, "new": "gone"}}]}, {**base, "filters": [{"name": "x", "shows": {**REVIEW, "future": "hide"}}]},   # 값·모르는 상태
                {**base, "filters": [{"name": "x", "shows": dict(REVIEW), "extra": 1}]}, {**base, "filters": "x"},
                {**base, "graphics": {}}, {**base, "graphics": {"future": {"color": BLUE}}}, {**base, "graphics": {"demolished": {"dash": True}}},                  # 비었다·모르는 상태·기본과 같다
                {**base, "graphics": {"new": {}}}, {**base, "graphics": {"existing": {"color": GRAY}}}, {**base, "graphics": {"existing": {"color": "red"}}},      # 기본과 같다(없는 기본)·같은 값·색 형식
                {**base, "graphics": {"existing": {"cut_weight": 9.0}}}, {**base, "graphics": {"existing": {"cut_weight": 1}}}, {**base, "graphics": {"existing": {"dash": False}}},
                {**base, "graphics": {"existing": {"hidden": True}}}):  # 굵기 범위·정수·거짓 값·키
        assert PH.params_error(bad) is not None, bad
        assert K.row_params_error("phases", bad) is not None, bad
    ordered = {**base, "graphics": {"temporary": {"dash": True, "color": BLUE}, "existing": {"color": BLUE}}, "filters": [{"name": "x", "shows": dict(reversed(list(REVIEW.items())))}]}
    assert PH.params_error(ordered) is None                                                                              # 키 순서는 저장 글(키 정렬 JSON)을 왕복하면 사라지므로 보지 않는다
    assert PH.cfg_of(ordered) == PH.cfg_of({**base, "graphics": {"existing": {"color": BLUE}, "temporary": {"color": BLUE, "dash": True}}, "filters": [{"name": "x", "shows": dict(REVIEW)}]})
    assert PH.params_error({**base, "graphics": {"existing": {}}}) is None                                                # 기본에 그래픽이 있는 상태의 빈 그래픽 = 원래 그래픽으로 보기
    assert PH.params_of(["a", "b"], filters=[f1], graphics={"demolished": {"dash": True, "color": BLUE}}) == {
        "name": "phases", "names": ["a", "b"], "filters": [f1], "graphics": {"demolished": {"dash": True, "color": BLUE}}}


def test_7_정의_왕복은_변조를_알아본다():
    good = {"name": "phases", "names": ["기존", "신설"], "filters": [{"name": "검토", "shows": dict(REVIEW)}], "graphics": {"existing": {"color": BLUE}}}

    def parse(p):
        return VD.parse_def(PH.ID, VD.def_text(PH.ID, {"kind": "phases", "family_id": "project.phases", "params": p}))
    assert parse(good)["params"] == good
    for bad in ({**good, "filters": [{"name": "x\ud800", "shows": dict(REVIEW)}]}, {**good, "filters": [{"name": "all", "shows": dict(REVIEW)}]}, {**good, "graphics": {"existing": {"color": "red"}}}):
        with pytest.raises(ValueError):
            parse(bad)
    d = json.loads(VD.def_text(PH.ID, {"kind": "phases", "family_id": "project.phases", "params": good}))
    d["params"] = {**good, "filters": []}
    with pytest.raises(ValueError):
        VD.parse_def(PH.ID, VD.canon(d))


def test_7_위상_추가_이름_바꾸기_지우기_기준_정하기가_설정을_잃지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    setf(s, "검토", REVIEW)
    ok(s.run("phase.graphic.set", {"status": "existing", "color": BLUE}))
    use(s, "검토", (VP,))

    def cfg():
        return PH.cfg_of(PH.row_params(s.eng.st))
    c0 = cfg()
    assert c0 is not None
    ok(s.run("phase.add", {"name": "넷째"}))
    assert cfg() == c0
    ok(s.run("phase.rename", {"name": P1, "new_name": "공사"}))
    assert cfg() == c0 and s.eng.st.el[VP]["params"]["phase"] == "공사" and s.eng.st.el[VP]["params"]["phase_filter"] == "검토"
    ok(s.run("phase.work.set", {"phase": "공사"}))
    assert cfg() == c0
    ok(s.run("phase.work.set", {"reset": True}))
    ok(s.run("phase.set", {"ids": [WN], "unset": ["created"]}))
    ok(s.run("phase.delete", {"name": "넷째"}))
    assert cfg() == c0
    s.close()


def test_7_위상_이름이_다른_프로젝트에서도_사용자_필터는_상태_이름으로_정해진다(tmp_path):
    """필터는 위상 이름이 아니라 상태(기존·신설·철거·임시)로 정한다: 위상을 더하거나 이름을 바꿔도 필터 표는 같다."""
    s = mk(tmp_path / "a.dobim")
    setf(s, "검토", REVIEW)
    use(s, "검토")
    w0 = shown_walls(s)
    ok(s.run("phase.rename", {"name": P2, "new_name": "먼 훗날"}))
    ok(s.run("phase.add", {"name": "더 훗날"}))
    assert shown_walls(s) == w0
    s.close()


# ---------------------------------------------------------------- 8. 일람표 비교의 임시 상태·증분·명령 등록
COMPARE_TABLE = {"category": "walls", "fields": ["phase_status", "area", "count"], "group_by": ["phase_status"], "itemize": False, "units": "m"}


def test_8_공사_전후_비교는_임시가_있을_때만_임시_상태_항목을_더한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("schedule.compare", {"by": "phases", "phase": P1, "table": COMPARE_TABLE}))
    assert [x["state"] for x in r["states"]] == ["existing", "demolished", "new", "temporary"]
    t = r["states"][3]
    assert t["label"] == "임시" and t["matched"] == 1 and t["totals"]["count"] == 1
    assert r["before"]["totals"]["count"] == 2 and r["after"]["totals"]["count"] == 2                 # 전·후에는 임시가 들지 않는다(130절 그대로)
    r2 = ok(s.run("schedule.compare", {"by": "phases", "phase": P1, "takeoff": {"categories": ["walls"], "units": "m"}}))
    assert [x["state"] for x in r2["states"]] == ["existing", "demolished", "new", "temporary"]
    r3 = ok(s.run("schedule.compare", {"by": "phases", "phase": P0, "table": COMPARE_TABLE}))          # 기존 위상 기준: 같은 위상에서 짓고 헐린 것은 WO(기존 위상) 하나
    assert [x["state"] for x in r3["states"]][-1] == "temporary" and r3["states"][-1]["matched"] == 1
    s.close()


def test_8_임시가_없으면_상태_목록과_응답_키가_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", temp=False)
    r = ok(s.run("schedule.compare", {"by": "phases", "phase": P1, "table": COMPARE_TABLE}))
    assert [x["state"] for x in r["states"]] == ["existing", "demolished", "new"]
    assert set(r) == {"by", "phase", "kind", "units", "columns", "states", "before", "after", "net_change", "category"}
    s.close()


def test_8_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    steps = (lambda: setf(s, "검토", REVIEW), lambda: use(s, "검토"), lambda: ok(s.run("phase.graphic.set", {"status": "existing", "color": BLUE})),
             lambda: setf(s, "검토", {"temporary": "hide"}), lambda: ok(s.run("phase.graphic.set", {"status": "demolished", "dash": False})),
             lambda: ok(s.run("history.undo", {})), lambda: ok(s.run("phase.filter.set", {"name": "검토", "rename_to": "검토2"})), lambda: ok(s.run("history.undo", {})),
             lambda: use(s, "all"), lambda: ok(s.run("phase.filter.set", {"name": "검토", "delete": True})), lambda: ok(s.run("history.undo", {})))
    for st in steps:
        st()
        s.eng.sync()
        g, r = s.eng.g, ref(s)
        for v in (VP, VE):
            assert g.q(VG.shown_scene, v) == VG.shown_scene(r, v)
            assert g.q(VG.vg_view, v, False) == VG.vg_view(r, v, False)
            assert g.q(PHV.view_rule, v) == PHV.view_rule(r, v)
    s.close()


def test_8_명령_등록과_오류_코드(base):
    from dobim_core import registry
    from dobim_core.errors import EXIT_CODES
    reg = registry.load()
    assert len(reg) == 448   # 명령 1개(phase.move)를 더한 W2 일흔여섯 번째 PR 이 445 -> 446 으로 고쳤다, 명령 2개(spacesep.create·spacesep.set)를 더한 W2 여든한 번째 PR 이 446 -> 448 로 고쳤다
    for n in ("phase.filter.set", "phase.graphic.set"):
        assert n in reg and reg[n].examples and reg[n].kind == "mutation" and reg[n].risk == "write" and reg[n].group == "project.phases" and reg[n].since == "0.72", n
    assert {"PHASE_FILTER_UNKNOWN", "PHASE_FILTER_IN_USE"} <= set(EXIT_CODES)
    assert ok(base.run("commands.describe", {"name": "phase.filter.set"}))["name"] == "phase.filter.set"


@pytest.mark.parametrize("name", ["phase.filter.set", "phase.graphic.set", "phase.list", "phase.status", "view.phase.set"])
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
