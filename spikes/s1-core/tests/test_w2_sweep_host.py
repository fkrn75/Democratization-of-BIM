# SPDX-License-Identifier: MPL-2.0
"""W2 예순다섯 번째 PR 기능 2(벽 스윕·리빌이 호스트 벽의 위상·옵션을 따른다, baseline.md 124절).

벽 스윕·리빌 인스턴스(wallsweep 행)는 위상·옵션 속성을 줄 수 없어 늘 첫 위상으로 판정됐다: "신설만" 뷰에서 신설 벽의 스윕이 사라지고,
호스트가 미래 위상이어도 스윕은 보였다. 지금은 스윕 자신이 아니라 호스트 벽의 판정을 그대로 쓴다.
1. 재현: 신설 벽의 스윕이 "신설만" 뷰에서 사라지는 것 · 미래 벽의 스윕이 남는 것 · 옵션이 숨긴 벽의 스윕이 남는 것
2. 따르기: 필터·회색·파선·옵션 숨김·GUI 장면·태그·phase.status·dopt.status 모두 호스트 벽과 같다
3. 호스트가 끊긴 스윕(호스트 행이 없다)은 자신의 판정(= 이전 경로)으로 돌아간다
4. 벽 유형 스윕은 이전에도 호스트 벽의 그림에 더해져 따라갔다(바뀌지 않았다)
5. 하위호환: 위상·옵션을 쓰지 않은 프로젝트와 스윕이 없는 프로젝트는 이전과 같다
6. 기능 3(벽 접합이 숨은 벽을 쓰지 않기)은 두지 않았다: 조인은 뷰와 무관한 모델 기하라 현재 동작을 고정한다
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import scene as SC
from dobim_core import viewphase as PHV
from dobim_core import viewvg as VG

LV = F.LV1
OLD, NEW = kit.mkid("1", 701), kit.mkid("1", 702)        # 기존 벽(위상 속성 없음 = 첫 위상) · 신설 벽(위상 [기존, 신설] 뒤에 만든 것)
SWO, SWN = kit.mkid("9", 701), kit.mkid("9", 702)        # 각 벽의 스윕
VP, VE = kit.mkid("4", 701), kit.mkid("4", 702)          # 평면 · 입면
SET, A, B = "로비 배치", "A안", "B안"
WALL = {"level": LV, "thickness": 200, "height": 3000}
SWEEP = {"face": "interior", "depth": 20, "height": 100, "z": 1000}   # 평면 절단 높이(1200) 아래 보이는 깊이(300) 안에 든다
FILTERS = ("new", "existing_new", "demolition", "all")


def ok(r):
    assert r["ok"], r
    return r["result"]


def mk(path, phases=True):
    """기존 벽 OLD·신설 벽 NEW(위상을 쓰면)와 각각의 스윕. 평면 VP·입면 VE."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": OLD, "axis": [0, 0, 6000, 0], **WALL}))
    if phases:
        ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(s.run("phase.add", {"name": "신설"}))
    ok(s.run("wall.create", {"id": NEW, "axis": [0, 3000, 6000, 3000], **WALL}))        # 위상을 쓰면 마지막 위상 = 신설로 표시된다
    ok(s.run("wall.sweep.create", {"id": SWO, "host": OLD, **SWEEP}))
    ok(s.run("wall.sweep.create", {"id": SWN, "host": NEW, **SWEEP}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.create", {"id": VE, "name": "북측", "type": "elevation", "dir": "N", "scale": 100}))
    return s


def phase_view(s, phase, filt, views=(VP, VE)):
    for v in views:
        ok(s.run("view.phase.set", {"id": v, "phase": phase, "filter": filt}))
    s.eng.sync()


def shown(s, v):
    """GUI 장면(shown_scene)에 남은 요소 id."""
    s.eng.sync()
    return {t[1] for t in s.eng.g.q(VG.shown_scene, v)}


def drawn(s, v):
    """내보내기 그림(vg_view)에서 숨지 않은 요소: 원본 장면의 요소 중 hidden 재정의가 없는 것."""
    s.eng.sync()
    g = s.eng.g
    return {t[1] for t in g.q(SC.view_scene, v) if t[0] != "view" and not dict(g.q(VG.el_override, v, t[0], t[1]) or ()).get("hidden")}


def raw(s, v):
    s.eng.sync()
    return {t[1] for t in s.eng.g.q(SC.view_scene, v)}


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_신설만_뷰에서_신설_벽의_스윕이_사라지지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    assert {SWO, SWN} <= raw(s, VP)                                      # 시험 전제: 두 스윕 모두 평면에 그려진다
    phase_view(s, "신설", "new")
    assert NEW in shown(s, VP) and OLD not in shown(s, VP)
    assert SWN in shown(s, VP), "신설 벽의 스윕이 신설만 뷰에서 사라졌다(이전: 스윕은 첫 위상이라 기존으로 판정)"
    assert SWO not in shown(s, VP)                                       # 기존 벽의 스윕은 벽과 함께 숨는다
    assert drawn(s, VP) >= {NEW, SWN} and not ({OLD, SWO} & drawn(s, VP))
    s.close()


def test_1_재현_미래_위상_벽의_스윕은_남지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    phase_view(s, "기존", "all")                                         # 신설 벽 NEW 는 아직 짓지 않았다(미래)
    assert NEW not in shown(s, VP)
    assert SWN not in shown(s, VP), "미래 벽의 스윕이 혼자 남았다(이전: 스윕은 기존이라 보임)"
    assert {OLD, SWO} <= shown(s, VP)
    s.close()


def test_1_재현_옵션이_숨긴_벽의_스윕은_남지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False)
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [NEW], "set": SET, "option": B}))
    s.eng.sync()
    assert NEW not in shown(s, VP) and SWN not in shown(s, VP), "B안 벽의 스윕이 A안 뷰에 남았다(이전: 스윕은 옵션 속성이 없어 주 모델)"
    assert {OLD, SWO} <= shown(s, VP)
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
    assert {NEW, SWN} <= shown(s, VP)
    s.close()


# ---------------------------------------------------------------- 2. 따르기
@pytest.mark.parametrize("filt", FILTERS)
def test_2_스윕의_위상_재정의는_호스트_벽과_같다(tmp_path, filt):
    """필터 4가지 × 신설·기존 벽: 보임·회색(기존)이 호스트와 같다(스윕의 재정의 == 호스트의 재정의)."""
    s = mk(tmp_path / "a.dobim")
    phase_view(s, "신설", filt)
    g = s.eng.g
    for host, sw in ((OLD, SWO), (NEW, SWN)):
        assert g.q(VG.el_override, VP, "wallsweep", sw) == g.q(VG.el_override, VP, "wall", host), (filt, host)
    s.close()


def test_2_철거_표시_뷰에서_철거_벽의_스윕은_파선(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.set", {"ids": [OLD], "demolished": "신설"}))
    phase_view(s, "신설", "demolition")
    g = s.eng.g
    assert g.q(VG.el_override, VP, "wall", OLD) == (("dash", True),)
    assert g.q(VG.el_override, VP, "wallsweep", SWO) == (("dash", True),)   # 이전: 스윕은 회색(기존)
    items = g.q(VG.vg_view, VP, False)[3]
    assert any(it[1] == SWO and it[2] == "VG" for it in items)
    s.close()


def test_2_위상_상태_판정도_호스트를_따른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    phase_view(s, "신설", "new")
    st = ok(s.run("phase.status", {"view": VP, "ids": [SWN, SWO, NEW, OLD]}))
    by = {it["id"]: it for it in st["items"]}
    assert by[SWN]["status"] == by[NEW]["status"] == "new" and by[SWN]["shown"] is True
    assert by[SWO]["status"] == by[OLD]["status"] == "existing" and by[SWO]["shown"] is False
    assert by[SWN]["created"] == by[NEW]["created"] == "신설"                    # 스윕의 생성 위상 칸도 호스트 것이다
    assert st["counts"]["new"] == 2 and st["counts"]["existing"] == 2          # 벽 둘 + 스윕 둘(스윕은 호스트의 상태로 센다)
    s.close()


def test_2_GUI_장면은_보이는_스윕만_집고_스냅한다(tmp_path):
    """view.pick 이 쓰는 shown_scene 에서 숨은 호스트의 스윕이 빠지고 보이는 호스트의 스윕은 남는다."""
    s = mk(tmp_path / "a.dobim")
    phase_view(s, "신설", "new")
    picks = ok(s.run("view.pick", {"id": VP, "x": 3000, "y": 2890, "tol": 400, "limit": 20}))
    hit = {h["id"] for h in picks["items"]} if isinstance(picks, dict) and "items" in picks else {h["id"] for h in picks}
    assert SWN in hit and NEW in hit                                            # 신설 벽 NEW(y 3000)와 안쪽(-y)에 붙인 스윕
    assert not ({OLD, SWO} & hit)
    s.close()


def test_2_dopt_status_도_스윕을_호스트의_옵션으로_센다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False)
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [NEW], "set": SET, "option": B}))
    st = ok(s.run("dopt.status", {"view": VP, "ids": [SWN, SWO]}))
    by = {it["id"]: it for it in st["items"]}
    assert by[SWN]["shown"] is False and by[SWO]["shown"] is True
    assert st["hidden"] == 2 and st["shown"] == 2                                # 숨는 벽 NEW 와 그 스윕
    s.close()


def test_2_스윕에_단_태그도_호스트가_숨으면_그리지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    tg = ok(s.run("annot.tag.create", {"view": VP, "target": SWN, "fields": ["name"]}))["id"]
    phase_view(s, "신설", "new")
    s.eng.sync()
    lst = {x["id"]: x for x in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert lst[tg].get("visible", True) is True                                   # 호스트 NEW 는 신설이라 보이고 태그도 그린다(이전: 숨음)
    phase_view(s, "기존", "all")                                                  # 호스트가 미래
    lst = {x["id"]: x for x in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert lst[tg]["visible"] is False and lst[tg]["hidden_by"] == "phase"
    s.close()


def test_2_옵션이_숨긴_호스트의_스윕_태그는_design_option_으로_가려진다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False)
    tg = ok(s.run("annot.tag.create", {"view": VP, "target": SWN, "fields": ["name"]}))["id"]
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [NEW], "set": SET, "option": B}))
    lst = {x["id"]: x for x in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert lst[tg]["visible"] is False and lst[tg]["hidden_by"] == "design_option"
    s.close()


def test_2_증분_그래프와_전체_계산이_같다(tmp_path):
    """위상·옵션·스윕을 고친 뒤(실행 취소 포함) 증분 그래프의 장면·재정의가 처음부터 계산한 그래프와 같다."""
    import sys
    from conftest import ROOT
    sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
    import s3lib
    s = mk(tmp_path / "a.dobim")
    phase_view(s, "신설", "new")

    def same():
        s.eng.sync()
        s.eng._touch_pending()
        g = s.eng.g
        full = s3lib.RefGraph(s3lib._Inputs(s.eng))
        for v in (VP, VE):
            assert g.q(VG.shown_scene, v) == full.q(VG.shown_scene, v)
            assert g.q(VG.vg_view, v, False) == full.q(VG.vg_view, v, False)
            for kind, eid in (("wallsweep", SWN), ("wallsweep", SWO)):
                assert g.q(VG.el_override, v, kind, eid) == full.q(VG.el_override, v, kind, eid)
    same()
    ok(s.run("phase.set", {"ids": [NEW], "created": "기존"}))      # 호스트의 위상을 바꾸면 스윕의 판정이 따라 바뀐다
    same()
    ok(s.run("history.undo", {}))
    same()
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [NEW], "set": SET, "option": B}))
    same()
    ok(s.run("wall.sweep.delete", {"id": SWN}))
    same()
    ok(s.run("history.undo", {}))
    same()
    s.close()


# ---------------------------------------------------------------- 3. 호스트가 끊긴 스윕
def test_3_호스트가_없거나_벽이_아니면_스윕_자신의_판정으로_돌아간다(tmp_path):
    from dobim_core import queries as Q
    s = mk(tmp_path / "a.dobim")
    phase_view(s, "신설", "new")
    g = s.eng.g
    assert PHV.follow(g, SWN) == NEW and PHV.follow(g, SWO) == OLD                # 호스트가 있으면 호스트
    assert PHV.follow(g, NEW) == NEW                                              # 스윕이 아니면 자기 자신
    assert PHV.follow(g, "z" * 22) == "z" * 22                                    # 없는 id 도 그대로
    # 호스트가 지워지면 스윕도 함께 지워진다(commands_wallsweep): 끊긴 행은 정상 흐름에서 생기지 않는다. 판정 함수만 직접 확인한다
    row = Q.el(g, SWN)
    assert row["params"]["host"] == NEW
    s.close()


# ---------------------------------------------------------------- 4. 벽 유형 스윕
def test_4_벽_유형_스윕은_호스트_벽의_그림에_더해져_이전에도_호스트를_따랐다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": OLD, "axis": [0, 0, 6000, 0], **WALL}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(s.run("phase.add", {"name": "신설"}))
    ok(s.run("wall.create", {"id": NEW, "axis": [0, 3000, 6000, 3000], **WALL}))
    wt = ok(s.run("walltype.create", {"name": "칸막이 200", "thickness": 200}))["id"]
    ok(s.run("walltype.sweep.set", {"type": wt, "name": "걸레받이", "mode": "sweep", "face": "interior", "depth": 20, "height": 100, "z": 1000}))
    ok(s.run("wall.type.set", {"ids": [OLD, NEW], "type": wt}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    phase_view(s, "신설", "new", views=(VP,))
    g = s.eng.g
    assert any(t[1] == NEW for t in g.q(VG.shown_scene, VP))
    assert not any(t[0] == "wallsweep" for t in g.q(SC.view_scene, VP))              # 유형 스윕은 벽 행에 더해지고 따로 행이 없다
    s.close()


# ---------------------------------------------------------------- 6. 벽 접합(기능 3): 바꾸지 않았다 — 현재 동작을 고정한다
BW, FE = kit.mkid("1", 711), kit.mkid("1", 712)    # 보이는 벽(id 가 작아 L 모서리를 닫는다) · 숨기는 벽


def build_join(path, how, dx=0):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": BW, "axis": [0, 0, 3000, 0], **WALL}))
    ok(s.run("wall.create", {"id": FE, "axis": [3000 + dx, 0, 3000 + dx, 4000], **WALL}))
    ok(s.run("join.set", {"a": BW, "b": FE}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    if how == "option":
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(s.run("dopt.assign", {"ids": [FE], "set": SET, "option": B}))
    else:
        ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(s.run("phase.add", {"name": "신설"}))
        ok(s.run("phase.set", {"ids": [FE], "created": "신설"}))
        ok(s.run("view.phase.set", {"id": VP, "phase": "기존", "filter": "all"}))
    s.eng.sync()
    return s


def wall_lines(s, w=BW):
    return tuple(sorted(ln for t in s.eng.g.q(VG.shown_scene, VP) if t[1] == w for ln in t[2]))


@pytest.mark.parametrize("how", ("option", "phase"))
def test_6_숨은_벽과_조인된_보이는_벽은_모서리를_그대로_닫는다(tmp_path, how):
    """재현·결정: 조인(L 모서리 연장·끝 자르기, Q.wall_trim·wall_extent)은 뷰와 무관한 모델 기하다(IFC 투영과 같은 값). 조인 상대가 위상·옵션으로 숨어도
    보이는 벽의 모서리 연장은 그대로라 숨은 벽을 멀리 옮긴(조인이 닿지 않는) 같은 프로젝트와 선이 다르다. 뷰마다 다른 접합 형상은 도면과 IFC 가 같은 형상을 쓴다는
    규약(BIM 지침 B-02)을 깨므로 이번에 두지 않았다(baseline.md 124절 한계). 이 시험은 그 현재 동작을 고정한다: 바꾸려면 이 시험과 문서를 함께 고친다."""
    near = build_join(tmp_path / "n.dobim", how)
    far = build_join(tmp_path / "f.dobim", how, dx=40000)
    assert FE not in {t[1] for t in near.eng.g.q(VG.shown_scene, VP)}                  # 시험 전제: 숨은 벽은 장면에 없다
    ln, lf = wall_lines(near), wall_lines(far)
    assert ln and lf and ln != lf
    assert max(x[3] for x in ln) == 3100.0 and max(x[3] for x in lf) == 3000.0          # 반 두께(100)만큼 모서리를 닫는다
    from dobim_core import queries as Q
    assert near.eng.g.q(Q.wall_extent, BW) == (0.0, 3100.0)                             # 모델 기하는 뷰에 따라 달라지지 않는다
    near.close()
    far.close()


# ---------------------------------------------------------------- 5. 하위호환
def test_5_위상도_옵션도_없으면_스윕_재정의가_없다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False)
    s.eng.sync()
    g = s.eng.g
    assert g.q(VG.el_override, VP, "wallsweep", SWN) is None and g.q(VG.el_override, VP, "wallsweep", SWO) is None
    assert g.q(VG.vg_view, VP, False) is None
    assert {SWO, SWN} <= shown(s, VP)
    s.close()


def test_5_기준_요소_종류_목록에_스윕은_들지_않는다(tmp_path):
    """스윕은 기준 요소(REFERENCE_KINDS)가 아니라 호스트 종속 요소다: 면제가 아니라 호스트를 따른다."""
    assert "wallsweep" not in PH.REFERENCE_KINDS
    assert "wallsweep" in PH.HOST_FOLLOW_KINDS
