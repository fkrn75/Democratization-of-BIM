# SPDX-License-Identifier: MPL-2.0
"""W2 예순여덟 번째 PR 기능 1(뷰 VG 로 숨긴 요소를 가림·이웃 판정에서 뺀다, baseline.md 127절).

이전에는 위상·옵션이 숨긴 요소만 가림에서 빠졌고(122절) 뷰 VG(범주 숨김·필터 숨김)로 숨긴 요소는 그려지지 않는데도 뒤의 선을 가렸다.
1. 재현: VG 범주·필터로 숨긴 앞 요소(벽·솔리드·계단)가 단면·입면에서 뒤 벽의 선을 지우던 것 -> 숨은 요소가 없는 것과 같은 그림
2. 규약: 그려지지 않는 것 = 가리지 않는 것(그림이 요소를 빼는 함수 el_override 의 hidden 과 같다), 색·하프톤 재정의는 가림에 그대로 참여
3. 평면 이웃 합침(plan_nbr_index)·외래 가림 자료·상세 선·숨은 선도 같은 규약, 위상·옵션 숨김과 함께, 뷰 템플릿
4. 하위호환: VG 숨김이 없는 뷰는 이전 경로 그대로(가림 목록이 scope 목록 객체 그대로). GUI 장면(shown_scene)의 VG 숨김은 W2 예순아홉 번째 PR(128절)에서 걸었다
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import scene as SC
from dobim_core import viewvg as VG

LV = F.LV1
BW = kit.mkid("1", 801)      # 뒤 벽(늘 보인다, 두께 200)
FE = kit.mkid("1", 802)      # 앞 요소(VG 로 숨긴다)
VE, VS, VP = kit.mkid("4", 801), kit.mkid("4", 802), kit.mkid("4", 803)   # 입면·단면·평면
FAR = 40000                  # 가림과 무관한 자리로 옮기는 거리(mm)
FILTER = {"name": "굵은 벽", "cats": ["wall"], "rules": [{"field": "thickness", "op": "ge", "value": "250"}]}   # 앞 벽(두께 300)만 걸린다
KINDS = ("wall", "solid", "stair")


def ok(r):
    assert r["ok"], r
    return r["result"]


def front_cmds(kind, dx):
    """앞 요소(y=3000 근처, 뒤 벽 BW 는 y=9000)를 만드는 명령. dx 만큼 옆으로 옮기면 가림과 무관하다. 뒤 벽(0~6000, 높이 3000)보다 좁고 높아서 윗선 일부(1000~5000)만 가린다."""
    if kind == "wall":
        return [("wall.create", {"id": FE, "level": LV, "axis": [dx + 1000, 3000, dx + 5000, 3000], "thickness": 300, "height": 3500})]
    if kind == "solid":
        return [("solid.create", {"id": FE, "level": LV, "form": "prism", "polygon": [[dx + 1000, 2800], [dx + 5000, 2800], [dx + 5000, 3200], [dx + 1000, 3200]], "z0": 0, "z1": 3500})]
    if kind == "stair":
        return [("stair.create", {"id": FE, "level": LV, "run": [dx + 1500, 3000, dx + 4500, 3000], "width": 1200, "height": 3500, "risers": 21})]
    raise AssertionError(kind)


def set_vg(s, kind, how, views=(VE, VS, VP)):
    """how: hide(범주 또는 필터로 숨김) · color(색만) · halftone(하프톤만) · none(설정 없음)."""
    for v in views:
        if how == "hide":
            if kind == "wall":
                ok(s.run("view.filter.set", {"id": v, **FILTER, "hidden": True}))
            else:
                ok(s.run("view.vg.set", {"id": v, "category": kind, "hidden": True}))
        elif how == "color":
            if kind == "wall":
                ok(s.run("view.filter.set", {"id": v, **FILTER, "color": "#c00000"}))
            else:
                ok(s.run("view.vg.set", {"id": v, "category": kind, "color": "#c00000"}))
        elif how == "halftone":
            if kind == "wall":
                ok(s.run("view.filter.set", {"id": v, **FILTER, "halftone": True}))
            else:
                ok(s.run("view.vg.set", {"id": v, "category": kind, "halftone": True}))


def build(path, kind, how, dx=0, scale=100):
    """뒤 벽 BW(보임) + 앞 요소 FE(VG: how). 입면·단면·평면 뷰를 만든다."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": BW, "level": LV, "axis": [0, 9000, 6000, 9000], "thickness": 200, "height": 3000}))
    for name, args in front_cmds(kind, dx):
        ok(s.run(name, args))
    ok(s.run("view.create", {"id": VE, "name": "남측", "type": "elevation", "dir": "S", "scale": scale}))
    ok(s.run("view.create", {"id": VS, "name": "단면", "type": "section", "p1": [-1000, 0], "p2": [8000, 0], "depth": 12000, "scale": scale}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    set_vg(s, kind, how)
    return s


def vg_all(s, view):
    """내보내기 그림의 모든 선(재정의 항목 포함). VG 설정이 없으면 원래 선분."""
    s.eng.sync()
    d = s.eng.g.q(VG.vg_view, view, False)
    if d is None:
        return tuple(sorted(s.eng.g.q(D.view_lines, view)))
    return tuple(sorted(d[0] + tuple(it[2:] for it in d[3] if it[0] == "line")))


def row_lines(s, view, eid):
    """장면에서 요소 eid 한 개의 선분(요소 자신의 선은 가림·이웃 판정 결과다)."""
    s.eng.sync()
    return next((t[2] for t in s.eng.g.q(SC.view_scene, view) if t[1] == eid), None)


# ---------------------------------------------------------------- 1. 재현
@pytest.mark.parametrize("v", (VE, VS))
@pytest.mark.parametrize("kind", KINDS)
def test_1_재현_VG_로_숨긴_앞_요소가_뒤_벽의_선을_가리지_않는다(tmp_path, kind, v):
    near = build(tmp_path / "n.dobim", kind, "hide")
    far = build(tmp_path / "f.dobim", kind, "hide", dx=FAR)
    assert row_lines(near, v, BW) and row_lines(near, v, BW) == row_lines(far, v, BW), (kind, v)   # 이전: 숨은 앞 요소가 뒤 벽의 윗선을 지웠다
    assert vg_all(near, v) == vg_all(far, v), (kind, v)
    near.close()
    far.close()


@pytest.mark.parametrize("kind", KINDS)
def test_1_숨김을_끄면_앞_요소가_이전처럼_가린다(tmp_path, kind):
    near = build(tmp_path / "n.dobim", kind, "hide")
    far = build(tmp_path / "f.dobim", kind, "hide", dx=FAR)
    hidden = row_lines(near, VE, BW)
    assert hidden == row_lines(far, VE, BW)
    set_vg(near, kind, "none")
    if kind == "wall":
        ok(near.run("view.filter.delete", {"id": VE, "name": FILTER["name"]}))
    else:
        ok(near.run("view.vg.set", {"id": VE, "category": kind, "clear": True}))
    shown = row_lines(near, VE, BW)
    assert shown != hidden and shown != row_lines(far, VE, BW)                                  # 보이면 가린다(가림 판정 자체는 그대로)
    ok(near.run("history.undo", {}))                                                           # 실행 취소로 숨김이 돌아오면 다시 가리지 않는다
    assert row_lines(near, VE, BW) == hidden
    near.close()
    far.close()


# ---------------------------------------------------------------- 2. 규약: 그려지지 않는 것 = 가리지 않는 것
@pytest.mark.parametrize("how", ("color", "halftone"))
@pytest.mark.parametrize("kind", KINDS)
def test_2_색과_하프톤_재정의는_가림에_그대로_참여한다(tmp_path, kind, how):
    plain = build(tmp_path / "p.dobim", kind, "none")
    styled = build(tmp_path / "s.dobim", kind, how)
    far = build(tmp_path / "f.dobim", kind, how, dx=FAR)
    for v in (VE, VS):
        assert row_lines(styled, v, BW) == row_lines(plain, v, BW), (kind, how, v)              # VG 가 없는 프로젝트와 같다(앞 요소가 가린다)
        assert row_lines(styled, v, BW) != row_lines(far, v, BW)
    styled.eng.sync()
    g = styled.eng.g
    assert g.q(VG.hide_kinds, VE) is None and VG.vg_hidden_pred(g, VE, "solid") is None         # 숨기지 않는 설정은 요소마다 묻지 않는다
    for k in ("walls", "solids", "stairs"):
        assert g.q(D.occ_scope, VE, k) is g.q(globals()["D"].__dict__["scope_" + k], VE)         # 가림 목록이 scope 목록 객체 그대로
    plain.close()
    styled.close()
    far.close()


def test_2_occ_scope_는_VG_가_숨기는_종류의_요소만_뺀다(tmp_path):
    s = build(tmp_path / "a.dobim", "wall", "hide")
    s.eng.sync()
    g = s.eng.g
    assert FE in g.q(D.scope_walls, VE) and BW in g.q(D.scope_walls, VE)
    assert g.q(D.occ_scope, VE, "walls") == (BW,) and g.q(D.occ_scope, VS, "walls") == (BW,)    # 필터가 건 앞 벽만 빠진다(뒤 벽은 두께가 얇아 안 걸린다)
    assert g.q(D.occ_scope, VP, "walls") == g.q(D.scope_walls, VP)                              # 평면은 이웃 합침(plan=True)만 거른다
    assert g.q(D.occ_scope, VP, "walls", True) == (BW,)
    assert g.q(D.occ_scope, VE, "slabs") is g.q(D.scope_slabs, VE)                              # 다른 종류는 그대로
    s.close()
    s2 = build(tmp_path / "b.dobim", "solid", "hide")
    s2.eng.sync()
    g2 = s2.eng.g
    assert g2.q(D.occ_scope, VE, "solids") == () and g2.q(D.occ_scope, VE, "walls") is g2.q(D.scope_walls, VE)   # 솔리드 범주를 숨겼어도 벽은 그대로
    assert g2.q(VG.hide_kinds, VE) == frozenset({"solid"})
    s2.close()


def test_2_그림에서_빠지는_요소와_가림에서_빠지는_요소가_같다(tmp_path):
    """범주 숨김(솔리드)·필터 숨김(굵은 벽)·모양만 바꾸는 재정의(계단 색)를 함께 건 뷰: 가림 목록에서 빠진 요소 == 그림이 그리지 않는 요소(el_override 의 hidden)."""
    s = build(tmp_path / "a.dobim", "wall", "hide")
    ok(s.run("solid.create", {"id": kit.mkid("1", 810), "level": LV, "form": "prism", "polygon": [[500, 500], [900, 500], [900, 900], [500, 900]], "z0": 0, "z1": 1000}))
    ok(s.run("stair.create", {"id": kit.mkid("1", 811), "level": LV, "run": [3000, 4000, 5000, 4000], "width": 1100, "height": 3000, "risers": 18}))
    ok(s.run("view.vg.set", {"id": VE, "category": "solid", "hidden": True}))
    ok(s.run("view.vg.set", {"id": VE, "category": "stair", "color": "#00aa00"}))
    s.eng.sync()
    g = s.eng.g
    seen = 0
    for k in ("walls", "fams", "slabs", "stairs", "roofs", "solids", "curtains", "beams", "found"):
        es = g.q(getattr(D, "scope_" + k), VE)
        kept = set(g.q(D.occ_scope, VE, k))
        drawn_hidden = {e for e in es if dict(g.q(VG.el_override, VE, D._OCC_KIND[k], e) or ()).get("hidden")}
        assert set(es) - kept == drawn_hidden, k
        seen += len(drawn_hidden)
    assert seen == 2                                                                            # 굵은 벽 FE 와 솔리드 1개
    hidden_rows = {t[1] for t in g.q(SC.view_scene, VE) if dict(g.q(VG.el_override, VE, t[0], t[1]) or ()).get("hidden")}
    assert hidden_rows == {FE, kit.mkid("1", 810)}                                              # 장면의 숨은 행도 같은 요소
    s.close()


def test_2_VG_숨김과_위상_옵션_숨김은_함께_걸린다(tmp_path):
    """앞 요소 둘: 하나는 위상(미래)으로, 하나는 VG 범주로 숨긴다. 둘 다 뒤 벽을 가리지 않는다(어느 한쪽만 걸어도 그 요소만 빠진다)."""
    s = build(tmp_path / "a.dobim", "solid", "hide")
    ok(s.run("wall.create", {"id": kit.mkid("1", 820), "level": LV, "axis": [1000, 5000, 5000, 5000], "thickness": 200, "height": 3500}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(s.run("phase.add", {"name": "신설"}))
    ok(s.run("phase.set", {"ids": [kit.mkid("1", 820)], "created": "신설"}))
    ok(s.run("view.phase.set", {"id": VE, "phase": "기존", "filter": "all"}))                  # 벽 820 은 미래라 숨는다
    far = build(tmp_path / "f.dobim", "solid", "hide", dx=FAR)
    ok(far.run("wall.create", {"id": kit.mkid("1", 820), "level": LV, "axis": [FAR + 1000, 5000, FAR + 5000, 5000], "thickness": 200, "height": 3500}))
    ok(far.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(far.run("phase.add", {"name": "신설"}))
    ok(far.run("phase.set", {"ids": [kit.mkid("1", 820)], "created": "신설"}))
    ok(far.run("view.phase.set", {"id": VE, "phase": "기존", "filter": "all"}))
    assert row_lines(s, VE, BW) == row_lines(far, VE, BW)
    s.eng.sync()
    assert s.eng.g.q(D.occ_scope, VE, "solids") == () and kit.mkid("1", 820) not in s.eng.g.q(D.occ_scope, VE, "walls")
    ok(s.run("view.phase.set", {"id": VE, "clear": True}))                                      # 위상 숨김을 걷으면 벽 820 은 가린다(솔리드는 여전히 VG 로 숨음)
    assert row_lines(s, VE, BW) != row_lines(far, VE, BW)
    s.close()
    far.close()


def test_2_뷰_템플릿이_정한_VG_숨김도_같다(tmp_path):
    near = build(tmp_path / "n.dobim", "solid", "none")
    far = build(tmp_path / "f.dobim", "solid", "none", dx=FAR)
    for s in (near, far):
        ok(s.run("view.template.create", {"id": F.VT1, "name": "숨김 템플릿", "scale": 100}))
        ok(s.run("view.vg.set", {"id": F.VT1, "category": "solid", "hidden": True}))
        ok(s.run("view.template.apply", {"view": VE, "template": F.VT1}))
    assert row_lines(near, VE, BW) == row_lines(far, VE, BW)
    assert row_lines(near, VS, BW) != row_lines(far, VS, BW)                                    # 템플릿을 따르지 않는 뷰는 그대로 가린다
    near.close()
    far.close()


def test_2_상세_선과_숨은_선_덧그림도_VG_로_숨긴_요소를_쓰지_않는다(tmp_path):
    near = build(tmp_path / "n.dobim", "wall", "hide", scale=50)
    far = build(tmp_path / "f.dobim", "wall", "hide", dx=FAR, scale=50)
    for v in (VE, VS):
        for fn in (D.view_detail_lines, D.view_hidden_lines):
            near.eng.sync()
            far.eng.sync()
            assert near.eng.g.q(fn, v) == far.eng.g.q(fn, v), (fn.__name__, v)
    near.close()
    far.close()


# ---------------------------------------------------------------- 3. 평면 이웃 합침·외래
def _tee(path, dx):
    """평면: 가로 벽 BW(0~6000, 두께 200) 가운데에서 세로 벽 FE(두께 300, 위로 4000)가 T 로 맞닿는다. dx 만큼 옮기면 맞닿지 않는다."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": BW, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": FE, "level": LV, "axis": [3000 + dx, 100, 3000 + dx, 4000], "thickness": 300, "height": 3000}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    return s


def test_3_평면_이웃_합침도_VG_로_숨긴_벽을_뺀다(tmp_path):
    """VG 필터로 숨긴 벽과 맞닿은 보이는 벽의 평면 윤곽은 이음매를 정리하지 않는다(숨은 벽이 처음부터 없는 것과 같다)."""
    near, far = _tee(tmp_path / "n.dobim", 0), _tee(tmp_path / "f.dobim", FAR)
    plain_before = row_lines(near, VP, BW)
    for s in (near, far):
        ok(s.run("view.filter.set", {"id": VP, **FILTER, "hidden": True}))
    assert row_lines(near, VP, BW) != plain_before                                              # 숨기면 BW 의 이음매 정리가 달라진다(이전: 숨은 벽을 그대로 봤다)
    assert row_lines(near, VP, BW) == row_lines(far, VP, BW)
    near.eng.sync()
    assert near.eng.g.q(D.plan_nbr_index, VP)[0] == (BW,)
    ok(near.run("view.filter.delete", {"id": VP, "name": FILTER["name"]}))
    assert row_lines(near, VP, BW) == plain_before                                              # 숨김을 걷으면 이전 그림
    near.close()
    far.close()


def _foreign_project(ws, hide):
    """저작 뒤 벽 WB(x 1000~3000, 높이 4000) 앞에 외래 벽 WF(x 0~4000, 높이 3000). hide 면 VG 범주 foreign 을 숨긴다(아니면 다른 범주를 숨겨 VG 경로만 탄다)."""
    import ifcopenshell

    from dobim_core import dispatch
    from dobim_core.ifc_model import INTENT_PSET
    wf, wb = kit.mkid("1", 901), kit.mkid("1", 902)
    s = kit.Session(ws / "src.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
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
    run("view.vg.set", {"id": VE, "category": "foreign" if hide else "slab", "hidden": True})
    return env, wb


def test_3_VG_로_숨긴_외래_요소는_저작_선을_가리지_않는다(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    shown, hidden = _foreign_project(tmp_path / "a", hide=False), _foreign_project(tmp_path / "b", hide=True)
    try:
        def vert(env, s):
            g = env[0].engine("mix.dobim").g
            lines = g.q(VG.vg_view, VE, False)[0]
            return sorted({(round(min(ln[2], ln[4]), 1), round(max(ln[2], ln[4]), 1)) for ln in lines if abs(ln[1] - s) < 0.01 and abs(ln[3] - s) < 0.01 and abs(ln[2] - ln[4]) > 0.01})
        assert hidden[0].engine("mix.dobim").g.q(D.occ_scope, VE, "foreign") == ()              # 숨긴 외래 벽은 가림 자료에 들지 않는다
        assert shown[0].engine("mix.dobim").g.q(D.occ_scope, VE, "foreign") != ()
        # 외래 앞 벽이 보이면 뒤 벽의 세로 모서리는 외래 벽 위로 나온 3000~4000 만 보인다(이전부터 있던 동작). 숨기면 모서리가 땅까지 이어진다
        got_shown = [x for x in vert(shown, 1000.0) if x[1] == 4000.0]
        assert got_shown == [(3000.0, 4000.0)]
        got_hidden = [x for x in vert(hidden, 1000.0) if x[1] == 4000.0]
        assert got_hidden == [(0.0, 4000.0)]
    finally:
        shown[0].close()
        hidden[0].close()


# ---------------------------------------------------------------- 4. 하위호환·증분
def test_4_VG_숨김이_없는_뷰는_이전_경로_그대로다(tmp_path):
    s = build(tmp_path / "a.dobim", "wall", "none")
    s.eng.sync()
    g = s.eng.g
    assert g.q(VG.hide_kinds, VE) is None and D._hidden_pred(g, VE) is None
    for k in ("walls", "fams", "slabs", "stairs", "roofs", "solids", "curtains", "beams", "found", "foreign"):
        assert g.q(D.occ_scope, VE, k) is g.q(getattr(D, "scope_" + k), VE), k
    assert g.q(VG.vg_view, VE, False) is None
    ok(s.run("view.vg.set", {"id": VE, "category": "dim", "hidden": True}))                     # 주석 범주 숨김은 요소를 가리지 않는 설정이다
    assert g.q(VG.hide_kinds, VE) is None
    s.close()


def test_4_GUI_장면은_VG_숨김을_걸고_원본_장면은_숨은_요소를_그대로_가진다(tmp_path):
    """W2 예순아홉 번째 PR(baseline.md 128절)이 바꾼 규약: 127 까지는 VG 숨김을 GUI 장면(view.scene·view.pick·geom.snap)에 걸지 않았다(122.3).
    이제 shown_scene 은 VG 로 숨긴 요소의 행을 뺀다(원본 view_scene 은 숨은 요소를 그대로 가진다: dopt.status·phase.status 가 센다)."""
    s = build(tmp_path / "a.dobim", "solid", "hide")
    s.eng.sync()
    g = s.eng.g
    assert FE in {t[1] for t in g.q(SC.view_scene, VE)}                                         # 원본 장면은 그대로
    assert FE not in {t[1] for t in g.q(VG.shown_scene, VE)} and g.q(VG.shown_scene, VE) is not g.q(SC.view_scene, VE)
    s.close()
    c = build(tmp_path / "b.dobim", "solid", "color")                                           # 색만 건 설정은 요소를 그리므로 장면은 값 객체 그대로
    c.eng.sync()
    assert c.eng.g.q(VG.shown_scene, VE) is c.eng.g.q(SC.view_scene, VE)
    c.close()


@pytest.mark.parametrize("kind", ("wall", "solid"))
def test_4_증분_그래프와_전체_계산이_같다(tmp_path, kind):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    s = build(tmp_path / "a.dobim", kind, "hide")
    for v in (VE, VS, VP):
        vg_all(s, v)
    ok(s.run("wall.create", {"id": kit.mkid("1", 830), "level": LV, "axis": [0, 6000, 3000, 6000], "thickness": 200, "height": 2500}))   # 보이는 앞 벽을 더한다
    set_vg(s, kind, "none")
    if kind == "wall":
        ok(s.run("view.filter.delete", {"id": VE, "name": FILTER["name"]}))                      # 숨김을 걷고
    else:
        ok(s.run("view.vg.set", {"id": VE, "category": kind, "clear": True}))
    set_vg(s, kind, "color", views=(VE,))                                                       # 색만 건다
    set_vg(s, kind, "hide", views=(VE,))                                                        # 다시 숨긴다
    ok(s.run("history.undo", {}))
    ok(s.run("history.redo", {}))
    s.eng.sync()
    r = RefGraph(_Inputs(s.eng))
    for v in (VE, VS, VP):
        assert s.eng.g.q(VG.vg_view, v, False) == r.q(VG.vg_view, v, False)
        for k in ("walls", "solids"):
            assert s.eng.g.q(D.occ_scope, v, k) == r.q(D.occ_scope, v, k)
    s.close()
