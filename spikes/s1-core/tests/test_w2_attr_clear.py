# SPDX-License-Identifier: MPL-2.0
"""W2 예순여덟 번째 PR 기능 2·3(속성을 지워 문·창을 다시 호스트 따르기로 되돌리기 / 목록의 따르는 요소 수, baseline.md 127절).

문·창이 위상·옵션 속성이 없으면 호스트 벽을 따르게 된 뒤(126절), 이미 자기 속성을 가진 문을 호스트 따르기로 되돌리는 길이 필요했다.
- 위상: phase.set 에 clear(위상 속성 둘 다 지움; 이미 있던 unset 으로 둘 다 주는 것과 같다). 응답의 follows 는 지금 호스트를 따르는 요소({문 id: 호스트 벽 id})
- 옵션: 이미 있던 dopt.unassign(소속 지움). 응답의 follows 가 같은 뜻
- 목록: phase.list·dopt.list 의 요소 수는 자기 속성만 센다(이전과 같다). 따르는 문·창은 따를 것이 있을 때만 별도 키로 더한다
1. 위상 되돌리기·응답·되돌리기(undo)·dry_run·검증 오류·부분 지우기  2. 옵션 되돌리기  3. 목록의 따르는 요소 수와 하위호환  4. 증분 == 전체
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import viewopt as OPV
from dobim_core import viewphase as PHV
from dobim_core import viewvg as VG

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
WE, WD, WN = (kit.mkid("1", n) for n in (951, 952, 953))   # 기존 벽(속성 없음) · 철거 벽(신설에서 철거) · 신설 벽
DD = kit.mkid("2", 951)      # 철거 벽 WD 의 문(위상 속성 없음: 호스트를 따른다)
DX = kit.mkid("2", 952)      # WD 의 문, 자기 위상 속성: 기존에서 지었다(철거 없음)
DY = kit.mkid("2", 953)      # WD 의 문, 자기 위상 속성: 기존에서 지었고 추후에 철거
DEX = kit.mkid("2", 954)     # 기존 벽 WE(위상 속성 없음)의 문, 자기 위상 속성: 신설에서 지었다
DN = kit.mkid("2", 955)      # 신설 벽 WN 의 문(속성 없음: 호스트를 따른다)
VP = kit.mkid("4", 951)
WM, WB = kit.mkid("1", 961), kit.mkid("1", 962)    # 주 모델 벽 · B안 벽
DM, DBOWN, DBFOL = (kit.mkid("2", n) for n in (961, 962, 963))   # 주 모델 벽의 문 · B안 벽의 문(자기 소속 A안) · B안 벽의 문(소속 없음: B안을 따른다)
SET, A, B = "로비 배치", "A안", "B안"
WALL = {"level": LV, "thickness": 200, "height": 3000}
DOOR = {"offset": 1500, "width": 900, "height": 2100}


def ok(r):
    assert r["ok"], r
    return r["result"]


def bad(r, code=None):
    assert not r["ok"], r
    if code:
        assert r["error"]["code"] == code, r["error"]
    return r["error"]


def door(s, did, host, **kw):
    ok(s.run("door.place", {"id": did, "host": host, **DOOR, **kw}))


def mk_phase(path):
    """위상 [기존, 신설, 추후]. 문은 위상이 하나일 때 놓아 속성이 없고, 그 뒤 자기 속성을 준다."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, y in ((WE, 0), (WD, 5000), (WN, 8000)):
        ok(s.run("wall.create", {"id": w, "axis": [0, y, 9000, y], **WALL}))
    for d, w, off in ((DD, WD, 1000), (DX, WD, 3000), (DY, WD, 5000), (DEX, WE, 3000), (DN, WN, 3000)):
        door(s, d, w, offset=off)
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.add", {"name": P2}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [WN], "created": P1}))
    ok(s.run("phase.set", {"ids": [DX], "created": P0}))
    ok(s.run("phase.set", {"ids": [DY], "created": P0, "demolished": P2}))
    ok(s.run("phase.set", {"ids": [DEX], "created": P1}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "existing_new"}))   # 철거 벽 WD 는 기존+신설 뷰에서 사라진다
    s.eng.sync()
    return s


def shown(s, v=VP):
    s.eng.sync()
    return {t[1] for t in s.eng.g.q(VG.shown_scene, v)}


def pset_of(s, eid):
    return s.eng.ifc.get_psets(eid).get(PH.PSET)


# ================================================================ 1. 위상: clear
def test_1_전제_자기_속성이_있는_문은_호스트가_철거여도_자기_것이다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    sh = shown(s)
    assert WD not in sh and DD not in sh                                           # 호스트 철거 + 속성 없는 문: 따라서 숨는다(126절)
    assert {DX, DY, DEX, DN} - {DN} <= sh and DN in sh                              # 자기 속성이 있는 문은 보인다
    assert s.eng.g.q(PHV.phase_followers) == {DD: WD, DN: WN}                      # 따르는 문은 둘
    s.close()


def test_1_clear_는_자기_위상_속성을_지워_문이_호스트를_따르게_한다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    assert DX in shown(s) and pset_of(s, DX) is not None
    r = ok(s.run("phase.set", {"ids": [DX], "clear": True}))
    assert r == {"changed": [DX], "unchanged": 0, "follows": {DX: WD}}              # 지운 문 DX 는 이제 철거 호스트 WD 를 따른다
    assert pset_of(s, DX) is None                                                   # 속성셋이 비어 남지 않는다(IFC 에도 없다)
    s.eng.sync()
    assert DX not in shown(s)                                                       # 철거 호스트를 따라 기존+신설 뷰에서 사라진다
    assert s.eng.g.q(PHV.phase_followers) == {DD: WD, DX: WD, DN: WN}
    st = ok(s.run("phase.status", {"view": VP, "ids": [DX]}))["items"][0]
    host = ok(s.run("phase.status", {"view": VP, "ids": [WD]}))["items"][0]
    assert st["follows"] == WD and (st["created"], st["demolished"], st["status"]) == (host["created"], host["demolished"], host["status"]) == (None, P1, "demolished")   # 호스트의 값(생성 위상은 속성이 없어 첫 위상)
    ok(s.run("history.undo", {}))                                                   # 실행 취소 한 번에 자기 속성이 돌아온다
    assert pset_of(s, DX) is not None and DX in shown(s)
    ok(s.run("history.redo", {}))
    assert pset_of(s, DX) is None and DX not in shown(s)
    s.close()


def test_1_생성과_철거를_모두_가진_문도_clear_로_되돌린다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    assert pset_of(s, DY)
    r = ok(s.run("phase.set", {"ids": [DY, DX], "clear": True}))
    assert r["changed"] == [DY, DX] and r["follows"] == {DY: WD, DX: WD}
    assert pset_of(s, DY) is None and DY not in shown(s)
    s.close()


def test_1_clear_는_unset_에_둘_다_주는_것과_같다(tmp_path):
    a, b = mk_phase(tmp_path / "a.dobim"), mk_phase(tmp_path / "b.dobim")
    ra = ok(a.run("phase.set", {"ids": [DY], "clear": True}))
    rb = ok(b.run("phase.set", {"ids": [DY], "unset": ["created", "demolished"]}))
    assert ra == rb and pset_of(a, DY) == pset_of(b, DY) is None
    a.close()
    b.close()


def test_1_한쪽만_지우면_자기_속성이_남아_호스트를_따르지_않는다(tmp_path):
    """이전부터의 규약(126.2): 자기 위상 속성이 하나라도 있으면 자기 것이다. 응답에도 follows 가 없다. 나머지도 지우면 따른다."""
    s = mk_phase(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"ids": [DY], "unset": ["created"]}))
    assert r == {"changed": [DY], "unchanged": 0}                                  # 철거 위상(추후)이 남았다: 키 follows 없음
    assert pset_of(s, DY) and DY in shown(s) and DY not in s.eng.g.q(PHV.phase_followers)
    r = ok(s.run("phase.set", {"ids": [DY], "unset": ["demolished"]}))
    assert r["follows"] == {DY: WD} and pset_of(s, DY) is None
    s.close()


def test_1_호스트가_속성이_없으면_follows_가_없다(tmp_path):
    """DEX 의 호스트 WE 는 위상 속성이 없다: 지우면 속성 없는 문과 호스트가 같은 기본 판정(첫 위상)이라 따를 것이 없다."""
    s = mk_phase(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"ids": [DEX], "clear": True}))
    assert r == {"changed": [DEX], "unchanged": 0}
    assert pset_of(s, DEX) is None and DEX in shown(s)
    s.close()


def test_1_이미_따르는_문과_벽에_써도_된다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"ids": [DD, WD], "clear": True}))
    assert r["changed"] == [WD] and r["unchanged"] == 1                             # DD 는 이미 속성이 없다. 벽은 철거 표시가 지워진다
    assert "follows" not in r                                                       # 호스트가 속성을 잃어 따를 것이 없다
    assert pset_of(s, WD) is None and pset_of(s, DD) is None
    s.eng.sync()
    assert WD in shown(s) and DD in shown(s) and DX in shown(s)                     # 호스트가 속성을 잃어 모두 기본(기존)이 된다
    s.close()


def test_1_검증_오류와_dry_run(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    for args in ({"ids": [DX], "clear": True, "created": P1}, {"ids": [DX], "clear": True, "demolished": P1},
                 {"ids": [DX], "clear": True, "unset": ["created"]}, {"ids": [DX]}, {"ids": [DX], "clear": False}):
        r = s.run("phase.set", args)
        assert not r["ok"], args
    r = ok(s.run("phase.set", {"ids": [DX], "clear": True}, dry_run=True))
    assert r["follows"] == {DX: WD}                                                 # 미리 보기도 같은 응답
    assert pset_of(s, DX) is not None                                               # 저장·상태는 그대로
    s.close()


def test_1_일람표와_철거_물량도_따른다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")

    def ids(**kw):
        return {r[0] for r in ok(s.run("schedule.table", {"category": "doors", "fields": ["id"], **kw}))["items"]}
    assert DX not in ids(phase=P1, phase_filter="demolished")                        # 자기 속성(기존): 철거 아님
    ok(s.run("phase.set", {"ids": [DX], "clear": True}))
    assert DX in ids(phase=P1, phase_filter="demolished") and DX not in ids(phase=P1, phase_filter="existing_new")
    s.close()


# ================================================================ 2. 옵션: dopt.unassign
def mk_opt(path):
    """주 모델 벽 WM(문 DM) · B안 벽 WB(문 DBOWN: 자기 소속 A안, 문 DBFOL: 소속 없음)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WM, "axis": [0, 0, 6000, 0], **WALL}))
    ok(s.run("wall.create", {"id": WB, "axis": [0, 4000, 6000, 4000], **WALL}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    for d, w, off in ((DM, WM, 1500), (DBOWN, WB, 1500), (DBFOL, WB, 4000)):
        door(s, d, w, offset=off)
    ok(s.run("dopt.assign", {"ids": [DBOWN], "set": SET, "option": A, "hosted": False}))   # B안 벽에 놓았지만 자기 소속은 A안
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    s.eng.sync()
    return s


def test_2_dopt_unassign_은_자기_소속을_지워_문이_호스트를_따르게_한다(tmp_path):
    s = mk_opt(tmp_path / "a.dobim")
    assert DBOWN in shown(s) and DBFOL not in shown(s) and WB not in shown(s)       # A안(주 옵션) 뷰: 자기 소속 A안인 문만 보인다
    r = ok(s.run("dopt.unassign", {"ids": [DBOWN]}))
    assert r == {"changed": [DBOWN], "unchanged": 0, "hosted": [], "follows": {DBOWN: WB}}
    assert s.eng.ifc.get_psets(DBOWN).get("DesignOption") is None
    assert DBOWN not in shown(s)                                                    # B안 호스트를 따라 A안 뷰에서 사라진다
    ok(s.run("history.undo", {}))
    assert DBOWN in shown(s)
    s.close()


def test_2_호스트도_소속이_없으면_follows_가_없고_하위호환_응답이다(tmp_path):
    s = mk_opt(tmp_path / "a.dobim")
    r = ok(s.run("dopt.unassign", {"ids": [DM]}))                                    # 소속이 없던 문: 그대로
    assert r == {"changed": [], "unchanged": 1, "hosted": []}
    r = ok(s.run("dopt.unassign", {"ids": [WB]}))                                    # 벽을 빼면 따르던 문 DBFOL 은 따를 소속이 없다
    assert r == {"changed": [WB], "unchanged": 0, "hosted": []} and DBFOL in shown(s)
    s.close()


# ================================================================ 3. 목록의 따르는 요소 수
def test_3_phase_list_는_자기_속성만_세고_따르는_문은_별도_키다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    r = ok(s.run("phase.list", {}))
    by = {p["name"]: p for p in r["phases"]}
    assert (by[P0]["created"], by[P1]["created"], by[P2]["created"]) == (2, 2, 0)    # 자기 생성 위상: DX·DY / DEX·WN (이전 규약 그대로)
    assert (by[P0]["demolished"], by[P1]["demolished"], by[P2]["demolished"]) == (0, 1, 1)
    assert r["elements"]["following"] == 2                                         # DD(철거 호스트 WD)·DN(신설 호스트 WN)
    assert (by[P0]["follows_created"], by[P1]["follows_created"], by[P2]["follows_created"]) == (0, 1, 0)       # DN 의 호스트 WN: 신설에서 지었다
    assert (by[P0]["follows_demolished"], by[P1]["follows_demolished"], by[P2]["follows_demolished"]) == (0, 1, 0)   # DD 의 호스트 WD: 신설에서 철거
    ok(s.run("phase.set", {"ids": [DX], "clear": True}))                           # 지우면 따르는 요소가 는다
    r = ok(s.run("phase.list", {}))
    assert r["elements"]["following"] == 3 and {p["name"]: p["follows_demolished"] for p in r["phases"]}[P1] == 2
    s.close()


def test_3_따르는_문이_없으면_phase_list_응답은_이전과_같다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WD, "axis": [0, 0, 6000, 0], **WALL}))
    door(s, DD, WD)
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [DD], "created": P0}))                           # 문에 자기 속성: 따르는 문이 없다
    r = ok(s.run("phase.list", {}))
    assert "following" not in r["elements"] and all("follows_created" not in p and "follows_demolished" not in p for p in r["phases"])
    assert set(r["elements"]) == {"phaseable", "marked_created", "first_phase_implicit", "unknown_names"}
    assert set(r["phases"][0]) == {"index", "name", "created", "demolished", "views", "first", "last"}
    ok(s.run("phase.set", {"ids": [DD], "clear": True}))
    assert ok(s.run("phase.list", {}))["elements"]["following"] == 1
    s.close()


def test_3_dopt_list_는_자기_소속만_세고_따르는_문은_별도_키다(tmp_path):
    s = mk_opt(tmp_path / "a.dobim")
    r = ok(s.run("dopt.list", {}))
    st = r["sets"][0]
    opt = {o["name"]: o for o in st["options"]}
    assert (opt[A]["elements"], opt[B]["elements"]) == (1, 1)                        # 자기 소속: DBOWN(A안)·WB(B안)
    assert r["elements"]["in_options"] == 2 and r["elements"]["following"] == 1      # DBFOL 이 B안 호스트 WB 를 따른다
    assert (opt[A]["follows"], opt[B]["follows"], st["follows"]) == (0, 1, 1)
    ok(s.run("dopt.unassign", {"ids": [DBOWN]}))
    r = ok(s.run("dopt.list", {}))
    assert r["elements"]["following"] == 2 and {o["name"]: o["follows"] for o in r["sets"][0]["options"]} == {A: 0, B: 2}
    s.close()


def test_3_따르는_문이_없으면_dopt_list_응답은_이전과_같다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WB, "axis": [0, 0, 6000, 0], **WALL}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    door(s, DBFOL, WB)
    ok(s.run("dopt.assign", {"ids": [DBFOL], "set": SET, "option": B, "hosted": False}))   # 문에도 자기 소속: 따르는 문이 없다
    r = ok(s.run("dopt.list", {}))
    assert set(r["elements"]) == {"in_options", "unknown_names"}
    assert all("follows" not in x for x in r["sets"]) and all("follows" not in o for x in r["sets"] for o in x["options"])
    s.close()


def test_3_옵션을_쓰지_않으면_dopt_list_는_빈_목록이다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    r = ok(s.run("dopt.list", {}))
    assert r["sets"] == [] and set(r["elements"]) == {"in_options", "unknown_names"}
    s.close()


# ================================================================ 4. 증분 == 전체
def test_4_증분_그래프와_전체_계산이_같다(tmp_path):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    s = mk_phase(tmp_path / "a.dobim")
    shown(s)
    ok(s.run("phase.set", {"ids": [DX, DY], "clear": True}))
    ok(s.run("history.undo", {}))
    ok(s.run("phase.set", {"ids": [DY], "clear": True}))
    ok(s.run("phase.set", {"ids": [DY], "created": P2}))                            # 다시 자기 속성
    ok(s.run("history.undo", {}))
    s.eng.sync()
    r = RefGraph(_Inputs(s.eng))
    assert s.eng.g.q(PHV.phase_followers) == r.q(PHV.phase_followers) and s.eng.g.q(PHV.phase_eff) == r.q(PHV.phase_eff)
    assert s.eng.g.q(VG.shown_scene, VP) == r.q(VG.shown_scene, VP)
    o = mk_opt(tmp_path / "b.dobim")
    ok(o.run("dopt.unassign", {"ids": [DBOWN]}))
    o.eng.sync()
    r = RefGraph(_Inputs(o.eng))
    assert o.eng.g.q(OPV.option_followers) == r.q(OPV.option_followers) == {DBOWN: WB, DBFOL: WB}
    s.close()
    o.close()
