# SPDX-License-Identifier: MPL-2.0
"""W2 일흔여섯 번째 PR 기능 1(위상 순서 바꾸기·끼우기·합치기: phase.move·phase.add before/after·phase.delete into, baseline.md 135절).

위상 목록의 순서가 위상의 순서인데(앞이 먼저) 지금까지는 맨 뒤에 더하는 길뿐이었다: 표시 없는 요소가 "첫 위상"이라는 규칙(119.2) 때문에 순서를 바꾸면 그 요소가 따라 옮겨 가기 때문이다.
이번에 첫 위상이 바뀔 때 표시 없는 요소에 지금의 첫 위상 이름을 새겨 그 규칙을 지킨다.
1. 재현: 순서 바꾸기·끼우기·합치기가 없다(main 에서 이 파일 전체가 실패한다)  2. 끼우기·옮기기: 요소의 (생성, 철거) 위상 이름은 그대로 — 순서만 바뀐다
3. 첫 위상이 바뀔 때 표시 없는 요소에 이름을 새긴다(문·창은 호스트를 따르므로 건너뛴다)  4. 철거가 생성보다 앞서게 되는 요소: 거절 · clamp
5. 합치기(이웃 위상으로만): 요소·뷰·템플릿·새 요소 기준이 옮겨진다  6. 참조하는 곳(뷰·일람표·실 경계·새 요소 기준·위상 필터)의 일관성
7. 실행 취소 한 번·dry_run·증분 == 전체  8. 저장·IFC4·IFC2X3 검증·가져오기 왕복·하위호환
합성 데이터만 쓴다."""
import sys

import pytest

import kit
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import viewphase as PHV
from dobim_core import viewvg as VG

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
W0, WN, WD, WT, WH, WF = (kit.mkid("1", n) for n in (971, 972, 973, 974, 975, 976))     # 표시 없음(첫 위상) · 신설 · 기존에서 짓고 신설에서 철거 · 신설에서 짓고 추후에서 철거 · 철거만 있음 · 추후에서 짓는다
D0, DD, DN = (kit.mkid("2", n) for n in (971, 972, 973))                                 # W0 의 문(속성 없음) · WD 의 문(속성 없음) · WN 의 문(자기 속성)
FREE = kit.mkid("3", 971)                                                                  # 호스트 없이 서는 인스턴스(속성 없음)
VP, VE, VT = kit.mkid("4", 971), kit.mkid("4", 972), kit.mkid("4", 973)                   # 평면(신설) · 입면(위상 없음: 마지막 위상을 따른다) · 뷰 템플릿(추후)
ELEMS = (W0, WN, WD, WT, WH, WF, D0, DD, DN, FREE)
WALL = {"level": LV, "thickness": 200, "height": 3000}


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def mk(path, phases=True):
    """위상 [기존, 신설, 추후]. W0 는 위상 속성이 없다(첫 위상)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, y in ((W0, 0), (WN, 4000), (WD, 8000), (WT, 12000), (WH, 16000), (WF, 20000)):
        ok(s.run("wall.create", {"id": w, "axis": [0, y, 9000, y], **WALL}))
    for d, w in ((D0, W0), (DD, WD), (DN, WN)):
        ok(s.run("door.place", {"id": d, "host": w, "offset": 2000, "width": 900, "height": 2100}))
    ok(s.run("family.place", {"id": FREE, "family": "column.section", "type_values": {"section": "round", "width": 500, "depth": 500}, "level": LV, "position": [2000, 24000]}))
    if phases:
        ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(s.run("phase.add", {"name": P1}))
        ok(s.run("phase.add", {"name": P2}))
        ok(s.run("phase.set", {"ids": [WN, DN], "created": P1}))
        ok(s.run("phase.set", {"ids": [WD], "created": P0, "demolished": P1}))
        ok(s.run("phase.set", {"ids": [WT], "created": P1, "demolished": P2}))
        ok(s.run("phase.set", {"ids": [WH], "demolished": P1}))
        ok(s.run("phase.set", {"ids": [WF], "created": P2}))
        ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
        ok(s.run("view.create", {"id": VE, "name": "북측", "type": "elevation", "dir": "N", "scale": 100}))
        ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "all"}))
        ok(s.run("view.phase.set", {"id": VE, "filter": "existing_new"}))                  # 위상 이름이 없다 = 마지막 위상
        ok(s.run("view.template.create", {"id": VT, "name": "추후 템플릿"}))
        ok(s.run("view.phase.set", {"id": VT, "phase": P2, "filter": "all"}))
    s.eng.sync()
    return s


def names(s):
    return [p["name"] for p in ok(s.run("phase.list", {}))["phases"]]


def eff(s):
    """요소별 실효 (생성 위상 이름, 철거 위상 이름): 생성 위상이 없으면 그때의 첫 위상. 순서만 바뀌는 편집은 이 표를 바꾸지 않는다."""
    s.eng.sync()
    ns = PH.names_of(PH.row_params(s.eng.st))
    pm = s.eng.g.q(PHV.phase_eff)
    out = {}
    for e in ELEMS:
        c, d = pm.get(e, (None, None))
        out[e] = (c if c in ns else ns[0], d if d in ns else None)
    return out


def statuses(s, view=VP, ids=ELEMS):
    r = ok(s.run("phase.status", {"view": view, "ids": list(ids)}))
    return {it["id"]: (it["status"], it["shown"]) for it in r["items"]}


def raw(s):
    """요소별 자기 위상 속성(없으면 None)."""
    return {e: s.eng.ifc.get_psets(e).get(PH.PSET) for e in ELEMS}


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


# ================================================================ 1. 재현
def test_1_재현_순서를_바꾸는_명령이_없고_첫_위상은_지울_수_없다(tmp_path):
    """main 에서도 같다: 위상은 맨 뒤에 더하는 길뿐이고 phase.move 는 없다. 지울 때는 쓰는 곳이 있으면 거절한다(합치는 길이 없다)."""
    s = mk(tmp_path / "a.dobim")
    assert names(s) == [P0, P1, P2]
    err(s.run("phase.delete", {"name": P0}), "PHASE_IN_USE")                          # 첫 위상
    err(s.run("phase.delete", {"name": P1}), "PHASE_IN_USE")                          # 쓰는 요소가 있다
    assert names(s) == [P0, P1, P2]
    s.close()


# ================================================================ 2. 끼우기·옮기기
def test_2_위상_사이에_끼우면_요소의_위상_이름은_그대로다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    e0, st0 = eff(s), statuses(s)
    r = ok(s.run("phase.add", {"name": "중간", "after": P0}))
    assert r["index"] == 1 and r["phases"] == [P0, "중간", P1, P2] and "stamped" not in r      # 첫 위상이 그대로라 새길 것이 없다
    assert names(s) == [P0, "중간", P1, P2] and eff(s) == e0
    assert statuses(s) == st0                                                           # 뷰 위상은 이름이라 같은 위상을 가리킨다
    r = ok(s.run("phase.add", {"name": "직전", "before": P2}))
    assert r["index"] == 3 and names(s) == [P0, "중간", P1, "직전", P2]
    assert eff(s) == e0 and statuses(s) == st0
    s.close()


def test_2_맨_뒤에_더하던_이전_동작은_그대로다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.add", {"name": "끝"}))
    assert r == {"name": "끝", "index": 3, "phases": [P0, P1, P2, "끝"]}                # 응답 키까지 이전과 같다
    err(s.run("phase.add", {"name": "x", "before": P0, "after": P1}), "SCHEMA_INVALID")
    err(s.run("phase.add", {"name": "x", "before": "없음"}), "PHASE_UNKNOWN")
    s.close()


def test_2_가운데_위상을_옮기면_순서만_바뀌고_이름은_그대로다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    e0 = eff(s)
    r = ok(s.run("phase.move", {"name": P2, "before": P1, "conflicts": "clamp"}))      # 추후를 신설 앞으로: 신설에서 짓고 추후에서 철거하는 WT 가 모순이 된다
    assert r["changed"] and r["phases"] == [P0, P2, P1] and r["index"] == 1 and r["stamped"] == 0
    assert r["conflicts"] == 1 and r["clamped"] == [WT]
    assert names(s) == [P0, P2, P1]
    e1 = eff(s)
    assert {k: v for k, v in e1.items() if k != WT} == {k: v for k, v in e0.items() if k != WT}
    assert e0[WT] == (P1, P2) and e1[WT] == (P1, P1)                                    # 철거 위상을 생성 위상으로 당긴다(임시 요소)
    s.close()


def test_2_move_는_before_after_index_로_위치를_정하고_제자리면_아무것도_안_바꾼다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False)
    for n in (P0, P1, P2, "넷"):                                                         # 위상이 하나(기본)일 때도 추가는 된다
        if n != P0:
            ok(s.run("phase.add", {"name": n}))
        else:
            ok(s.run("phase.rename", {"name": "신설", "new_name": n}))
    assert names(s) == [P0, P1, P2, "넷"]
    ok(s.run("phase.move", {"name": "넷", "index": 1}))
    assert names(s) == [P0, "넷", P1, P2]
    ok(s.run("phase.move", {"name": P0, "after": P2}))
    assert names(s) == ["넷", P1, P2, P0]
    ok(s.run("phase.move", {"name": P1, "before": "넷"}))
    assert names(s) == [P1, "넷", P2, P0]
    h, rev = hashes(s), s.eng.rev
    r = ok(s.run("phase.move", {"name": P2, "after": "넷"}))                              # 이미 그 자리
    assert r["changed"] is False and hashes(s) == h and s.eng.rev == rev
    for args in ({"name": P1}, {"name": P1, "before": P2, "after": "넷"}, {"name": P1, "before": P1}, {"name": P1, "index": -1}, {"name": P1, "index": 4}, {"name": P1, "conflicts": "x", "index": 0}):
        assert not s.run("phase.move", args)["ok"], args
    err(s.run("phase.move", {"name": "없음", "index": 0}), "PHASE_UNKNOWN")
    err(s.run("phase.move", {"name": P1, "before": "없음"}), "PHASE_UNKNOWN")
    assert hashes(s) == h
    s.close()


def test_2_위상이_하나뿐이면_옮길_수_없다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False)
    h, rev = hashes(s), s.eng.rev
    r = ok(s.run("phase.move", {"name": "신설", "index": 0}))                            # 제자리라 바뀌는 것이 없다
    assert r["changed"] is False and hashes(s) == h and s.eng.rev == rev and s.eng.st.ph == set()   # 위상 행이 생기지 않는다
    err(s.run("phase.move", {"name": "신설", "index": 1}), "CONSTRAINT")                  # 번호가 위상 개수를 넘는다
    s.close()


# ================================================================ 3. 첫 위상이 바뀔 때 표시 없는 요소에 이름을 새긴다
def test_3_첫_위상_앞에_끼우면_표시_없는_요소에_지금의_첫_위상_이름이_새겨져_그림이_그대로다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    e0, st0 = eff(s), statuses(s)
    ve0 = statuses(s, VE)
    assert raw(s)[W0] is None and raw(s)[FREE] is None and raw(s)[WH] == {PH.P_DEMOLISHED: P1}
    r = ok(s.run("phase.add", {"name": "공사 전", "before": P0}))
    assert r["index"] == 0 and r["phases"] == ["공사 전", P0, P1, P2]
    assert r["stamped"] == 3                                                            # W0 · WH(철거만 있다 = 생성 위상 없음) · FREE. 문 D0·DD 는 호스트를 따른다
    rw = raw(s)
    assert rw[W0] == {PH.P_CREATED: P0} and rw[FREE] == {PH.P_CREATED: P0} and rw[WH] == {PH.P_CREATED: P0, PH.P_DEMOLISHED: P1}
    assert rw[D0] is None and rw[DD] is None                                            # 호스트를 따르는 문은 건드리지 않는다
    assert eff(s) == e0 and statuses(s) == st0                                          # 모든 요소의 이름·판정이 그대로
    assert statuses(s, VE) == ve0                                                       # 위상 이름이 없는 뷰(마지막 위상)도 그대로
    s.close()


def test_3_첫_위상을_옮기면_이름이_새겨져_요소의_소속은_그대로이고_순서만_바뀐다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    e0 = eff(s)
    r = ok(s.run("phase.move", {"name": P0, "after": P1, "conflicts": "clamp"}))        # 기존을 신설 뒤로: 기존에서 짓고 신설에서 철거하는 WD 가 모순이 된다
    assert r["phases"] == [P1, P0, P2] and r["stamped"] == 3 and r["conflicts"] == 2 and sorted(r["clamped"]) == sorted([WD, WH])
    e1 = eff(s)
    assert {k: v for k, v in e1.items() if k not in (WD, WH, DD)} == {k: v for k, v in e0.items() if k not in (WD, WH, DD)}   # DD 는 호스트 WD 를 따른다
    assert e1[W0] == (P0, None) and e1[D0] == (P0, None)                                 # 표시 없던 W0 는 여전히 기존에서 지었다(새 첫 위상 신설이 아니다)
    assert e1[WD] == (P0, P0) and e1[WH] == (P0, P0) and e1[DD] == (P0, P0)
    s.close()


def test_3_첫_위상이_안_바뀌면_새기지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    before = raw(s)
    err(s.run("phase.move", {"name": P2, "after": P0}), "PHASE_ORDER")                  # WT(신설→추후)가 모순이 되어 거절: 아무것도 새기지 않는다
    assert raw(s) == before
    r = ok(s.run("phase.move", {"name": P2, "after": P0, "conflicts": "clamp"}))
    assert r["phases"] == [P0, P2, P1] and r["stamped"] == 0 and r["conflicts"] == 1 and r["clamped"] == [WT]
    after = raw(s)
    assert {e: v for e, v in after.items() if e != WT} == {e: v for e, v in before.items() if e != WT}   # 첫 위상이 그대로라 표시 없는 요소는 그대로 표시가 없다
    assert after[W0] is None and after[WT] == {PH.P_CREATED: P1, PH.P_DEMOLISHED: P1}
    s.close()


def test_3_위상이_하나뿐인_프로젝트에서_앞에_끼우면_모든_요소가_이름을_받고_되돌리면_행도_사라진다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False)
    h0 = hashes(s)
    r = ok(s.run("phase.add", {"name": "공사 전", "before": "신설"}))
    assert r["phases"] == ["공사 전", "신설"] and r["stamped"] == 7                       # 벽 6 + 인스턴스 1, 문 D0·DD·DN 은 호스트를 따른다
    assert all(v == {PH.P_CREATED: "신설"} for e, v in raw(s).items() if e not in (D0, DD, DN))
    ok(s.run("history.undo", {}))
    assert hashes(s) == h0 and s.eng.st.ph == set()                                     # 위상을 쓰지 않은 프로젝트와 같다
    s.close()


# ================================================================ 4. 철거가 생성보다 앞서게 되는 요소
def test_4_모순이_생기면_거절하고_아무것도_바꾸지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h, rev = hashes(s), s.eng.rev
    e = err(s.run("phase.move", {"name": P1, "before": P0}), "PHASE_ORDER")             # WD(기존→신설) · 신설 첫 위상: WH(생성 없음 = 기존)도 모순
    assert e["details"]["conflicts"] == 2 and {x["element"] for x in e["details"]["sample"]} == {WD, WH}
    assert "clamp" in e["hint"] and hashes(s) == h and s.eng.rev == rev and names(s) == [P0, P1, P2]
    s.close()


def test_4_clamp_는_철거_위상을_생성_위상으로_당겨_임시_요소로_만든다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.move", {"name": P1, "before": P0, "conflicts": "clamp"}))
    assert r["phases"] == [P1, P0, P2] and r["conflicts"] == 2 and sorted(r["clamped"]) == sorted([WD, WH]) and r["stamped"] == 3
    e = eff(s)
    assert e[WD] == (P0, P0) and e[WH] == (P0, P0)                                       # 생성 = 철거 = 기존: 같은 위상에서 짓고 헐린다
    st = ok(s.run("phase.status", {"view": VP, "ids": [WD, WH]}))                        # 뷰 위상 신설(이제 첫 위상): 기존은 아직 짓지 않았다
    assert {i["id"]: i["status"] for i in st["items"]} == {WD: "future", WH: "future"}
    ok(s.run("view.phase.set", {"id": VP, "phase": P0, "filter": "all"}))
    st = ok(s.run("phase.status", {"view": VP, "ids": [WD, WH]}))
    assert {i["id"]: i["status"] for i in st["items"]} == {WD: "temporary", WH: "temporary"}
    ok(s.run("history.undo", {}))                                                        # 실행 취소 한 번에 철거 위상·이름 새김·순서가 모두 돌아온다(위의 view.phase.set 이 아니라 이전 명령)
    ok(s.run("history.undo", {}))
    assert names(s) == [P0, P1, P2] and eff(s)[WD] == (P0, P1) and raw(s)[W0] is None
    s.close()


# ================================================================ 5. 합치기
def test_5_이웃으로_합치면_요소_뷰_템플릿이_이웃_위상으로_옮겨진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.work.set", {"phase": P2}))
    r = ok(s.run("phase.delete", {"name": P2, "into": P1}))                              # 추후를 신설로 합친다(앞 이웃)
    assert r["deleted"] == P2 and r["phases"] == [P0, P1] and r["merged_into"] == P1
    assert r["moved"] == {"created": 1, "demolished": 1, "views": 0, "templates": 1, "work": True}
    assert r["temporary"] == 1                                                           # WT: 신설에서 짓고 추후에서 철거 -> 신설에서 짓고 헐린다
    e = eff(s)
    assert e[WF] == (P1, None) and e[WT] == (P1, P1) and e[WN] == (P1, None) and e[WD] == (P0, P1)
    assert s.eng.st.el[VT]["params"]["phase"] == P1
    assert ok(s.run("phase.list", {}))["new"]["phase"] == P1                             # 새 요소 기준
    assert ok(s.run("phase.status", {"view": VE}))["phase"] == P1                        # 위상 이름이 없는 뷰는 마지막 위상
    s.close()


def test_5_뒤_이웃으로_합치면_표시_없는_요소는_새_첫_위상에_속한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("phase.delete", {"name": P0, "into": P1}))                              # 첫 위상 기존을 신설로 합친다
    assert r["phases"] == [P1, P2] and r["moved"]["created"] == 1 and r["moved"]["demolished"] == 0
    e = eff(s)
    assert e[W0] == (P1, None) and e[FREE] == (P1, None) and e[WD] == (P1, P1) and e[WH] == (P1, P1)   # WD: 기존→신설 이던 것, WH: 생성 없음(기존) → 신설 철거
    assert r["temporary"] == 2
    assert raw(s)[W0] is None                                                            # 표시 없는 요소는 그대로(새 첫 위상 = 신설)
    s.close()


def test_5_이웃이_아닌_위상으로는_합칠_수_없고_into_없이는_이전_규칙이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h = hashes(s)
    e = err(s.run("phase.delete", {"name": P0, "into": P2}), "CONSTRAINT")
    assert e["details"]["neighbors"] == [P1] and "phase.move" in e["hint"]
    err(s.run("phase.delete", {"name": P1, "into": P1}), "CONSTRAINT")
    err(s.run("phase.delete", {"name": P1, "into": "없음"}), "PHASE_UNKNOWN")
    err(s.run("phase.delete", {"name": "없음", "into": P1}), "PHASE_UNKNOWN")
    assert hashes(s) == h
    s.close()


def test_5_합쳐도_철거가_생성보다_앞서는_요소가_생기지_않는다(tmp_path):
    """이웃으로 옮기는 사상은 순서를 지켜(c <= d 이던 쌍이 c' <= d') 모순이 없다. 모든 이웃 합치기에서 모든 요소가 PHASE_ORDER 를 통과한다."""
    for victim, into in ((P0, P1), (P1, P0), (P1, P2), (P2, P1)):
        s = mk(tmp_path / f"{victim}-{into}.dobim")
        ok(s.run("phase.delete", {"name": victim, "into": into}))
        ns = names(s)
        for e, (c, d) in eff(s).items():
            assert d is None or ns.index(c) <= ns.index(d), (victim, into, e, c, d)
        s.close()


def test_5_합치기는_실행_취소_한_번에_돌아온다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h = hashes(s)
    ok(s.run("phase.delete", {"name": P1, "into": P0}))
    assert hashes(s) != h
    ok(s.run("history.undo", {}))
    assert hashes(s) == h and names(s) == [P0, P1, P2]
    ok(s.run("history.redo", {}))
    assert names(s) == [P0, P2]
    s.close()


# ================================================================ 6. 참조하는 곳의 일관성
def test_6_뷰_위상_일람표_위상_인자_새_요소_기준이_순서_변경_뒤에도_이름으로_따라온다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.work.set", {"phase": P1}))
    ok(s.run("phase.move", {"name": P0, "after": P2, "conflicts": "clamp"}))              # [신설, 추후, 기존]
    assert names(s) == [P1, P2, P0]
    assert s.eng.st.el[VP]["params"]["phase"] == P1 and s.eng.st.el[VT]["params"]["phase"] == P2
    assert ok(s.run("phase.status", {"view": VP}))["phase"] == P1 and ok(s.run("phase.status", {"view": VE}))["phase"] == P0   # 위상 이름이 없는 뷰는 새 마지막 위상
    assert ok(s.run("phase.list", {}))["new"] == {"phase": P1, "source": "phase", "view": None}
    s.eng.sync()
    new_wall = kit.mkid("1", 979)
    ok(s.run("wall.create", {"id": new_wall, "axis": [0, 30000, 9000, 30000], **WALL}))   # 새 요소 기준 신설 = 이제 첫 위상이라 표시가 없다
    assert s.eng.ifc.get_psets(new_wall).get(PH.PSET) is None
    ok(s.run("phase.work.set", {"phase": P0}))
    nw2 = kit.mkid("1", 978)
    ok(s.run("wall.create", {"id": nw2, "axis": [0, 31000, 9000, 31000], **WALL}))
    assert s.eng.ifc.get_psets(nw2).get(PH.PSET) == {PH.P_CREATED: P0}
    r = ok(s.run("schedule.table", {"category": "walls", "fields": ["id", "phase_status"], "phase": P2, "phase_filter": "existing_new"}))   # 일람표 phase 인자도 이름
    assert r["design_options"]["phase"] == {"phase": P2, "filter": "existing_new"}
    s.close()


def test_6_위상_필터와_그래픽_설정은_상태별이라_순서와_무관하다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.filter.set", {"name": "검토", "shows": {"existing": "hide", "new": "override"}}))
    ok(s.run("phase.graphic.set", {"status": "existing", "color": "#3366aa"}))
    lst = ok(s.run("phase.list", {}))
    ok(s.run("phase.add", {"name": "앞", "before": P0}))
    ok(s.run("phase.move", {"name": "앞", "index": 2}))
    after = ok(s.run("phase.list", {}))
    assert after["filters"] == lst["filters"] and after["graphics"] == lst["graphics"]
    p = PH.row_params(s.eng.st)
    assert p["names"] == [P0, P1, "앞", P2] and p["filters"][0]["name"] == "검토" and p["graphics"]["existing"]["color"] == "#3366aa"   # 순서를 바꿔도 사용자 설정이 남는다
    s.close()


LV2 = kit.mkid("0", 971)
RM = {k: kit.mkid("1", 940 + i) for i, k in enumerate("bruls")}   # 아래·오른·위·왼 + 칸막이(shared 가 아니라 이 파일의 id)


def test_6_실_경계는_순서_변경_뒤에_낡음으로_알려지고_다시_계산하면_새_순서를_따른다(tmp_path):
    """실(벽에서 만든 공간)의 경계는 그 실의 생성 위상이 끝났을 때 남은 벽으로 모은다. 순서를 바꾸면 그 기준이 달라져 저장된 경계가 낡는다(133.2: 자동 재계산은 하지 않고 model.check 가 알린다)."""
    s = kit.Session(tmp_path / "r.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ax = {"b": [0, 0, 6000, 0], "r": [6000, 0, 6000, 4000], "u": [6000, 4000, 0, 4000], "l": [0, 4000, 0, 0], "s": [2000, 0, 2000, 4000]}
    for k, a in ax.items():
        ok(s.run("wall.create", {"id": RM[k], "axis": a, **WALL}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.set", {"ids": [RM["s"]], "created": P1}))                              # 칸막이는 신설에서 짓는다
    ok(s.run("phase.work.set", {"phase": P0}))
    made = ok(s.run("space.from_walls", {"level": LV, "all": True}))["created"]            # 기존이 끝났을 때: 칸막이 없음 -> 방 하나
    assert len(made) == 1
    s.eng.sync()
    chk = lambda: ok(s.run("model.check", {"checks": ["space_stale"]}))["counts"]["space_stale"]   # noqa: E731
    assert chk() == 0
    ok(s.run("phase.move", {"name": P1, "before": P0}))                                    # [신설, 기존]: 칸막이(신설)가 기존보다 먼저 지어진다
    assert chk() == 1                                                                       # 저장된 경계는 그대로이고(자동 재계산 없음) 낡음으로 알린다
    r = ok(s.run("space.rebound", {}))
    assert r["changed_count"] == 1
    assert chk() == 0
    ok(s.run("history.undo", {}))                                                           # rebound 만 되돌려도 낡음, 순서까지 되돌리면 다시 맞는다
    assert chk() == 1
    ok(s.run("history.undo", {}))
    assert chk() == 0
    s.close()


# ================================================================ 7. 실행 취소·dry_run·증분
def test_7_dry_run_은_같은_응답을_내고_아무것도_바꾸지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    h = hashes(s)
    for name, args in (("phase.move", {"name": P0, "after": P1, "conflicts": "clamp"}), ("phase.add", {"name": "앞", "before": P0}), ("phase.delete", {"name": P2, "into": P1})):
        rev = s.eng.rev
        r = s.run(name, args, dry_run=True)
        assert r["ok"] and r.get("dry_run") is True
        assert hashes(s) == h and s.eng.rev == rev
        real = ok(s.run(name, args))
        assert real == r["result"]
        ok(s.run("history.undo", {}))
        assert hashes(s) == h
    s.close()


def test_7_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    steps = (lambda: ok(s.run("phase.add", {"name": "앞", "before": P0})), lambda: ok(s.run("phase.move", {"name": P2, "after": P0, "conflicts": "clamp"})),
             lambda: ok(s.run("history.undo", {})), lambda: ok(s.run("phase.delete", {"name": P1, "into": P2})), lambda: ok(s.run("history.undo", {})))
    for st in steps:
        st()
        s.eng.sync()
        g, r = s.eng.g, ref(s)
        assert g.q(PHV.phase_eff) == PHV.phase_eff(r) and g.q(PHV.phase_names) == PHV.phase_names(r)
        for v in (VP, VE):
            assert g.q(VG.shown_scene, v) == VG.shown_scene(r, v)
    s.close()


def test_7_여러_명령을_한_배치로_묶어도_된다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = s.batch([{"command": "phase.add", "args": {"name": "앞", "before": P0}}, {"command": "phase.move", "args": {"name": "앞", "after": P1}}])
    assert r["ok"], r
    assert names(s) == [P0, P1, "앞", P2]
    s.close()


# ================================================================ 8. 저장·IFC·가져오기·하위호환
def test_8_저장하고_다시_열어도_새_순서와_새긴_이름이_이어진다(tmp_path):
    p = tmp_path / "a.dobim"
    s = mk(p)
    ok(s.run("phase.move", {"name": P0, "after": P1, "conflicts": "clamp"}))
    h, e, st = hashes(s), eff(s), statuses(s)
    s.close()
    s = kit.Session(p, create=False)
    assert hashes(s) == h and names(s) == [P1, P0, P2] and eff(s) == e and statuses(s) == st
    s.close()


def test_8_IFC4_IFC2X3_검증_오류가_없고_가져오면_같은_해시다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(b.run("phase.add", {"name": P1}))
        ok(b.run("phase.set", {"ids": [F.W2], "created": P0, "demolished": P1}))
        ok(b.run("phase.add", {"name": "공사 전", "before": P0}))                          # 첫 위상 앞: 표시 없던 요소에 이름이 새겨진다
        ok(b.run("phase.move", {"name": P1, "after": "공사 전", "conflicts": "clamp"}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert [x for x in f.by_type("IfcPropertySet") if x.Name == "Phasing"]
        import test_w2_phases_basic as PB
        assert PB._ifc_errors(f) == []
        r = b.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"}, confirm=r["error"]["details"]["confirm_token"])["ok"]
        assert PB._ifc_errors(ifcopenshell.open(str(tmp_path / "x2.ifc"))) == []
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.run("phase.list", {}, project="imp.dobim")["result"] == b.run("phase.list", {})["result"]
        assert [i["name"] for i in b.run("phase.list", {}, project="imp.dobim")["result"]["phases"]] == ["공사 전", P1, P0]
        assert b.export("t3.ifc", "imp.dobim").read_bytes() == out.read_bytes()
    finally:
        b.close()


def test_8_위상을_쓰지_않은_프로젝트는_순서_명령을_쓰지_않으면_그대로다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False)
    h = hashes(s)
    ok(s.run("phase.add", {"name": "추가"}))                                              # 맨 뒤에 더하면 새길 것이 없다(이전과 같다)
    ok(s.run("history.undo", {}))
    assert hashes(s) == h and s.eng.st.ph == set()
    assert ok(s.run("phase.list", {}))["default"] is True
    s.close()


@pytest.mark.parametrize("first", [True, False])
def test_8_순서를_바꿔도_위상_설정이_없는_뷰는_이전처럼_그려진다(tmp_path, first):
    """위상 설정이 없는 뷰(view_phase 가 None)는 위상 목록을 몇 번 바꿔도 그림이 같다."""
    s = mk(tmp_path / "a.dobim")
    v = kit.mkid("4", 980)
    ok(s.run("view.create", {"id": v, "name": "설정없음", "type": "plan", "level": LV}))
    s.eng.sync()
    d0 = s.eng.g.q(VG.vg_view, v, False)
    ok(s.run("phase.add", {"name": "앞", "before": P0}) if first else s.run("phase.move", {"name": P2, "after": P0, "conflicts": "clamp"}))
    s.eng.sync()
    assert s.eng.g.q(VG.vg_view, v, False) == d0
    s.close()
