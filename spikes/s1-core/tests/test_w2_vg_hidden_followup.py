# SPDX-License-Identifier: MPL-2.0
"""W2 예순아홉 번째 PR(VG 숨김 일관성 후속, baseline.md 128절).

1. 절단선 합집합(scene.view_scene 의 _minus_cut): 위상·옵션·VG 로 숨은 요소의 절단선이 보이는 요소의 선을 지우던 것 -> 숨은 요소가 없는 것과 같은 선
2. GUI 장면(view.scene·view.pick·geom.snap): 뷰 VG(범주·필터)로 숨긴 요소와 숨긴 주석 범주를 빼고, 색·하프톤 재정의는 걸지 않는다
3. 배치도 치수·선, 계단·승강기 치수: VG 로 숨긴 벽·슬래브·계단·승강기를 기준으로 그리지 않는다
4. 면적 평면(gross·legal)은 모델 수량이라 VG 숨김의 영향을 받지 않는다(동작을 고정)
5. 위상·옵션·VG 판정을 하나로 합친 drawing._hidden_kind_pred, 하위호환(숨김 설정이 없으면 이전 경로 그대로)
합성 데이터만 쓴다."""
import pytest

import kit
from conftest import ROOT  # noqa: F401
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import scene as SC
from dobim_core import viewplans as VPL
from dobim_core import viewvg as VG

LV = F.LV1
WH = kit.mkid("1", 901)      # 숨기는 요소(절단선 시험: 단면을 가로지르는 키 큰 벽)
WV = kit.mkid("1", 902)      # 늘 보이는 벽
BW = kit.mkid("1", 903)      # 뒤 벽(GUI 시험)
FE = kit.mkid("1", 904)      # 앞 벽(VG 로 숨긴다)
SL = kit.mkid("1", 905)      # 배치도 시험의 슬래브
VS, VE, VP, VT = kit.mkid("4", 901), kit.mkid("4", 902), kit.mkid("4", 903), kit.mkid("4", 904)   # 단면·입면·평면·배치도
SITE = kit.mkid("a", 901)
SET, A, B = "로비 배치", "A안", "B안"
FAR = 40000                  # 영향이 없는 자리로 옮기는 거리(mm)
TALL = {"name": "키 큰 벽", "cats": ["wall"], "rules": [{"field": "height", "op": "ge", "value": "2800"}]}   # 높이 3000 인 벽만 걸린다(WV 는 2500)
THICK = {"name": "굵은 벽", "cats": ["wall"], "rules": [{"field": "thickness", "op": "ge", "value": "250"}]}   # 두께 300 인 벽만 걸린다


def ok(r):
    assert r["ok"], r
    return r["result"]


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def mk(path):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    return s


def rows_of(s, view, eid, fn=SC.view_scene):
    s.eng.sync()
    return next((t[2] for t in s.eng.g.q(fn, view) if t[1] == eid), None)


def vg_all(s, view):
    """내보내기 그림의 모든 선(재정의 항목 포함)."""
    s.eng.sync()
    d = s.eng.g.q(VG.vg_view, view, False)
    if d is None:
        return tuple(sorted(s.eng.g.q(D.view_lines, view)))
    return tuple(sorted(d[0] + tuple(it[2:] for it in d[3] if it[0] == "line")))


# ---------------------------------------------------------------- 1. 절단선 합집합
def build_cut(path, how, dx=0, with_wall=True):
    """단면 VS 를 가로지르는 키 큰 벽 WH(숨긴다)와 그 뒤의 낮은 벽 WV(보인다, 같은 두께라 모서리가 같은 직선 위에 있다).
    how: vg(높이 필터로 숨김) · option(옵션 B안) · phase(미래 위상) · none(숨기지 않음). dx 만큼 옆으로 옮기면 WV 와 무관하다."""
    s = mk(path)
    if with_wall:
        ok(s.run("wall.create", {"id": WH, "level": LV, "axis": [dx + 3000, 1000, dx + 3000, 3000], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": WV, "level": LV, "axis": [3000, 5000, 3000, 8000], "thickness": 200, "height": 2500}))
    ok(s.run("view.create", {"id": VS, "name": "단면", "type": "section", "p1": [-1000, 2000], "p2": [8000, 2000], "depth": 12000, "scale": 100}))
    if how == "vg":
        ok(s.run("view.filter.set", {"id": VS, **TALL, "hidden": True}))
    elif how == "option":
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        if with_wall:
            ok(s.run("dopt.assign", {"ids": [WH], "set": SET, "option": B}))
    elif how == "phase":
        ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(s.run("phase.add", {"name": "신설"}))
        if with_wall:
            ok(s.run("phase.set", {"ids": [WH], "created": "신설"}))
        ok(s.run("view.phase.set", {"id": VS, "phase": "기존", "filter": "all"}))
    return s


@pytest.mark.parametrize("how", ("vg", "option", "phase"))
def test_1_재현_숨은_요소의_절단선이_보이는_요소의_선을_지우지_않는다(tmp_path, how):
    near = build_cut(tmp_path / "n.dobim", how)
    far = build_cut(tmp_path / "f.dobim", how, dx=FAR)
    alone = build_cut(tmp_path / "a.dobim", how, with_wall=False)
    want = rows_of(alone, VS, WV)
    assert want and len(want) == 4                                                       # 낮은 벽의 윤곽(옆면 둘·바닥·윗선)
    assert rows_of(far, VS, WV) == want                                                  # 숨은 벽이 멀리 있으면 처음부터 같다
    assert rows_of(near, VS, WV) == want                                                 # 이전: 숨은 키 큰 벽의 절단선이 같은 직선 위의 옆면·바닥을 지웠다
    assert vg_all(near, VS) == vg_all(far, VS) == vg_all(alone, VS)                      # 내보내기 그림도 같다
    for x in (near, far, alone):
        x.close()


def test_1_보이는_요소의_절단선은_이전처럼_낮은_선을_지운다(tmp_path):
    near = build_cut(tmp_path / "n.dobim", "none")
    far = build_cut(tmp_path / "f.dobim", "none", dx=FAR)
    assert rows_of(near, VS, WV) != rows_of(far, VS, WV)                                 # 보이는 벽이면 가리고 지운다(판정 자체는 그대로)
    near.close()
    far.close()


@pytest.mark.parametrize("how", ("vg", "option", "phase"))
def test_1_숨은_행은_원본_장면에_남고_GUI_장면에서만_빠진다(tmp_path, how):
    s = build_cut(tmp_path / "a.dobim", how)
    s.eng.sync()
    g = s.eng.g
    assert WH in {t[1] for t in g.q(SC.view_scene, VS)}                                  # 원본 장면(수치·상태 명령이 센다)은 숨은 요소를 그대로 가진다
    assert WH not in {t[1] for t in g.q(VG.shown_scene, VS)} and WV in {t[1] for t in g.q(VG.shown_scene, VS)}
    hid = VG.row_hidden_pred(g, VS)
    assert hid("wall", WH) and not hid("wall", WV) and not hid("view", VS) and not hid("draft", "x")
    s.close()


def test_1_숨은_행의_상태_수치는_그대로다(tmp_path):
    """dopt.status·phase.status 는 원본 장면의 행을 센다(숨은 행은 이전처럼 모든 절단선을 걸어 행의 유무가 바뀌지 않는다)."""
    for how, cmd in (("option", "dopt.status"), ("phase", "phase.status")):
        s = build_cut(tmp_path / f"{how}.dobim", how)
        st = ok(s.run(cmd, {"view": VS}))
        assert (st["shown"], st["hidden"]) == (1, 1), (how, st)
        s.close()


def test_1_증분_그래프와_전체_계산이_같다(tmp_path):
    s = build_cut(tmp_path / "a.dobim", "vg")
    for step in range(3):
        s.eng.sync()
        g, r = s.eng.g, ref(s)
        assert g.q(SC.view_scene, VS) == SC.view_scene(r, VS) and g.q(VG.shown_scene, VS) == VG.shown_scene(r, VS), step
        if step == 0:
            ok(s.run("view.filter.delete", {"id": VS, "name": TALL["name"]}))            # 숨김을 걷으면 보이는 키 큰 벽의 절단선이 다시 지운다
            s.eng.sync()
            assert rows_of(s, VS, WV) != rows_of(build_cut(tmp_path / "b.dobim", "vg", dx=FAR), VS, WV)
        elif step == 1:
            ok(s.run("history.undo", {}))
    s.close()


def test_1_숨기는_설정이_없으면_이전_경로다(tmp_path):
    s = build_cut(tmp_path / "a.dobim", "none")
    s.eng.sync()
    g = s.eng.g
    assert VG.row_hidden_pred(g, VS) is None and g.q(VG.hide_annos, VS) is None
    assert g.q(VG.shown_scene, VS) is g.q(SC.view_scene, VS)                             # 값 객체 그대로
    ok(s.run("view.vg.set", {"id": VS, "category": "wall", "color": "#c00000"}))          # 색만 건 설정도 숨김이 아니다
    s.eng.sync()
    assert VG.row_hidden_pred(s.eng.g, VS) is None and s.eng.g.q(VG.shown_scene, VS) is s.eng.g.q(SC.view_scene, VS)
    s.close()


# ---------------------------------------------------------------- 2. GUI 장면(view.scene·view.pick·geom.snap)
def build_gui(path, how, dx=0, views=(VP, VE, VS)):
    """뒤 벽 BW(보임, 두께 200)와 앞 벽 FE(두께 300). how: hide(굵은 벽 필터로 숨김) · color(색만) · none."""
    s = mk(path)
    ok(s.run("wall.create", {"id": BW, "level": LV, "axis": [0, 9000, 6000, 9000], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": FE, "level": LV, "axis": [dx + 1000, 3000, dx + 5000, 3000], "thickness": 300, "height": 3500}))
    ok(s.run("view.create", {"id": VE, "name": "남측", "type": "elevation", "dir": "S", "scale": 100}))
    ok(s.run("view.create", {"id": VS, "name": "단면", "type": "section", "p1": [-1000, 0], "p2": [8000, 0], "depth": 12000, "scale": 100}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    for v in views:
        if how == "hide":
            ok(s.run("view.filter.set", {"id": v, **THICK, "hidden": True}))
        elif how == "color":
            ok(s.run("view.filter.set", {"id": v, **THICK, "color": "#c00000"}))
    return s


def scene(s, view, **kw):
    return ok(s.run("view.scene", {"id": view, "decimals": 0, "limit": 1000, **kw}))


def ids_of(s, view):
    return {it["id"] for it in scene(s, view)["items"]}


def test_2_view_scene_은_VG_로_숨긴_요소를_빼고_걷으면_다시_나온다(tmp_path):
    s = build_gui(tmp_path / "a.dobim", "hide")
    full = build_gui(tmp_path / "b.dobim", "none")
    for v in (VP, VE, VS):
        ids = ids_of(s, v)
        assert BW in ids and FE not in ids, v                                            # 이전: 숨긴 요소도 장면에 실렸다
        assert FE in ids_of(full, v)
    ok(s.run("view.filter.delete", {"id": VP, "name": THICK["name"]}))
    assert FE in ids_of(s, VP) and FE not in ids_of(s, VE)                               # 뷰마다 따로
    ok(s.run("history.undo", {}))
    assert FE not in ids_of(s, VP)
    s.close()
    full.close()


def test_2_요약_집기_스냅도_VG_로_숨긴_요소를_쓰지_않는다(tmp_path):
    s = build_gui(tmp_path / "a.dobim", "hide")
    full = build_gui(tmp_path / "b.dobim", "none")
    sc, sf = scene(s, VP)["summary"], scene(full, VP)["summary"]
    assert sc["elements"] < sf["elements"] and sc["segments"] < sf["segments"] and sc["digest"] != sf["digest"]
    hit = ok(s.run("view.pick", {"id": VP, "x": 3000, "y": 3000, "tol": 300}))
    assert FE not in {h["id"] for h in hit["items"]}
    assert FE in {h["id"] for h in ok(full.run("view.pick", {"id": VP, "x": 3000, "y": 3000, "tol": 300}))["items"]}
    for kinds in (["axis", "end", "mid"], ["end", "int", "perp"]):
        sn = ok(s.run("geom.snap", {"view": VP, "x": 3000, "y": 3050, "tol": 300, "kinds": kinds, "from": [0, 2000]}))
        assert all(FE not in c["ids"] for c in sn["items"]), kinds                       # 숨은 벽의 축선·모서리에는 붙지 않는다
    assert any(FE in c["ids"] for c in ok(full.run("geom.snap", {"view": VP, "x": 3000, "y": 3050, "tol": 300, "kinds": ["axis", "end", "mid"]}))["items"])
    s.close()
    full.close()


def test_2_색_재정의는_요소를_그리므로_장면에_그대로_둔다(tmp_path):
    s = build_gui(tmp_path / "a.dobim", "color")
    plain = build_gui(tmp_path / "b.dobim", "none")
    for v in (VP, VE, VS):
        assert ids_of(s, v) == ids_of(plain, v) and FE in ids_of(s, v)
    s.eng.sync()
    assert s.eng.g.q(VG.shown_scene, VP) is s.eng.g.q(SC.view_scene, VP)                 # 숨김 설정이 없어 값 객체 그대로
    s.close()
    plain.close()


def test_2_범주로_숨긴_문_기호_행도_빠지고_위상_옵션_숨김과_함께_걸린다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("wall.create", {"id": BW, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}))
    ok(s.run("family.place", {"family": "door.single", "values": {"swing": "R"}, "host": BW, "offset": 2000}))
    ok(s.run("solid.create", {"id": FE, "level": LV, "form": "prism", "polygon": [[1000, 2800], [2000, 2800], [2000, 3200], [1000, 3200]], "z0": 0, "z1": 3500}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    kinds0 = {it["kind"] for it in scene(s, VP)["items"]}
    assert {"wall", "solid"} <= kinds0 and (kinds0 & {"finst", "door"})
    ok(s.run("view.vg.set", {"id": VP, "category": "solid", "hidden": True}))
    ok(s.run("view.vg.set", {"id": VP, "category": "finst", "hidden": True}))
    ok(s.run("view.vg.set", {"id": VP, "category": "door", "hidden": True}))
    kinds1 = {it["kind"] for it in scene(s, VP)["items"]}
    assert "wall" in kinds1 and not (kinds1 & {"solid", "finst", "door"}), kinds1
    s.close()


def test_2_숨긴_주석_범주는_장면에서_빠진다(tmp_path):
    s = build_gui(tmp_path / "a.dobim", "none")
    ok(s.run("draft.create", {"view": VP, "shape": "line", "pts": [[0, -1500], [6000, -1500]]}))
    ok(s.run("draft.create", {"view": VP, "shape": "text", "pts": [[3000, 2000]], "text": "메모"}))
    before = {it["kind"] for it in scene(s, VP)["items"]}
    assert "draft" in before
    ok(s.run("view.vg.set", {"id": VP, "category": "draft", "hidden": True}))
    after = {it["kind"] for it in scene(s, VP)["items"]}
    assert "draft" not in after and "wall" in after
    ok(s.run("view.vg.set", {"id": VP, "category": "draft", "clear": True}))
    assert "draft" in {it["kind"] for it in scene(s, VP)["items"]}
    s.close()


def stair_view(s, scale=50):
    """계단·승강기가 있고 dims 를 켠 평면 뷰(자동 치수·문자가 나온다)."""
    ok(s.run("stair.create", {"id": F.ST1, "level": LV, "run": [1000, 2000, 5400, 2000], "width": 1200, "height": 3300, "risers": 19}))
    ok(s.run("elevator.create", {"id": F.EL1, "level": LV, "shaft": [3000, 500, 4800, 2300], "rise": 6000}))
    ok(s.run("view.create", {"id": VP, "name": "계단 평면", "type": "plan", "level": LV, "scale": scale, "dims": True, "crop": [0, 0, 6000, 4000]}))


def test_2_숨긴_치수_범주는_뷰_단위_행의_뷰_치수를_장면에서_뺀다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    stair_view(s)
    s.eng.sync()
    view_row = lambda: next((t for t in s.eng.g.q(VG.shown_scene, VP) if t[0] == "view"), None)   # noqa: E731
    assert view_row() is not None and view_row()[5]                                      # 뷰 치수(계단·승강기)가 뷰 단위 행에 붙는다
    n_texts = len(view_row()[4])
    ok(s.run("view.vg.set", {"id": VP, "category": "dim", "hidden": True}))
    s.eng.sync()
    vr = view_row()
    assert vr is None or not vr[5]                                                       # 치수 항목이 빠진다
    assert vr is None or len(vr[4]) == n_texts                                           # 단수 문자(계단 라벨)는 치수가 아니라 그대로
    s.close()


# ---------------------------------------------------------------- 3. 배치도·계단·승강기 치수
def build_site(path, how, dx=0, slab=False):
    """대지 + 건물 벽 BW(아래) + 위쪽 벽 FE(두께 300) [+ 위쪽 슬래브 SL]. how: hide(VG 로 숨김) · color · none · alone(숨길 요소가 처음부터 없다)."""
    s = mk(path)
    ok(s.run("site.create", {"id": SITE, "boundary": [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]], "name": "대지"}))
    ok(s.run("wall.create", {"id": BW, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}))
    if slab:   # 슬래브 변형: 벽 FE 는 늘 있고(보인다) 슬래브 SL 을 범주로 숨긴다
        ok(s.run("wall.create", {"id": FE, "level": LV, "axis": [0, 3000, 4000, 3000], "thickness": 300, "height": 3000}))
        if how != "alone":
            ok(s.run("slab.create", {"id": SL, "level": LV, "boundary": [[dx + 8000, 8000], [dx + 12000, 8000], [dx + 12000, 11000], [dx + 8000, 11000]], "thickness": 200}))
    elif how != "alone":
        ok(s.run("wall.create", {"id": FE, "level": LV, "axis": [dx, 9000, dx + 4000, 9000], "thickness": 300, "height": 3000}))
    ok(s.run("view.create", {"id": VT, "name": "배치도", "type": "site"}))
    if how in ("hide", "alone"):
        if slab:
            ok(s.run("view.vg.set", {"id": VT, "category": "slab", "hidden": True}))
        else:
            ok(s.run("view.filter.set", {"id": VT, **THICK, "hidden": True}))
    elif how == "color":
        ok(s.run("view.filter.set", {"id": VT, **THICK, "color": "#c00000"}))
    return s


def site_of(s):
    s.eng.sync()
    g = s.eng.g
    assert g.q(D.site_dims, VT) == D.site_dims(ref(s), VT) and g.q(D.site_lines, VT) == D.site_lines(ref(s), VT)   # 증분 == 전체
    return g.q(D.site_dims, VT), g.q(D.site_lines, VT)


@pytest.mark.parametrize("slab", (False, True))
def test_3_배치도는_VG_로_숨긴_벽_슬래브를_이격_치수와_외곽에_쓰지_않는다(tmp_path, slab):
    s = build_site(tmp_path / "a.dobim", "hide", slab=slab)
    alone = build_site(tmp_path / "b.dobim", "alone", slab=slab)                         # 숨은 요소가 처음부터 없는 같은 프로젝트(VG 설정만 같다)
    full = build_site(tmp_path / "c.dobim", "none", slab=slab)
    colored = build_site(tmp_path / "d.dobim", "color", slab=slab)
    d_hid, l_hid = site_of(s)
    d_alone, l_alone = site_of(alone)
    d_full, l_full = site_of(full)
    assert d_hid == d_alone and l_hid == l_alone                                         # 이전: 숨은 요소가 이격 치수·외곽에 그대로 들어갔다
    if not slab:
        assert d_full != d_hid and l_full != l_hid                                       # 숨기지 않으면 다르다
    else:
        assert l_full != l_hid
    assert site_of(colored) == (d_full, l_full)                                          # 색만 건 설정은 숨김이 아니다
    for x in (s, alone, full, colored):
        x.close()


def test_3_배치도_VG_가_벽_슬래브를_숨기지_않으면_이전_질의를_탄다(tmp_path):
    s = build_site(tmp_path / "a.dobim", "none")
    ok(s.run("view.vg.set", {"id": VT, "category": "stair", "hidden": True}))             # 숨기지만 벽·슬래브는 아니다
    s.eng.sync()
    g = s.eng.g
    assert D._hidden_pred(g, VT) is None and D._hidden_kind_pred(g, VT, "wall") is None and not D._site_hides(g, VT)
    site_of(s)
    assert all(k[0] not in (D.building_polys_in, D.building_outline_in, D.site_setbacks_in) for k in g.nodes)
    s.close()


def dims_of(s, view=VP):
    s.eng.sync()
    g = s.eng.g
    assert g.q(D.view_dims, view) == D.view_dims(ref(s), view) and g.q(D.view_dim_labels, view) == D.view_dim_labels(ref(s), view)   # 증분 == 전체
    return g.q(D.view_dims, view), g.q(D.view_dim_labels, view)


def test_3_계단_승강기_자동_치수는_VG_로_숨긴_요소를_기준으로_그리지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    stair_view(s)
    dims, labels = dims_of(s)
    assert dims and labels
    ok(s.run("view.vg.set", {"id": VP, "category": "stair", "hidden": True}))
    d2, l2 = dims_of(s)
    assert len(d2) < len(dims) and d2 and len(l2) < len(labels) and not any("단" in x[2] for x in l2)   # 승강기 치수만 남는다(이전: 숨은 계단의 치수·단수 문자가 그려졌다)
    ok(s.run("view.vg.set", {"id": VP, "category": "elevator", "hidden": True}))
    assert dims_of(s) == ((), ())
    ok(s.run("view.vg.set", {"id": VP, "category": "stair", "clear": True}))
    ok(s.run("view.vg.set", {"id": VP, "category": "elevator", "clear": True}))
    assert dims_of(s) == (dims, labels)                                                  # 숨김을 걷으면 처음과 같다
    ok(s.run("view.vg.set", {"id": VP, "category": "stair", "color": "#00aa00"}))
    assert dims_of(s) == (dims, labels)                                                  # 색만 건 설정은 숨김이 아니다
    s.close()


def test_3_필터로_숨긴_계단도_같고_뷰마다_따로다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    stair_view(s)
    ok(s.run("view.create", {"id": VS, "name": "다른 평면", "type": "plan", "level": LV, "scale": 50, "dims": True, "crop": [0, 0, 6000, 4000]}))
    base_dims = dims_of(s, VP)
    ok(s.run("view.filter.set", {"id": VP, "name": "계단 전부", "cats": ["stair"], "rules": [{"field": "width", "op": "ge", "value": "1000"}], "hidden": True}))
    assert len(dims_of(s, VP)[0]) < len(base_dims[0])
    assert dims_of(s, VS) == base_dims                                                   # 다른 뷰는 그대로
    s.close()


# ---------------------------------------------------------------- 4. 면적 평면은 VG 숨김의 영향을 받지 않는다(모델 수량)
BOX = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]
W4 = kit.mkid("1", 4)


def close_box(s):
    ok(s.run("wall.create", {"id": W4, "level": F.LV1, "axis": [0, 4000, 0, 0], "thickness": 200, "height": 3000}))
    for a, b in ((F.W2, F.W3), (F.W3, W4), (W4, F.W1)):
        ok(s.run("join.set", {"a": a, "b": b}))


def test_4_면적_평면은_VG_로_벽을_숨겨도_면적이_그대로다(base):
    s = base
    close_box(s)
    ok(s.run("space.create", {"id": F.SP1, "level": F.LV1, "boundary": BOX, "name": "사무실", "category": "사무실"}))
    ok(s.run("view.area_plan", {"id": F.VA1, "name": "1F 바닥면적", "level": F.LV1, "scheme": "gross"}))
    ok(s.run("view.area_plan", {"id": F.VR1, "name": "1F 실면적", "level": F.LV1, "scheme": "rooms"}))
    lg = kit.mkid("4", 950)
    ok(s.run("view.area_plan", {"id": lg, "name": "1F 법정", "level": F.LV1, "scheme": "legal"}))
    views = (F.VA1, F.VR1, lg)
    s.eng.sync()
    g = s.eng.g
    before = {v: (ok(s.run("view.areas", {"id": v})), g.q(VPL.area_items, v), g.q(VPL.area_labels, v)) for v in views}
    assert before[F.VA1][0]["total_m2"] == 26.04 and before[F.VR1][0]["total_m2"] == 24.0
    for v in views:
        ok(s.run("view.vg.set", {"id": v, "category": "wall", "hidden": True}))
    s.eng.sync()
    g = s.eng.g
    for v in views:
        assert (ok(s.run("view.areas", {"id": v})), g.q(VPL.area_items, v), g.q(VPL.area_labels, v)) == before[v], v   # 면적은 모델 수량이라 그대로
    assert any(t[0] == "view" for t in g.q(VG.shown_scene, F.VA1))                      # 면적 경계·문자(뷰 단위 그림)는 남는다
    assert not {t[0] for t in g.q(VG.shown_scene, F.VA1)} & {"wall"}                    # 숨긴 벽 자체는 그림·장면에서 빠진다(이번 PR)


# ---------------------------------------------------------------- 5. 판정 합치기·하위호환
def test_5_hidden_kind_pred_는_위상_옵션과_VG_를_하나로_합친다(tmp_path):
    s = build_cut(tmp_path / "a.dobim", "vg")
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WV], "set": SET, "option": B}))                    # WV 는 옵션으로, WH 는 VG 로 숨는다
    s.eng.sync()
    g = s.eng.g
    both = D._hidden_kind_pred(g, VS, "wall")
    assert both(WH) and both(WV)                                                         # 둘 다 숨는다
    assert D._hidden_pred(g, VS)(WV) and not D._hidden_pred(g, VS)(WH)                   # 위상·옵션 판정은 VG 를 모른다(일람표·수량이 쓴다)
    assert VG.vg_hidden_pred(g, VS, "wall")(WH)                                          # 그림이 요소를 빼는 판정(el_override)은 위상·옵션도 담는다
    assert D._hidden_kind_pred(g, VS, "slab") == D._hidden_pred(g, VS)                   # 그 종류를 숨기는 VG 가 없으면 위상·옵션 판정 그대로(합치지 않는다)
    assert g.q(D.occ_scope, VS, "walls") == ()                                           # 가림 목록도 같은 판정
    s.close()


def test_5_VG_숨김은_일람표_수량을_바꾸지_않는다(tmp_path):
    """수량은 모델이라 VG 로 숨겨도 그대로다(일람표·면적 평면이 위상·옵션만 아는 _hidden_pred 를 쓰는 이유)."""
    s = build_gui(tmp_path / "a.dobim", "none")
    assert ok(s.run("schedule.summary", {"kind": "wall", "view": VP}))["count"] == 2
    ok(s.run("view.filter.set", {"id": VP, **THICK, "hidden": True}))                    # 굵은 앞 벽 FE 를 이 뷰에서 숨긴다(그림에서는 빠진다)
    s.eng.sync()
    assert D._hidden_pred(s.eng.g, VP) is None and D._hidden_kind_pred(s.eng.g, VP, "wall") is not None   # 일람표 쪽 판정은 VG 를 모른다
    assert FE not in ids_of(s, VP)
    assert ok(s.run("schedule.summary", {"kind": "wall", "view": VP}))["count"] == 2     # 수량은 그대로
    s.close()


def test_5_VG_위상_옵션을_쓰지_않은_뷰는_모든_판정이_None_이다(tmp_path):
    s = build_gui(tmp_path / "a.dobim", "none")
    s.eng.sync()
    g = s.eng.g
    for v in (VP, VE, VS):
        assert D._hidden_pred(g, v) is None and VG.row_hidden_pred(g, v) is None
        assert all(D._hidden_kind_pred(g, v, k) is None for k in ("wall", "slab", "stair", "elevator", "railing", "finst"))
        assert g.q(VG.shown_scene, v) is g.q(SC.view_scene, v)
    s.close()
