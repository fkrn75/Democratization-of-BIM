# SPDX-License-Identifier: MPL-2.0
"""W2 여든세 번째 PR(벽 편집 뒤 실 고치기, baseline.md 142절).

#157 로 분리선은 편집 뒤 안내와 `space.rebound {level, fill: true}` 한 번으로 실을 고칠 수 있게 됐지만, 벽을 옮기거나 지우거나 위상을 바꿨을 때는 안내가 없고
고칠 실을 레벨 전체가 아니라 그 벽에 닿는 실로 좁힐 방법이 없었다.
1. `space.rebound` 의 `ids` 에 저작 벽·실 분리선 id: 요소의 현재 기하가 같은 레벨 실의 저장된 경계 또는 다시 계산한 경계와 닿는 실로 풀린다(합집합)
2. 벽 편집(이동·회전·축선·두께·지우기·복사·위상) 뒤 낡을 수 있는 실이 있으면 경고 한 줄(부를 명령은 space.rebound {ids: [벽], fill: true})
합성 데이터만 쓴다."""
import kit
from dobim_core import commands_spacebound as CSB

from test_w2_space_separation import (LV, LV2, P0, P1, SEP, SEP2, areas, bad, box_of, build, check, make_rooms, ok, rebound, rooms, sep)  # noqa: E402

MM = kit.mkid("1", 985)                                  # 본관을 가운데서 가르는 칸막이 벽(x=3000, 두께 200)
CB, CR, CT, CL = (kit.mkid("1", n) for n in range(986, 990))   # 별채(x 8000~12000, y 0~3000) 네 벽
WALL = {"level": LV, "thickness": 200, "height": 3000}
CAX = {CB: [8000, 0, 12000, 0], CR: [12000, 0, 12000, 3000], CT: [12000, 3000, 8000, 3000], CL: [8000, 3000, 8000, 0]}
PT_L, PT_R, PT_C = (1500, 2000), (4500, 2000), (10000, 1500)   # 왼쪽 방·오른쪽 방·별채 방 안의 점
FACE = [[3000, 100], [3000, 3900]]


def world(path, mid=True, annex=True, phases=False):
    """본관 6000 x 4000(가운데 칸막이 벽 MM 으로 방 둘) + 별채 4000 x 3000 의 방 하나. 실은 만들지 않았다."""
    s = build(path, phases=phases)
    if mid:
        ok(s.run("wall.create", {"id": MM, "axis": [3000, 0, 3000, 4000], **WALL}))
    if annex:
        for w, ax in CAX.items():
            ok(s.run("wall.create", {"id": w, "axis": ax, **WALL}))
    s.eng.sync()
    return s


def room_at(s, pt, level=LV):
    """점 pt 를 경계 안에 둔 저작 실의 id(없으면 None)."""
    from dobim_core import spacebound as SB
    for sid in sorted(s.eng.st.by_kind.get("space", ())):
        r = s.eng.st.el[sid]
        if s.eng.st.out[("on_level", sid)] == [level] and SB.inside(r["params"]["boundary"], r["params"].get("holes", ()), pt):
            return sid
    return None


def stale_ids(s):
    return sorted(i for it in check(s, checks=["space_stale"])["items"] for i in it["ids"])


def warns(r):
    return r.get("warnings", [])


def stale_warn(r):
    return [w for w in warns(r) if "space.rebound" in w]


# ---------------------------------------------------------------- 1. space.rebound 의 ids 에 벽·분리선
def test_1_옮긴_벽_id_로_그_벽에_닿는_실만_다시_계산한다(tmp_path):
    """재현: main 은 ids 에 벽 id 를 주면 NOT_FOUND(space 가 아니다)다. 이제 벽의 현재 기하가 닿는 실로 풀린다."""
    s = world(tmp_path / "a.dobim")
    assert len(make_rooms(s)["created"]) == 3
    left, right, annex = room_at(s, PT_L), room_at(s, PT_R), room_at(s, PT_C)
    ok(s.run("wall.move", {"id": MM, "dx": 500, "dy": 0}))
    ok(s.run("wall.set", {"id": CT, "thickness": 400}))                              # 별채 방도 다른 까닭으로 낡았다
    s.eng.sync()
    assert stale_ids(s) == sorted([left, right, annex])
    r = rebound(s, ids=[MM])
    assert r["targets"] == 2 and r["expanded"] == {MM: sorted([left, right])}          # 옛 자리(저장된 경계)와 새 자리(다시 계산한 경계)의 합집합
    assert sorted(c["id"] for c in r["changed"]) == sorted([left, right]) and r["changed_count"] == 2
    assert box_of(s, left) == ((100.0, 100.0), (100.0, 3900.0), (3400.0, 100.0), (3400.0, 3900.0))   # 벽 새 자리(3500 +- 100)의 안쪽 면
    assert box_of(s, right) == ((3600.0, 100.0), (3600.0, 3900.0), (5900.0, 100.0), (5900.0, 3900.0))
    assert stale_ids(s) == [annex]                                                       # 별채 방은 건드리지 않았다(낡은 채)
    r2 = rebound(s, level=LV)                                                            # level 은 그 방까지
    assert r2["changed_count"] == 1 and stale_ids(s) == []
    s.close()


def test_1_두께를_줄이면_저장된_경계가_닿지_않아도_다시_계산한_경계로_푼다(tmp_path):
    s = world(tmp_path / "a.dobim", annex=False)
    make_rooms(s)
    left, right = room_at(s, PT_L), room_at(s, PT_R)
    ok(s.run("wall.set", {"id": MM, "thickness": 100}))
    s.eng.sync()
    poly = s.eng.st.el[left]["params"]["boundary"]                                       # 저장된 왼쪽 방 경계: x=2900. 새 몸체(2950~3050 + 1mm)와 100mm 떨어져 닿지 않는다
    from dobim_core import spacesep as SS
    assert not SS.touches_region(poly, [[3000, 0], [3000, 4000]], 51.0)
    r = rebound(s, ids=[MM])
    assert r["expanded"] == {MM: sorted([left, right])} and r["changed_count"] == 2      # 다시 계산한 경계(x=2950)가 닿는다
    assert stale_ids(s) == []
    s.close()


def test_1_실_id_와_섞어_줄_수_있고_겹치면_한_번만_센다(tmp_path):
    s = world(tmp_path / "a.dobim")
    make_rooms(s)
    left, right, annex = room_at(s, PT_L), room_at(s, PT_R), room_at(s, PT_C)
    ok(s.run("wall.move", {"id": MM, "dx": 500, "dy": 0}))
    ok(s.run("wall.set", {"id": CT, "thickness": 400}))
    s.eng.sync()
    r = rebound(s, ids=[right, MM, MM, annex])
    assert r["targets"] == 3 and r["expanded"] == {MM: sorted([left, right])}
    assert r["changed_count"] == 3 and stale_ids(s) == []
    s.close()


def test_1_다른_레벨의_실은_같은_자리여도_풀리지_않는다(tmp_path):
    s = world(tmp_path / "a.dobim", annex=False)
    make_rooms(s)
    for k, ax in enumerate([[0, 0, 6000, 0], [6000, 0, 6000, 4000], [6000, 4000, 0, 4000], [0, 4000, 0, 0]]):
        ok(s.run("wall.create", {"id": kit.mkid("2", 960 + k), "level": LV2, "axis": ax, "thickness": 200, "height": 3000}))
    s.eng.sync()
    ok(s.run("space.from_walls", {"level": LV2, "all": True}))
    s.eng.sync()
    upper = room_at(s, (3000, 2000), LV2)
    assert upper is not None
    ok(s.run("wall.move", {"id": MM, "dx": 500, "dy": 0}))
    s.eng.sync()
    r = rebound(s, ids=[MM])
    assert upper not in r["expanded"][MM] and r["targets"] == 2
    s.close()


def test_1_실_분리선_id_도_푼다_fill_과_함께_한_번에_갈라진_쪽에_실을_만든다(tmp_path):
    s = world(tmp_path / "a.dobim", mid=False)
    make_rooms(s)
    big, annex = room_at(s, (3000, 2000)), room_at(s, PT_C)
    sep(s, pts=FACE)
    ok(s.run("wall.set", {"id": CT, "thickness": 400}))                              # 별채 방은 다른 까닭으로 낡았다
    s.eng.sync()
    r = rebound(s, ids=[SEP], fill=True)
    assert r["expanded"] == {SEP: [big]} and r["targets"] == 1 and r["changed_count"] == 1
    assert len(r["created"]) == 1 and r["created"][0]["from"] == big
    assert areas(s) == [10.64, 11.02, 11.02]                                             # 별채 방은 낡은 채(10.64), 큰 방은 반쪽 둘
    assert stale_ids(s) == [annex]                                                       # 별채 방은 그대로
    assert r["created"][0]["id"] != annex
    s.close()


def test_1_닿는_실이_없으면_빈_목록과_경고를_준다(tmp_path):
    s = world(tmp_path / "a.dobim", mid=False)
    make_rooms(s)
    sep(s, SEP2, pts=[[20000, 0], [20000, 1000]])                                        # 건물 밖
    r = ok(s.run("space.rebound", {"ids": [SEP2]}))
    assert r["targets"] == 0 and r["expanded"] == {SEP2: []} and r["changed_count"] == 0
    assert any("닿는 벽에서 만든 공간이 없다" in w for w in warns(s.run("space.rebound", {"ids": [SEP2]})))
    s.close()


def test_1_dry_run_과_실행_취소_한_번(tmp_path):
    s = world(tmp_path / "a.dobim", mid=False, annex=False)
    make_rooms(s)
    big = room_at(s, (3000, 2000))
    sep(s, pts=FACE)
    d = s.run("space.rebound", {"ids": [SEP], "fill": True}, dry_run=True)
    assert d["ok"] and d.get("dry_run") is True and len(d["result"]["created"]) == 1
    assert len(s.eng.st.by_kind["space"]) == 1
    rebound(s, ids=[SEP], fill=True)
    assert len(s.eng.st.by_kind["space"]) == 2
    ok(s.run("history.undo"))
    s.eng.sync()
    assert len(s.eng.st.by_kind["space"]) == 1 and box_of(s, big)[0] == (100.0, 100.0)
    s.close()


def test_1_오류는_지금과_같다_지운_요소는_NOT_FOUND_실도_벽도_분리선도_아닌_id_도_같은_오류(tmp_path):
    s = world(tmp_path / "a.dobim")
    make_rooms(s)
    ok(s.run("element.delete", {"id": MM}))
    s.eng.sync()
    e = bad(s.run("space.rebound", {"ids": [MM]}))
    assert e["code"] == "NOT_FOUND" and e["path"] == "/id"
    e2 = bad(s.run("space.rebound", {"ids": [LV]}))                                      # 레벨 id: 이전과 같은 오류
    assert e2["code"] == "NOT_FOUND" and e2["path"] == "/id"
    assert ok(s.run("space.rebound", {"level": LV}))["targets"] == 3                     # 지운 벽 뒤에는 level 로
    e3 = bad(s.run("space.rebound", {"ids": [CB], "level": LV}))                         # ids 와 level 은 함께 줄 수 없다(이전 그대로)
    assert e3
    s.close()


def test_1_실_id_만_주면_응답_키와_동작은_그대로다(tmp_path):
    s = world(tmp_path / "a.dobim")
    make_rooms(s)
    left = room_at(s, PT_L)
    ok(s.run("wall.move", {"id": MM, "dx": 500, "dy": 0}))
    s.eng.sync()
    r = rebound(s, ids=[left])
    assert set(r) == {"targets", "changed", "changed_count", "unchanged", "not_enclosed", "redundant"} and "expanded" not in r
    assert r["targets"] == 1
    assert set(rebound(s, level=LV)) == set(r)
    s.close()


def test_1_손으로_그린_실은_벽_id_로도_건드리지_않는다(tmp_path):
    s = world(tmp_path / "a.dobim", annex=False)
    make_rooms(s)
    left = room_at(s, PT_L)
    ok(s.run("space.set", {"id": left, "boundary": [[100, 100], [2900, 100], [2900, 3900], [100, 3900]]}))   # 경계를 손으로 고쳐 표식이 없어진 실
    s.eng.sync()
    ok(s.run("wall.move", {"id": MM, "dx": 500, "dy": 0}))
    s.eng.sync()
    r = rebound(s, ids=[MM])
    assert left not in r["expanded"][MM] and box_of(s, left)[2] == (2900.0, 100.0)
    s.close()


# ---------------------------------------------------------------- 2. 벽 편집 뒤 안내
def test_2_벽을_옮기면_다시_계산할_실이_있다고_한_줄_알린다(tmp_path):
    s = world(tmp_path / "a.dobim")
    make_rooms(s)
    r = s.run("wall.move", {"id": MM, "dx": 500, "dy": 0})
    assert r["ok"] and len(stale_warn(r)) == 1
    w = stale_warn(r)[0]
    assert "2개" in w and f"ids: [{MM}]" in w and "fill: true" in w and "space.rebound" in w   # 옛 자리의 두 방(별채 방은 세지 않는다)
    r2 = ok(s.run("space.rebound", {"ids": [MM], "fill": True}))                         # 안내한 명령 그대로 부른다
    s.eng.sync()
    assert r2["changed_count"] == 2 and stale_ids(s) == [] and check(s)["counts"]["space_redundant"] == 0
    s.close()


def test_2_축선과_두께를_바꾸면_알리고_높이_이름만_바꾸면_알리지_않는다(tmp_path):
    s = world(tmp_path / "a.dobim")
    make_rooms(s)
    assert stale_warn(s.run("wall.set", {"id": MM, "height": 2800})) == []
    assert stale_warn(s.run("wall.set", {"id": MM, "name": "칸막이"})) == []
    assert len(stale_warn(s.run("wall.set", {"id": MM, "thickness": 100}))) == 1
    assert len(stale_warn(s.run("wall.set", {"id": MM, "axis": [3200, 0, 3200, 4000]}))) == 1
    assert len(stale_warn(s.run("wall.set_many", {"ids": [MM, CB], "thickness": 150}))) == 1   # 여러 벽도 한 줄
    s.close()


def test_2_회전_대칭_복사_지우기도_알린다(tmp_path):
    s = world(tmp_path / "a.dobim", annex=False)
    make_rooms(s)
    r = s.run("element.rotate", {"ids": [MM], "center": [3000, 2000], "angle": 90})
    assert len(stale_warn(r)) == 1 and f"ids: [{MM}]" in stale_warn(r)[0]
    ok(s.run("history.undo"))
    assert len(stale_warn(s.run("element.mirror", {"ids": [MM], "axis": [4000, 0, 4000, 4000]}))) == 1
    ok(s.run("history.undo"))
    c = s.run("element.copy", {"ids": [MM], "dx": 500, "count": 3})                      # 배열 복사: 한 줄만
    assert len(stale_warn(c)) == 1 and "편집한 벽 3개와" in stale_warn(c)[0]
    ok(s.run("history.undo"))
    d = s.run("element.delete", {"id": MM})
    assert len(stale_warn(d)) == 1 and f"level: {LV}" in stale_warn(d)[0] and "지운 벽과" in stale_warn(d)[0] and "ids:" not in stale_warn(d)[0]
    s.eng.sync()
    r2 = ok(s.run("space.rebound", {"level": LV, "fill": True}))                         # 지운 벽은 level 로 고친다: 두 방이 한 방이 되어 중복
    assert r2["changed_count"] >= 1
    s.close()


def test_2_벽이_많으면_level_로_부르라고_한다(tmp_path):
    s = world(tmp_path / "a.dobim", annex=False)
    make_rooms(s)
    c = s.run("element.copy", {"ids": [MM], "dx": 50, "count": CSB.WARN_IDS_MAX + 1})
    w = stale_warn(c)
    assert len(w) == 1 and f"level: {LV}" in w[0] and "ids:" not in w[0]
    s.close()


def test_2_새_벽이_방을_가르면_알리고_안내한_명령으로_갈라진_쪽에_실을_만든다(tmp_path):
    s = world(tmp_path / "a.dobim", mid=False, annex=False)
    make_rooms(s)
    r = s.run("wall.create", {"id": MM, "axis": [3000, 0, 3000, 4000], **WALL})
    w = stale_warn(r)
    assert r["ok"] and len(w) == 1 and f"ids: [{MM}]" in w[0] and "1개" in w[0]
    r2 = ok(s.run("space.rebound", {"ids": [MM], "fill": True}))
    s.eng.sync()
    assert r2["changed_count"] == 1 and len(r2["created"]) == 1
    assert rooms(s) == sorted([((100.0, 100.0), (100.0, 3900.0), (2900.0, 100.0), (2900.0, 3900.0)),
                               ((3100.0, 100.0), (3100.0, 3900.0), (5900.0, 100.0), (5900.0, 3900.0))])
    assert stale_ids(s) == [] and check(s)["counts"]["space_redundant"] == 0
    s.close()


def test_2_닿지_않는_벽_실이_없는_레벨_손으로_그린_실만_있는_레벨은_알리지_않는다(tmp_path):
    s = world(tmp_path / "a.dobim")
    make_rooms(s)
    far = s.run("wall.create", {"id": kit.mkid("1", 995), "axis": [20000, 0, 20000, 4000], **WALL})   # 건물 밖에 새 벽
    assert far["ok"] and stale_warn(far) == []
    up = s.run("wall.create", {"id": kit.mkid("2", 996), "level": LV2, "axis": [3000, 0, 3000, 4000], "thickness": 200, "height": 3000})   # 실이 없는 다른 레벨
    assert up["ok"] and stale_warn(up) == []
    t = world(tmp_path / "b.dobim")
    make_rooms(t)
    for sid in list(t.eng.st.by_kind["space"]):                                          # 모든 실의 경계를 손으로 고쳐 표식을 없앤다
        b = t.eng.st.el[sid]["params"]["boundary"]
        ok(t.run("space.set", {"id": sid, "boundary": [list(q) for q in b]}))
    r = t.run("wall.move", {"id": MM, "dx": 500, "dy": 0})
    assert r["ok"] and stale_warn(r) == []
    u = world(tmp_path / "c.dobim")                                                      # 실이 하나도 없는 프로젝트
    r2 = u.run("wall.move", {"id": MM, "dx": 500, "dy": 0})
    assert r2["ok"] and stale_warn(r2) == [] and r2.get("warnings", []) == []
    s.close(), t.close(), u.close()


def test_2_벽을_나누기와_되돌리기는_알리지_않는다(tmp_path):
    s = world(tmp_path / "a.dobim")
    make_rooms(s)
    assert stale_warn(s.run("wall.split", {"id": MM, "at": 2000})) == []                 # 벽 몸체의 합이 같다
    ok(s.run("history.undo"))
    ok(s.run("wall.move", {"id": MM, "dx": 500, "dy": 0}))
    assert stale_warn(s.run("history.undo")) == []                                       # 되돌리기는 이미 확인한 값의 복원이다
    s.close()


def test_2_위상을_바꾸면_알린다(tmp_path):
    """위상 지정(철거 위상 등)으로 벽이 어떤 기준의 경계에서 빠지거나 든다: 같은 값싼 판정으로 알린다(142.4)."""
    s = world(tmp_path / "a.dobim", phases=True)
    make_rooms(s)
    r = s.run("phase.set", {"ids": [MM], "demolished": P1})
    assert r["ok"] and len(stale_warn(r)) == 1 and f"ids: [{MM}]" in stale_warn(r)[0]
    r2 = s.run("phase.set", {"ids": [CB], "created": P0})                                # 별채 벽: 별채 방이 닿는다
    assert r2["ok"] and len(stale_warn(r2)) == 1 and "1개" in stale_warn(r2)[0]
    assert stale_warn(s.run("phase.set", {"ids": [MM], "demolished": P1})) == []         # 같은 값이면 바뀐 것이 없다
    assert stale_warn(s.run("phase.rename", {"name": P1, "new_name": "신설 2"})) == []   # 이름만 바꾸는 것은 소속이 그대로다
    s.close()


def test_2_새_명령은_없다():
    from dobim_core import registry
    assert len(registry.load()) == 448
