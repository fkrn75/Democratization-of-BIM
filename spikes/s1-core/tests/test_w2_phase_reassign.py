# SPDX-License-Identifier: MPL-2.0
"""W2 일흔여섯 번째 PR 기능 2(요소 위상 일괄 재지정: phase.set 의 select·follow_hosted, baseline.md 135절).

phase.set 은 요소 id 를 최대 2000개까지 직접 받았다. 레벨·종류별로 "기존 위상에서 지은 벽을 모두 신설로" 같은 일괄 재지정에는 id 목록을 먼저 뽑아야 했고 호스트에 놓인 문·창이
벽의 이전 값을 따로 들고 있으면 벽만 바꿔서는 문·창이 따로 놀았다. 이번에 조건으로 뽑는 select 와 벽을 따라 다니던 문·창을 새 벽 값에 맞추는 follow_hosted 를 더한다.
1. 선택(종류·레벨·지금의 생성·철거 위상)  2. 호스트를 따르는 문·창은 뽑지 않고 벽을 따라온다  3. follow_hosted: 벽의 이전 값과 같은 문·창만 지운다
4. 모순·잘못된 인자는 아무것도 바꾸지 않는다  5. dry_run·실행 취소·증분 == 전체  6. 이전 인자(ids)의 응답은 그대로다  7. IFC·저장
합성 데이터만 쓴다."""
import sys

import pytest

import kit
from conftest import ROOT
from dobim_core import commands_phase as CP
from dobim_core import phases as PH
from dobim_core import viewphase as PHV
from dobim_core import viewvg as VG
from test_w2_phase_reorder import (D0, DD, DN, ELEMS, FREE, LV, P0, P1, P2, VE, VP, W0, WALL, WD, WF, WH, WN, WT, eff, err, hashes, mk, names, ok, raw, ref,  # noqa: F401
                                   statuses)

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

LV2 = kit.mkid("0", 981)
W2F = kit.mkid("1", 981)      # 2층의 벽
DK = kit.mkid("2", 981)       # WN 의 두 번째 문(자기 값이 벽의 이전 값과 다르다)


def mk2(path):
    """mk + 2층 벽 W2F + 문 DK(WN 에 놓임, 자기 위상은 기존)."""
    s = mk(path)
    ok(s.run("level.create", {"id": LV2, "name": "2F", "elevation": 3300}))
    ok(s.run("wall.create", {"id": W2F, "axis": [0, 0, 9000, 0], "level": LV2, "thickness": 200, "height": 3000}))
    ok(s.run("door.place", {"id": DK, "host": WN, "offset": 5000, "width": 900, "height": 2100}))
    ok(s.run("phase.set", {"ids": [DK], "created": P0}))
    s.eng.sync()
    return s


def pm(s):
    s.eng.sync()
    return s.eng.g.q(PHV.phase_eff)


# ================================================================ 1. 선택
def test_1_재현_일괄로_고치려면_id_를_먼저_뽑아야_하고_ids_없이는_거절한다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    err(s.run("phase.set", {"created": P1}), "SCHEMA_INVALID")                           # ids 도 select 도 없다
    err(s.run("phase.set", {"ids": [W0], "select": {"kinds": ["wall"]}, "created": P1}), "SCHEMA_INVALID")
    s.close()


def test_1_종류와_지금의_생성_위상으로_뽑아_한꺼번에_바꾼다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"select": {"kinds": ["wall"], "created": P1}, "created": P2}))      # 신설에서 지은 벽 WN·WT 를 추후로
    assert r["matched"] == 2 and r["changed_count"] == 2 and sorted(r["changed"]) == sorted([WN, WT]) and r["unchanged"] == 0
    e = eff(s)
    assert e[WN] == (P2, None) and e[WT] == (P2, P2)                                      # WT 는 철거 위상이 추후라 같은 위상에서 짓고 헐린다
    assert e[W0] == (P0, None) and e[WD] == (P0, P1) and e[WF] == (P2, None) and e[DN] == (P1, None)   # 나머지는 그대로(문 DN 은 벽이 아니라 뽑히지 않았다)
    s.close()


def test_1_생성_위상이_없는_요소는_첫_위상으로_뽑힌다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"select": {"created": P0}, "created": P1}))
    ids = {W0, WD, WH, FREE, DK}                                                          # 표시 없는 W0·FREE, 기존에서 지은 WD·DK, 생성 없이 철거만 있는 WH(첫 위상). 문 D0·DD 는 호스트를 따른다. 2층 벽은 새 요소라 마지막 위상(추후)이 새겨져 있다
    assert r["matched"] == len(ids) and set(r["changed"]) == ids
    e = eff(s)
    assert e[W0] == (P1, None) and e[FREE] == (P1, None) and e[WH] == (P1, P1)
    assert e[D0] == (P1, None) and e[DD] == (P1, P1)                                      # 호스트를 따르는 문은 뽑히지 않았지만 벽을 따라온다
    assert raw(s)[D0] is None and raw(s)[DD] is None
    s.close()


def test_1_철거_위상으로_뽑고_속성을_지울_수도_있다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"select": {"demolished": P1}, "unset": ["demolished"]}))
    assert sorted(r["changed"]) == sorted([WD, WH]) and eff(s)[WD] == (P0, None) and eff(s)[WH] == (P0, None)
    s.close()


def test_1_레벨로_뽑는다_호스트에_놓인_문은_호스트_벽의_레벨이다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"select": {"level": LV2}, "created": P1}))
    assert r["changed"] == [W2F] and pm(s)[W2F] == (P1, None)
    r = ok(s.run("phase.set", {"select": {"level": LV, "kinds": ["door"]}, "demolished": P2}))   # 1층 문 중 자기 속성이 있는 것(DN·DK)
    assert sorted(r["changed"]) == sorted([DN, DK]) and r["matched"] == 2
    err(s.run("phase.set", {"select": {"level": W0}, "created": P1}), "NOT_FOUND")       # 레벨이 아니다
    s.close()


def test_1_조건을_합치면_모두_만족하는_요소만_뽑힌다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"select": {"kinds": ["wall"], "level": LV, "created": P0, "demolished": P1}, "demolished": P2}))
    assert sorted(r["changed"]) == sorted([WD, WH]) and r["matched"] == 2
    s.close()


def test_1_뽑힌_것이_없으면_아무것도_바꾸지_않는다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    h, rev = hashes(s), s.eng.rev
    r = ok(s.run("phase.set", {"select": {"kinds": ["wall"], "created": P2, "demolished": P0}, "created": P1}))
    assert r["matched"] == 0 and r["changed"] == [] and r["changed_count"] == 0 and hashes(s) == h and s.eng.rev == rev
    s.close()


def test_1_응답의_changed_는_앞_200개만_싣는다(tmp_path, monkeypatch):
    monkeypatch.setattr(CP, "LIST_MAX", 2)
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"select": {"kinds": ["wall"]}, "created": P0}))
    assert r["matched"] == 7 and len(r["changed"]) == 2 and r["changed_count"] == 6        # WD 는 이미 기존
    s.close()


# ================================================================ 2. 호스트를 따르는 문·창
def test_2_속성이_없는_문은_뽑지_않고_벽을_바꾸면_따라온다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    assert D0 not in ok(s.run("phase.set", {"select": {"kinds": ["door"]}, "created": P1}))["changed"]   # 문 중 자기 속성이 있는 DN·DK 만 뽑힌다
    r = ok(s.run("phase.set", {"select": {"kinds": ["wall"], "created": P0}, "created": P1}))
    assert D0 in pm(s) and pm(s)[D0] == (P1, None)                                        # 벽 W0 의 새 값을 따른다
    assert D0 not in r["changed"]
    s.close()


# ================================================================ 3. follow_hosted
def test_3_벽의_이전_값과_같은_문만_지워_새_벽_값을_따르게_한다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    assert raw(s)[DN] == {PH.P_CREATED: P1} and s.eng.ifc.get_psets(DK).get(PH.PSET) == {PH.P_CREATED: P0}          # WN(신설)의 문: DN 은 벽과 같다, DK 는 다르다
    r = ok(s.run("phase.set", {"ids": [WN], "created": P2, "follow_hosted": True}))
    assert r["hosted"]["cleared"] == [DN] and r["hosted"]["cleared_count"] == 1 and r["hosted"]["kept_count"] == 1
    k = r["hosted"]["kept"][0]
    assert k == {"id": DK, "host": WN, "own": {"created": P0, "demolished": None}, "host_before": {"created": P1, "demolished": None}}
    assert raw(s)[DN] is None and s.eng.ifc.get_psets(DK).get(PH.PSET) == {PH.P_CREATED: P0}                       # DK 는 건드리지 않는다
    assert pm(s)[DN] == (P2, None)                                                        # DN 은 이제 벽을 따라 추후다
    s.close()


def test_3_기본은_문을_건드리지_않는다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"ids": [WN], "created": P2}))
    assert "hosted" not in r and raw(s)[DN] == {PH.P_CREATED: P1}                         # 이전 동작: 벽만 바뀌고 문은 자기 값을 쥔다
    s.close()


def test_3_같은_요청에서_직접_바뀌는_문은_대상이_아니다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    ok(s.run("phase.set", {"ids": [WN, DN], "created": P2, "follow_hosted": True}))
    assert raw(s)[DN] == {PH.P_CREATED: P2}                                                # 직접 정한 값 그대로(지우지 않는다)
    s.close()


def test_3_select_와_함께_쓴다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"select": {"kinds": ["wall"], "created": P1}, "created": P2, "follow_hosted": True}))
    assert r["hosted"]["cleared"] == [DN]                                                  # 두 벽 WN·WT 의 문 중 벽의 이전 값과 같은 것
    s.close()


# ================================================================ 4. 모순·잘못된 인자
def test_4_철거가_생성보다_앞서면_거절하고_아무것도_바꾸지_않는다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    h, rev = hashes(s), s.eng.rev
    err(s.run("phase.set", {"select": {"kinds": ["wall"]}, "demolished": P0}), "PHASE_ORDER")    # WN(신설)·WT(신설)·WF(추후)의 생성이 기존보다 뒤
    assert hashes(s) == h and s.eng.rev == rev
    s.close()


def test_4_잘못된_인자는_거절한다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    h = hashes(s)
    err(s.run("phase.set", {"select": {"kinds": ["wall"], "created": "없음"}, "created": P1}), "PHASE_UNKNOWN")
    err(s.run("phase.set", {"select": {"kinds": ["wall"]}, "created": "없음"}), "PHASE_UNKNOWN")
    err(s.run("phase.set", {"select": {"kinds": ["level"]}, "created": P1}), "CONSTRAINT")  # 위상을 가질 수 없는 종류
    for args in ({"select": {}, "created": P1}, {"select": {"kinds": []}, "created": P1}, {"select": {"kinds": ["wall"]}}, {"select": {"x": 1}, "created": P1},
                 {"select": {"kinds": ["wall"]}, "created": P1, "clear": True}, {"select": None, "created": P1}):
        assert not s.run("phase.set", args)["ok"], args
    assert hashes(s) == h
    s.close()


# ================================================================ 5. dry_run·실행 취소·증분
def test_5_dry_run_은_같은_응답을_내고_아무것도_바꾸지_않는다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    h, rev = hashes(s), s.eng.rev
    args = {"select": {"kinds": ["wall"], "created": P1}, "created": P2, "follow_hosted": True}
    r = s.run("phase.set", args, dry_run=True)
    assert r["ok"] and r.get("dry_run") is True and hashes(s) == h and s.eng.rev == rev
    assert ok(s.run("phase.set", args)) == r["result"]
    s.close()


def test_5_실행_취소_한_번에_모두_돌아온다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    h = hashes(s)
    ok(s.run("phase.set", {"select": {"kinds": ["wall"], "created": P1}, "created": P2, "follow_hosted": True}))
    assert hashes(s) != h
    ok(s.run("history.undo", {}))
    assert hashes(s) == h
    ok(s.run("history.redo", {}))
    assert eff(s)[WN] == (P2, None)
    ok(s.run("history.undo", {}))
    assert hashes(s) == h
    s.close()


def test_5_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    steps = (lambda: ok(s.run("phase.set", {"select": {"kinds": ["wall"], "created": P1}, "created": P2, "follow_hosted": True})), lambda: ok(s.run("history.undo", {})),
             lambda: ok(s.run("phase.set", {"select": {"created": P0}, "created": P1})), lambda: ok(s.run("history.undo", {})))
    for st in steps:
        st()
        s.eng.sync()
        g, r = s.eng.g, ref(s)
        assert g.q(PHV.phase_eff) == PHV.phase_eff(r)
        for v in (VP, VE):
            assert g.q(VG.shown_scene, v) == VG.shown_scene(r, v)
    s.close()


# ================================================================ 6. 이전 인자의 응답
def test_6_ids_로_부르는_이전_응답은_그대로다(tmp_path):
    s = mk2(tmp_path / "a.dobim")
    r = ok(s.run("phase.set", {"ids": [W0, WN], "created": P2}))
    assert r == {"changed": [W0, WN], "unchanged": 0}                                      # 새 키(matched·changed_count·hosted)가 없다
    r = ok(s.run("phase.set", {"ids": [W0, WN], "created": P2}))
    assert r == {"changed": [], "unchanged": 2}
    s.close()


# ================================================================ 7. IFC·저장
def test_7_저장하고_다시_열어도_일괄_재지정이_이어진다(tmp_path):
    p = tmp_path / "a.dobim"
    s = mk2(p)
    ok(s.run("phase.set", {"select": {"kinds": ["wall"], "created": P1}, "created": P2, "follow_hosted": True}))
    h, e = hashes(s), eff(s)
    s.close()
    s = kit.Session(p, create=False)
    assert hashes(s) == h and eff(s) == e and names(s) == [P0, P1, P2]
    s.close()


def test_7_IFC4_IFC2X3_검증_오류가_없고_가져오면_같은_해시다(tmp_path):
    import ifcopenshell
    import test_w2_phases_basic as PB
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(b.run("phase.add", {"name": P1}))
        ok(b.run("phase.set", {"select": {"kinds": ["wall"]}, "created": P1}))
        ok(b.run("phase.set", {"select": {"kinds": ["wall"], "created": P1}, "demolished": P1, "follow_hosted": True}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert PB.phasing(f) and PB._ifc_errors(f) == []
        r = b.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"}, confirm=r["error"]["details"]["confirm_token"])["ok"]
        assert PB._ifc_errors(ifcopenshell.open(str(tmp_path / "x2.ifc"))) == []
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.export("t3.ifc", "imp.dobim").read_bytes() == out.read_bytes()
    finally:
        b.close()


def test_7_외래_요소도_종류로_뽑는다(tmp_path):
    import ifc2x3_samples as S23
    S23.write(tmp_path / "ext.ifc", "mm")
    b = S.Bench(tmp_path)
    try:
        r = b.import_ifc("ext.ifc", "q.dobim")
        assert r["ok"], r
        ok(b.run("phase.add", {"name": "증축"}, project="q.dobim"))
        r = ok(b.run("phase.set", {"select": {"kinds": ["foreign"]}, "demolished": "증축"}, project="q.dobim"))
        assert r["matched"] > 0 and r["changed_count"] == r["matched"]
    finally:
        b.close()


@pytest.mark.parametrize("kind", ["wall", "door"])
def test_7_위상을_쓰지_않은_프로젝트에서도_선택은_된다(tmp_path, kind):
    s = mk(tmp_path / "a.dobim", phases=False)
    ok(s.run("phase.add", {"name": "추가"}))
    r = ok(s.run("phase.set", {"select": {"kinds": [kind]}, "created": "추가"}))
    assert r["matched"] == (6 if kind == "wall" else 0)                                   # 문은 속성이 없어 호스트를 따르므로 뽑히지 않는다
    s.close()
