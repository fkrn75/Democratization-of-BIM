# SPDX-License-Identifier: MPL-2.0
"""W2 여든네 번째 PR(간섭 검토·치수 구속의 위상·옵션 반영, baseline.md 143절).

위상(신축·기존·철거)과 디자인 옵션은 그림·일람표·실 경계에는 반영됐지만 간섭 검토(clash.*)는 옵션만 알고 위상을 몰랐다: 철거된 벽과 같은 자리의 새 벽이 간섭으로 잡혔다.
1. 간섭 검토의 위상(기능 1): 재현 / 기본 규칙(어느 위상 끝에도 함께 남지 않는 쌍을 뺀다) / phase 인자(그 위상 끝의 구성) / 옵션과 함께 / 내보내기·비교 / 하위호환
2. 치수 구속(기능 2): 철거·다른 옵션 요소에 걸린 구속의 현재 동작을 고정한다(위상·옵션과 무관하게 지킨다)
3. 기둥 편집 뒤 낡은 실 안내(기능 3, 142.2 의 넓힘)
합성 데이터만 쓴다."""
import json

import pytest

import kit
from dobim_core import fixture as F
from dobim_core import schedopt as SOP

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
SET, A, B = "로비 배치", "A안", "B안"
WE, WD, WN, WF, WM, WT = (kit.mkid("1", n) for n in (961, 962, 963, 964, 965, 966))   # 기존(속성 없음)·철거(신설에서)·신설·미래(추후에 신설)·가로지르는 주 모델 벽·임시(신설에서 짓고 헐린)
WALL = {"level": LV, "thickness": 200, "height": 3000}
COL1, COL2 = kit.mkid("1", 975), kit.mkid("1", 976)   # 기둥(기능 3)
MB_ = kit.mkid("1", 980)   # test_w2_space_separation 의 본관 아래 벽 MB
SAME = [0, 0, 4000, 0]            # 같은 자리 벽들
CROSS = [2000, -1500, 2000, 1500]  # 이 자리를 가로지르는 벽


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def P(*ids):
    return frozenset(ids)


def mk(path, phases=True, cross=False, walls=(WE, WD, WN, WF)):
    """위상 [기존, 신설, 추후]. 같은 자리(SAME)의 벽: WE 기존(속성 없음), WD 신설에서 철거, WN 신설에서 생성, WF 추후에서 생성. cross 면 가로지르는 주 모델 벽 WM(속성 없음)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w in walls:
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
    if cross:
        ok(s.run("wall.create", {"id": WM, "axis": CROSS, **WALL}))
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


def pairs(s, **kw):
    a = {"a": {"categories": ["walls"]}}
    a.update(kw)
    r = ok(s.run("clash.check", a))
    return {frozenset((p["a"]["id"], p["b"]["id"])) for p in r["pairs"]}, r


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_철거_벽과_같은_자리의_새_벽이_간섭으로_잡혔다(tmp_path):
    """위상을 몰랐을 때: 신설에서 철거되는 벽 WD 와 신설에서 짓는 같은 자리의 벽 WN 이 서로 겹쳐 간섭이 나왔다. 둘은 한 시점에 함께 서 있지 않다(거짓 양성)."""
    s = mk(tmp_path / "a.dobim", walls=(WD, WN))
    got, r = pairs(s)
    assert got == set() and r["count"] == 0, r                       # 이전: {WD-WN} 한 건
    assert r["skipped_by_phase"] == {"pairs": 1}                      # 후보에는 올랐으나 위상 때문에 뺀 쌍
    s.close()


def test_1_재현_모든_쌍을_위상_구분_없이_보던_때의_네_벽(tmp_path):
    """같은 자리의 벽 넷(기존 WE·철거 WD·신설 WN·미래 WF): 이전에는 여섯 쌍이 모두 간섭이었다. 지금은 함께 남는 위상이 있는 쌍만 간섭이다."""
    s = mk(tmp_path / "a.dobim")
    got, r = pairs(s)
    # WE(속성 없음) 는 모든 위상 끝에 남는다. WD 는 기존 끝까지, WN 은 신설·추후 끝, WF 는 추후 끝에 남는다.
    assert got == {P(WE, WD), P(WE, WN), P(WE, WF), P(WN, WF)}       # WD-WN·WD-WF 는 함께 남는 위상이 없다
    assert r["count"] == 4 and r["skipped_by_phase"] == {"pairs": 2}
    s.close()


def test_1_고정_같은_위상에_함께_남는_쌍은_이전처럼_간섭이다(tmp_path):
    """주 모델(속성 없는) 벽이 가로지르면 철거 벽·신설 벽 모두와 간섭이다(철거 벽은 기존 끝까지, 신설 벽은 신설 끝부터 남는다). 위상이 없던 때와 같다."""
    s = mk(tmp_path / "a.dobim", cross=True, walls=(WD, WN))
    got, _ = pairs(s)
    assert got == {P(WM, WD), P(WM, WN)}
    s.close()


# ---------------------------------------------------------------- 2. 기본 규칙(phase 생략)
def test_2_철거가_생성보다_앞서면_함께_있지_않다(tmp_path):
    """규약표: 두 요소의 '남는 위상 집합'(위상이 끝났을 때 기존·신설인 위상)이 겹치지 않으면 뺀다."""
    s = mk(tmp_path / "a.dobim")
    conflict = SOP.phase_clash(s.eng.g, None)[1]
    assert conflict(WD, WN) and conflict(WN, WD) and conflict(WD, WF)       # WD 는 기존 끝까지, WN 은 신설부터, WF 는 추후
    assert not conflict(WE, WD) and not conflict(WE, WN) and not conflict(WN, WF) and not conflict(WE, WF) and not conflict(WE, WE)
    s.close()


def test_2_세_위상에서_철거_위상이_뒤여도_그_앞_위상_끝에는_함께_남는다(tmp_path):
    """WD 를 추후에서 철거하면 기존·신설 끝까지 남아 신설에서 지은 WN 과 함께 남는다(간섭). 추후에서 지은 WF 와는 함께 남지 않는다."""
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.set", {"ids": [WD], "demolished": P2}))
    got, r = pairs(s)
    assert P(WD, WN) in got and P(WD, WF) not in got and r["skipped_by_phase"] == {"pairs": 1}
    s.close()


def test_2_임시_요소는_어느_위상_끝에도_남지_않아_간섭_쌍에서_빠진다(tmp_path):
    """신설에서 짓고 같은 위상에서 헐린 임시 벽은 면적·실 경계와 같이 어느 위상 끝에도 남지 않는다: 쌍에서 뺀다(공사 중 가설물)."""
    s = mk(tmp_path / "a.dobim", walls=(WE,))
    ok(s.run("wall.create", {"id": WT, "axis": SAME, **WALL}))
    ok(s.run("phase.set", {"ids": [WT], "created": P1, "demolished": P1}))
    got, r = pairs(s)
    assert got == set() and r["skipped_by_phase"] == {"pairs": 1}
    s.close()


def test_2_위상_속성을_바꾸면_다음_검사가_따라간다(tmp_path):
    s = mk(tmp_path / "a.dobim", walls=(WD, WN))
    assert pairs(s)[0] == set()
    ok(s.run("phase.set", {"ids": [WD], "clear": True}))               # 철거 표시를 지우면 둘 다 기존·신설 끝에 함께 남는다
    assert pairs(s)[0] == {P(WD, WN)}
    ok(s.run("history.undo", {}))
    assert pairs(s)[0] == set()
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)   # 증분 == 전체
    s.close()


def test_2_문과_창은_호스트_벽의_위상을_따라_판정한다(tmp_path):
    """호스트 벽에 속성이 있고 자기 속성이 없는 문은 호스트의 위상으로 판정한다(viewphase.phase_eff). 다른 벽과 같은 자리에 놓인 철거 벽의 문은 새 벽과 간섭이 아니다."""
    s = mk(tmp_path / "a.dobim", walls=(WD, WN))
    d = kit.mkid("2", 961)
    ok(s.run("door.place", {"id": d, "host": WD, "offset": 2000, "width": 900, "height": 2100}))
    ok(s.run("phase.set", {"ids": [d], "clear": True}))                        # 위상이 둘 이상이면 새 요소는 마지막 위상 생성 표시를 받으니 지워 호스트를 따르게 한다
    got, r = pairs(s, a={"categories": ["doors"]}, b={"categories": ["walls"]})
    assert P(d, WN) not in got and r["skipped_by_phase"] == {"pairs": 1}      # 문은 WD 와 같이 신설에서 철거되는 것으로 판정돼 신설 벽과 함께 남지 않는다
    ok(s.run("phase.set", {"ids": [d], "created": P1}))                        # 자기 속성이 있으면 자기 것: 신설 문은 신설 벽과 함께 남는다
    got, _ = pairs(s, a={"categories": ["doors"]}, b={"categories": ["walls"]})
    assert P(d, WN) in got
    s.close()


# ---------------------------------------------------------------- 3. phase 인자
def test_3_위상을_고르면_그_위상이_끝났을_때_남은_요소만_본다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got, r = pairs(s, phase=P0)                                         # 기존 끝: WE·WD (WN·WF 는 미래)
    assert got == {P(WE, WD)} and r["skipped_by_phase"] == {"phase": P0, "pairs": 0, "elements": 2}
    got, r = pairs(s, phase=P1)                                         # 신설 끝: WE·WN (WD 철거, WF 미래)
    assert got == {P(WE, WN)} and r["skipped_by_phase"] == {"phase": P1, "pairs": 0, "elements": 2}
    got, r = pairs(s, phase=P2)                                         # 추후 끝: WE·WN·WF (WD 는 이미 철거)
    assert got == {P(WE, WN), P(WE, WF), P(WN, WF)} and r["skipped_by_phase"]["elements"] == 1
    s.close()


def test_3_id_로_직접_준_요소는_묶음에서는_빼지_않고_쌍에서_뺀다(tmp_path):
    """옵션과 같은 규약: 일부러 지목한 요소를 조용히 빼지 않는다(elements 에 세지 않는다). 그 요소가 낀 쌍은 그 위상 끝에 함께 있지 않으면 뺀다(pairs 에 센다)."""
    s = mk(tmp_path / "a.dobim")
    got, r = pairs(s, a={"ids": [WD, WN]}, phase=P1)
    assert got == set() and r["skipped_by_phase"] == {"phase": P1, "pairs": 1, "elements": 0}
    got, r = pairs(s, a={"ids": [WD, WE]}, phase=P0)
    assert got == {P(WE, WD)}
    s.close()


def test_3_두_묶음과_종류_레벨_선택에도_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got, _ = pairs(s, a={"kinds": ["wall"], "level": LV}, b={"ids": [WE]}, phase=P1)
    assert got == {P(WE, WN)}
    got, _ = pairs(s, a={"ids": [WD]}, b={"categories": ["walls"]}, phase=P0)
    assert got == {P(WD, WE)}
    s.close()


def test_3_모르는_위상은_거절한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    e = err(s.run("clash.check", {"a": {"categories": ["walls"]}, "phase": "없는 위상"}), "PHASE_UNKNOWN")
    assert e["details"]["phases"] == [P0, P1, P2]
    args = {"path": "c.json", "a": {"categories": ["walls"]}, "phase": "없는 위상"}
    tok = s.run("clash.export", args)["error"]["details"]["confirm_token"]
    err(s.run("clash.export", args, confirm=tok), "PHASE_UNKNOWN")
    assert not (tmp_path / "c.json").exists()
    s.close()


def test_3_위상을_쓰지_않은_프로젝트에서_위상을_고르면_모두_남는다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False, walls=(WE, WN))
    got, r = pairs(s, phase="신설")                                     # 기본 위상 하나(이름 '신설')
    assert got == {P(WE, WN)} and r["skipped_by_phase"] == {"phase": "신설", "pairs": 0, "elements": 0}
    err(s.run("clash.check", {"a": {"categories": ["walls"]}, "phase": P0}), "PHASE_UNKNOWN")
    s.close()


# ---------------------------------------------------------------- 4. 옵션과 함께
def mk_opts(path):
    """같은 자리: 기존 WE, A안 WA(속성 없음), B안 WB(속성 없음). 위상 [기존, 신설]: WD 는 신설에서 철거, WN 은 신설에서 생성(옵션은 없다)."""
    s = mk(path, walls=(WE, WD, WN))
    WA, WB = kit.mkid("1", 971), kit.mkid("1", 972)
    for w in (WA, WB):
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
        ok(s.run("phase.set", {"ids": [w], "clear": True}))                  # 위상이 둘 이상이면 새 벽은 마지막 위상 생성 표시를 받으니 지워 첫 위상(기존)의 벽으로 둔다
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    return s, WA, WB


def test_4_고정_다른_옵션의_쌍은_빠지고_주_모델과_옵션_요소는_그대로_본다(tmp_path):
    """옵션 규약(125절)은 그대로다: 같은 세트의 다른 옵션 쌍(WA-WB)은 간섭이 아니고, 주 모델 요소와 옵션 요소(WE-WA)는 간섭이다."""
    s, WA, WB = mk_opts(tmp_path / "a.dobim")
    got, r = pairs(s, options="all")
    assert P(WA, WB) not in got and {P(WE, WA), P(WE, WB)} <= got
    assert r["design_options"]["excluded_pairs"] == 1
    s.close()


def test_4_옵션이_뺀_쌍과_위상이_뺀_쌍은_따로_센다(tmp_path):
    s, WA, WB = mk_opts(tmp_path / "a.dobim")
    _, r = pairs(s, options="all")
    assert r["design_options"]["excluded_pairs"] == 1 and r["skipped_by_phase"] == {"pairs": 1}   # WA-WB 는 옵션이, WD-WN 은 위상이 뺀다
    s.close()


def test_4_옵션과_위상은_함께_걸린다(tmp_path):
    s, WA, WB = mk_opts(tmp_path / "a.dobim")
    got, r = pairs(s, options={SET: B}, phase=P1)                       # B안 구성 + 신설 끝: WE·WN·WB (WD 철거, WA 는 구성 밖)
    assert got == {P(WE, WN), P(WE, WB), P(WN, WB)}
    assert r["design_options"]["choice"] == {SET: B} and r["skipped_by_phase"]["phase"] == P1
    s.close()


# ---------------------------------------------------------------- 5. 내보내기·비교
def test_5_내보내기는_정의에_위상을_싣고_비교가_같은_위상으로_다시_돈다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    args = {"path": "c.json", "a": {"categories": ["walls"]}, "phase": P1}
    r = s.run("clash.export", args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    r = ok(s.run("clash.export", args, confirm=r["error"]["details"]["confirm_token"]))
    assert r["count"] == 1 and r["skipped_by_phase"]["phase"] == P1
    doc = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    assert doc["definition"]["phase"] == P1 and doc["count"] == 1
    c = ok(s.run("clash.compare", {"before": "c.json"}))                 # 파일의 정의(phase 포함)로 다시 돈다: 달라진 것 없음
    assert c["new_count"] == 0 and c["resolved_count"] == 0 and c["unchanged_count"] == 1 and c["skipped_by_phase"]["phase"] == P1
    ok(s.run("wall.move", {"id": WN, "dy": 5000}))                       # WN 을 멀리 옮기면 신설 끝의 간섭이 해소된다
    c = ok(s.run("clash.compare", {"before": "c.json"}))
    assert c["resolved_count"] == 1 and c["new_count"] == 0
    s.close()


def test_5_위상을_주지_않은_내보내기_정의에는_phase_키가_없다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    args = {"path": "c.json", "a": {"categories": ["walls"]}}
    r = s.run("clash.export", args)
    ok(s.run("clash.export", args, confirm=r["error"]["details"]["confirm_token"]))
    doc = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    assert "phase" not in doc["definition"] and doc["count"] == 4
    s.close()


# ---------------------------------------------------------------- 6. 하위호환
def test_6_위상을_쓰지_않은_프로젝트의_응답은_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False, cross=True, walls=(WE, WN))
    got, r = pairs(s)
    assert got == {P(WE, WN), P(WM, WE), P(WM, WN)} and "skipped_by_phase" not in r and "design_options" not in r
    s.close()


def test_6_위상을_쓰지_않으면_위상_판정이_없다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False, walls=(WE, WN))
    assert SOP.phase_clash(s.eng.g, None)[1] is None
    assert SOP.phase_clash(s.eng.g, "신설")[:2] == (None, None)
    s.close()


def test_6_위상_목록만_늘고_위상_속성이_없는_프로젝트도_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False, walls=(WE, WN))
    ok(s.run("phase.add", {"name": "추후"}))
    got, r = pairs(s)
    assert got == {P(WE, WN)} and "skipped_by_phase" not in r
    s.close()


def test_6_새_명령은_없다(tmp_path):
    from dobim_core import registry
    assert len(registry.load()) == 448


# ---------------------------------------------------------------- 7. 치수 구속(기능 2): 현재 동작을 고정한다(위상·옵션과 무관하게 지킨다)
V1 = kit.mkid("4", 961)
DIM = kit.mkid("5", 961)
WO2, WN2 = (kit.mkid("1", n) for n in (967, 968))   # 철거 벽(신설에서)·신설 벽: 평행하고 3m 떨어졌다


def mk_dim(path, opts=False):
    """평행한 두 벽 WO2(y=0)·WN2(y=3000) 사이의 치수를 잠근 프로젝트. opts 면 두 벽이 같은 세트의 다른 옵션, 아니면 위상 [기존, 신설](WO2 는 신설에서 철거, WN2 는 신설에서 생성)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("view.create", {"id": V1, "name": "1F 평면", "type": "plan", "level": LV, "cut_height": 1200}))
    ok(s.run("wall.create", {"id": WO2, "axis": [0, 0, 4000, 0], **WALL}))
    ok(s.run("wall.create", {"id": WN2, "axis": [0, 3000, 4000, 3000], **WALL}))
    if opts:
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(s.run("dopt.assign", {"ids": [WO2], "set": SET, "option": A}))
        ok(s.run("dopt.assign", {"ids": [WN2], "set": SET, "option": B}))
    else:
        ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(s.run("phase.add", {"name": P1}))
        ok(s.run("phase.set", {"ids": [WO2], "demolished": P1}))
        ok(s.run("phase.set", {"ids": [WN2], "created": P1}))
    ok(s.run("annot.dim.create", {"id": DIM, "view": V1, "a": f"wall:{WO2}#axis", "b": f"wall:{WN2}#axis"}))
    ok(s.run("annot.dim.lock", {"id": DIM}))
    return s


def ax(s, w):
    return s.eng.st.el[w]["params"]["axis"]


def test_7_고정_새_벽을_옮기면_잠근_철거_벽이_따라_움직이고_경고가_알린다(tmp_path):
    """치수 구속은 요소 사이의 기하 관계라 위상과 무관하게 지킨다(잠근 거리를 조용히 깨지 않는다). 따라 움직인 요소는 경고에 id 로 나온다. 이 동작은 바뀌지 않았다."""
    s = mk_dim(tmp_path / "a.dobim")
    r = s.run("wall.move", {"id": WN2, "dx": 0, "dy": 500})
    assert r["ok"] and r["warnings"] == [f"치수 구속에 따라 1개 요소를 함께 옮겼다: wall:{WO2}(철거 {P1})"], r   # 85번째 PR(144절): 위상이 다른 벽에는 위상 표시가 붙는다
    assert ax(s, WO2) == [0.0, 500.0, 4000.0, 500.0] and ax(s, WN2) == [0.0, 3500.0, 4000.0, 3500.0]   # 철거 벽이 3000 간격을 지키며 따라갔다
    r = s.run("wall.move", {"id": WO2, "dx": 0, "dy": -200})                                             # 거꾸로 철거 벽을 옮기면 새 벽이 따라간다
    assert r["ok"] and ax(s, WN2) == [0.0, 3300.0, 4000.0, 3300.0]
    s.close()


def test_7_고정_다른_옵션의_벽에_걸린_구속도_지킨다(tmp_path):
    s = mk_dim(tmp_path / "a.dobim", opts=True)
    r = s.run("wall.move", {"id": WN2, "dx": 0, "dy": 500})
    assert r["ok"] and ax(s, WO2) == [0.0, 500.0, 4000.0, 500.0] and "치수 구속" in r["warnings"][0]
    s.close()


def test_7_고정_위상_옵션_속성을_바꾸는_것은_구속을_움직이지_않는다(tmp_path):
    """구속을 푸는 것은 요소의 기하(벽·통심선·참조 평면·레벨 높이)를 바꾼 편집뿐이다. 위상을 바꿔도 아무것도 따라 움직이지 않고, 구속은 그대로 남아 이후 편집에서 지켜진다."""
    s = mk_dim(tmp_path / "a.dobim")
    r = s.run("phase.set", {"ids": [WO2], "demolished": P0})
    assert r["ok"] and not any("치수 구속" in w for w in r.get("warnings", ())), r
    assert ax(s, WO2) == [0.0, 0.0, 4000.0, 0.0] and ax(s, WN2) == [0.0, 3000.0, 4000.0, 3000.0]
    ok(s.run("wall.move", {"id": WN2, "dx": 0, "dy": 100}))
    assert ax(s, WO2)[1] == 100.0
    c = ok(s.run("constraint.list", {}))
    assert [(x["kind"], x["status"]) for x in c["items"]] == [("lock", "ok")]
    s.close()


# ---------------------------------------------------------------- 8. 기둥 편집 뒤 낡은 실 안내(기능 3)
def _room_world(path, phases=False, islands=True):
    """본관 6000 x 4000(벽 넷, 안쪽 면 5800 x 3800 = 22.04 ㎡)의 실 하나. 기둥은 아직 없다."""
    from test_w2_space_separation import build, make_rooms
    s = build(path, phases=phases)
    r = make_rooms(s, **({} if islands else {"islands": False}))
    assert len(r["created"]) == 1
    return s


def _place_col(s, cid, pos, **kw):
    return s.run("family.place", {"id": cid, "family": "column.section", "type_values": {"section": "round", "width": 500, "depth": 500}, "level": LV, "position": list(pos), **kw})


def _col_warn(r):
    return [w for w in r.get("warnings", ()) if "섬 구멍(기둥)" in w]


def _area(s):
    from test_w2_space_separation import areas
    return areas(s)[0]


def test_8_재현_기둥을_놓거나_옮기거나_지워도_낡은_실_안내가_없었다(tmp_path):
    """벽에서 만든 실의 섬 구멍은 기둥으로도 정해진다(space.from_walls·space.rebound 가 방 안에 선 기둥을 구멍으로 뺀다). 이전에는 벽 편집만 안내했다(142.12)."""
    s = _room_world(tmp_path / "a.dobim")
    a0 = _area(s)
    r = _place_col(s, COL1, (3000, 2000))
    assert r["ok"] and _col_warn(r), r                                   # 이전: 경고 없음
    from test_w2_space_separation import rebound
    assert _area(s) == a0                                                # 자동으로 다시 계산하지 않는다
    rebound(s, level=LV)
    assert _area(s) < a0
    s.close()



def test_8_옮기면_안내하고_안내한_명령으로_구멍이_고쳐진다(tmp_path):
    from test_w2_space_separation import rebound
    s = _room_world(tmp_path / "a.dobim")
    ok(_place_col(s, COL1, (3000, 2000)))
    rebound(s, level=LV)
    holed = _area(s)
    r = s.run("family.set", {"id": COL1, "position": [1000, 1000]})      # 방 안에서 다른 자리로
    w = _col_warn(r)
    assert len(w) == 1 and f"space.rebound {{level: {LV}}}" in w[0] and "이 기둥과" in w[0] and "fill" not in w[0], w
    assert _area(s) == holed                                             # 안내만 한다
    r2 = rebound(s, level=LV)                                            # 안내한 명령
    assert r2["changed_count"] == 1 and _area(s) == holed                # 구멍의 위치만 바뀌어 면적은 같다
    from test_w2_space_separation import check
    assert [i for it in check(s, checks=["space_stale"])["items"] for i in it["ids"]] == []
    s.close()


def test_8_지우면_지운_기둥으로_알리고_구멍이_없어진다(tmp_path):
    from test_w2_space_separation import rebound
    s = _room_world(tmp_path / "a.dobim")
    ok(_place_col(s, COL1, (3000, 2000)))
    rebound(s, level=LV)
    holed = _area(s)
    r = s.run("element.delete", {"id": COL1})
    w = _col_warn(r)
    assert len(w) == 1 and "지운 기둥과" in w[0]
    rebound(s, level=LV)
    assert _area(s) > holed and _area(s) == 22.04
    s.close()


def test_8_복사와_회전도_알린다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    ok(_place_col(s, COL1, (3000, 2000)))
    r = s.run("element.copy", {"ids": [COL1], "dx": 0, "dy": 800})
    assert len(_col_warn(r)) == 1
    r = s.run("family.set", {"id": COL1, "rotation": 30})
    assert len(_col_warn(r)) == 1
    s.close()


def test_8_방_밖의_기둥과_윤곽이_같은_편집은_알리지_않는다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    r = _place_col(s, COL2, (9000, 9000))                                # 방 밖
    assert r["ok"] and not _col_warn(r)
    ok(_place_col(s, COL1, (3000, 2000)))
    r = s.run("family.set", {"id": COL1, "elevation": 100})              # 놓인 점·회전·타입이 그대로(밑 높이만): 바닥 윤곽이 같다
    assert r["ok"] and not _col_warn(r), r
    r = s.run("family.set", {"id": COL1, "name": "기둥 가"})
    assert r["ok"] and not _col_warn(r)
    s.close()


def test_8_섬을_구멍으로_빼지_않은_실은_기둥_편집에_낡지_않는다(tmp_path):
    s = _room_world(tmp_path / "a.dobim", islands=False)
    r = _place_col(s, COL1, (3000, 2000))
    assert r["ok"] and not _col_warn(r), r
    s.close()


def test_8_벽과_기둥을_함께_편집하면_한_줄이고_레벨로_부른다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    ok(_place_col(s, COL1, (3000, 2000)))
    r = s.run("element.copy", {"ids": [COL1, MB_], "dx": 0, "dy": 500})
    w = [x for x in r.get("warnings", ()) if "space.rebound" in x]
    assert len(w) == 1 and f"{{level: {LV}, fill: true}}" in w[0] and "편집한 벽·기둥 2개" in w[0], w
    s.close()



def test_8_위상을_바꾸면_기둥도_알린다(tmp_path):
    from test_w2_space_separation import rebound
    s = _room_world(tmp_path / "a.dobim", phases=True)
    ok(_place_col(s, COL1, (3000, 2000)))
    rebound(s, level=LV)
    holed = _area(s)
    r = s.run("phase.set", {"ids": [COL1], "demolished": P1})            # 신설에서 철거(그 위상이 끝나면 남지 않아 구멍이 아니다)
    assert len(_col_warn(r)) == 1, r
    rebound(s, level=LV)
    assert _area(s) > holed
    s.close()


def test_8_실이_없는_프로젝트와_기둥이_없는_프로젝트의_응답은_이전과_같다(tmp_path):
    from test_w2_space_separation import build
    s = build(tmp_path / "a.dobim")                                      # 실이 없다
    r = _place_col(s, COL1, (3000, 2000))
    assert r["ok"] and not r.get("warnings"), r
    s.close()


def test_8_벽_편집_안내_문구는_그대로다(tmp_path):
    """기둥을 넓혀도 벽만 편집한 경우의 문구는 142절과 같다."""
    s = _room_world(tmp_path / "a.dobim")
    r = s.run("wall.move", {"id": MB_, "dx": 0, "dy": 300})
    w = [x for x in r.get("warnings", ()) if "space.rebound" in x]
    assert w == [f"같은 레벨의 벽에서 만든 실 1개가 이 벽과 닿아 경계가 낡았을 수 있다(자동으로 다시 계산하지 않는다): space.rebound {{ids: [{MB_}], fill: true}} 로 고치고 갈라진 영역에 실을 만든다"], w
    s.close()