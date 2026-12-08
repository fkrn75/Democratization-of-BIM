# SPDX-License-Identifier: MPL-2.0
"""W2 예순네 번째 PR(숨김 후속, baseline.md 123절).

1. 기준 요소 면제: 통심선·참조 평면·모델 선·모델 문자는 위상 속성을 줄 수 없어 첫 위상으로 판정되던 탓에 "신설만"·"철거 표시" 필터 뷰에서 사라지고
   "기존+신설"·"전체"에서는 회색이 되었다 -> 지금은 위상 필터·위상 그래픽을 받지 않는다(범주 가시성·VG 는 그대로)
2. 평면 이웃 벽 합침: 위상·옵션으로 숨은 벽이 보이는 벽의 평면 윤곽 이음매를 지우던 것이 사라졌다(숨은 벽을 멀리 옮긴 같은 프로젝트와 선분이 같다)
3. 하위호환: 숨김 설정이 없거나 숨는 요소가 없는 뷰는 이전 경로 그대로(이웃 색인이 scope 목록 객체를 그대로 쓴다)
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import scene as SC
from dobim_core import viewvg as VG

LV = F.LV1
OLD, NEW = kit.mkid("1", 801), kit.mkid("1", 802)      # 기존 벽(위상 속성 없음 = 첫 위상) · 신설 벽
VP, VE = kit.mkid("4", 801), kit.mkid("4", 802)        # 평면·입면
BW, FE = kit.mkid("1", 811), kit.mkid("1", 812)        # 보이는 벽 · 숨기는 벽(평면 이웃 합침 시험)
VP2 = kit.mkid("4", 811)
SET, A, B = "로비 배치", "A안", "B안"
FAR = 40000
REF_KINDS = ("grid", "refplane", "modelline", "modeltext")
FILTERS = ("new", "existing_new", "demolition", "all")
SHOWS_NEW = {"new": True, "existing_new": True, "demolition": False, "all": True}   # 신설 벽 NEW 가 필터에서 보이는가


def ok(r):
    assert r["ok"], r
    return r["result"]


def mk(path):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    return s


# ---------------------------------------------------------------- 1. 기준 요소 면제
def build_ref(path, filt):
    """기준 요소 넷(통심선·참조 평면·모델 선·모델 문자) + 기존 벽 OLD(위상 속성 없음) + 위상 [기존, 신설] 뒤에 만든 신설 벽 NEW.
    평면 VP·입면 VE 의 위상은 신설, 위상 필터는 filt. 반환: (세션, {종류: id})."""
    s = mk(path)
    ids = {"grid": ok(s.run("grid.create", {"name": "X1", "line": [3000, -2000, 3000, 6000]}))["id"],
           "refplane": ok(s.run("refplane.create", {"name": "R1", "line": [-1000, 3500, 8000, 3500]}))["id"],
           "modelline": ok(s.run("modelline.create", {"level": LV, "pts": [[500, 4500], [2500, 4500]]}))["id"],
           "modeltext": ok(s.run("modeltext.create", {"level": LV, "text": "AB", "at": [4500, 4500], "height": 300, "depth": 30}))["id"]}
    ok(s.run("wall.create", {"id": OLD, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(s.run("phase.add", {"name": "신설"}))
    ok(s.run("wall.create", {"id": NEW, "level": LV, "axis": [0, 2000, 6000, 2000], "thickness": 200, "height": 3000}))   # 마지막 위상 = 신설로 표시된다
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.create", {"id": VE, "name": "남측", "type": "elevation", "dir": "S", "scale": 100}))
    for v in (VP, VE):
        ok(s.run("view.phase.set", {"id": v, "phase": "신설", "filter": filt}))
    return s, ids


def raw_rows(s, v):
    s.eng.sync()
    return s.eng.g.q(SC.view_scene, v)


@pytest.mark.parametrize("filt", FILTERS)
def test_1_재현_기준_요소는_위상_필터_뷰에서도_그려진다(tmp_path, filt):
    """이전에는 위상 속성이 없는 기준 요소가 첫 위상(기존)으로 판정돼 '신설만'·'철거 표시'에서 사라지고 그 밖에서는 회색이 되었다."""
    s, ids = build_ref(tmp_path / "a.dobim", filt)
    g = s.eng.g
    for v in (VP, VE):
        present = {t[1] for t in raw_rows(s, v) if t[0] in REF_KINDS}
        assert present, v
        if v == VP:
            assert present == set(ids.values())                              # 평면에는 네 가지가 모두 그려진다(시험 전제)
        assert present <= {t[1] for t in g.q(VG.shown_scene, v)}, (filt, v)   # GUI 장면에도 남는다
        d = g.q(VG.vg_view, v, False)
        assert not any(it[1] in present for it in d[3]), (filt, v)           # 회색·파선 재정의가 걸리지 않는다
        keep = present | {v} | ({NEW} if SHOWS_NEW[filt] else set())
        want = D.merge_lines([ln for t in raw_rows(s, v) if t[1] in keep for ln in t[2]])
        if filt in ("demolition", "all", "existing_new"):                      # 기존 벽 OLD 는 회색이라 재정의 항목으로 간다(d[0] 에는 없다)
            assert d[0] == want, (filt, v)
        else:                                                                  # 신설만: 기존 벽 OLD 는 숨고 기준 요소·신설 벽은 보인다
            assert d[0] == want, (filt, v)
    for kind, eid in ids.items():
        assert g.q(VG.el_override, VP, kind, eid) is None, (filt, kind)       # 기준 요소에는 위상 재정의가 없다
    s.close()


def test_1_위상_필터는_모델_요소에는_그대로_걸린다(tmp_path):
    """기준 요소를 면제했을 뿐 벽의 위상 거르기·회색·파선은 이전과 같다."""
    s, ids = build_ref(tmp_path / "a.dobim", "new")
    g = s.eng.g
    s.eng.sync()
    assert g.q(VG.el_override, VP, "wall", OLD) == (("hidden", True),)       # 신설만: 기존 벽은 숨는다
    assert g.q(VG.el_override, VP, "wall", NEW) is None
    ok(s.run("view.phase.set", {"id": VP, "phase": "신설", "filter": "existing_new"}))
    s.eng.sync()
    assert g.q(VG.el_override, VP, "wall", OLD) == (("color", PH.GRAY),)     # 기존은 회색
    ok(s.run("view.phase.set", {"id": VP, "phase": "기존", "filter": "all"}))
    s.eng.sync()
    assert g.q(VG.el_override, VP, "wall", NEW) == (("hidden", True),)       # 미래: 숨는다
    s.close()


def test_1_기준_요소는_범주_가시성_재정의는_그대로_받는다(tmp_path):
    """면제는 위상(과 옵션)만이다: 범주 숨김(VG)으로는 이전처럼 끌 수 있다."""
    s, ids = build_ref(tmp_path / "a.dobim", "new")
    ok(s.run("view.vg.set", {"id": VP, "category": "grid", "hidden": True}))
    s.eng.sync()
    g = s.eng.g
    assert g.q(VG.el_override, VP, "grid", ids["grid"]) == (("hidden", True),)
    assert g.q(VG.el_override, VP, "refplane", ids["refplane"]) is None
    s.close()


def test_1_기준_요소_종류와_위상_종류는_겹치지_않는다():
    from dobim_core import kinds as K
    assert PH.REFERENCE_KINDS.isdisjoint(PH.phaseable_kinds())
    assert PH.REFERENCE_KINDS <= set(K.ELEMENT_KINDS)                          # 모르는 종류 이름이 들어 있지 않다
    assert set(REF_KINDS) <= PH.REFERENCE_KINDS


def test_1_phase_status_는_기준_요소를_판정에서_뺀다(tmp_path):
    s, ids = build_ref(tmp_path / "a.dobim", "new")
    st = ok(s.run("phase.status", {"view": VP, "ids": [OLD, NEW] + list(ids.values())}))
    assert sum(st["counts"].values()) == 2                                     # 벽 둘만 센다(이전에는 기준 요소 넷이 기존으로 더해졌다)
    assert st["counts"]["existing"] == 1 and st["counts"]["new"] == 1 and st["hidden"] == 1 and st["shown"] == 1
    by = {it["id"]: it for it in st["items"]}
    assert by[OLD]["status"] == "existing" and by[OLD]["shown"] is False
    assert by[NEW]["status"] == "new" and by[NEW]["shown"] is True
    for kind, eid in ids.items():
        assert by[eid]["kind"] == kind and by[eid]["status"] is None and by[eid]["shown"] is True, kind
    s.close()


def test_1_기준_요소에는_위상도_옵션도_줄_수_없다(tmp_path):
    """옵션 쪽 확인: 기준 요소는 dopt.assign·phase.set·pset.set 어느 길로도 소속·위상을 가질 수 없다(속성셋을 실을 IFC 요소가 아니다).
    그래서 디자인 옵션은 기준 요소를 숨길 수 없고(원래 문제가 없는 곳), 위상 쪽만 면제가 필요했다. 옵션 숨김도 el_override 에서 같이 면제해 두었다(방어)."""
    s, ids = build_ref(tmp_path / "a.dobim", "all")
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    for eid in ids.values():
        assert not s.run("dopt.assign", {"ids": [eid], "set": SET, "option": B})["ok"], eid
        assert not s.run("phase.set", {"ids": [eid], "created": "신설"})["ok"], eid
        assert not s.run("pset.set", {"id": eid, "pset": "DesignOption", "prop": "OptionSet", "value": SET})["ok"], eid
    s.close()

# ---------------------------------------------------------------- 2. 평면 이웃 벽 합침
def build_plan(path, how, dx=0, height=3000):
    """보이는 벽 BW(가로) 한가운데에 숨기는 벽 FE(세로)가 T 로 맞닿는다. dx 만큼 옆으로 옮기면 맞닿지 않는다(같은 숨김 설정).
    how: option 이면 FE 가 옵션 B안(뷰는 주 옵션 A안), phase 면 FE 가 미래 위상, none 이면 숨김 없음."""
    s = mk(path)
    ok(s.run("wall.create", {"id": BW, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 200, "height": height}))
    ok(s.run("wall.create", {"id": FE, "level": LV, "axis": [3000 + dx, 0, 3000 + dx, 4000], "thickness": 200, "height": height}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    if how == "option":
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(s.run("dopt.assign", {"ids": [FE], "set": SET, "option": B}))
    elif how == "phase":
        ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(s.run("phase.add", {"name": "신설"}))
        ok(s.run("phase.set", {"ids": [FE], "created": "신설"}))
        ok(s.run("view.phase.set", {"id": VP, "phase": "기존", "filter": "all"}))
    return s


def plan_lines(s, v=VP):
    """BW 가 그리는 평면 선분(윤곽). 숨은 FE 의 선은 장면에서 빠지므로 BW 의 것만 남는다."""
    s.eng.sync()
    g = s.eng.g
    return tuple(sorted(ln for t in g.q(VG.shown_scene, v) if t[1] == BW for ln in t[2]))


HOWS = ("option", "phase")
HEIGHTS = (3000, 1000)   # 3000: 절단된 벽(cut), 1000: 절단면(1200) 아래에서 보이는 깊이(300) 안에 끝나는 벽(proj 윤곽)


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("height", HEIGHTS)
def test_2_숨은_이웃_벽은_보이는_벽의_평면_윤곽을_바꾸지_않는다(tmp_path, how, height):
    near = build_plan(tmp_path / "n.dobim", how, height=height)
    far = build_plan(tmp_path / "f.dobim", how, dx=FAR, height=height)
    got, want = plan_lines(near), plan_lines(far)
    assert want and got == want, (how, height)                                 # 옛 동작: FE 와 맞닿은 자리의 윤곽이 지워졌다
    near.close()
    far.close()


@pytest.mark.parametrize("height", HEIGHTS)
def test_2_보이는_이웃_벽은_이전처럼_이음매를_정리한다(tmp_path, height):
    """숨기지 않으면(옵션을 보이게 하면) 맞닿은 자리의 윤곽이 정리돼 멀리 둔 것과 다르다(합침 자체는 그대로)."""
    near = build_plan(tmp_path / "n.dobim", "option", height=height)
    far = build_plan(tmp_path / "f.dobim", "option", dx=FAR, height=height)
    ok(near.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
    assert plan_lines(near) != plan_lines(far)
    near.close()
    far.close()


def test_2_숨은_벽은_평면_이웃_목록에서_빠지고_보이면_다시_들어온다(tmp_path):
    s = build_plan(tmp_path / "a.dobim", "option")
    s.eng.sync()
    g = s.eng.g
    assert g.q(D.plan_nbrs, VP, BW) == ()
    assert g.q(D.plan_nbr_index, VP)[0] == (BW,)
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
    s.eng.sync()
    assert g.q(D.plan_nbrs, VP, BW) == (FE,)
    s.close()


def test_2_상세_선도_숨은_이웃_벽을_쓰지_않는다(tmp_path):
    """큰 축척 평면의 마감선(plan_detail_lines)도 이웃 벽 절단 조각 안쪽을 지운다: 숨은 벽 몫은 지우지 않는다."""
    def detail(s):
        s.eng.sync()
        return tuple(s.eng.g.q(D.plan_detail_lines, VP, BW))
    near = build_plan(tmp_path / "n.dobim", "option")
    far = build_plan(tmp_path / "f.dobim", "option", dx=FAR)
    for s in (near, far):
        ok(s.run("view.set", {"id": VP, "scale": 50}))
        ok(s.run("material.set", {"id": BW, "name": "치장벽돌"}))
    assert detail(far)                                                         # 시험 전제: 마감선이 있다
    assert detail(near) == detail(far)
    near.close()
    far.close()


def test_2_평면_이웃_색인은_숨길_것이_없으면_scope_목록_그대로다(tmp_path):
    for how in ("none", "option", "phase"):
        s = build_plan(tmp_path / f"{how}.dobim", how)
        s.eng.sync()
        g = s.eng.g
        if how == "option":                                                    # 뷰가 B안을 보면 숨길 것이 없다
            ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
            s.eng.sync()
        if how == "phase":
            ok(s.run("view.phase.set", {"id": VP, "phase": "신설", "filter": "all"}))
            s.eng.sync()
        assert g.q(D.plan_nbr_index, VP)[0] is g.q(D.scope_walls, VP), how
        s.close()


def test_2_평면_occ_scope_의_기본_동작은_그대로다(tmp_path):
    """122 의 규약: 평면의 occ_scope(v, 'walls') 는 거르지 않는다(이웃 합침만 plan=True 로 거른다)."""
    s = build_plan(tmp_path / "a.dobim", "option")
    s.eng.sync()
    g = s.eng.g
    assert g.q(D.occ_scope, VP, "walls") is g.q(D.scope_walls, VP)
    assert g.q(D.occ_scope, VP, "walls", True) == (BW,)
    s.close()


@pytest.mark.parametrize("how", HOWS)
def test_2_증분_그래프와_전체_계산이_같다(tmp_path, how):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    s = build_plan(tmp_path / "a.dobim", how)
    plan_lines(s)
    ok(s.run("wall.create", {"id": kit.mkid("1", 813), "level": LV, "axis": [0, 2000, 3000, 2000], "thickness": 200, "height": 2500}))
    if how == "option":
        ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
        ok(s.run("view.dopt.set", {"id": VP, "clear": True}))
    ok(s.run("history.undo", {}))
    ok(s.run("history.redo", {}))
    s.eng.sync()
    r = RefGraph(_Inputs(s.eng))
    assert s.eng.g.q(VG.shown_scene, VP) == r.q(VG.shown_scene, VP)
    assert s.eng.g.q(D.plan_nbr_index, VP) == r.q(D.plan_nbr_index, VP)
    s.close()
