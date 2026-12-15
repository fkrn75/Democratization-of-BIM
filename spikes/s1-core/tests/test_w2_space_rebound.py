# SPDX-License-Identifier: MPL-2.0
"""W2 일흔네 번째 PR(벽에서 만든 실의 경계 다시 계산 + 닫히지 않은 실·중복 실 진단, baseline.md 133절).

132.10 은 "이미 만든 실의 경계는 벽을 따라 바뀌지 않는다"를 남겼다(실은 경계를 저장한 요소). 벽을 옮기거나 지우거나 위상·옵션을 바꿔도 실 면적·일람표·면적 평면(rooms)이 그대로였다.
이번에 space.from_walls 가 출처 표식(src_walls: 경계 방식·섬 여부·방 안쪽 기준점)을 남기고, space.rebound 가 그 기준점을 그 공간 자신의 위상·옵션 기준의 현재 벽에서 둘러싼
닫힌 영역으로 경계를 다시 계산한다(자동으로 하지 않는다). 기준점이 닫힌 영역에 없으면 not_enclosed, 같은 위상·옵션의 공간이 같은 영역을 차지하면 redundant 로 알리고
아무것도 지우지 않는다. 손으로 그린 공간은 건드리지 않는다. model.check 의 space_unenclosed·space_redundant 가 같은 분석을 읽기 전용으로 쓴다.
1. 재현(벽 이동·철거 위상 변경 뒤 저장된 실이 그대로)과 다시 계산  2. 공간 자신의 위상·옵션 기준  3. 손으로 그린 공간·규약(이동·고침·복사)  4. 닫히지 않음  5. 중복
6. 실행 취소·dry_run·여러 개  7. 섬 구멍·중심선  8. model.check  9. 하위호환
합성 데이터만 쓴다."""
import kit
import pytest

from dobim_core import fixture as F

LV = F.LV1
P0, P1 = "기존", "신설"
SET, OA, OB = "배치", "A안", "B안"
WALL = {"level": LV, "thickness": 200, "height": 3000}
MB, MR, MT, ML, PW = (kit.mkid("1", n) for n in range(940, 945))
# 본관 6000 x 4000(MB·MR·MT·ML) + 칸막이 PW(x=2000: 왼쪽 6.84 ㎡, 오른쪽 14.44 ㎡)
AX = {MB: [0, 0, 6000, 0], MR: [6000, 0, 6000, 4000], MT: [6000, 4000, 0, 4000], ML: [0, 4000, 0, 0], PW: [2000, 0, 2000, 4000]}
WIDE = {MB: [0, 0, 8000, 0], MR: [8000, 0, 8000, 4000], MT: [8000, 4000, 0, 4000]}   # 본관을 8000 으로 넓힌다
MAIN = (MB, MR, MT, ML)
VR_ = kit.mkid("4", 951)   # 면적 평면(rooms)
BOX = ((100.0, 100.0), (100.0, 3900.0), (5900.0, 100.0), (5900.0, 3900.0))                 # 본관 안쪽 면 22.04 ㎡
WIDEBOX = ((100.0, 100.0), (100.0, 3900.0), (7900.0, 100.0), (7900.0, 3900.0))             # 넓힌 본관 29.64 ㎡
LEFT = ((100.0, 100.0), (100.0, 3900.0), (1900.0, 100.0), (1900.0, 3900.0))                # 칸막이 왼쪽 6.84 ㎡
RIGHT = ((2100.0, 100.0), (2100.0, 3900.0), (5900.0, 100.0), (5900.0, 3900.0))             # 칸막이 오른쪽 14.44 ㎡


def ok(r):
    assert r["ok"], r
    return r["result"]


def bad(r):
    assert not r["ok"], r
    return r["error"]


def build(path, names, phases=False):
    """names 의 벽만 있는 프로젝트. phases=True 면 위상 [기존, 신설](벽은 위상 속성이 없어 첫 위상 = 기존, 새 요소 기준은 마지막 위상 = 신설)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w in names:
        ok(s.run("wall.create", {"id": w, "axis": AX[w], **WALL}))
    if phases:
        ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(s.run("phase.add", {"name": P1}))
    s.eng.sync()
    return s


def rooms(s):
    """공간 경계의 정렬된 목록(id 는 같을 수 없어 경계만 비교한다)."""
    return sorted(tuple(sorted(tuple(map(float, q)) for q in r["params"]["boundary"])) for r in s.eng.st.el.values() if r["kind"] == "space")


def box_of(s, sid):
    return tuple(sorted(tuple(map(float, q)) for q in s.eng.st.el[sid]["params"]["boundary"]))


def make_rooms(s, **kw):
    r = ok(s.run("space.from_walls", {"level": LV, "all": True, **kw}))
    s.eng.sync()
    return r


def area_of(s, sid):
    return ok(s.run("element.get", {"id": sid}))["derived"]["area_m2"]


def sched_area(s):
    r = ok(s.run("schedule.table", {"category": "rooms", "fields": ["area"], "options": "all"}))
    return sorted(round(row[0] / 1e6, 4) for row in r["items"]), round(r["totals"]["area"] / 1e6, 4)


def plan_areas(s):
    ok(s.run("view.area_plan", {"id": VR_, "name": "면적 rooms", "level": LV, "scheme": "rooms"})) if VR_ not in s.eng.st.el else None
    s.eng.sync()
    r = ok(s.run("view.areas", {"id": VR_}))
    return sorted(it["area_m2"] for it in r["items"]), r["total_m2"]


def widen(s):
    for w, ax in WIDE.items():
        ok(s.run("wall.set", {"id": w, "axis": ax}))
    s.eng.sync()


def rebound(s, **kw):
    r = ok(s.run("space.rebound", kw))
    s.eng.sync()
    return r


# ---------------------------------------------------------------- 1. 재현과 다시 계산
def test_1_벽을_옮겨도_저장된_실은_그대로이고_다시_계산하면_따라간다(tmp_path):
    """재현(main 에서도 같다): 본관을 넓혀도 실 경계·일람표 면적·면적 평면(rooms)이 옛 값 그대로다. 고친 뒤: space.rebound 가 현재 벽으로 다시 계산한다."""
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    ok(s.run("space.set", {"id": sid, "name": "사무실", "category": "업무", "height": 3300}))
    assert plan_areas(s) == ([22.04], 22.04)
    widen(s)
    assert box_of(s, sid) == BOX and area_of(s, sid) == 22.04                      # 자동으로 따라가지 않는다(133.2)
    assert sched_area(s) == ([22.04], 22.04) and plan_areas(s) == ([22.04], 22.04)
    r = rebound(s)
    assert r["targets"] == 1 and r["changed"] == [{"id": sid, "before_m2": 22.04, "area_m2": 29.64}] and r["changed_count"] == 1
    assert r["unchanged"] == 0 and r["not_enclosed"] == [] and r["redundant"] == [] and "skipped" not in r
    assert box_of(s, sid) == WIDEBOX and area_of(s, sid) == 29.64
    p = s.eng.st.el[sid]["params"]
    assert p["name"] == "사무실" and p["category"] == "업무" and p["height"] == 3300      # 이름·분류·높이는 그대로
    assert sched_area(s) == ([29.64], 29.64) and plan_areas(s) == ([29.64], 29.64)      # 일람표·면적 평면까지 따라간다
    t = build(tmp_path / "t.dobim", MAIN)                                              # 처음부터 넓은 벽으로 만든 같은 프로젝트와 같다
    widen(t)
    make_rooms(t)
    assert rooms(s) == rooms(t) == [WIDEBOX]
    r2 = rebound(s)                                                                    # 다시 하면 바뀔 것이 없다
    assert r2["changed"] == [] and r2["changed_count"] == 0 and r2["unchanged"] == 1
    s.close(), t.close()


def test_1_칸막이를_지우면_두_실은_같은_영역이_되고_중복으로_알린다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    a, b = make_rooms(s)["created"]
    assert sorted(rooms(s)) == [LEFT, RIGHT]
    ok(s.run("element.delete", {"id": PW}))
    s.eng.sync()
    assert sorted(rooms(s)) == [LEFT, RIGHT]                                           # 재현: 벽이 없는데 실은 나뉜 채
    r = rebound(s)
    assert [c["id"] for c in r["changed"]] == sorted([a, b]) and r["not_enclosed"] == []
    assert rooms(s) == [BOX, BOX]                                                      # 지우지도 바꾸지도 않고 둘 다 같은 영역을 가리킨다
    assert r["redundant"] == [{"level": LV, "ids": sorted([a, b])}]
    assert sched_area(s) == ([0.0, 22.04], 22.04)                                      # 중복은 면적을 한 번만 센다(W2 일흔다섯 번째 PR, 134절: 133 에서는 [22.04, 22.04] 합 44.08 이중)
    ok(s.run("space.delete", {"id": b}))
    s.eng.sync()
    assert rebound(s)["redundant"] == [] and rooms(s) == [BOX]
    s.close()


def test_1_철거_위상으로_바꾼_칸막이는_신설_위상_실을_합친다(tmp_path):
    """재현: 칸막이를 신설에서 철거해도 신설 위상에서 만든 실 둘은 나뉜 채다(main 에서도 같다). 고친 뒤: 철거 벽은 신설이 끝났을 때 없으므로 두 실이 같은 영역을 가리킨다."""
    s = build(tmp_path / "a.dobim", MAIN + (PW,), phases=True)
    a, b = make_rooms(s)["created"]                                                    # 새 요소 기준 = 신설: 기존 위상의 칸막이가 서 있다
    assert sorted(rooms(s)) == [LEFT, RIGHT]
    ok(s.run("phase.set", {"ids": [PW], "demolished": P1}))
    ok(s.run("view.area_plan", {"id": VR_, "name": "면적 rooms", "level": LV, "scheme": "rooms"}))
    ok(s.run("view.phase.set", {"id": VR_, "phase": P1, "filter": "all"}))
    s.eng.sync()
    assert sorted(rooms(s)) == [LEFT, RIGHT] and plan_areas(s) == ([6.84, 14.44], 21.28)   # 재현
    r = rebound(s)
    assert r["changed_count"] == 2 and r["redundant"] == [{"level": LV, "ids": sorted([a, b])}]
    assert rooms(s) == [BOX, BOX]
    t = build(tmp_path / "t.dobim", MAIN)                                              # 처음부터 칸막이가 없는 프로젝트와 같은 영역
    make_rooms(t)
    assert rooms(t) == [BOX]
    assert sched_area(s) == ([0.0, 22.04], 22.04) and plan_areas(s) == ([22.04], 22.04)   # 일람표·면적 평면까지 따라가되 중복 실은 한 번만 센다(W2 일흔다섯 번째 PR, 134절: 133 에서는 둘 다 44.08 이중)
    s.close(), t.close()


def test_1_미래_벽을_지으면_기존_위상_실은_그대로이고_신설_위상_실만_나뉜다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,), phases=True)
    ok(s.run("phase.set", {"ids": [PW], "created": P1}))                                # 칸막이는 신설에서 짓는다
    ok(s.run("phase.work.set", {"phase": P0}))
    old = make_rooms(s)["created"]
    ok(s.run("phase.work.set", {"phase": P1}))
    new = make_rooms(s)["created"]
    assert len(old) == 1 and len(new) == 2 and rooms(s) == sorted([BOX, LEFT, RIGHT])  # 기존: 한 실, 신설: 칸막이로 둘
    r = rebound(s)                                                                     # 위상·벽이 그대로면 바꿀 것이 없다
    assert r["targets"] == 3 and r["changed"] == [] and r["unchanged"] == 3 and r["redundant"] == []
    ok(s.run("phase.set", {"ids": [PW], "created": P0}))                               # 칸막이를 기존에서 짓는 것으로 고친다
    r2 = rebound(s)
    assert sorted(c["id"] for c in r2["changed"]) == [old[0]]                           # 기존 위상의 실만 칸막이에 나뉜다(이미 나뉜 신설의 실은 그대로)
    assert box_of(s, old[0]) == RIGHT                                                  # 기준점(3000, 2000)이 든 쪽
    s.close()


# ---------------------------------------------------------------- 2. 공간 자신의 위상·옵션 기준
def test_2_다시_계산은_그_공간의_위상을_기준으로_한다(tmp_path):
    """같은 벽이라도 기존에서 만든 실은 칸막이에 나뉜 채고(그 위상이 끝났을 때 서 있다) 신설에서 만든 실은 합쳐진다. 전역 기준 하나로 돌리지 않는다."""
    s = build(tmp_path / "a.dobim", MAIN + (PW,), phases=True)
    ok(s.run("phase.set", {"ids": [PW], "demolished": P1}))
    ok(s.run("phase.work.set", {"phase": P0}))
    old = make_rooms(s)["created"]                                                     # 기존 위상: 칸막이가 서 있다 -> 둘
    ok(s.run("phase.work.set", {"phase": P1}))
    new = make_rooms(s)["created"]                                                     # 신설 위상: 칸막이는 철거돼 없다 -> 하나
    assert len(old) == 2 and len(new) == 1 and rooms(s) == sorted([LEFT, RIGHT, BOX])
    r = rebound(s)
    assert r["changed"] == [] and r["unchanged"] == 3 and r["redundant"] == []         # 서로 다른 위상의 겹친 실은 중복이 아니다
    ok(s.run("phase.set", {"ids": [PW], "demolished": P0}))                            # 칸막이를 기존에서 철거하는 것으로 고친다: 기존이 끝났을 때 없다
    r2 = rebound(s)
    assert sorted(c["id"] for c in r2["changed"]) == sorted(old)
    assert box_of(s, old[0]) == box_of(s, old[1]) == BOX and box_of(s, new[0]) == BOX
    assert r2["redundant"] == [{"level": LV, "ids": sorted(old)}]                      # 같은 위상(기존)에서 둘이 같은 영역이다. 신설의 실은 다른 위상
    s.close()


def test_2_옵션_기준도_그_공간의_옵션이다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    ok(s.run("dopt.assign", {"ids": [PW], "set": SET, "option": OA}))                  # 칸막이는 주 옵션(A안)
    main = make_rooms(s)["created"]                                                    # 작업 옵션 없음: 주 옵션 구성 -> 칸막이가 서 있다
    ok(s.run("dopt.work.set", {"set": SET, "option": OB}))
    bro = make_rooms(s)["created"]                                                     # B안 구성: 칸막이(A안)는 없다 -> 하나
    assert len(main) == 2 and len(bro) == 1 and rooms(s) == sorted([LEFT, RIGHT, BOX])
    assert rebound(s)["changed"] == []
    ok(s.run("dopt.assign", {"ids": [PW], "set": SET, "option": OB}))                  # 칸막이를 B안으로 옮긴다
    r = rebound(s)
    assert sorted(c["id"] for c in r["changed"]) == sorted(main + bro)
    for m in main:                                                                     # 주 옵션 기준 실은 칸막이(B안)가 없다
        assert box_of(s, m) == BOX
    assert box_of(s, bro[0]) == RIGHT                                                  # B안 기준 실은 칸막이가 든다(기준점이 든 쪽)
    assert r["redundant"] == [{"level": LV, "ids": sorted(main)}]
    s.close()


# ---------------------------------------------------------------- 3. 손으로 그린 공간·규약
def test_3_손으로_그린_공간은_건드리지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    hand = kit.mkid("8", 941)
    ok(s.run("space.create", {"id": hand, "level": LV, "boundary": [[0, 0], [3000, 0], [3000, 2000], [0, 2000]], "name": "손"}))
    sid = make_rooms(s)["created"][0]
    assert "src_walls" not in s.eng.st.el[hand]["params"] and "src_walls" in s.eng.st.el[sid]["params"]
    widen(s)
    r = rebound(s)
    assert r["targets"] == 1 and [c["id"] for c in r["changed"]] == [sid] and "skipped" not in r
    r2 = ok(s.run("space.rebound", {"ids": [hand, sid]}))                              # 손으로 그린 공간을 직접 주면 건드리지 않고 알린다
    assert r2["targets"] == 1 and r2["skipped"] == [{"id": hand, "reason": "벽에서 만든 공간이 아니다(손으로 그린 공간)"}]
    assert s.eng.st.el[hand]["params"]["boundary"] == [[0.0, 0.0], [3000.0, 0.0], [3000.0, 2000.0], [0.0, 2000.0]]
    bad(s.run("space.rebound", {"ids": [LV]}))                                          # 실·벽·분리선이 아닌 요소(레벨). 벽 id 는 W2 여든세 번째 PR 부터 그 벽에 닿는 실로 푼다(142.1)
    bad(s.run("space.rebound", {"ids": [sid], "level": LV}))                           # ids 와 level 은 함께 줄 수 없다
    s.close()


def test_3_경계를_손으로_고친_공간은_더_이상_다시_계산하지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    ok(s.run("space.set", {"id": sid, "name": "이름만"}))                               # 이름·분류·높이는 출처를 지우지 않는다
    assert "src_walls" in s.eng.st.el[sid]["params"]
    ok(s.run("space.set", {"id": sid, "boundary": [[100, 100], [3000, 100], [3000, 3900], [100, 3900]]}))
    assert "src_walls" not in s.eng.st.el[sid]["params"]
    widen(s)
    r = ok(s.run("space.rebound", {"ids": [sid]}))
    assert r["targets"] == 0 and r["skipped"][0]["id"] == sid and r["changed"] == []
    assert rebound(s)["targets"] == 0 and box_of(s, sid) == ((100.0, 100.0), (100.0, 3900.0), (3000.0, 100.0), (3000.0, 3900.0))
    s.close()


def test_3_옮기거나_복사한_공간은_기준점이_따라가고_새_자리의_벽에서_다시_계산된다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    ok(s.run("space.move", {"id": sid, "dx": 600, "dy": 0}))
    sd = s.eng.st.el[sid]["params"]["src_walls"]["seed"]
    assert sd == [3600.0, 2000.0] and box_of(s, sid) == ((700.0, 100.0), (700.0, 3900.0), (6500.0, 100.0), (6500.0, 3900.0))
    r = rebound(s)                                                                     # 옮긴 실도 기준점을 둘러싼 벽 영역으로 돌아온다(벽에서 계산한 실이다)
    assert [c["id"] for c in r["changed"]] == [sid] and box_of(s, sid) == BOX
    cp = ok(s.run("element.copy", {"ids": [sid], "dx": 20000, "dy": 0}))["ids"][0]       # 벽 없이 복사한 실: 기준점도 따라가 새 자리를 둘러싼 벽이 없다
    assert s.eng.st.el[cp]["params"]["src_walls"]["seed"] == [23600.0, 2000.0]
    r2 = rebound(s)
    assert r2["targets"] == 2 and r2["changed"] == [] and r2["not_enclosed"] == [{"id": cp, "point": [23600.0, 2000.0]}]
    assert box_of(s, cp)[0][0] == 20100.0                                              # 경계는 그대로(지우지도 바꾸지도 않는다)
    s.close()


# ---------------------------------------------------------------- 4. 닫히지 않음
def test_4_벽이_열리면_닫히지_않음으로_알리고_경계는_그대로다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    ok(s.run("element.delete", {"id": MR}))
    s.eng.sync()
    r = rebound(s)
    assert r["targets"] == 1 and r["changed"] == [] and r["unchanged"] == 0
    assert r["not_enclosed"] == [{"id": sid, "point": [3000.0, 2000.0]}]
    assert box_of(s, sid) == BOX and area_of(s, sid) == 22.04 and sid in s.eng.st.el   # 데이터는 그대로
    ok(s.run("wall.create", {"id": kit.mkid("1", 946), "axis": AX[MR], **WALL}))        # 벽을 다시 지으면 닫힌다
    s.eng.sync()
    r2 = rebound(s)
    assert r2["not_enclosed"] == [] and r2["unchanged"] == 1
    s.close()


# ---------------------------------------------------------------- 5. 중복
def test_5_다른_위상_옵션의_겹친_공간은_중복이_아니다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    a = make_rooms(s)["created"][0]
    b = kit.mkid("8", 942)
    ok(s.run("space.create", {"id": b, "level": LV, "boundary": [[200, 200], [5800, 200], [5800, 3800], [200, 3800]], "name": "겹침"}))   # 손으로 그린 같은 영역
    r = rebound(s)
    assert r["redundant"] == [{"level": LV, "ids": sorted([a, b])}]                    # 같은 위상·옵션에서 같은 영역: 손으로 그린 공간과도 중복이다
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    ok(s.run("dopt.assign", {"ids": [b], "set": SET, "option": OB}))                    # 다른 옵션(B안)이면 함께 있을 수 없다
    assert rebound(s)["redundant"] == []
    assert sorted(s.eng.st.by_kind["space"]) == sorted([a, b])                          # 아무것도 지우지 않았다
    s.close()


# ---------------------------------------------------------------- 6. 실행 취소·dry_run·여러 개
def test_6_다시_계산은_한_번의_실행_취소로_모두_돌아온다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    ids = make_rooms(s)["created"]
    before = {i: s.eng.st.el[i]["params"] for i in ids}
    ok(s.run("element.delete", {"id": PW}))
    widen(s)
    r = rebound(s)
    assert r["changed_count"] == 2
    assert rooms(s) == [WIDEBOX, WIDEBOX]
    ok(s.run("history.undo", {}))
    s.eng.sync()
    assert {i: s.eng.st.el[i]["params"] for i in ids} == before                        # 두 실이 한 번에 원래 경계(칸막이로 나뉜 값)로
    ok(s.run("history.redo", {}))
    s.eng.sync()
    assert rooms(s) == [WIDEBOX, WIDEBOX]
    s.close()


def test_6_dry_run_은_바꾸지_않고_결과만_보인다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    widen(s)
    r = s.run("space.rebound", {}, dry_run=True)
    assert r["ok"] and r.get("dry_run") is True and r["result"]["changed"][0]["area_m2"] == 29.64
    assert box_of(s, sid) == BOX
    s.close()


def test_6_레벨로_고르고_여러_레벨의_실을_함께_다시_계산한다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    lv2 = kit.mkid("3", 940)
    ok(s.run("level.create", {"id": lv2, "name": "2F", "elevation": 3500}))
    a = make_rooms(s)["created"][0]
    for w, ax in AX.items():
        if w in MAIN:
            ok(s.run("wall.create", {"id": kit.mkid("1", 950 + MAIN.index(w)), "axis": ax, **{**WALL, "level": lv2}}))
    b = ok(s.run("space.from_walls", {"level": lv2, "all": True}))["created"][0]
    for k, ax in zip(range(3), WIDE.values()):
        ok(s.run("wall.set", {"id": kit.mkid("1", 950 + k), "axis": ax}))
    widen(s)
    r = rebound(s, level=lv2)
    assert [c["id"] for c in r["changed"]] == [b] and box_of(s, a) == BOX              # 2F 만
    r2 = rebound(s)
    assert [c["id"] for c in r2["changed"]] == [a] and r2["unchanged"] == 1
    bad(s.run("space.rebound", {"level": MB}))                                          # 레벨이 아닌 요소
    s.close()


# ---------------------------------------------------------------- 7. 섬 구멍·중심선
ISL = {kit.mkid("1", 960 + k): ax for k, ax in enumerate(([2000, 1500, 3000, 1500], [3000, 1500, 3000, 2500], [3000, 2500, 2000, 2500], [2000, 2500, 2000, 1500]))}


def test_7_섬_구멍도_다시_계산하고_기준점은_구멍_밖으로_옮긴다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    assert "holes" not in s.eng.st.el[sid]["params"] and s.eng.st.el[sid]["params"]["src_walls"]["seed"] == [3000.0, 2000.0]
    for w, ax in ISL.items():                                                           # 방 한가운데(기준점 위)에 닫힌 벽 고리를 짓는다
        ok(s.run("wall.create", {"id": w, "axis": ax, **WALL}))
    s.eng.sync()
    r = rebound(s)
    p = s.eng.st.el[sid]["params"]
    assert r["changed_count"] == 1 and len(p["holes"]) == 1 and area_of(s, sid) < 22.04 and box_of(s, sid) == BOX
    seed = p["src_walls"]["seed"]
    from dobim_core import spacebound as SB
    assert SB.inside(p["boundary"], p["holes"], seed) and seed != [3000.0, 2000.0]      # 기준점이 구멍 안에 들어가면 영역 안쪽으로 옮긴다
    assert rebound(s)["changed"] == []                                                  # 안정: 다시 하면 바뀌지 않는다
    for w in ISL:
        ok(s.run("element.delete", {"id": w}))
    s.eng.sync()
    r3 = rebound(s)
    assert r3["changed_count"] == 1 and "holes" not in s.eng.st.el[sid]["params"] and area_of(s, sid) == 22.04
    s.close()


def test_7_중심선_방식은_다시_계산해도_중심선이다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s, edge="center")["created"][0]
    assert box_of(s, sid) == ((0.0, 0.0), (0.0, 4000.0), (6000.0, 0.0), (6000.0, 4000.0))
    widen(s)
    rebound(s)
    assert box_of(s, sid) == ((0.0, 0.0), (0.0, 4000.0), (8000.0, 0.0), (8000.0, 4000.0)) and s.eng.st.el[sid]["params"]["src_walls"]["edge"] == "center"
    s.close()


# ---------------------------------------------------------------- 8. model.check
def test_8_모델_점검이_닫히지_않은_실과_중복_실을_알린다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    a, b = make_rooms(s)["created"]
    base = ok(s.run("model.check", {}))
    assert base["counts"]["space_unenclosed"] == 0 and base["counts"]["space_redundant"] == 0 and base["problems"] == 0
    ok(s.run("element.delete", {"id": PW}))
    s.eng.sync()
    assert ok(s.run("model.check", {}))["counts"]["space_unenclosed"] == 0            # 한쪽 칸막이만 사라진 것은 닫히지 않음이 아니다
    rebound(s)
    r = ok(s.run("model.check", {"checks": ["space_redundant", "space_unenclosed"]}))
    assert r["counts"] == {"space_unenclosed": 0, "space_redundant": 1}
    assert r["items"][0]["check"] == "space_redundant" and r["items"][0]["ids"] == sorted([a, b])
    ok(s.run("element.delete", {"id": MR}))
    s.eng.sync()
    r2 = ok(s.run("model.check", {"checks": ["space_unenclosed"]}))
    assert r2["counts"] == {"space_unenclosed": 2} and sorted(i for it in r2["items"] for i in it["ids"]) == sorted([a, b])
    s.close()


def test_8_모델_점검의_새_항목은_벽에서_만든_공간이_없으면_기본에_들지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    ok(s.run("space.create", {"id": kit.mkid("8", 943), "level": LV, "boundary": [[0, 0], [3000, 0], [3000, 2000], [0, 2000]]}))
    r = ok(s.run("model.check", {}))
    assert set(r["counts"]) == {"short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open"}   # 이전과 같은 키
    assert ok(s.run("model.check", {"checks": ["space_unenclosed", "space_redundant"]}))["counts"] == {"space_unenclosed": 0, "space_redundant": 0}
    make_rooms(s)
    assert set(ok(s.run("model.check", {}))["counts"]) >= {"space_unenclosed", "space_redundant"}
    s.close()


# ---------------------------------------------------------------- 9. 하위호환
def test_9_space_from_walls_는_이전_응답_키와_경계를_그대로_두고_출처_표식만_더한다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    r = make_rooms(s)
    assert set(r) == {"created", "skipped", "regions"} and len(r["created"]) == 2
    for sid in r["created"]:
        p = s.eng.st.el[sid]["params"]
        assert set(p) == {"name", "category", "boundary", "height", "src_walls"}
        assert set(p["src_walls"]) == {"edge", "islands", "seed"} and p["src_walls"]["edge"] == "inner" and p["src_walls"]["islands"] is True
    assert sorted(rooms(s)) == [LEFT, RIGHT]
    assert make_rooms(s)["created"] == []                                              # 이미 같은 경계의 공간이 있다(이전과 같다)
    h = kit.mkid("8", 944)
    ok(s.run("space.create", {"id": h, "level": LV, "boundary": [[0, 0], [3000, 0], [3000, 2000], [0, 2000]]}))
    assert set(s.eng.st.el[h]["params"]) == {"name", "category", "boundary", "height"}   # 손으로 그린 공간의 행은 이전과 같다
    s.close()


def test_9_출처_표식이_없는_이전_공간은_손으로_그린_공간처럼_다룬다(tmp_path):
    """이전 버전이 만든 프로젝트(출처 표식 없음)의 실은 다시 계산하지 않는다: 새로 만들거나 지우고 space.from_walls 로 다시 만든다."""
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    row = s.eng.st.el[sid]
    legacy = {k: v for k, v in row["params"].items() if k != "src_walls"}
    assert set(legacy) == {"name", "category", "boundary", "height"}
    from dobim_core import kinds as K
    assert K.row_params_error("space", legacy) is None and K.row_params_error("space", row["params"]) is None
    bad = dict(row["params"], src_walls={"edge": "x", "islands": True, "seed": [0, 0]})
    assert K.row_params_error("space", bad) is not None                                 # 출처 표식은 형식을 검사한다
    s.close()
