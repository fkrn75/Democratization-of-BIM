# SPDX-License-Identifier: MPL-2.0
"""W2 일흔 번째 PR 기능 2(위상·옵션 일괄 호스트 따르기 phase.follow_host, baseline.md 129절).

문·창은 자기 위상·옵션 속성이 없으면 호스트 벽을 따른다(126절). 하나씩 되돌리는 길은 있었다(phase.set clear·dopt.unassign, 127절)지만, 기존 프로젝트에서 수백 개 개구부의
속성을 한 번에 정리하는 길이 없었다. phase.follow_host 는 문·창의 자기 속성 중 호스트 벽과 같은 값만 지우고(그림·일람표는 달라지지 않는다) 다른 값은 건드리지 않고 보고한다.
1. 전체·벽·문 선택, 속성 선택  2. 호스트와 다른 값·호스트에 속성이 없는 경우는 건드리지 않고 보고
3. 그림·장면·일람표가 달라지지 않는다  4. dry_run·실행 취소·다시 실행·두 번째 실행은 아무것도 안 바꾼다  5. 검증 오류·건너뜀·IFC·저장  6. 증분 == 전체
합성 데이터만 쓴다."""
import kit
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import scene as SC  # noqa: F401
from dobim_core import viewphase as PHV
from dobim_core import viewopt as OPV  # noqa: F401
from dobim_core import viewvg as VG

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
SET, A, B = "로비 배치", "A안", "B안"
WE, WD, WN, WB, WM = (kit.mkid("1", n) for n in (981, 982, 983, 984, 985))     # 기존(속성 없음) · 철거(신설에서 철거) · 신설 · B안(+신설) · 주 모델
DD, DX, DY, DZ, DEX = (kit.mkid("2", n) for n in (981, 982, 983, 984, 985))     # 철거 벽 WD 의 문 3(속성 없음 · 호스트와 같은 속성 · 다른 속성) · 신설 벽 WN 의 문(같은 속성) · 기존 벽 WE 의 문(호스트에 속성이 없다)
DB1, DB2, DB3 = (kit.mkid("2", n) for n in (986, 987, 988))                      # B안 벽 WB 의 문: 위상·옵션이 호스트와 같다 · 위상은 같고 옵션이 다르다 · 속성 없음
WIN = kit.mkid("3", 981)                                                          # 철거 벽 WD 의 창(패밀리 인스턴스, 호스트와 같은 속성)
FREE = kit.mkid("3", 982)                                                         # 호스트 없이 서는 인스턴스
VP, VE = kit.mkid("4", 981), kit.mkid("4", 982)
WALL = {"level": LV, "thickness": 200, "height": 3000}
DOOR = {"offset": 1500, "width": 900, "height": 2100}
FILTERS = ("all", "new", "existing_new", "demolition")


def ok(r):
    assert r["ok"], r
    return r["result"]


def door(s, did, host, off):
    ok(s.run("door.place", {"id": did, "host": host, **DOOR, "offset": off}))


def mk(path):
    """위상 [기존, 신설, 추후] + 옵션 세트(A안·B안). 문은 위상이 하나일 때 놓아 속성이 없고 그 뒤 속성을 준다."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, y in ((WE, 0), (WD, 5000), (WN, 8000), (WB, 12000), (WM, 16000)):
        ok(s.run("wall.create", {"id": w, "axis": [0, y, 9000, y], **WALL}))
    for d, w, off in ((DD, WD, 1000), (DX, WD, 3000), (DY, WD, 5000), (DZ, WN, 3000), (DEX, WE, 3000), (DB1, WB, 1000), (DB2, WB, 3000), (DB3, WB, 5000)):
        door(s, d, w, off)
    ok(s.run("family.place", {"id": WIN, "family": "window.fixed", "host": WD, "offset": 7000}))
    ok(s.run("family.place", {"id": FREE, "family": "column.section", "type_values": {"section": "round", "width": 500, "depth": 500}, "level": LV, "position": [2000, 20000]}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.add", {"name": P2}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [WN, WB], "created": P1}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B, "hosted": False}))
    ok(s.run("phase.set", {"ids": [DX, WIN], "demolished": P1}))                    # 호스트 WD 와 같은 속성
    ok(s.run("phase.set", {"ids": [DY], "created": P0, "demolished": P2}))           # 호스트와 다른 속성
    ok(s.run("phase.set", {"ids": [DZ, DB1, DB2], "created": P1}))                   # 호스트 WN·WB 와 같은 생성 위상
    ok(s.run("phase.set", {"ids": [DEX], "created": P1}))                            # 호스트 WE 에는 속성이 없다
    ok(s.run("dopt.assign", {"ids": [DB1], "set": SET, "option": B, "hosted": False}))   # 호스트와 같은 옵션
    ok(s.run("dopt.assign", {"ids": [DB2], "set": SET, "option": A, "hosted": False}))   # 호스트와 다른 옵션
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


def snapshot(s):
    """모든 문·창의 자기 속성(위상, 옵션)."""
    return {e: own(s, e) for e in (DD, DX, DY, DZ, DEX, DB1, DB2, DB3, WIN, WE, WD, WN, WB, WM)}


def look(s):
    """그림이 같아야 하는 것: 모든 위상 필터·옵션 선택의 장면 요소 집합과 내보내기 그림(vg_view)."""
    out = {}
    for flt in FILTERS:
        for v in (VP, VE):
            ok(s.run("view.phase.set", {"id": v, "phase": P1, "filter": flt}))
        s.eng.sync()
        for v in (VP, VE):
            out[("phase", flt, v)] = (tuple((t[0], t[1]) for t in s.eng.g.q(VG.shown_scene, v)), s.eng.g.q(VG.vg_view, v, False))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "all"}))
    ok(s.run("view.phase.set", {"id": VE, "phase": P1, "filter": "all"}))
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
    """일람표(위상·옵션 인자): 문 id 집합."""
    res = {}
    for kw in ({"phase": P1, "phase_filter": "demolished"}, {"phase": P1, "phase_filter": "new"}, {"phase": P1, "phase_filter": "existing_new"},
               {"options": {SET: A}}, {"options": {SET: B}}):
        res[str(kw)] = sorted(r[0] for r in ok(s.run("schedule.table", {"category": "doors", "fields": ["id"], **kw}))["items"])
    return res


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


# ================================================================ 1. 선택과 속성
def test_1_전제_자기_속성이_있는_문과_따르는_문이_섞여_있다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    assert pset(s, DD, PH.PSET) is None and pset(s, DX, PH.PSET) is not None and pset(s, DB1, "DesignOption") is not None
    fo = s.eng.g.q(PHV.phase_followers)
    assert DD in fo and DX not in fo and DEX not in fo                            # DEX 의 호스트 WE 는 속성이 없다
    s.close()


def test_1_ids_생략은_프로젝트의_모든_문_창을_대상으로_호스트와_같은_속성만_지운다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.follow_host", {}))
    assert r["openings"] == 9                                                     # 문 8 + 창 1(자립 인스턴스는 호스트 벽에 놓이지 않아 세지 않는다)
    assert len(r["phase"]["cleared"]) == 5 and set(r["phase"]["cleared"]) == {DX, WIN, DZ, DB1, DB2}
    assert {k["id"] for k in r["phase"]["kept"]} == {DY, DEX}
    assert r["phase"]["already"] == 2 and r["phase"]["kept_count"] == 2          # DD·DB3 은 이미 호스트를 따른다
    assert r["option"]["cleared"] == [DB1] and {k["id"] for k in r["option"]["kept"]} == {DB2} and r["option"]["already"] == 7
    assert set(r["changed"]) == {DX, WIN, DZ, DB1, DB2}
    after = snapshot(s)
    assert after[DX] == (None, None) and after[WIN] == (None, None) and after[DZ] == (None, None) and after[DB1] == (None, None)   # 지운 요소는 속성셋이 비어 남지 않는다
    assert after[DB2][0] is None and after[DB2][1] is not None                    # DB2: 위상은 지우고 옵션(호스트와 다름)은 남긴다
    assert after[DY][0] is not None and after[DEX][0] is not None                 # 호스트와 다른 값은 그대로
    assert after[WD][0] is not None and after[WB][0] is not None and after[WB][1] is not None   # 호스트 벽은 건드리지 않는다
    s.close()


def test_1_kept_는_호스트와_자기_값을_알린다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.follow_host", {}))
    k = {x["id"]: x for x in r["phase"]["kept"]}
    assert k[DY] == {"id": DY, "host": WD, "own": {"created": P0, "demolished": P2}, "host_value": {"created": None, "demolished": P1}}
    assert k[DEX] == {"id": DEX, "host": WE, "own": {"created": P1, "demolished": None}, "host_value": {"created": None, "demolished": None}}   # 호스트에 속성이 없으면 같지 않다
    ko = r["option"]["kept"][0]
    assert ko == {"id": DB2, "host": WB, "own": {"set": SET, "option": A}, "host_value": {"set": SET, "option": B}}
    s.close()


def test_1_벽을_주면_그_벽의_문_창_전부가_대상이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.follow_host", {"ids": [WD]}))
    assert r["openings"] == 4 and set(r["changed"]) == {DX, WIN}                  # WD 의 DD·DX·DY·WIN
    assert {k["id"] for k in r["phase"]["kept"]} == {DY}
    assert snapshot(s)[DZ][0] is not None                                          # 다른 벽의 문은 그대로
    s.close()


def test_1_문_창을_직접_주고_속성을_고른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.follow_host", {"ids": [DB1, DB2, DD], "attrs": ["option"]}))
    assert "phase" not in r and r["option"]["cleared"] == [DB1] and set(r["changed"]) == {DB1}
    assert pset(s, DB1, PH.PSET) is not None                                       # 위상은 건드리지 않았다
    assert pset(s, DB1, "DesignOption") is None
    r = ok(s.run("phase.follow_host", {"ids": [DB1, DB2], "attrs": ["phase"]}))
    assert "option" not in r and r["phase"]["cleared"] == [DB1, DB2]
    s.close()


def test_1_두_번째_실행은_아무것도_바꾸지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.follow_host", {}))
    snap = snapshot(s)
    rev = s.eng.rev
    r = ok(s.run("phase.follow_host", {}))
    assert r["changed"] == [] and r["phase"]["cleared"] == [] and r["option"]["cleared"] == []
    assert snapshot(s) == snap and s.eng.rev == rev                               # 효과가 없어 개정도 오르지 않는다
    s.close()


# ================================================================ 2. 그림·일람표는 달라지지 않는다
def test_2_지워도_그림_장면_일람표가_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    before, sb = look(s), sched(s)
    ok(s.run("phase.follow_host", {}))
    assert look(s) == before                                                       # 모든 위상 필터·옵션 선택의 장면·내보내기 그림이 같다
    assert sched(s) == sb
    s.close()


def test_2_호스트가_바뀌면_따르던_문은_따라간다(tmp_path):
    """지운 뒤에는 호스트 따르기라 호스트의 속성을 바꾸면 문도 따라간다(이전에는 자기 속성이 남아 따로 놀았다)."""
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.follow_host", {}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P2}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "existing_new"}))
    s.eng.sync()
    shown = {t[1] for t in s.eng.g.q(VG.shown_scene, VP)}
    assert WD in shown and DX in shown and WIN in shown                          # 호스트가 추후 철거로 바뀌어 신설 위상에서는 기존이다
    s.close()


# ================================================================ 3. dry_run·실행 취소
def test_3_dry_run_은_같은_응답을_내고_아무것도_바꾸지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    snap = snapshot(s)
    rev = s.eng.rev
    r = s.run("phase.follow_host", {}, dry_run=True)
    assert r["ok"] and r.get("dry_run") is True and set(r["result"]["changed"]) == {DX, WIN, DZ, DB1, DB2}
    assert snapshot(s) == snap and s.eng.rev == rev
    real = ok(s.run("phase.follow_host", {}))
    assert real == r["result"]                                                     # 미리 보기와 실제 실행의 응답이 같다
    s.close()


def test_3_실행_취소_한_번에_모두_돌아온다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    snap = snapshot(s)
    ok(s.run("phase.follow_host", {}))
    assert snapshot(s) != snap
    ok(s.run("history.undo", {}))
    assert snapshot(s) == snap
    ok(s.run("history.redo", {}))
    assert snapshot(s)[DX] == (None, None)
    ok(s.run("history.undo", {}))
    assert snapshot(s) == snap
    s.close()


# ================================================================ 4. 검증·건너뜀·IFC·저장
def test_4_호스트에_놓이지_않은_요소는_건너뛰고_알린다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.follow_host", {"ids": [FREE, WM, DX]}))
    assert r["skipped"] == [FREE] and r["openings"] == 1 and r["changed"] == [DX]  # WM 은 벽이지만 문이 없다
    s.close()


def test_4_없는_id_와_잘못된_인자는_거절한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    snap = snapshot(s)
    for args in ({"ids": [kit.mkid("2", 999)]}, {"ids": []}, {"attrs": []}, {"attrs": ["size"]}, {"ids": None}, {"attrs": ["phase", "option", "phase"]}):
        assert not s.run("phase.follow_host", args)["ok"], args
    assert snapshot(s) == snap
    s.close()


def test_4_문이_없는_프로젝트는_경고만_한다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WE, "axis": [0, 0, 5000, 0], **WALL}))
    r = s.run("phase.follow_host", {})
    assert r["ok"] and r["result"]["openings"] == 0 and r["result"]["changed"] == [] and r.get("warnings")
    s.close()


def test_4_저장하고_다시_열어도_지운_상태다(tmp_path):
    p = tmp_path / "a.dobim"
    s = mk(p)
    ok(s.run("phase.follow_host", {}))
    s.close()
    s2 = kit.Session(p, create=False)
    assert own(s2, DX) == (None, None) and own(s2, DB1) == (None, None) and own(s2, DY)[0] is not None
    s2.eng.sync()
    assert s2.eng.g.q(PHV.phase_followers).get(DX) == WD                           # 이제 호스트를 따른다
    s2.close()


def test_4_IFC_속성셋이_지워져_내보낸다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.follow_host", {}))
    r = s.run("ifc.export", {"path": "o.ifc"})
    if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
        r = s.run("ifc.export", {"path": "o.ifc"}, confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], r
    txt = (tmp_path / "o.ifc").read_text(encoding="utf-8", errors="replace")
    assert txt.count("'Phasing'") >= 1                                             # 호스트 벽·호스트와 다른 문의 속성은 남는다
    s.close()


# ================================================================ 5. 증분 == 전체
def test_5_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    steps = (lambda: ok(s.run("phase.follow_host", {})), lambda: ok(s.run("history.undo", {})), lambda: ok(s.run("phase.follow_host", {"ids": [WD], "attrs": ["phase"]})),
             lambda: ok(s.run("phase.set", {"ids": [WD], "created": P1})), lambda: ok(s.run("history.undo", {})))
    for st in steps:
        st()
        s.eng.sync()
        g, r = s.eng.g, ref(s)
        assert g.q(PHV.phase_eff) == PHV.phase_eff(r) and g.q(OPV.option_eff) == OPV.option_eff(r)
        for v in (VP, VE):
            assert g.q(VG.shown_scene, v) == VG.shown_scene(r, v)
    s.close()
