# SPDX-License-Identifier: MPL-2.0
"""W2 예순세 번째 PR(위상·디자인 옵션 숨김의 일관성, baseline.md 122절).

1. 재현(이전 동작): 위상·옵션으로 숨긴 앞 요소가 단면·입면에서 뒤 요소의 선을 지웠다 -> 지금은 숨은 요소가 없는 것과 같은 그림이다
2. 가림 판정: 벽·솔리드·계단이 앞에 숨어 있어도 뒤 벽의 선이 같다(입면·단면, 위상·옵션), 보이면 가린다, 가림 목록(occ_scope)·증분 == 전체
3. GUI 장면(view.scene·view.pick·geom.snap): 숨은 요소를 빼고, 숨김이 없으면 이전과 같다
4. 배치도: 이격 치수·건물 외곽이 숨은 벽·슬래브를 쓰지 않는다
5. 하위호환: 위상·옵션을 쓰지 않은 뷰는 이전 경로 그대로(가림 목록이 scope 목록 객체 그대로)
합성 데이터만 쓴다."""
import json

import pytest

import kit
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import viewvg as VG

LV = F.LV1
BW = kit.mkid("1", 701)      # 뒤 벽(늘 보인다)
FE = kit.mkid("1", 702)      # 앞 요소(숨긴다)
VE, VS, VP, VT = kit.mkid("4", 701), kit.mkid("4", 702), kit.mkid("4", 703), kit.mkid("4", 704)   # 입면·단면·평면·배치도
SET, A, B = "로비 배치", "A안", "B안"
SITE = kit.mkid("a", 701)
FAR = 40000                  # 가림과 무관한 자리로 옮기는 거리(mm)


def ok(r):
    assert r["ok"], r
    return r["result"]


def mk(path):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    return s


def front_cmds(kind, dx):
    """앞 요소(y=3000 근처, 뒤 벽 BW 는 y=9000)를 만드는 명령. dx 만큼 옆으로 옮기면 가림과 무관하다."""
    if kind == "wall":   # 뒤 벽(0~6000, 높이 3000)보다 좁고 높아서 뒤 벽의 윗선 일부(1000~5000)만 가린다(윤곽이 같거나 경계에 놓인 선은 가려도 같아 보인다)
        return [("wall.create", {"id": FE, "level": LV, "axis": [dx + 1000, 3000, dx + 5000, 3000], "thickness": 200, "height": 3500})]
    if kind == "solid":
        return [("solid.create", {"id": FE, "level": LV, "form": "prism", "polygon": [[dx + 1000, 2800], [dx + 5000, 2800], [dx + 5000, 3200], [dx + 1000, 3200]], "z0": 0, "z1": 3500})]
    if kind == "stair":
        return [("stair.create", {"id": FE, "level": LV, "run": [dx + 1500, 3000, dx + 4500, 3000], "width": 1200, "height": 3500, "risers": 21})]
    raise AssertionError(kind)


def build(path, kind, how, dx=0, scale=100):
    """뒤 벽 BW(보임) + 앞 요소 FE(how: option 이면 옵션 B안, phase 면 미래 위상 -> 입면·단면에서 숨는다). 입면·단면·평면 뷰를 만든다."""
    s = mk(path)
    ok(s.run("wall.create", {"id": BW, "level": LV, "axis": [0, 9000, 6000, 9000], "thickness": 200, "height": 3000}))
    for name, args in front_cmds(kind, dx):
        ok(s.run(name, args))
    ok(s.run("view.create", {"id": VE, "name": "남측", "type": "elevation", "dir": "S", "scale": scale}))
    ok(s.run("view.create", {"id": VS, "name": "단면", "type": "section", "p1": [-1000, 0], "p2": [8000, 0], "depth": 12000, "scale": scale}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    if how == "option":
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(s.run("dopt.assign", {"ids": [FE], "set": SET, "option": B}))
    elif how == "phase":
        ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(s.run("phase.add", {"name": "신설"}))
        ok(s.run("phase.set", {"ids": [FE], "created": "신설"}))
        for v in (VE, VS, VP):
            ok(s.run("view.phase.set", {"id": v, "phase": "기존", "filter": "all"}))   # 신설 요소는 이 뷰의 위상보다 뒤(미래)라 숨는다
    return s


def vg_lines(s, view):
    s.eng.sync()
    d = s.eng.g.q(VG.vg_view, view, False)
    if d is None:   # 숨길 요소가 없는 뷰: 재정의 경로를 타지 않는다(원래 선분)
        return tuple(sorted(s.eng.g.q(D.view_lines, view)))
    return tuple(sorted(d[0] + tuple(it[2:] for it in d[3] if it[0] == "line")))


def plain_lines(s, view):
    s.eng.sync()
    return tuple(s.eng.g.q(D.view_lines, view))


KINDS = ("wall", "solid", "stair")
HOWS = ("option", "phase")


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_숨긴_앞_벽이_뒤_벽의_선을_지우던_것이_사라졌다(tmp_path):
    near = build(tmp_path / "n.dobim", "wall", "option")
    far = build(tmp_path / "f.dobim", "wall", "option", dx=FAR)
    for v in (VE, VS):
        got, want = vg_lines(near, v), vg_lines(far, v)
        assert want and got == want, v                                    # 숨은 앞 벽은 없는 것과 같다(옛 동작: 뒤 벽의 선이 거의 지워졌다)
        assert len(got) >= 4                                              # 뒤 벽 윤곽선이 남아 있다
    ok(near.run("view.dopt.set", {"id": VE, "set": SET, "option": B}))    # 앞 벽이 보이면 가린다(가림 판정 자체는 그대로)
    assert vg_lines(near, VE) != vg_lines(far, VE)
    near.close()
    far.close()


# ---------------------------------------------------------------- 2. 가림 판정
@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("kind", KINDS)
def test_2_숨은_앞_요소는_뒤_요소를_가리지_않는다(tmp_path, kind, how):
    near = build(tmp_path / "n.dobim", kind, how)
    far = build(tmp_path / "f.dobim", kind, how, dx=FAR)
    for v in (VE, VS):
        assert vg_lines(near, v) == vg_lines(far, v), (kind, how, v)
    near.close()
    far.close()


@pytest.mark.parametrize("kind", KINDS)
def test_2_보이는_앞_요소는_뒤_요소를_가린다(tmp_path, kind):
    """숨기지 않은 앞 요소는 이전처럼 가린다(옵션을 모두 보이게 하면 앞 요소가 선을 가려 그림이 다르다)."""
    near = build(tmp_path / "n.dobim", kind, "option")
    hidden = vg_lines(near, VE)
    ok(near.run("view.dopt.set", {"id": VE, "set": SET, "option": B}))
    shown = vg_lines(near, VE)
    assert shown != hidden
    # 앞 요소를 옵션에서 빼도(주 모델) 같은 그림이다
    ok(near.run("dopt.unassign", {"ids": [FE]}))
    ok(near.run("view.dopt.set", {"id": VE, "clear": True}))
    assert vg_lines(near, VE) == shown
    near.close()


def test_2_상세_선과_숨은_선_덧그림도_숨은_벽을_쓰지_않는다(tmp_path):
    near = build(tmp_path / "n.dobim", "wall", "phase", scale=50)
    far = build(tmp_path / "f.dobim", "wall", "phase", dx=FAR, scale=50)
    for v in (VE, VS):
        for fn in (D.view_detail_lines, D.view_hidden_lines):
            near.eng.sync()
            far.eng.sync()
            assert near.eng.g.q(fn, v) == far.eng.g.q(fn, v), (fn.__name__, v)
    near.close()
    far.close()


def test_2_occ_scope_는_숨는_요소만_뺀다_숨김이_없으면_scope_목록_그대로(tmp_path):
    s = build(tmp_path / "a.dobim", "wall", "option")
    s.eng.sync()
    g = s.eng.g
    assert FE in g.q(D.scope_walls, VE) and BW in g.q(D.scope_walls, VE)
    assert g.q(D.occ_scope, VE, "walls") == (BW,)                         # 입면·단면은 숨는 요소를 뺀다
    assert g.q(D.occ_scope, VS, "walls") == (BW,)
    assert g.q(D.occ_scope, VP, "walls") == g.q(D.scope_walls, VP)        # 평면은 이웃·가림 목록을 거르지 않는다
    ok(s.run("view.dopt.set", {"id": VE, "set": SET, "option": B}))
    s.eng.sync()
    assert g.q(D.occ_scope, VE, "walls") == g.q(D.scope_walls, VE)
    assert g.q(D.occ_scope, VE, "walls") is g.q(D.scope_walls, VE)        # 숨길 것이 없으면 같은 객체(이전 경로)
    s.close()


def test_2_숨김_설정이_없는_뷰는_이전_경로_그대로다(tmp_path):
    s = build(tmp_path / "a.dobim", "wall", "none")
    s.eng.sync()
    g = s.eng.g
    assert D._hidden_pred(g, VE) is None
    for k in ("walls", "fams", "slabs", "stairs", "roofs", "solids", "curtains", "beams", "found", "foreign"):
        assert g.q(D.occ_scope, VE, k) is g.q(globals()["D"].__dict__["scope_" + k], VE)
    assert g.q(VG.vg_view, VE, False) is None
    assert g.q(VG.shown_scene, VE) is g.q(__import__("dobim_core.scene", fromlist=["x"]).view_scene, VE)
    s.close()


@pytest.mark.parametrize("how", HOWS)
def test_2_증분_그래프와_전체_계산이_같다(tmp_path, how):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    s = build(tmp_path / "a.dobim", "wall", how)
    for v in (VE, VS):
        vg_lines(s, v)
    ok(s.run("wall.create", {"id": kit.mkid("1", 703), "level": LV, "axis": [0, 6000, 3000, 6000], "thickness": 200, "height": 2500}))   # 보이는 앞 벽을 더한다
    if how == "option":
        ok(s.run("view.dopt.set", {"id": VE, "set": SET, "option": B}))                                                              # 옵션을 바꾼다
        ok(s.run("view.dopt.set", {"id": VE, "clear": True}))
    ok(s.run("history.undo", {}))
    ok(s.run("history.redo", {}))
    s.eng.sync()
    r = RefGraph(_Inputs(s.eng))
    for v in (VE, VS):
        assert s.eng.g.q(VG.vg_view, v, False) == r.q(VG.vg_view, v, False)
        assert s.eng.g.q(D.occ_scope, v, "walls") == r.q(D.occ_scope, v, "walls")
    s.close()


def _foreign_project(ws, how, hide):
    """저작 뒤 벽 WB(x 1000~3000, 높이 4000) 앞에 외래 벽 WF(x 0~4000, 높이 3000). hide 면 WF 를 위상(미래)·옵션(B안)으로 숨긴다. 입면 뷰 VE 를 돌려준다."""
    import ifcopenshell

    from dobim_core import dispatch
    from dobim_core.ifc_model import INTENT_PSET
    wf, wb = kit.mkid("1", 901), kit.mkid("1", 902)
    s = mk(ws / "src.dobim")
    ok(s.run("wall.create", {"id": wf, "level": LV, "axis": [0, 0, 4000, 0], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": wb, "level": LV, "axis": [1000, 5000, 3000, 5000], "thickness": 200, "height": 4000}))
    r = s.run("ifc.export", {"path": "src.ifc"})
    if not r["ok"]:
        r = s.run("ifc.export", {"path": "src.ifc"}, confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], r
    s.close()
    f = ifcopenshell.open(str(ws / "src.ifc"))
    for el in f.by_type("IfcProduct"):
        if el.GlobalId == wf:   # 의도 속성셋을 지워 다시 가져오면 이 벽만 외래가 된다
            for rel in list(el.IsDefinedBy or ()):
                if rel.is_a("IfcRelDefinesByProperties") and rel.RelatingPropertyDefinition.Name == INTENT_PSET:
                    f.remove(rel)
    f.write(str(ws / "mix.ifc"))
    env = dispatch.Env(ws, "t")
    r = dispatch.run(env, "ifc.import", {"source": "mix.ifc", "path": "mix.dobim"})
    assert r["ok"] and r["result"]["elements"]["foreign"] == 1, r

    def run(name, args):
        rr = dispatch.run(env, name, args, project="mix.dobim")
        assert rr["ok"], rr
        return rr["result"]
    run("view.create", {"id": VE, "name": "남", "type": "elevation", "dir": "S"})
    if how == "phase":
        run("phase.rename", {"name": "신설", "new_name": "기존"})
        run("phase.add", {"name": "신설"})
        run("view.phase.set", {"id": VE, "phase": "기존", "filter": "all"})
        if hide:
            run("phase.set", {"ids": [wf], "created": "신설"})
    else:
        run("dopt.set.add", {"name": SET, "options": [A, B]})
        if hide:
            run("dopt.assign", {"ids": [wf], "set": SET, "option": B})
        else:
            run("dopt.assign", {"ids": [wb], "set": SET, "option": A})   # 숨길 것이 없어도 옵션 설정이 있는 뷰로(재정의 경로)
    return env, wb


@pytest.mark.parametrize("how", HOWS)
def test_2_숨은_외래_요소도_저작_선을_가리지_않는다(tmp_path, how):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    shown, hidden = _foreign_project(tmp_path / "a", how, hide=False), _foreign_project(tmp_path / "b", how, hide=True)
    try:
        def vert(env, s):
            g = env[0].engine("mix.dobim").g
            lines = g.q(D.view_lines, VE)
            return sorted({(round(min(ln[2], ln[4]), 1), round(max(ln[2], ln[4]), 1)) for ln in lines if abs(ln[1] - s) < 0.01 and abs(ln[3] - s) < 0.01 and abs(ln[2] - ln[4]) > 0.01})
        # 외래 앞 벽이 보이면 뒤 벽의 세로 모서리는 외래 벽 위로 나온 3000~4000 만 보인다(이전부터 있던 동작)
        assert vert(shown, 1000.0) == [(3000.0, 4000.0)]
        assert hidden[0].engine("mix.dobim").g.q(D.occ_scope, VE, "foreign") == ()   # 숨은 외래 벽은 가림 자료에 들지 않는다
        g = hidden[0].engine("mix.dobim").g
        assert g.q(D._fview, VE) is None
        for s in (1000.0, 3000.0):
            assert [ln for ln in g.q(VG.vg_view, VE, False)[0] if abs(ln[1] - s) < 0.01 and abs(ln[3] - s) < 0.01 and ln[0] == "proj"] == [("proj", s, 0.0, s, 4000.0)]
    finally:
        shown[0].close()
        hidden[0].close()


# ---------------------------------------------------------------- 3. GUI 장면
def scene(s, view, **kw):
    return ok(s.run("view.scene", {"id": view, "decimals": 0, "limit": 1000, **kw}))


def test_3_view_scene_은_숨은_요소를_빼고_숨김이_없으면_그대로다(tmp_path):
    for how in HOWS:
        s = build(tmp_path / f"{how}.dobim", "wall", how)
        for v in (VP, VE, VS):
            ids = {it["id"] for it in scene(s, v)["items"]}
            assert BW in ids and FE not in ids, (how, v)
        # 이전에는 숨은 요소가 그대로 실렸다(원본 장면): 숨김을 걷으면 다시 나온다
        if how == "option":
            ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
        else:
            ok(s.run("view.phase.set", {"id": VP, "clear": True}))
        assert FE in {it["id"] for it in scene(s, VP)["items"]}
        s.close()
    plain = build(tmp_path / "plain.dobim", "wall", "none")
    s_all = scene(plain, VE)
    assert {it["id"] for it in s_all["items"]} >= {BW, FE}
    plain.close()


def test_3_요약과_집기와_스냅도_숨은_요소를_쓰지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim", "wall", "option")
    full = build(tmp_path / "b.dobim", "wall", "none")
    sc, sf = scene(s, VP)["summary"], scene(full, VP)["summary"]
    assert sc["elements"] < sf["elements"] and sc["segments"] < sf["segments"]
    hit = ok(s.run("view.pick", {"id": VP, "x": 3000, "y": 3000, "tol": 300}))
    assert FE not in {h["id"] for h in hit["items"]}
    hit_f = ok(full.run("view.pick", {"id": VP, "x": 3000, "y": 3000, "tol": 300}))
    assert FE in {h["id"] for h in hit_f["items"]}
    sn = ok(s.run("geom.snap", {"view": VP, "x": 3000, "y": 3050, "tol": 300, "kinds": ["axis", "end", "mid"]}))
    assert all(FE not in c["ids"] for c in sn["items"])
    sn_f = ok(full.run("geom.snap", {"view": VP, "x": 3000, "y": 3050, "tol": 300, "kinds": ["axis", "end", "mid"]}))
    assert any(FE in c["ids"] for c in sn_f["items"])
    s.close()
    full.close()


def test_3_숨은_요소의_장면_밖_효과_뷰별_수치는_바뀌지_않는다(tmp_path):
    """dopt.status·phase.status 의 숨은 요소 수는 원본 장면(view_scene)을 센다: GUI 장면(shown_scene)이 숨은 요소를 빼도 이 수치는 그대로다.
    (W2 예순네 번째 PR: 예전 단언은 `hidden >= 1 if "hidden" in st else True` 라 숨은 수·보이는 수가 틀려도 통과했다. 세 뷰의 정확한 수와
    '장면은 줄고 수치는 같다'를 고정한다.)"""
    from dobim_core import kinds as K
    from dobim_core import scene as SC
    for how in HOWS:
        s = build(tmp_path / f"{how}.dobim", "wall", how)
        s.eng.sync()
        g = s.eng.g
        for v in (VP, VE, VS):
            rows = [t for t in g.q(SC.view_scene, v) if t[0] not in K.VG_ANNO_CATS and t[0] != "view"]
            raw_ids = {t[1] for t in g.q(SC.view_scene, v)}
            assert FE in raw_ids and BW in raw_ids and len(rows) == 2, (how, v)   # 원본 장면은 숨은 요소를 그대로 가진다(시험 전제: 벽 둘)
            assert {t[1] for t in g.q(VG.shown_scene, v)} == raw_ids - {FE}, (how, v)   # GUI 장면은 숨은 요소만 뺀다
            if how == "option":
                st = ok(s.run("dopt.status", {"view": v}))
                assert (st["shown"], st["hidden"]) == (1, 1), (how, v, st)           # 장면에서 빠진 FE 도 숨은 수에 센다
            else:
                st = ok(s.run("phase.status", {"view": v}))
                assert (st["shown"], st["hidden"]) == (1, 1) and sum(st["counts"].values()) == 2, (how, v, st)
        # 숨김을 걷어도 합계(보임 + 숨김)는 같고 전부 보임으로 옮겨 간다
        if how == "option":
            ok(s.run("view.dopt.set", {"id": VE, "set": SET, "option": B}))
            st = ok(s.run("dopt.status", {"view": VE}))
        else:
            ok(s.run("view.phase.set", {"id": VE, "clear": True}))
            st = ok(s.run("phase.status", {"view": VE}))
        assert (st["shown"], st["hidden"]) == (2, 0), (how, st)
        s.close()

# ---------------------------------------------------------------- 4. 배치도
def build_site(path, how, dx=0):
    s = mk(path)
    ok(s.run("site.create", {"id": SITE, "boundary": [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]], "name": "대지"}))
    ok(s.run("wall.create", {"id": BW, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": FE, "level": LV, "axis": [dx, 9000, dx + 4000, 9000], "thickness": 200, "height": 3000}))
    ok(s.run("view.create", {"id": VT, "name": "배치도", "type": "site"}))
    if how == "option":
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(s.run("dopt.assign", {"ids": [FE], "set": SET, "option": B}))
    elif how == "phase":
        ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(s.run("phase.add", {"name": "신설"}))
        ok(s.run("phase.set", {"ids": [FE], "created": "신설"}))
        ok(s.run("view.phase.set", {"id": VT, "phase": "기존", "filter": "all"}))
    return s


def site_of(s):
    s.eng.sync()
    g = s.eng.g
    return g.q(D.site_dims, VT), g.q(D.site_lines, VT)


@pytest.mark.parametrize("how", HOWS)
def test_4_배치도는_숨은_벽을_이격_치수와_외곽에_쓰지_않는다(tmp_path, how):
    s = build_site(tmp_path / "a.dobim", how)
    alone = mk(tmp_path / "b.dobim")                                     # 숨은 벽이 처음부터 없는 같은 프로젝트(숨김 설정만 같다)
    ok(alone.run("site.create", {"id": SITE, "boundary": [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]], "name": "대지"}))
    ok(alone.run("wall.create", {"id": BW, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}))
    ok(alone.run("view.create", {"id": VT, "name": "배치도", "type": "site"}))
    d_hid, l_hid = site_of(s)
    d_alone, l_alone = site_of(alone)
    assert d_hid == d_alone and l_hid == l_alone                          # 숨은 벽은 없는 것과 같다
    full = build_site(tmp_path / "c.dobim", "none")
    d_full, l_full = site_of(full)
    assert d_full != d_hid and l_full != l_hid                            # 숨기지 않으면 이격 치수·외곽이 다르다(위 벽이 대지 위쪽에 가깝다)
    for x in (s, alone, full):
        x.close()


def test_4_배치도_숨김이_없으면_이전_질의를_탄다(tmp_path):
    s = build_site(tmp_path / "a.dobim", "none")
    s.eng.sync()
    g = s.eng.g
    assert D._hidden_pred(g, VT) is None
    assert all(k[0] not in (D.building_polys_in, D.building_outline_in, D.site_setbacks_in) for k in g.nodes)
    s.close()


# ---------------------------------------------------------------- 5. 하위호환
def test_5_위상_옵션을_쓰지_않은_뷰의_그림은_가림_목록을_거르지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim", "wall", "none")
    s.eng.sync()
    g = s.eng.g
    lines = tuple(g.q(D.view_lines, VE))
    assert lines                                                          # 앞 벽이 뒤 벽을 가린 그림
    assert json.dumps(lines)
    s.close()
