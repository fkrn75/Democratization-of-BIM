# SPDX-License-Identifier: MPL-2.0
"""W2 여든다섯 번째 PR(모델 점검의 위상 반영, baseline.md 144절).

간섭 검토(143절)는 위상을 알게 됐지만 model.check 의 겹친 벽(overlap_wall)·중복 요소(duplicate)는 옵션만 알고 위상을 몰랐다:
리모델링 도면에서 흔한 "철거 벽 자리에 새 벽"이 겹침·중복으로 잡혔다.
1. 겹친 벽·중복의 위상(기능 1): 재현 / 규칙(어느 위상 끝에도 함께 남지 않는 쌍은 뺀다) / 옵션과 함께 / 응답 / 하위호환
2. 열린 공간 경계(기능 2): 같은 위상에 함께 남지 않는 벽은 경계를 닫지 못한다
3. 치수 구속이 따라 옮긴 요소의 위상·옵션 표시(기능 3)
합성 데이터만 쓴다."""
import kit
from dobim_core import fixture as F
from dobim_core import schedopt as SOP

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
SET, A, B = "로비 배치", "A안", "B안"
WE, WD, WN, WF, WT = (kit.mkid("1", n) for n in (961, 962, 963, 964, 966))   # 기존(속성 없음)·철거(신설에서)·신설·미래(추후에 신설)·임시(신설에서 짓고 헐린)
WA, WB = kit.mkid("1", 971), kit.mkid("1", 972)
WALL = {"level": LV, "thickness": 200, "height": 3000}
SAME = [0, 0, 4000, 0]            # 같은 자리 벽들


def ok(r):
    assert r["ok"], r
    return r["result"]


def P(*ids):
    return frozenset(ids)


def mk(path, phases=True, walls=(WE, WD, WN, WF)):
    """위상 [기존, 신설, 추후]. 같은 자리(SAME)의 벽: WE 기존(속성 없음), WD 신설에서 철거, WN 신설에서 생성, WF 추후에서 생성."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w in walls:
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
    if phases:
        ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(s.run("phase.add", {"name": P1}))
        ok(s.run("phase.add", {"name": P2}))
        if WD in walls:
            ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
        if WN in walls:
            ok(s.run("phase.set", {"ids": [WN], "created": P1}))
        if WF in walls:
            ok(s.run("phase.set", {"ids": [WF], "created": P2}))
    return s


def chk(s, checks=("overlap_wall", "duplicate"), **kw):
    r = ok(s.run("model.check", {"checks": list(checks), **kw}))
    return r


def ov(r):
    return {frozenset(i["ids"]) for i in r["items"] if i["check"] == "overlap_wall"}


def dup(r):
    return {frozenset(i["ids"]) for i in r["items"] if i["check"] == "duplicate"}


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_철거_벽과_같은_자리의_새_벽이_겹침과_중복으로_잡혔다(tmp_path):
    """위상을 몰랐을 때: 신설에서 철거되는 벽 WD 와 신설에서 짓는 같은 자리의 벽 WN 이 겹친 벽·중복으로 나왔다. 둘은 한 시점에 함께 서 있지 않다(거짓 양성)."""
    s = mk(tmp_path / "a.dobim", walls=(WD, WN))
    r = chk(s)
    assert r["counts"] == {"overlap_wall": 0, "duplicate": 0} and r["problems"] == 0, r        # 이전: 겹침 1건·중복 1건
    s.close()


def test_1_재현_같은_자리_벽_넷에서_함께_남는_쌍만_겹침이다(tmp_path):
    """같은 자리의 벽 넷(기존 WE·철거 WD·신설 WN·미래 WF): 이전에는 여섯 쌍이 모두 겹침이고 네 벽이 한 중복 묶음이었다.
    WE(속성 없음)는 모든 위상 끝에 남고, WD 는 기존 끝까지, WN 은 신설·추후 끝, WF 는 추후 끝에 남는다."""
    s = mk(tmp_path / "a.dobim")
    r = chk(s)
    assert ov(r) == {P(WE, WD), P(WE, WN), P(WE, WF), P(WN, WF)}                               # WD-WN·WD-WF 는 함께 남는 위상이 없다
    assert dup(r) == {P(WE, WD), P(WE, WN, WF)}                                                # 함께 있을 수 있는 부분 묶음(옵션이 갈린 묶음과 같은 방식)
    assert r["counts"] == {"overlap_wall": 4, "duplicate": 2}
    s.close()


def test_1_고정_같은_위상에_함께_남는_진짜_겹침은_이전처럼_잡는다(tmp_path):
    """같은 위상(신설)에서 지은 두 벽, 위상 속성이 없는 두 벽은 이전처럼 겹침·중복이다. 한쪽만 철거돼도 함께 남는 위상이 있으면(철거가 뒤) 잡는다."""
    s = mk(tmp_path / "a.dobim", walls=(WE, WN))
    ok(s.run("wall.create", {"id": WF, "axis": SAME, **WALL}))
    ok(s.run("phase.set", {"ids": [WF], "created": P1}))                                      # WN·WF 둘 다 신설에서 짓는다
    r = chk(s)
    assert ov(r) == {P(WE, WN), P(WE, WF), P(WN, WF)} and dup(r) == {P(WE, WN, WF)}
    ok(s.run("phase.set", {"ids": [WN], "demolished": P2}))                                   # WN 을 추후에서 철거: 신설 끝까지 남아 WF 와 함께 있다
    r = chk(s)
    assert P(WN, WF) in ov(r) and dup(r) == {P(WE, WN, WF)}
    s.close()


def test_1_고정_다른_옵션의_요소는_옵션이_뺀다(tmp_path):
    """옵션 규약(66절)은 그대로다: 같은 세트의 다른 옵션 쌍(WA-WB)은 겹침·중복이 아니고, 주 모델과 옵션 요소는 겹침이다."""
    s = mk(tmp_path / "a.dobim", phases=False, walls=(WE,))
    for w in (WA, WB):
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    r = chk(s, options="all")
    assert ov(r) == {P(WE, WA), P(WE, WB)} and dup(r) == {P(WE, WA), P(WE, WB)}
    assert "skipped_by_phase" not in r                                                         # 위상을 쓰지 않은 프로젝트
    s.close()


# ---------------------------------------------------------------- 2. 규칙
def test_2_판정은_간섭_검토와_같은_함수다(tmp_path):
    """새 판정을 만들지 않는다: 겹침 쌍이 빠지는 것은 schedopt.phase_clash 가 '함께 남지 않는다'고 한 쌍과 정확히 같다."""
    s = mk(tmp_path / "a.dobim")
    apart = SOP.phase_clash(s.eng.g, None)[1]
    walls = [WE, WD, WN, WF]
    pairs = {P(a, b) for i, a in enumerate(walls) for b in walls[i + 1:]}
    expect = {p for p in pairs if not apart(*sorted(p))}
    assert ov(chk(s)) == expect
    s.close()


def test_2_임시_요소는_어느_위상_끝에도_남지_않아_쌍에서_빠진다(tmp_path):
    """신설에서 짓고 같은 위상에서 헐린 임시 벽은 면적·실 경계·간섭과 같이 어느 위상 끝에도 남지 않는다: 겹침·중복에서 뺀다(공사 중 가설물)."""
    s = mk(tmp_path / "a.dobim", walls=(WE,))
    ok(s.run("wall.create", {"id": WT, "axis": SAME, **WALL}))
    ok(s.run("phase.set", {"ids": [WT], "created": P1, "demolished": P1}))
    r = chk(s)
    assert ov(r) == set() and dup(r) == set()
    assert r["skipped_by_phase"] == {"overlap_wall": 1, "duplicate": 1}
    s.close()


def test_2_위상_속성을_바꾸면_다음_점검이_따라간다(tmp_path):
    s = mk(tmp_path / "a.dobim", walls=(WD, WN))
    assert chk(s)["problems"] == 0
    ok(s.run("phase.set", {"ids": [WD], "clear": True}))                                      # 철거 표시를 지우면 둘 다 기존·신설 끝에 함께 남는다
    r = chk(s)
    assert ov(r) == {P(WD, WN)} and dup(r) == {P(WD, WN)}
    ok(s.run("history.undo", {}))
    assert chk(s)["problems"] == 0
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)                         # 증분 == 전체
    s.close()


def test_2_철거_위상이_뒤여도_그_앞_위상_끝에는_함께_남는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.set", {"ids": [WD], "demolished": P2}))                                   # 기존·신설 끝까지 남는다
    r = chk(s)
    assert P(WD, WN) in ov(r) and P(WD, WF) not in ov(r)
    assert dup(r) == {P(WE, WD, WN), P(WE, WN, WF)}
    s.close()


def test_2_문_중복은_호스트의_위상을_따르고_자기_속성이_있으면_자기_것이다(tmp_path):
    """같은 호스트에 이름만 다른 같은 문 둘. 속성이 없으면 둘 다 호스트(철거 벽)를 따라 함께 남으니 중복이다. 한 문이 신설에서 새로 놓였다면(자기 속성) 함께 남지 않아 중복이 아니다."""
    s = mk(tmp_path / "a.dobim", walls=(WD,))
    d1, d2 = kit.mkid("2", 961), kit.mkid("2", 962)
    for d in (d1, d2):
        ok(s.run("door.place", {"id": d, "host": WD, "offset": 2000, "width": 900, "height": 2100}))
        ok(s.run("phase.set", {"ids": [d], "clear": True}))                                   # 위상이 둘 이상이면 새 문은 마지막 위상 생성 표시를 받으니 지워 호스트를 따르게 한다
    assert dup(chk(s, checks=("duplicate",))) == {P(d1, d2)}
    ok(s.run("phase.set", {"ids": [d2], "created": P1}))                                      # d2 는 신설 문: d1(호스트 WD 처럼 신설에서 철거)과 함께 남지 않는다
    r = chk(s, checks=("duplicate",))
    assert dup(r) == set() and r["skipped_by_phase"] == {"duplicate": 1}
    s.close()


# ---------------------------------------------------------------- 3. 옵션과 함께·응답
def mk_opts(path):
    """같은 자리: 기존 WE, A안 WA(속성 없음), B안 WB(속성 없음), 철거 WD, 신설 WN."""
    s = mk(path, walls=(WE, WD, WN))
    for w in (WA, WB):
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
        ok(s.run("phase.set", {"ids": [w], "clear": True}))                                  # 위상이 둘 이상이면 새 벽은 마지막 위상 생성 표시를 받으니 지워 첫 위상(기존)의 벽으로 둔다
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    return s


def test_3_옵션과_위상은_함께_걸리고_옵션이_뺀_쌍은_위상으로_세지_않는다(tmp_path):
    s = mk_opts(tmp_path / "a.dobim")
    r = chk(s, options="all")
    assert P(WA, WB) not in ov(r) and P(WD, WN) not in ov(r)                                   # WA-WB 는 옵션이, WD-WN 은 위상이 뺀다
    assert ov(r) == {P(WE, WD), P(WE, WN), P(WE, WA), P(WE, WB), P(WD, WA), P(WD, WB), P(WN, WA), P(WN, WB)}
    assert r["skipped_by_phase"]["overlap_wall"] == 1                                          # 위상이 뺀 쌍은 WD-WN 하나(WA-WB 는 옵션 몫)
    assert dup(r) == {P(WE, WD, WA), P(WE, WN, WA), P(WE, WD, WB), P(WE, WN, WB)}              # 옵션별 부분 묶음을 다시 위상으로 나눈다
    assert r["skipped_by_phase"]["duplicate"] == 1                                             # 같은 쌍 WD-WN 을 두 옵션 묶음에서 두 번 세지 않는다
    s.close()


def test_3_옵션을_고르면_그_구성만_본다(tmp_path):
    s = mk_opts(tmp_path / "a.dobim")
    r = chk(s, options={SET: B})
    assert WA not in {i for ids in ov(r) | dup(r) for i in ids}
    assert dup(r) == {P(WE, WD, WB), P(WE, WN, WB)} and r["design_options"]["choice"] == {SET: B}
    s.close()


def test_3_응답은_위상을_쓰는_프로젝트에만_뺀_쌍_수를_싣는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = chk(s)
    assert r["skipped_by_phase"] == {"overlap_wall": 2, "duplicate": 2}                        # WD-WN·WD-WF
    assert list(r)[:2] == ["counts", "problems"]
    r = chk(s, checks=("short_wall",))
    assert "skipped_by_phase" not in r                                                         # 위상이 거르는 항목을 보지 않았다
    r = chk(s, checks=("overlap_wall",))
    assert r["skipped_by_phase"] == {"overlap_wall": 2}
    s.close()


def test_3_수준_인자와_쪽나누기는_그대로다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    env = s.run("model.check", {"checks": ["overlap_wall", "duplicate"], "limit": 1})
    assert env["ok"] and len(env["result"]["items"]) == 1 and env["page"]["next_cursor"] and env["result"]["problems"] == 6
    r = chk(s, level=F.LV1)
    assert r["problems"] == 6
    s.close()


# ---------------------------------------------------------------- 4. 하위호환
def test_4_위상을_쓰지_않은_프로젝트의_응답은_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False, walls=(WE, WN, WF))
    r = chk(s)
    assert ov(r) == {P(WE, WN), P(WE, WF), P(WN, WF)} and dup(r) == {P(WE, WN, WF)}
    assert set(r) == {"counts", "problems", "items"}                                           # 새 키 없음
    s.close()


def test_4_위상_목록만_늘고_위상_속성이_없는_프로젝트도_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False, walls=(WE, WN))
    ok(s.run("phase.add", {"name": "추후"}))
    r = chk(s)
    assert ov(r) == {P(WE, WN)} and "skipped_by_phase" not in r
    s.close()


def test_4_기본_항목_집합과_명령_수는_그대로다(tmp_path):
    from dobim_core import commands_check as CC
    from dobim_core import registry
    assert CC.CHECKS == ("short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open")
    assert len(registry.load()) == 448


# ---------------------------------------------------------------- 5. 열린 공간 경계(기능 2)
def mk_room(path, room_phase=P1):
    """test_w2_space_separation 의 본관 네 벽(속성 없음 = 기존부터)과 벽에서 만든 실 하나. 위상 [기존, 신설]. 실은 room_phase 에서 짓는다."""
    from test_w2_space_separation import MR, build, make_rooms
    s = build(path, phases=True)
    r = make_rooms(s)
    (room,) = r["created"]
    rid = room["id"] if isinstance(room, dict) else room
    ok(s.run("phase.set", {"ids": [rid], "created": room_phase}))
    return s, rid, MR


def test_5_재현_철거된_벽이_새_실의_경계를_닫은_것으로_보였다(tmp_path):
    """신설에서 짓는 실의 경계 변을 신설에서 철거되는 벽이 덮는다. 위상을 몰랐을 때는 닫힌 것으로 봤다(거짓 음성): 신설 끝에는 그 벽이 없다."""
    s, rid, MR = mk_room(tmp_path / "a.dobim")
    assert ok(s.run("model.check", {"checks": ["space_open"]}))["counts"]["space_open"] == 0
    ok(s.run("phase.set", {"ids": [MR], "demolished": P1}))                                    # 신설에서 철거
    r = ok(s.run("model.check", {"checks": ["space_open"]}))
    assert r["counts"]["space_open"] == 1 and r["items"][0]["ids"] == [rid], r
    s.close()


def test_5_고정_함께_남는_위상이_있으면_벽이_경계를_닫는다(tmp_path):
    """실이 기존에 있고 그 벽이 신설에서 철거되면 기존 끝에는 둘이 함께 있다: 닫힌 것으로 본다. 위상 속성이 없는 벽도 같다."""
    s, rid, MR = mk_room(tmp_path / "a.dobim", room_phase=P0)
    ok(s.run("phase.set", {"ids": [MR], "demolished": P1}))
    assert ok(s.run("model.check", {"checks": ["space_open"]}))["counts"]["space_open"] == 0
    s.close()


def test_5_위상을_쓰지_않은_프로젝트의_열린_경계_점검은_이전과_같다(tmp_path):
    from test_w2_space_separation import build, make_rooms
    s = build(tmp_path / "a.dobim")
    make_rooms(s)
    r = ok(s.run("model.check", {"checks": ["space_open"]}))
    assert r["counts"]["space_open"] == 0 and "skipped_by_phase" not in r
    s.close()


# ---------------------------------------------------------------- 6. 치수 구속이 따라 옮긴 요소의 위상·옵션 표시(기능 3)
V1 = kit.mkid("4", 961)
DIM = kit.mkid("5", 961)
WO2, WN2 = (kit.mkid("1", n) for n in (967, 968))   # 철거 벽(신설에서)·신설 벽: 평행하고 3m 떨어졌다


def mk_dim(path, opts=False, phased=True):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("view.create", {"id": V1, "name": "1F 평면", "type": "plan", "level": LV, "cut_height": 1200}))
    ok(s.run("wall.create", {"id": WO2, "axis": [0, 0, 4000, 0], **WALL}))
    ok(s.run("wall.create", {"id": WN2, "axis": [0, 3000, 4000, 3000], **WALL}))
    if opts:
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(s.run("dopt.assign", {"ids": [WO2], "set": SET, "option": A}))
        ok(s.run("dopt.assign", {"ids": [WN2], "set": SET, "option": B}))
    elif phased:
        ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(s.run("phase.add", {"name": P1}))
        ok(s.run("phase.set", {"ids": [WO2], "demolished": P1}))
        ok(s.run("phase.set", {"ids": [WN2], "created": P1}))
    ok(s.run("annot.dim.create", {"id": DIM, "view": V1, "a": f"wall:{WO2}#axis", "b": f"wall:{WN2}#axis"}))
    ok(s.run("annot.dim.lock", {"id": DIM}))
    return s


def test_6_위상이_다른_벽이_따라_움직이면_경고에_위상_표시가_붙는다(tmp_path):
    s = mk_dim(tmp_path / "a.dobim")
    r = s.run("wall.move", {"id": WN2, "dx": 0, "dy": 500})
    assert r["ok"] and r["warnings"] == [f"치수 구속에 따라 1개 요소를 함께 옮겼다: wall:{WO2}(철거 {P1})"], r
    r = s.run("wall.move", {"id": WO2, "dx": 0, "dy": -200})                                  # 거꾸로: 새 벽이 따라간다
    assert r["ok"] and r["warnings"] == [f"치수 구속에 따라 1개 요소를 함께 옮겼다: wall:{WN2}(생성 {P1})"], r
    s.close()


def test_6_옵션이_다른_벽이_따라_움직이면_경고에_옵션_표시가_붙는다(tmp_path):
    s = mk_dim(tmp_path / "a.dobim", opts=True)
    r = s.run("wall.move", {"id": WN2, "dx": 0, "dy": 500})
    assert r["ok"] and r["warnings"] == [f"치수 구속에 따라 1개 요소를 함께 옮겼다: wall:{WO2}(옵션 {SET}/{A})"], r
    s.close()


def test_6_같은_위상_옵션이면_표시가_없고_위상을_쓰지_않으면_이전_문구_그대로다(tmp_path):
    s = mk_dim(tmp_path / "a.dobim")
    ok(s.run("phase.set", {"ids": [WO2], "clear": True}))
    ok(s.run("phase.set", {"ids": [WO2], "created": P1}))                                     # 둘 다 신설에서 짓는다
    r = s.run("wall.move", {"id": WN2, "dx": 0, "dy": 100})
    assert r["ok"] and r["warnings"] == [f"치수 구속에 따라 1개 요소를 함께 옮겼다: wall:{WO2}"], r
    s.close()
    s = mk_dim(tmp_path / "b.dobim", phased=False)
    r = s.run("wall.move", {"id": WN2, "dx": 0, "dy": 100})
    assert r["ok"] and r["warnings"] == [f"치수 구속에 따라 1개 요소를 함께 옮겼다: wall:{WO2}"], r
    s.close()
