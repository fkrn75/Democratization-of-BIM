# SPDX-License-Identifier: MPL-2.0
"""W2 일흔여덟 번째 PR 기능 1(첫 변경 명령 T0 의 일람표 행 비용 줄이기, baseline.md 137절).

5만 요소 합성 모델의 첫 변경 명령은 모델 전체의 T0 상태(일람표 행·요약·개수)를 한 번 계산하는 비용이고, 136절이 속성셋·재료 읽기를 일괄로 줄인 뒤 남은 큰 몫은
벽·문 한 쌍마다 약 14.5개의 질의 노드(재계산)를 만드는 것이었다. 이번에는 값이 입력을 그대로 돌려주거나 다른 입력에서 바로 나오는 통과 노드를 일람표 행에서 만들지 않는다
(`wall_hosted`·`wall_length`·`wall_level`·`wall_arc`·함께 자르는 창이 없을 때의 `wall_xcuts`·`wall_xcut_area`). 결과·해시·응답 바이트는 그대로여야 한다. 이 시험이 고정하는 것
1. 재현: 일람표 행을 처음 읽은 뒤 그래프에 그 통과 노드가 없다(main 은 벽마다 있다), 쌍마다 재계산 횟수가 줄었다(호출 횟수)
2. 같은 값: 새 행 == main 의 행 식(이 파일에 그대로 옮겨 둔 옛 질의 식)이다. 곡선 벽·상단 윤곽·함께 자르는 창·속성·재료가 든 모델에서 증분 그래프와 기준 그래프 모두
3. 무효화: 함께 자르는 창이 생기고 사라질 때·벽을 옮길 때·조인을 바꿀 때·실행 취소 뒤에도 증분 == 기준 == 옛 식
합성 데이터만 쓴다."""
import kit
import pytest

from dobim_core import arcgeom as AG
from dobim_core import fixture as F
from dobim_core import queries as Q
from dobim_core import solids as SO
from dobim_core import wallcut as WC
from dobim_core import walltop as WT
from dobim_core.engine import _Inputs
from dobim_core.graph import RefGraph

AW = "1" + "0" * 20 + "9"      # 곡선 벽(반원 앱스)
AD = "2" + "0" * 20 + "9"      # 곡선 벽의 문
PTS = [[0, 4000], [-2000, 2000], [0, 0]]


def ok(r):
    assert r["ok"], r
    return r["result"]


def gid(c, n):
    return c + f"{n:021d}"


# ---------------------------------------------------------------- main 의 행 식(옮겨 둔 것: 통과 질의를 그대로 부른다)
def old_door_world(g, d):
    w = g.q(Q.door_host, d)
    p = Q.el(g, d)["params"]
    _, elev = g.q(Q.level_info, g.q(Q.wall_level, w))
    off = p["offset"]
    ai = g.q(Q.wall_arc, w)
    if ai is not None:
        x, y = AG.point(ai, off)
        return (x, y, elev + p["sill"])
    x, y, c, s, _ = g.q(Q.wall_frame, w)
    return (x + off * c, y + off * s, elev + p["sill"])


def old_door_row(g, d):
    p = Q.el(g, d)["params"]
    w = g.q(Q.door_host, d)
    lname, elev = g.q(Q.level_info, g.q(Q.wall_level, w))
    wx, wy, wz = old_door_world(g, d)
    return (d, p["name"], w, lname, elev, p["width"], p["height"], p["sill"], p["offset"], wx, wy, wz,
            Q._pset_val(g, d, "Pset_DoorCommon", "FireRating"),
            Q._pset_val(g, d, "Pset_DoorCommon", "IsExternal"),
            Q.material(g, d), g.q(Q.door_status, d))


def old_wall_row(g, w):
    p = Q.el(g, w)["params"]
    lname, elev = g.q(Q.level_info, g.q(Q.wall_level, w))
    length = g.q(Q.wall_length, w)
    gross = length * p["height"]
    height = p["height"]
    if "top_profile" in p:
        start, end, _ = g.q(Q.wall_trim, w)
        b0 = WT.base(p)
        gross = WT.area(p["top_profile"], start, end) - b0 * (end - start)
        height = WT.zmax(p["top_profile"], start, end) - b0
    opening = 0.0
    hosted = g.q(Q.wall_hosted, w)
    for d in hosted:
        dp = Q.el(g, d)["params"]
        if dp.get("also_cuts"):
            start, end, _ = g.q(Q.wall_trim, w)
            box = g.q(Q.finst_box, d)
            ov = Q._overlap(box, (start, end), Q._wall_zrange(p)) if box is not None else None
            opening += ov[0] * ov[1] if ov is not None else 0.0
            continue
        opening += dp["width"] * dp["height"]
    for o in p.get("openings", ()):
        opening += abs(SO.area2(SO.opening_loop(o))) / 2.0
    if g.q(Q.opening_objs):
        for _o, _n, d in g.q(Q.wall_voids, w):
            opening += abs(SO.area2(SO.opening_loop(d))) / 2.0
    if "cuts" in p:
        opening += WC.through_area(g.q(Q.wall_cut_boxes, w), p["thickness"] / 2.0)
    opening += g.q(Q.wall_xcut_area, w)[0]
    return (w, p["name"], lname, elev, length, height, p["thickness"], gross - opening, len(hosted),
            Q._pset_val(g, w, "Pset_WallCommon", "FireRating"),
            Q._pset_val(g, w, "Pset_WallCommon", "IsExternal"),
            Q.material(g, w), g.q(Q.wall_trim, w)[2])


def g_of(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def all_ids(s, kind):
    return sorted(s.eng.st.by_kind[kind])


def rows_new(g, s):
    return ([g.q(Q.door_row, d) for d in all_ids(s, "door")], [g.q(Q.wall_row, w) for w in all_ids(s, "wall")])


def rows_old(g, s):
    return ([old_door_row(g, d) for d in all_ids(s, "door")], [old_wall_row(g, w) for w in all_ids(s, "wall")])


def check_same(s):
    """새 행 == 옛 식의 행(증분 그래프·기준 그래프 모두), 증분 해시 == 기준 해시."""
    g = g_of(s)
    ref = RefGraph(_Inputs(s.eng))
    new = rows_new(g, s)
    assert new == rows_old(g, s)
    assert new == rows_new(ref, s) == rows_old(ref, s)
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    return new


def rich(path):
    """기준 프로젝트 + 곡선 벽(문 하나)·상단 윤곽 벽·속성·재료·함께 자르는 창이 든 프로젝트."""
    s = kit.Session(path)
    for name, args in F.SCRIPT:
        ok(s.run(name, args))
    ok(s.run("wall.arc", {"id": AW, "level": F.LV1, "points": PTS, "thickness": 200, "height": 3000}))
    ok(s.run("join.set", {"a": F.W3, "b": AW}))
    ok(s.run("join.set", {"a": F.W1, "b": AW}))
    ok(s.run("door.place", {"id": AD, "host": AW, "offset": 1500, "width": 900, "height": 2100}))
    ok(s.run("wall.set", {"id": F.W2, "top_profile": [[0, 3000], [2000, 3600], [4000, 3000]]}))
    ok(s.run("pset.set", {"id": F.W1, "pset": "Pset_WallCommon", "prop": "FireRating", "value": "REI90"}))
    ok(s.run("pset.set", {"id": F.D2, "pset": "Pset_DoorCommon", "prop": "IsExternal", "value": True}))
    ok(s.run("material.set", {"id": F.W3, "name": "Brick"}))
    return s


def xcut_pair(s):
    """같은 선의 이웃 벽 둘과 그 사이를 가로지르는 창(함께 자르는 개구부). 돌려주는 값: (벽 a, 벽 b, 창)."""
    ok(s.run("wall.create", {"id": gid("1", 60), "level": F.LV1, "axis": [0, 9000, 3000, 9000], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": gid("1", 61), "level": F.LV1, "axis": [3000, 9000, 6000, 9000], "thickness": 200, "height": 3000}))
    i = gid("b", 3)
    ok(s.run("family.place", {"family": "window.framed", "type_values": {"width": 1200}, "id": i, "host": gid("1", 60), "offset": 2800, "also_cuts": [gid("1", 61)]}))
    return gid("1", 60), gid("1", 61), i


def node_kinds(g):
    return {k[0].__name__ for k, n in g.nodes.items() if n.fn is not None}


GONE = ("door_host", "wall_hosted", "wall_length", "wall_level", "wall_arc", "wall_xcuts", "wall_xcut_area")


# ---------------------------------------------------------------- 1. 재현: 노드·계산 횟수
def test_1_재현_일람표_행은_통과_질의_노드를_벽마다_만들지_않는다(tmp_path):
    p = tmp_path / "a.dobim"
    s = kit.Session(p)
    for name, args in F.SCRIPT:
        ok(s.run(name, args))
    s.close()
    s = kit.Session(p, create=False)   # 그래프가 차가운 새 엔진
    ok(s.run("schedule.summary", {"kind": "wall"}))
    ok(s.run("schedule.summary", {"kind": "door"}))
    kinds = node_kinds(s.eng.g)
    assert {"wall_row", "door_row", "wall_trim", "door_world", "door_status"} <= kinds   # 시험이 헛돌지 않게: 행·접합·문 질의는 그대로 만들어진다
    assert not (set(GONE) & kinds), set(GONE) & kinds   # main 은 벽(문)마다 이 노드들을 만든다


def test_1_재현_T0_계산_횟수가_벽_문_쌍마다_줄었다(tmp_path):
    p = tmp_path / "a.dobim"
    s = kit.Session(p)
    ok(s.run("level.create", {"id": F.LV1, "name": "1F", "elevation": 0}))
    n = 40
    cmds = [{"command": "wall.create", "args": {"id": gid("1", 100 + i), "level": F.LV1, "axis": [0, i * 3000, 6000, i * 3000], "thickness": 200, "height": 3000}} for i in range(n)]
    cmds += [{"command": "door.place", "args": {"id": gid("2", 100 + i), "host": gid("1", 100 + i), "offset": 1500, "width": 900, "height": 2100}} for i in range(n)]
    assert s.batch(cmds)["ok"]
    s.close()
    s = kit.Session(p, create=False)
    g = s.eng.g
    r0 = g.recomputes
    ok(s.run("level.set", {"id": F.LV1, "name": "1F-x"}))   # 첫 변경 명령: T0 상태 전체를 처음 계산한다
    used = g.recomputes - r0
    # 고정 몫: 버킷 64개 x (행·id·요약) x (문·벽) = 384 + 개수 등 약 36. 쌍마다는 main 이 14개(door_row·door_world·wall_frame·door_status·wall_trim·wall_joins·wall_row
    # + 통과 노드 door_host·wall_level·wall_arc·wall_length·wall_hosted·wall_xcut_area·wall_xcuts), 이번에는 앞의 7개뿐이다
    assert used <= 7 * n + 450, used   # main 은 14 * 40 + 420 = 980
    assert used >= 7 * n   # 시험이 헛돌지 않게: 행·접합 질의는 실제로 계산된다


def test_1_함께_자르는_창이_있으면_벽마다_그_질의를_묻는다(tmp_path):
    s = rich(tmp_path / "a.dobim")
    a, b, i = xcut_pair(s)
    g = g_of(s)
    g.q(Q.schedule_digest, "wall")
    assert {"wall_xcut_area", "wall_xcuts"} <= node_kinds(g)   # 함께 자르는 창이 있으면 이전처럼 벽마다 묻는다
    assert g.q(Q.has_xcuts) is True


# ---------------------------------------------------------------- 2. 같은 값
def test_2_새_행은_옛_식과_같다_곡선_벽_상단_윤곽_함께_자르는_창_속성_재료(tmp_path):
    s = rich(tmp_path / "a.dobim")
    xcut_pair(s)
    doors, walls = check_same(s)
    # 시험이 헛돌지 않게: 섞은 모양이 실제로 행에 들어 있다
    by = {r[0]: r for r in walls}
    assert by[F.W1][9] == "REI90" and by[F.W3][11] == "Brick" and by[F.W2][5] > 3000   # 속성·재료·상단 윤곽 높이
    assert by[gid("1", 61)][7] < 3000.0 * 3000.0   # 함께 자르는 창이 이웃 벽의 면적에서 빠진다
    dby = {r[0]: r for r in doors}
    assert dby[F.D1][12] == "EI30" and dby[F.D2][13] is True and dby[AD][9] != dby[F.D1][9]
    assert any(r[12] == "degenerate_join" or r[12] == "ok" for r in walls)


def test_2_함께_자르는_창이_없는_모델도_같다(tmp_path):
    s = rich(tmp_path / "a.dobim")
    new = check_same(s)
    assert new[1] and new[0]
    assert g_of(s).q(Q.has_xcuts) is False


# ---------------------------------------------------------------- 3. 무효화
def test_3_함께_자르는_창이_생기고_사라져도_증분은_옛_식과_같다(tmp_path):
    s = rich(tmp_path / "a.dobim")
    check_same(s)
    a, b, i = xcut_pair(s)
    check_same(s)
    ok(s.run("family.set", {"id": i, "offset": 2000, "also_cuts": []}))   # 창이 함께 자르지 않게 하면 다시 비어 있다
    check_same(s)
    assert g_of(s).q(Q.has_xcuts) is False
    ok(s.run("history.undo", {}))
    check_same(s)
    assert g_of(s).q(Q.has_xcuts) is True
    ok(s.run("history.undo", {}))
    ok(s.run("history.undo", {}))   # 창 배치와 벽 둘까지 되돌린다
    check_same(s)


def test_3_벽을_옮기고_조인을_바꾸고_곡선_벽을_지워도_같다(tmp_path):
    s = rich(tmp_path / "a.dobim")
    check_same(s)
    ok(s.run("wall.set", {"id": F.W1, "axis": [0, 0, 5500, 0]}))   # 문 D1 이 조인으로 줄어든 벽 끝 쪽으로 나갈 수 있는 변경
    check_same(s)
    ok(s.run("join.clear", {"a": F.W1, "b": F.W2}))   # 조인을 풀면 W1·W2 의 접합 자르기가 달라진다
    check_same(s)
    ok(s.run("history.undo", {}))
    check_same(s)
    r = s.run("element.delete", {"id": AW})   # 곡선 벽: 위험 명령이면 확인 토큰이 필요하다
    if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
        r = s.run("element.delete", {"id": AW}, confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], r
    check_same(s)
    ok(s.run("history.undo", {}))
    check_same(s)


def test_3_속성과_재료를_바꿔도_같다(tmp_path):
    s = rich(tmp_path / "a.dobim")
    check_same(s)
    ok(s.run("pset.set", {"id": F.W2, "pset": "Pset_WallCommon", "prop": "IsExternal", "value": False}))
    ok(s.run("pset.set", {"id": F.D1, "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI120"}))
    ok(s.run("material.set", {"id": F.W1, "name": "Steel"}))
    new = check_same(s)
    assert {r[0]: r for r in new[1]}[F.W2][10] is False and {r[0]: r for r in new[0]}[F.D1][12] == "EI120"
    ok(s.run("history.undo", {}))
    ok(s.run("history.undo", {}))
    ok(s.run("history.undo", {}))
    check_same(s)


def test_3_엔진을_다시_열어도_같고_첫_변경_명령_뒤에도_같다(tmp_path):
    p = tmp_path / "a.dobim"
    s = rich(p)
    xcut_pair(s)
    before = check_same(s)
    s.close()
    s = kit.Session(p, create=False)
    ok(s.run("level.set", {"id": F.LV1, "name": "1F-x"}))   # 차가운 엔진의 첫 변경 명령(T0 가 처음 계산된다)
    ok(s.run("level.set", {"id": F.LV1, "name": "1F"}))
    assert check_same(s) == before
