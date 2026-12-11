# SPDX-License-Identifier: MPL-2.0
"""W2 일흔한 번째 PR 기능 3(phase.follow_host 의 same_effect: "그림 같은 값" 모드, baseline.md 130절).

phase.follow_host 는 문·창의 자기 속성 중 호스트 벽과 글자 그대로 같은 값만 지웠다(129.3). 호스트에 위상 속성이 없고 문 자신의 생성 위상이 첫 위상(기본 판정과 같다)이거나,
생성 위상이 없는 호스트와 같은 철거 위상을 가진 문처럼 그림이 같은 값도 kept 로 남았다. same_effect=true 는 판정 효과(위상: 생성·철거 번호, 옵션: 알려진 소속)가 같으면 지운다.
1. 효과가 같은 값을 지운다(기본은 이전 그대로)  2. 효과가 다르면 건드리지 않는다(옵션 포함)  3. 그림·장면·일람표가 달라지지 않는다  4. 응답(by_effect)·dry_run·실행 취소·두 번째 실행
합성 데이터만 쓴다."""
import kit
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import viewopt as OPV  # noqa: F401
from dobim_core import viewphase as PHV
from dobim_core import viewvg as VG

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
SET, A, B = "로비 배치", "A안", "B안"
WN_, WA, WD, WB = (kit.mkid("1", n) for n in (971, 972, 973, 974))        # 속성 없는 호스트 · 신설(생성만) 호스트 · 신설에서 철거하는 호스트(생성 속성 없음) · B안 호스트
D1, D2, D3, D4, D5, D6, D7, D8 = (kit.mkid("2", n) for n in (971, 972, 973, 974, 975, 976, 977, 978))
VP, VE = kit.mkid("4", 971), kit.mkid("4", 972)
WALL = {"level": LV, "thickness": 200, "height": 3000}
DOOR = {"offset": 1500, "width": 900, "height": 2100}
FILTERS = ("all", "new", "existing_new", "demolition")
# 문마다(호스트, 자기 속성) — 글자 그대로 같은가 / 효과가 같은가
#   D1: 속성 없는 호스트 + 생성 기존(첫 위상)        글자 다름 · 효과 같음(둘 다 기본 판정)
#   D2: 속성 없는 호스트 + 생성 신설                 글자 다름 · 효과 다름
#   D3: 신설 호스트 + 생성 신설                      글자 같음
#   D4: 철거 호스트(생성 없음, 철거 신설) + (기존, 신설)  글자 다름 · 효과 같음(생성 없음 = 첫 위상 = 기존)
#   D5: 신설 호스트 + (신설, 신설)                   글자 다름 · 효과 다름(철거가 더 있다)
#   D6: B안 호스트 + B안                             글자 같음(옵션)
#   D7: 속성 없는 호스트 + A안(주 옵션)               옵션: 글자 다름 · 효과 다름(뷰가 B안을 고르면 숨는다)
#   D8: 속성 없는 호스트 + 속성 없음                  이미 따른다


def ok(r):
    assert r["ok"], r
    return r["result"]


def mk(path):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, y in ((WN_, 0), (WA, 4000), (WD, 8000), (WB, 12000)):
        ok(s.run("wall.create", {"id": w, "axis": [0, y, 9000, y], **WALL}))
    for d, w, off in ((D1, WN_, 1000), (D2, WN_, 3000), (D3, WA, 1000), (D4, WD, 1000), (D5, WA, 3000), (D6, WB, 1000), (D7, WN_, 5000), (D8, WN_, 7000)):
        ok(s.run("door.place", {"id": d, "host": w, **DOOR, "offset": off}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.add", {"name": P2}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("phase.set", {"ids": [WA], "created": P1}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [D1], "created": P0}))
    ok(s.run("phase.set", {"ids": [D2, D3], "created": P1}))
    ok(s.run("phase.set", {"ids": [D4], "created": P0, "demolished": P1}))
    ok(s.run("phase.set", {"ids": [D5], "created": P1, "demolished": P1}))
    ok(s.run("dopt.assign", {"ids": [WB, D6], "set": SET, "option": B, "hosted": False}))
    ok(s.run("dopt.assign", {"ids": [D7], "set": SET, "option": A, "hosted": False}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.create", {"id": VE, "name": "북측", "type": "elevation", "dir": "N", "scale": 100}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "all"}))
    ok(s.run("view.phase.set", {"id": VE, "phase": P1, "filter": "all"}))
    s.eng.sync()
    return s


def pset(s, eid, name):
    return s.eng.ifc.get_psets(eid).get(name)


def own(s, eid):
    return pset(s, eid, PH.PSET), pset(s, eid, "DesignOption")


def look(s):
    """그림이 같아야 하는 것: 모든 위상 필터·옵션 선택의 장면 요소 집합과 내보내기 그림(vg_view)."""
    out = {}
    for flt in FILTERS:
        for v in (VP, VE):
            ok(s.run("view.phase.set", {"id": v, "phase": P1, "filter": flt}))
        s.eng.sync()
        for v in (VP, VE):
            out[("phase", flt, v)] = (tuple((t[0], t[1]) for t in s.eng.g.q(VG.shown_scene, v)), s.eng.g.q(VG.vg_view, v, False))
    for v in (VP, VE):
        ok(s.run("view.phase.set", {"id": v, "phase": P1, "filter": "all"}))
    for opt in (A, B):
        for v in (VP, VE):
            ok(s.run("view.dopt.set", {"id": v, "set": SET, "option": opt}))
        s.eng.sync()
        for v in (VP, VE):
            out[("option", opt, v)] = (tuple((t[0], t[1]) for t in s.eng.g.q(VG.shown_scene, v)), s.eng.g.q(VG.vg_view, v, False))
    for v in (VP, VE):
        ok(s.run("view.dopt.set", {"id": v, "clear": True}))
    s.eng.sync()
    return out


def sched(s):
    res = {}
    for kw in ({"phase": P1, "phase_filter": "demolished"}, {"phase": P1, "phase_filter": "new"}, {"phase": P1, "phase_filter": "existing_new"}, {"phase": P1, "phase_filter": "temporary"},
               {"phase": P0}, {"phase": P2}, {"options": {SET: A}}, {"options": {SET: B}}):
        res[str(kw)] = sorted(tuple(r) for r in ok(s.run("schedule.table", {"category": "doors", "fields": ["id", "phase_status"], **kw}))["items"])
    return res


# ---------------------------------------------------------------- 1. 효과가 같은 값
def test_1_기본은_이전처럼_글자_그대로_같은_값만_지운다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.follow_host", {}))
    assert r["phase"]["cleared"] == [D3] and "by_effect" not in r["phase"]                        # 이전 응답과 같다(키도 같다)
    assert {k["id"] for k in r["phase"]["kept"]} == {D1, D2, D4, D5}
    s.close()


def test_1_same_effect_는_효과가_같은_위상_값도_지운다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.follow_host", {"same_effect": True, "attrs": ["phase"]}))
    assert set(r["phase"]["cleared"]) == {D1, D3, D4} and set(r["phase"]["by_effect"]) == {D1, D4}   # D3 는 글자도 같아 by_effect 에 들지 않는다
    assert {k["id"] for k in r["phase"]["kept"]} == {D2, D5} and r["phase"]["kept_count"] == 2
    assert own(s, D1)[0] is None and own(s, D4)[0] is None and own(s, D3)[0] is None
    assert own(s, D2)[0] is not None and own(s, D5)[0] is not None                                    # 효과가 다른 값은 그대로
    s.close()


def test_1_효과가_다르면_옵션도_건드리지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.follow_host", {"same_effect": True, "attrs": ["option"]}))
    assert r["option"]["cleared"] == [D6] and r["option"]["by_effect"] == []                          # D6(B안·호스트도 B안)만. D7(주 옵션 A안)은 호스트가 속성이 없어 효과가 다르다
    assert {k["id"] for k in r["option"]["kept"]} == {D7}
    assert own(s, D7)[1] is not None
    s.close()


def test_1_위상_이름이_목록에_없는_생성은_첫_위상으로_본다():
    """효과 키는 phases.status 가 이름을 번호로 바꾸는 규칙과 같다."""
    from dobim_core.commands_phase import _effect_key
    names = ("기존", "신설")
    assert _effect_key("phase", names, (), (None, None)) == _effect_key("phase", names, (), ("기존", None)) == _effect_key("phase", names, (), ("없는 이름", "없는 이름")) == (0, None)
    assert _effect_key("phase", names, (), ("신설", None)) == (1, None) and _effect_key("phase", names, (), (None, "신설")) == (0, 1)
    sets = (("S", ("a", "b"), "a"),)
    assert _effect_key("option", names, sets, (None, None)) is None and _effect_key("option", names, sets, ("S", "b")) == ("S", "b")
    assert _effect_key("option", names, sets, ("없는 세트", "b")) is None                           # 모르는 소속은 주 모델처럼 늘 보인다


# ---------------------------------------------------------------- 2. 그림·일람표가 달라지지 않는다
def test_2_지워도_그림_장면_일람표가_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    before, sb = look(s), sched(s)
    r = ok(s.run("phase.follow_host", {"same_effect": True}))
    assert set(r["changed"]) >= {D1, D3, D4, D6}
    after, sa = look(s), sched(s)
    assert before == after and sb == sa
    s.close()


def test_2_호스트가_바뀌면_효과가_같아서_지운_문도_따라간다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.follow_host", {"same_effect": True, "attrs": ["phase"]}))
    ok(s.run("phase.set", {"ids": [WN_], "created": P1}))                                              # 속성이 없던 호스트가 신설이 된다: D1 은 이제 따른다
    s.eng.sync()
    got = {i["id"]: i for i in ok(s.run("phase.status", {"view": VP, "ids": [D1, D8]}))["items"]}
    assert got[D1]["status"] == "new" and got[D1]["follows"] == WN_
    s.close()


# ---------------------------------------------------------------- 3. dry_run·실행 취소·두 번째 실행
def test_3_dry_run_은_같은_응답을_내고_아무것도_바꾸지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    snap = {d: own(s, d) for d in (D1, D2, D3, D4, D5, D6, D7, D8)}
    d = ok(s.run("phase.follow_host", {"same_effect": True}, dry_run=True))   # 봉투의 dry_run
    assert {x: own(s, x) for x in snap} == snap
    r = ok(s.run("phase.follow_host", {"same_effect": True}))
    assert d == r
    s.close()


def test_3_실행_취소_한_번에_모두_돌아오고_두_번째_실행은_아무것도_안_바꾼다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    snap = {d: own(s, d) for d in (D1, D2, D3, D4, D5, D6, D7, D8)}
    ok(s.run("phase.follow_host", {"same_effect": True}))
    r2 = ok(s.run("phase.follow_host", {"same_effect": True}))
    assert r2["changed"] == [] and r2["phase"]["cleared"] == [] and r2["phase"]["by_effect"] == []
    ok(s.run("history.undo", {}))
    assert {x: own(s, x) for x in snap} == snap
    s.close()


def test_3_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    steps = (lambda: ok(s.run("phase.follow_host", {"same_effect": True})), lambda: ok(s.run("history.undo", {})), lambda: ok(s.run("phase.follow_host", {"same_effect": True, "ids": [WD]})))
    for st in steps:
        st()
        s.eng.sync()
        g, r = s.eng.g, RefGraph(_Inputs(s.eng))
        assert g.q(PHV.phase_eff) == PHV.phase_eff(r)
        for v in (VP, VE):
            assert g.q(VG.shown_scene, v) == VG.shown_scene(r, v)
    s.close()
