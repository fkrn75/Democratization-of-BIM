# SPDX-License-Identifier: MPL-2.0
"""W2 일흔다섯 번째 PR(중복 실 면적 한 번만 세기 + 벽 편집 뒤 실 경계 낡음 표시, baseline.md 134절).

133 은 같은 영역을 둘 이상의 실이 차지하면 `redundant`(중복)로 알리기만 했고 실 일람표·면적 평면(rooms)의 합계는 그 면적을 이중으로 더했다. Revit 의 중복(Redundant) 방은
면적이 0 으로 잡혀 합계에 두 번 들지 않는다. 이번에 133 의 중복 판정을 그대로 써서 묶음마다 셈에 드는 실 중 id 순 첫 실만 값을 갖고 나머지는 0 으로 센다(데이터는 그대로).
또 자동 재계산을 하지 않으므로(133.2) 벽을 고친 뒤 저장된 경계가 현재 벽과 어긋났음을 model.check 의 새 항목 space_stale 로 알린다.
1. 중복 실 한 번만 세기(일람표·면적 평면·법정 면적과의 관계)  2. 낡음 표시(model.check)  3. 하위호환
합성 데이터만 쓴다."""
import kit

from dobim_core import fixture as F

LV = F.LV1
P0, P1 = "기존", "신설"
SET, OA, OB = "배치", "A안", "B안"
WALL = {"level": LV, "thickness": 200, "height": 3000}
MB, MR, MT, ML, PW = (kit.mkid("1", n) for n in range(970, 975))
# 본관 6000 x 4000(MB·MR·MT·ML) + 칸막이 PW(x=2000: 왼쪽 6.84 ㎡, 오른쪽 14.44 ㎡)
AX = {MB: [0, 0, 6000, 0], MR: [6000, 0, 6000, 4000], MT: [6000, 4000, 0, 4000], ML: [0, 4000, 0, 0], PW: [2000, 0, 2000, 4000]}
WIDE = {MB: [0, 0, 8000, 0], MR: [8000, 0, 8000, 4000], MT: [8000, 4000, 0, 4000]}   # 본관을 8000 으로 넓힌다
MAIN = (MB, MR, MT, ML)
VR_, VL_ = kit.mkid("4", 971), kit.mkid("4", 972)   # 면적 평면(rooms·legal)
BOX = ((100.0, 100.0), (100.0, 3900.0), (5900.0, 100.0), (5900.0, 3900.0))   # 본관 안쪽 면 22.04 ㎡


def ok(r):
    assert r["ok"], r
    return r["result"]


def bad(r):
    assert not r["ok"], r
    return r["error"]


def build(path, names, phases=False):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w in names:
        ok(s.run("wall.create", {"id": w, "axis": AX[w], **WALL}))
    if phases:
        ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(s.run("phase.add", {"name": P1}))
    s.eng.sync()
    return s


def make_rooms(s):
    r = ok(s.run("space.from_walls", {"level": LV, "all": True}))
    s.eng.sync()
    return r


def rebound(s, **kw):
    r = ok(s.run("space.rebound", kw))
    s.eng.sync()
    return r


def dup_pair(path, phases=False):
    """같은 영역을 차지한 실 둘: 칸막이로 나뉜 두 실을 만든 뒤 칸막이를 지우고 다시 계산한다(둘 다 본관 전체 22.04 ㎡). (세션, 앞 id, 뒤 id)."""
    s = build(path, MAIN + (PW,), phases)
    a, b = sorted(make_rooms(s)["created"])
    ok(s.run("element.delete", {"id": PW}))
    s.eng.sync()
    assert len(rebound(s)["redundant"]) == 1
    return s, a, b


def sched(s, fields=("id", "area", "perimeter", "volume"), **kw):
    r = ok(s.run("schedule.table", {"category": "rooms", "fields": list(fields), "options": "all", **kw}))
    return r


def area_col(r):
    return [row[1] for row in r["items"]]


def plan(s, scheme="rooms", vid=None):
    vid = vid or (VR_ if scheme == "rooms" else VL_)
    if vid not in s.eng.st.el:
        ok(s.run("view.area_plan", {"id": vid, "name": f"면적 {scheme}", "level": LV, "scheme": scheme}))
    s.eng.sync()
    return ok(s.run("view.areas", {"id": vid}))


def export(s, vid, name):
    r = s.run("view.export", {"id": vid, "path": name, "overwrite": True})
    if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
        r = s.run("view.export", {"id": vid, "path": name, "overwrite": True}, confirm=r["error"]["details"]["confirm_token"])
    ok(r)
    return (s.path.parent / name).read_text(encoding="utf-8")


def check(s, **kw):
    return ok(s.run("model.check", kw))


# ---------------------------------------------------------------- 1. 중복 실 한 번만 세기
def test_1_중복_실은_실_일람표_합계에_한_번만_든다(tmp_path):
    """재현: 같은 영역을 차지한 실 둘의 면적이 일람표 합계에 이중으로 잡혔다(main 에서 44.08). 고친 뒤: id 순 첫 실만 22.04, 나머지는 0, 합계 22.04."""
    s, a, b = dup_pair(tmp_path / "a.dobim")
    r = sched(s)
    assert [row[0] for row in r["items"]] == [a, b]
    assert [row[1] for row in r["items"]] == [22040000.0, 0.0]                         # 면적 mm2: 대표(앞 id)만 값을 갖는다
    assert r["totals"]["area"] == 22040000.0 and r["totals"]["count"] == 2             # 합계는 한 번, 행(실 수)은 둘 다 센다
    assert r["totals"]["perimeter"] == 0.0 + r["items"][0][2] and r["items"][1][2:] == [0.0, 0.0]   # 둘레·부피도 0
    assert r["redundant"] == [{"id": b, "counted": a}]
    assert any("중복 실" in w for w in s.run("schedule.table", {"category": "rooms", "options": "all"}).get("warnings", []))
    s.close()


def test_1_데이터는_그대로이고_읽는_값만_0이다(tmp_path):
    """경계·이름·행은 건드리지 않는다(다시 계산 직후와 같다). 일람표·면적 평면·점검을 불러도 요소 행·개정 번호가 변하지 않는다."""
    s, a, b = dup_pair(tmp_path / "a.dobim")
    plan(s)                                                                           # 면적 평면 뷰를 먼저 만든다(그 뒤의 읽기만 본다)
    before = {i: s.eng.st.el[i] for i in (a, b)}
    rev = s.eng.rev
    sched(s), plan(s), check(s)
    assert s.eng.rev == rev and {i: s.eng.st.el[i] for i in (a, b)} == before
    assert [tuple(sorted(map(tuple, s.eng.st.el[i]["params"]["boundary"]))) for i in (a, b)] == [tuple(sorted(BOX)), tuple(sorted(BOX))]
    d = ok(s.run("element.get", {"id": b}))["derived"]
    assert d["area_m2"] == 22.04 and d["redundant_of"] == a and d["counted_area_m2"] == 0.0   # 요소 자신의 면적은 그대로, 셈에서 빠졌음을 알린다
    assert "redundant_of" not in ok(s.run("element.get", {"id": a}))["derived"]
    s.close()


def test_1_단위_그룹_계산_필드_필터와_함께_쓴다(tmp_path):
    s, a, b = dup_pair(tmp_path / "a.dobim")
    r = sched(s, units="m")
    assert [row[1] for row in r["items"]] == [22.04, 0.0] and r["totals"]["area"] == 22.04
    g = ok(s.run("schedule.table", {"category": "rooms", "fields": ["level", "area", "count"], "group_by": ["level"], "itemize": False, "options": "all", "units": "m"}))
    assert g["items"][0][1] == 22.04 and g["items"][0][2] == 2                         # 그룹 합계도 한 번
    c = sched(s, fields=("id", "area", "area_x"), calc=[{"name": "area_x", "expr": "area * 2"}], units="m")
    assert [row[2] for row in c["items"]] == [44.08, 0.0]                              # 계산 필드는 셈 면적으로
    f = sched(s, filters=[{"field": "id", "op": "eq", "value": b}], units="m")        # 필터로 대표를 가려도 대표는 바뀌지 않는다(보이는 행이 아니라 셈에 드는 행 기준)
    assert [row[1] for row in f["items"]] == [0.0] and f["totals"]["area"] == 0.0
    s.close()


def test_1_면적_평면_rooms_는_대표_하나만_그리고_센다(tmp_path):
    """재현: rooms 면적 평면의 항목·합계·'합계 N실' 문자가 중복 실을 이중으로 셌다(main 에서 44.08 ㎡ 2실)."""
    s, a, b = dup_pair(tmp_path / "a.dobim")
    r = plan(s)
    assert r["items"] == [{"name": s.eng.st.el[a]["params"]["name"], "area_m2": 22.04}] and r["total_m2"] == 22.04
    assert r["redundant"] == [{"id": b, "counted": a}]
    svg = export(s, VR_, "rm.svg")
    assert "합계 1실 22.04㎡" in svg and s.eng.st.el[b]["params"]["name"] not in svg   # 센 실만 그린다(같은 영역에 같은 해치·이름이 겹쳐 그려지지 않는다)
    s.close()


def test_1_법정_면적과_세움터_면적은_공간이_아니라_벽에서_셈하므로_중복_실의_영향이_없다(tmp_path):
    """area.legal·법정 면적 평면·세움터 면적 객체(area.export)는 그 층 벽 중심선으로 닫힌 영역의 합집합이라 공간이 몇 개든 값이 같다(처음부터 실 하나인 프로젝트와 같다)."""
    s, a, b = dup_pair(tmp_path / "a.dobim")
    t = build(tmp_path / "t.dobim", MAIN)
    make_rooms(t)
    for k in (s, t):
        k.eng.sync()
    ls, lt = ok(s.run("area.legal", {"site_area_m2": 300})), ok(t.run("area.legal", {"site_area_m2": 300}))
    assert ls["gross_floor_m2"] == lt["gross_floor_m2"] == 24.0 and ls["building"] == lt["building"]
    ps, pt = plan(s, "legal"), plan(t, "legal")
    assert ps["total_m2"] == pt["total_m2"] and "redundant" not in ps
    s.close(), t.close()


def test_1_대표는_셈에_드는_실_중에서_id_순_첫_실이다(tmp_path):
    """대표(앞 id)가 위상 필터로 일람표에서 빠지면 보이는 실 중에서 다시 정한다: 셈에 드는 실의 합계는 늘 한 번이다."""
    s = build(tmp_path / "a.dobim", MAIN + (PW,), phases=True)
    ok(s.run("phase.work.set", {"phase": P0}))                                        # 기존에서 실을 만든다
    a, b = sorted(make_rooms(s)["created"])
    ok(s.run("element.delete", {"id": PW}))
    rebound(s)
    ok(s.run("phase.set", {"ids": [a], "demolished": P1}))                            # 앞 id 의 실만 신설에서 철거한다
    s.eng.sync()
    r_all = sched(s, units="m")
    assert [row[1] for row in r_all["items"]] == [22.04, 0.0] and r_all["redundant"] == [{"id": b, "counted": a}]
    r_new = sched(s, units="m", phase=P1, phase_filter="existing_new")                # 신설이 끝났을 때 남은 실만: 철거되는 a 는 빠진다
    assert [row[0] for row in r_new["items"]] == [b] and [row[1] for row in r_new["items"]] == [22.04]
    assert r_new["totals"]["area"] == 22.04 and "redundant" not in r_new               # b 가 대표가 되어 값을 가진다
    s.close()


def test_1_손으로_그린_실끼리의_겹침은_이전처럼_그대로_센다(tmp_path):
    """영역이 같다는 근거(닫힌 벽 영역)가 없다: 표식이 없는 묶음은 건드리지 않는다(133.4 의 '대상 실이 하나라도 든 묶음'과 같은 범위)."""
    s = build(tmp_path / "a.dobim", MAIN)
    for k in range(2):
        ok(s.run("space.create", {"id": kit.mkid("8", 971 + k), "level": LV, "boundary": [[0, 0], [3000, 0], [3000, 2000], [0, 2000]], "name": f"손{k}"}))
    s.eng.sync()
    r = sched(s, units="m")
    assert [row[1] for row in r["items"]] == [6.0, 6.0] and r["totals"]["area"] == 12.0 and "redundant" not in r
    p = plan(s)
    assert p["total_m2"] == 12.0 and "redundant" not in p
    s.close()


def test_1_벽에서_만든_실과_겹친_손으로_그린_실도_한_번만_센다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    a = make_rooms(s)["created"][0]
    h = kit.mkid("8", 973)
    ok(s.run("space.create", {"id": h, "level": LV, "boundary": [[200, 200], [5800, 200], [5800, 3800], [200, 3800]], "name": "손"}))   # 같은 영역을 손으로 또 그렸다
    s.eng.sync()
    r = sched(s, units="m")
    first, second = sorted((a, h))
    assert [row[0] for row in r["items"]] == sorted([a, h]) and r["redundant"] == [{"id": second, "counted": first}]
    assert r["totals"]["area"] == r["items"][0][1] > 0 and r["items"][1][1] == 0.0
    s.close()


def test_1_다른_위상_옵션의_겹친_실은_중복이_아니라_둘_다_센다(tmp_path):
    """같은 위치에 기존 실과 신설 실이 있는 것은 정상이다(133.4): 서로 다른 위상 기준의 실은 묶지 않는다."""
    s = build(tmp_path / "a.dobim", MAIN, phases=True)
    ok(s.run("phase.work.set", {"phase": P0}))
    make_rooms(s)
    ok(s.run("phase.work.set", {"phase": P1}))
    ok(s.run("space.create", {"id": kit.mkid("8", 974), "level": LV, "boundary": [[200, 200], [5800, 200], [5800, 3800], [200, 3800]], "name": "신설실"}))
    s.eng.sync()
    r = sched(s, units="m")
    assert len(r["items"]) == 2 and "redundant" not in r and r["totals"]["area"] == sum(row[1] for row in r["items"]) > 22.04
    s.close()


def test_1_중복을_지우면_값이_돌아온다(tmp_path):
    s, a, b = dup_pair(tmp_path / "a.dobim")
    ok(s.run("space.delete", {"id": b}))
    s.eng.sync()
    r = sched(s, units="m")
    assert [row[1] for row in r["items"]] == [22.04] and r["totals"]["area"] == 22.04 and "redundant" not in r
    assert "redundant" not in plan(s) and "redundant_of" not in ok(s.run("element.get", {"id": a}))["derived"]
    s.close()


def test_1_중복이_없는_프로젝트의_응답은_이전과_같다(tmp_path):
    """하위호환: 중복이 없으면 응답 키·값이 이전과 같다(redundant·redundant_count 키가 없고 경고도 없다)."""
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    make_rooms(s)
    r = ok(s.run("schedule.table", {"category": "rooms", "fields": ["id", "area"], "options": "all"}))
    assert set(r) <= {"category", "columns", "units", "totals", "groups", "items", "page"} and "redundant" not in r and not s.run("schedule.table", {"category": "rooms"}).get("warnings")
    p = plan(s)
    assert set(p) == {"id", "scheme", "items", "total_m2"} and p["total_m2"] == 21.28
    s.close()


# ---------------------------------------------------------------- 2. 낡음 표시
def widen(s):
    for w, ax in WIDE.items():
        ok(s.run("wall.set", {"id": w, "axis": ax}))
    s.eng.sync()


def test_2_벽을_옮기면_모델_점검이_낡은_실을_알리고_다시_계산하면_사라진다(tmp_path):
    """재현: 벽을 옮겨도 실 경계는 옛 값 그대로이고 사용자가 알 길이 없었다(main 에는 space_stale 항목 자체가 없다). 고친 뒤: model.check 가 낡은 실과 면적 변화를 알린다."""
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    assert check(s)["counts"]["space_stale"] == 0 and check(s)["problems"] == 0        # 벽이 그대로면 낡지 않았다
    widen(s)
    r = check(s)
    assert r["counts"]["space_stale"] == 1 and r["counts"]["space_unenclosed"] == 0
    it = next(x for x in r["items"] if x["check"] == "space_stale")                   # 기존 space_open(경계 변을 벽이 덮는가)도 함께 알릴 수 있다
    assert it["ids"] == [sid] and "22.04 -> 29.64" in it["msg"] and "space.rebound" in it["msg"]
    rev = s.eng.rev
    dry = s.run("space.rebound", {}, dry_run=True)["result"]
    assert [c["id"] for c in dry["changed"]] == [sid] and s.eng.rev == rev            # dry_run 이 같은 실을 알린다(아무것도 바꾸지 않는다)
    rebound(s)
    assert check(s)["counts"]["space_stale"] == 0
    s.close()


def test_2_닫히지_않음은_낡음이_아니다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    ok(s.run("element.delete", {"id": MR}))
    s.eng.sync()
    r = check(s)
    assert r["counts"]["space_unenclosed"] == 1 and r["counts"]["space_stale"] == 0 and r["items"][0]["ids"] == [sid]
    s.close()


def test_2_위상을_바꾸면_낡음으로_알린다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,), phases=True)
    a, b = make_rooms(s)["created"]                                                   # 새 요소 기준 = 신설: 기존의 칸막이가 서 있다
    assert check(s)["counts"]["space_stale"] == 0
    ok(s.run("phase.set", {"ids": [PW], "demolished": P1}))                           # 칸막이를 신설에서 철거: 신설이 끝났을 때 없다
    s.eng.sync()
    r = check(s, checks=["space_stale"])
    assert r["counts"] == {"space_stale": 2} and sorted(i for it in r["items"] for i in it["ids"]) == sorted([a, b])
    assert check(s)["counts"]["space_redundant"] == 0                                 # 저장된 경계 기준 중복은 아직 아니다(다시 계산하면 중복)
    rebound(s)
    assert check(s)["counts"]["space_stale"] == 0 and check(s)["counts"]["space_redundant"] == 1
    s.close()


def test_2_새_항목은_벽에서_만든_공간이_없으면_기본에_들지_않고_고르면_늘_본다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    ok(s.run("space.create", {"id": kit.mkid("8", 975), "level": LV, "boundary": [[0, 0], [3000, 0], [3000, 2000], [0, 2000]]}))
    assert set(check(s)["counts"]) == {"short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open"}   # 이전과 같은 키
    assert check(s, checks=["space_stale"])["counts"] == {"space_stale": 0}
    make_rooms(s)
    assert set(check(s)["counts"]) >= {"space_unenclosed", "space_redundant", "space_stale"}
    s.close()


def test_2_손으로_그린_실과_경계를_고친_실은_낡음이_아니다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN)
    sid = make_rooms(s)["created"][0]
    ok(s.run("space.set", {"id": sid, "boundary": [[100, 100], [3000, 100], [3000, 3900], [100, 3900]]}))   # 손으로 고치면 출처 표식이 지워진다
    widen(s)
    assert check(s, checks=["space_stale", "space_unenclosed"])["counts"] == {"space_unenclosed": 0, "space_stale": 0}
    s.close()


def test_2_점검은_아무것도_바꾸지_않고_닫히지_않음과_낡음을_함께_본다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    a, b = make_rooms(s)["created"]
    ok(s.run("element.delete", {"id": PW}))
    widen(s)
    rev = s.eng.rev
    r = check(s, checks=["space_unenclosed", "space_stale", "space_redundant"])
    assert r["counts"] == {"space_unenclosed": 0, "space_redundant": 0, "space_stale": 2} and s.eng.rev == rev
    s.close()
