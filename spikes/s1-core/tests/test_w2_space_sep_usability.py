# SPDX-License-Identifier: MPL-2.0
"""W2 여든두 번째 PR(실 분리선 쓰기 편하게, baseline.md 141절).

#156 의 실 분리선은 벽 중심선(축선)까지 이어야 실이 나뉘었고, 이미 실이 있는 공간에 분리선을 그으면 space.rebound·space.from_walls 를 차례로 불러야 하는데 편집 응답에 안내가 없었다.
1. 벽 몸체 안에서 끝난 분리선 끝을 실 경계를 구할 때만 축선까지 잇는다(저장된 점은 그대로)  2. 분리선 편집 뒤 낡은 실 안내(경고 한 줄)  3. space.rebound fill: 갈라져 나온 빈 영역에만 실을 만든다
합성 데이터만 쓴다."""
from math import isclose

import pytest

import kit
from dobim_core import spacesep as SS

from test_w2_space_separation import (AX, BOX, LEFT, LV, LV2, MB, ML, MR, MT, P0, P1, RIGHT, SEP, SEP2, areas, bad, box_of, build, check, make_rooms, ok, rebound, rooms, sep)  # noqa: E402

FACE = [[3000, 100], [3000, 3900]]    # 벽 안쪽 면까지 그은 분리선(벽 두께 200 이라 면은 축선에서 100mm)


def warns(r):
    return r.get("warnings", [])


def stale_warn(r):
    return [w for w in warns(r) if "space.rebound" in w]


# ---------------------------------------------------------------- 1. 벽 몸체 안 끝을 축선까지 잇기
def test_1_벽_면까지_그은_분리선도_실을_나눈다_저장된_점은_그대로다(tmp_path):
    """재현: main 에서는 끝이 벽 몸체 안(축선 100mm)이라 닿지 않은 것으로 진단되어 실이 나뉘지 않는다."""
    s = build(tmp_path / "a.dobim")
    sep(s, pts=FACE)
    r = make_rooms(s)
    assert len(r["created"]) == 2 and "separation_open" not in r and r["skipped"] == []
    assert rooms(s) == sorted([LEFT, RIGHT])                                  # 경계는 벽 면까지 그은 선 위치(x=3000) 그대로
    a = areas(s)
    assert a == [11.02, 11.02] and isclose(sum(a), 22.04, abs_tol=1e-9)
    assert s.eng.st.el[SEP]["params"]["pts"] == [[3000.0, 100.0], [3000.0, 3900.0]]   # 저장된 점은 바꾸지 않는다
    s.close()


def test_1_축선까지_이은_선과_면까지_그은_선은_같은_실을_만든다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=FACE)
    make_rooms(s)
    t = build(tmp_path / "b.dobim")
    sep(t, pts=[[3000, 0], [3000, 4000]])
    make_rooms(t)
    assert rooms(s) == rooms(t)
    s.close(), t.close()


def test_1_벽을_옮기면_다음_계산에서_새로_판정한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=FACE)
    assert len(make_rooms(s)["created"]) == 2
    for sid in list(s.eng.st.by_kind["space"]):
        ok(s.run("space.delete", {"id": sid}))
    ok(s.run("wall.set", {"id": MT, "axis": [6000, 4600, 0, 4600]}))              # 위 벽이 600 올라가 분리선 끝(y=3900)이 몸체 밖이 된다
    s.eng.sync()
    r = make_rooms(s)
    assert r["separation_open"] == [{"id": SEP, "point": [3000.0, 3900.0]}]
    assert s.eng.st.el[SEP]["params"]["pts"] == [[3000.0, 100.0], [3000.0, 3900.0]]
    s.close()


def test_1_몸체_밖에서_끝나면_지금처럼_나뉘지_않고_진단한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[3000, 102], [3000, 3898]])                                       # 축선에서 102mm = 두께/2 + 1mm 밖
    r = make_rooms(s)
    assert len(r["created"]) == 1 and len(r["separation_open"]) == 2
    assert any("닿지 않은" in w for w in warns(s.run("space.rebound", {})))
    t = build(tmp_path / "b.dobim")
    sep(t, pts=[[3000, 101], [3000, 3899]])                                       # 두께/2 + 1mm 안
    assert len(make_rooms(t)["created"]) == 2
    s.close(), t.close()


def test_1_몸체_안에서_축선을_지나친_끝은_축선으로_줄인다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[3000, -50], [3000, 4050]])                                       # 두 끝이 축선을 넘어 몸체 안에서 끝난다
    r = make_rooms(s)
    assert len(r["created"]) == 2 and "separation_open" not in r and rooms(s) == sorted([LEFT, RIGHT])
    s.close()


def test_1_사선_분리선도_선_위치_그대로_나눈다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[2000, 100], [4000, 3900]])                                       # 벽과 62도로 만나는 선
    r = make_rooms(s)
    assert len(r["created"]) == 2 and "separation_open" not in r
    a = areas(s)
    assert a == [11.02, 11.02] and isclose(sum(a), 22.04, abs_tol=1e-9)
    xs = {tuple(map(float, q)) for b in rooms(s) for q in b}
    assert (2000.0, 100.0) in xs and (4000.0, 3900.0) in xs                       # 이어 붙인 부분이 실 안쪽 모양을 바꾸지 않는다
    s.close()


def test_1_벽과_거의_평행한_끝은_잇지_않고_진단한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[1000, 300], [3000, 50]])                                         # 끝 선분이 벽과 7도: 20도 미만
    r = make_rooms(s)
    assert {"id": SEP, "point": [3000.0, 50.0]} in r["separation_open"]
    s.close()


def test_1_한_곳에서_처리해_from_walls_rebound_check_가_같은_입력을_쓴다(tmp_path):
    s = build(tmp_path / "a.dobim")
    (rid,) = make_rooms(s)["created"]
    sep(s, pts=FACE)
    c = check(s)
    assert c["counts"]["space_stale"] == 1 and "22.04 -> 11.02" in c["items"][0]["msg"]   # model.check
    r = rebound(s)                                                                # space.rebound
    assert r["changed"] == [{"id": rid, "before_m2": 22.04, "area_m2": 11.02}] and "separation_open" not in r
    assert check(s)["counts"]["space_stale"] == 0 and check(s)["counts"]["space_open"] == 0
    assert len(make_rooms(s)["created"]) == 1                                     # from_walls: 남은 반쪽
    assert areas(s) == [11.02, 11.02]
    s.close()


# 순수 함수: 규약표(모서리·겹친 벽·곡선 조각·평행)
def _wall(k, a, b, t=200.0):
    return (k, a, b, t)


def test_1_reach_axes_규약_순수_함수():
    bottom = _wall("b", (0, 0), (6000, 0))
    left = _wall("l", (0, 4000), (0, 0))
    seg = SS.segments("S", {"pts": [[3000, 3000], [3000, 100]]})
    out = SS.reach_axes([bottom, left] + seg)
    assert out[2][2] == pytest.approx((3000.0, 0.0))                              # 연장 방향 그대로 축선까지
    assert out[2][1] == (3000.0, 3000.0)
    # 모서리: 두 벽 몸체가 겹쳐도 교점이 그 벽 길이 안인 쪽(옮기는 거리가 짧은 쪽)
    seg2 = SS.segments("S", {"pts": [[3000, 2000], [60, 60]]})
    out2 = SS.reach_axes([bottom, left] + seg2)
    assert out2[2][2][0] == pytest.approx(0.0, abs=1e-6) and out2[2][2][1] == pytest.approx(20.4, abs=0.1)
    # 같은 선 위에 겹친 두 벽: 키 순으로 같은 점
    dup = _wall("a", (0, 0), (6000, 0))
    out3 = SS.reach_axes([bottom, dup] + seg)
    assert out3[2][2] == pytest.approx((3000.0, 0.0))
    # 곡선 벽 조각(현): 조각마다 몸체
    chords = [_wall("c#000", (0, 0), (1000, 100)), _wall("c#001", (1000, 100), (2000, 400))]
    seg4 = SS.segments("S", {"pts": [[1000, 1000], [1000, 150]]})
    out4 = SS.reach_axes(chords + seg4)
    assert out4[2][2] != (1000.0, 150.0)                                          # 조각 몸체 안 끝은 그 조각 축선으로 옮긴다
    # 평행: 20도 미만이면 그대로
    seg5 = SS.segments("S", {"pts": [[1000, 300], [3000, 50]]})
    assert SS.reach_axes([bottom] + seg5)[1] == seg5[0]
    # 분리선만 있거나 닿은 끝만 있으면 같은 객체
    top = _wall("t", (6000, 3000), (0, 3000))
    only = [bottom, top] + SS.segments("S", {"pts": [[3000, 0], [3000, 3000]]})
    assert SS.reach_axes(only) is only
    mid = [bottom] + SS.segments("S", {"pts": [[3000, 0], [3000, 2000]]})   # 허공에서 끝난 끝은 몸체 안이 아니라 그대로
    assert SS.reach_axes(mid) == mid


# ---------------------------------------------------------------- 2. 분리선 편집 뒤 안내
def test_2_분리선을_만들면_다시_계산할_실이_있다고_경고한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    make_rooms(s)
    r = s.run("spacesep.create", {"id": SEP, "level": LV, "pts": FACE})
    assert r["ok"] and len(stale_warn(r)) == 1
    w = stale_warn(r)[0]
    assert "1개" in w and "space.rebound" in w and "fill" in w and LV in w
    s.close()


def test_2_고치기와_지우기와_복사도_알린다_이름만_바꾸면_알리지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    make_rooms(s)
    sep(s, pts=FACE)
    rebound(s)
    assert stale_warn(s.run("spacesep.set", {"id": SEP, "name": "칸"})) == []              # 이름만: 경계에 영향 없다
    assert len(stale_warn(s.run("spacesep.set", {"id": SEP, "pts": [[3500, 100], [3500, 3900]]}))) == 1
    assert len(stale_warn(s.run("element.delete", {"id": SEP}))) == 1
    s.run("history.undo")
    assert len(stale_warn(s.run("element.copy", {"ids": [SEP], "dx": 500, "dy": 0}))) == 1
    assert len(stale_warn(s.run("element.rotate", {"ids": [SEP], "center": [3000, 2000], "angle": 90}))) == 1
    s.close()


def test_2_실이_없는_레벨_손으로_그린_실만_있는_레벨_멀리_있는_실은_알리지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    r = s.run("spacesep.create", {"id": SEP, "level": LV, "pts": FACE})                  # 실이 하나도 없다
    assert r["ok"] and stale_warn(r) == []
    t = build(tmp_path / "b.dobim")
    make_rooms(t)
    r2 = t.run("spacesep.create", {"id": SEP, "level": LV2, "pts": FACE})                # 실이 없는 다른 레벨
    assert r2["ok"] and stale_warn(r2) == []
    ok(t.run("space.set", {"id": next(iter(t.eng.st.by_kind["space"])), "boundary": [[100, 100], [5900, 100], [5900, 3900], [100, 3900]]}))   # 경계를 손으로 고쳐 표식이 없어진 실
    r3 = t.run("spacesep.create", {"id": SEP2, "level": LV, "pts": [[3000, 100], [3000, 3900]]})
    assert r3["ok"] and stale_warn(r3) == []
    s.close(), t.close()


def test_2_분리선과_만나지_않는_실은_세지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    make_rooms(s)
    r = s.run("spacesep.create", {"id": SEP, "level": LV, "pts": [[7000, 0], [7000, 4000]]})    # 건물 밖
    assert r["ok"] and stale_warn(r) == []
    s.close()


# ---------------------------------------------------------------- 3. space.rebound fill
def test_3_fill_은_한_번에_갈라진_쪽에_실을_만든다(tmp_path):
    """재현: main 에는 fill 이 없어 rebound 뒤 from_walls 를 따로 불러야 한다(인자 거절)."""
    s = build(tmp_path / "a.dobim")
    (rid,) = make_rooms(s)["created"]
    sep(s, pts=FACE)
    r = rebound(s, level=LV, fill=True)
    assert r["changed_count"] == 1 and len(r["created"]) == 1 and r["created"][0]["from"] == rid and r["created"][0]["area_m2"] == 11.02
    assert sorted(areas(s)) == [11.02, 11.02] and rooms(s) == sorted([LEFT, RIGHT])
    new = r["created"][0]["id"]
    row = s.eng.st.el[new]
    assert row["kind"] == "space" and row["params"]["name"] == f"SP-{new[-6:]}" and s.eng.st.out[("on_level", new)] == [LV]
    assert set(row["params"]) == set(s.eng.st.el[rid]["params"]) and row["params"]["src_walls"]["edge"] == "inner"
    assert check(s)["counts"]["space_stale"] == 0 and check(s)["counts"]["space_redundant"] == 0
    r2 = rebound(s, level=LV, fill=True)                                           # 다시 하면 아무것도 만들지 않는다(멱등)
    assert r2["created"] == [] and r2["changed_count"] == 0
    s.close()


def test_3_fill_새_실은_from_walls_로_만든_실과_같은_모양이다(tmp_path):
    s = build(tmp_path / "a.dobim")
    make_rooms(s)
    sep(s, pts=FACE)
    r = rebound(s, fill=True)
    new = r["created"][0]["id"]
    t = build(tmp_path / "b.dobim")
    sep(t, pts=FACE)
    make_rooms(t)
    ref = {tuple(map(tuple, v["params"]["boundary"])): v["params"] for v in t.eng.st.el.values() if v["kind"] == "space"}
    p = s.eng.st.el[new]["params"]
    q = ref[tuple(map(tuple, p["boundary"]))]
    assert {k: v for k, v in p.items() if k != "name"} == {k: v for k, v in q.items() if k != "name"}
    s.close(), t.close()


def test_3_fill_기본값은_이전_동작_그대로다(tmp_path):
    s = build(tmp_path / "a.dobim")
    make_rooms(s)
    sep(s, pts=FACE)
    r = rebound(s)
    assert set(r) == {"targets", "changed", "changed_count", "unchanged", "not_enclosed", "redundant"}
    assert len(s.eng.st.by_kind["space"]) == 1
    s.close()


def test_3_fill_원래_비어_있던_영역에는_만들지_않는다(tmp_path):
    """작은 방 A(칸막이 왼쪽)는 원래 실이 없다. 큰 방 B 의 실만 분리선으로 갈라져도 A 에는 실을 만들지 않는다."""
    s = build(tmp_path / "a.dobim")
    ok(s.run("wall.create", {"id": kit.mkid("1", 985), "axis": [2000, 0, 2000, 4000], **{"level": LV, "thickness": 200, "height": 3000}}))
    s.eng.sync()
    ok(s.run("space.from_walls", {"level": LV, "points": [[4000, 2000]]}))             # 오른쪽 방 B 에만 실
    s.eng.sync()
    assert len(s.eng.st.by_kind["space"]) == 1
    sep(s, pts=[[4000, 100], [4000, 3900]])
    r = rebound(s, level=LV, fill=True)
    assert len(r["created"]) == 1 and len(s.eng.st.by_kind["space"]) == 2             # B 의 반쪽만. A 는 비어 있다
    pts_all = [q for sp in s.eng.st.by_kind["space"] for q in s.eng.st.el[sp]["params"]["boundary"]]
    assert all(q[0] > 2000 for q in pts_all)
    s.close()


def test_3_fill_이미_실이_있는_영역에는_만들지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    make_rooms(s)
    sep(s, pts=FACE)
    ok(s.run("space.rebound", {}))
    s.eng.sync()
    ok(s.run("space.from_walls", {"level": LV, "all": True}))                          # 남은 반쪽에 이미 실이 있다
    s.eng.sync()
    n = len(s.eng.st.by_kind["space"])
    r = rebound(s, fill=True)
    assert r["created"] == [] and len(s.eng.st.by_kind["space"]) == n
    s.close()


def test_3_fill_dry_run_과_되돌리기_한_번(tmp_path):
    s = build(tmp_path / "a.dobim")
    (rid,) = make_rooms(s)["created"]
    sep(s, pts=FACE)
    d = s.run("space.rebound", {"fill": True}, dry_run=True)
    assert d["ok"] and d.get("dry_run") is True and len(d["result"]["created"]) == 1
    assert len(s.eng.st.by_kind["space"]) == 1 and box_of(s, rid) == BOX               # 아무것도 바뀌지 않았다
    rebound(s, fill=True)
    assert len(s.eng.st.by_kind["space"]) == 2
    ok(s.run("history.undo"))
    s.eng.sync()
    assert len(s.eng.st.by_kind["space"]) == 1 and box_of(s, rid) == BOX
    s.close()


def test_3_fill_새_실은_원래_실의_위상_소속을_이어받는다(tmp_path):
    s = build(tmp_path / "a.dobim", phases=True)
    (rid,) = make_rooms(s)["created"]
    ok(s.run("phase.set", {"ids": [rid], "created": P0}))
    sep(s, pts=FACE)
    ok(s.run("phase.set", {"ids": [SEP], "created": P0}))
    ok(s.run("phase.work.set", {"phase": P1}))                                         # 작업 위상은 신설이지만 새 실은 원래 실(기존)을 따른다
    r = rebound(s, fill=True)
    assert len(r["created"]) == 1
    new = r["created"][0]["id"]
    assert s.eng.ifc.get_psets(new).get("Phasing", {}).get("PhaseCreated") == P0
    assert check(s)["counts"]["space_stale"] == 0
    s.close()


def test_3_새_명령은_없다():
    from dobim_core import registry
    assert len(registry.load()) == 448
