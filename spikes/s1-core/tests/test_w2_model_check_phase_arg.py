# SPDX-License-Identifier: MPL-2.0
"""W2 여든여섯 번째 PR(모델 점검의 기준 위상 인자, baseline.md 145절).

간섭 검토(clash.*)는 phase 인자로 "그 위상이 끝났을 때"의 구성만 볼 수 있지만 model.check 는 기본 규칙(어느 위상 끝에도 함께 남지 않는 쌍 제외)만 있어 시점을 정한 점검을 할 수 없었다.
1. model.check 의 phase 인자(기능 1): 재현 / 위상마다의 구성 / 항목별 규약 / 간섭 검토와 같은 판정 / 옵션과 함께 / 응답 / 위상 없는 프로젝트 / 임시 요소 / 하위호환
2. 위상 인자를 가진 질의 명령의 이름·오류 코드가 일관된다(기능 2의 표를 시험으로 고정)
3. 200 개를 넘는 중복 묶음을 위상 구간으로 나눈다(기능 3)
합성 데이터만 쓴다."""
import random

import pytest

import kit
from dobim_core import commands_check as CC
from dobim_core import fixture as F
from dobim_core import schedopt as SOP
from test_w2_phase_aware_model_check import B, LV, P0, P1, P2, SAME, SET, WALL, WA, WB, WD, WE, WF, WN, WT, P, chk, dup, mk, mk_opts, mk_room, ok, ov

LV2 = F.LV2
SH_N, SH_D, SH_B = (kit.mkid("1", n) for n in (941, 942, 943))   # 짧은 벽: 신설에서 짓는다 / 신설에서 철거한다 / 속성 없음
OF_N, OF_D = (kit.mkid("1", n) for n in (944, 945))              # 레벨 밖 벽: 신설에서 짓는다 / 신설에서 철거한다


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def skipped(r):
    return r["skipped_by_phase"]


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_phase_인자가_없어_위상_끝의_구성을_고를_수_없었다(tmp_path):
    """이전: model.check 에 phase 가 없어(알 수 없는 인자) 신설이 끝난 모습만 점검할 수 없었다. 기본 규칙은 추후에 짓는 벽 WF 가 낀 쌍도 겹침으로 보고했다."""
    s = mk(tmp_path / "a.dobim")
    r = chk(s)                                                                                  # phase 없음 = 지금까지의 기본 규칙
    assert ov(r) == {P(WE, WD), P(WE, WN), P(WE, WF), P(WN, WF)}                                # 신설 끝에는 없는 WD·WF 가 낀 쌍도 있다
    r = chk(s, phase=P1)
    assert ov(r) == {P(WE, WN)} and dup(r) == {P(WE, WN)}, r                                    # 신설이 끝났을 때: 기존 WE 와 신설 WN 만 서 있다
    assert r["counts"] == {"overlap_wall": 1, "duplicate": 1}
    s.close()


def test_1_위상마다_그_위상이_끝났을_때의_구성을_본다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r0 = chk(s, phase=P0)                                                                       # 기존 끝: WE·WD(신설에서 철거되니 아직 서 있다). WN·WF 는 아직 없다
    assert ov(r0) == {P(WE, WD)} and dup(r0) == {P(WE, WD)} and skipped(r0)["elements"] == 2
    r1 = chk(s, phase=P1)                                                                       # 신설 끝: WE·WN. WD 는 헐렸고 WF 는 아직 없다
    assert ov(r1) == {P(WE, WN)} and dup(r1) == {P(WE, WN)} and skipped(r1)["elements"] == 2
    r2 = chk(s, phase=P2)                                                                       # 추후 끝: WE·WN·WF. WD 는 이미 헐렸다
    assert ov(r2) == {P(WE, WN), P(WE, WF), P(WN, WF)} and dup(r2) == {P(WE, WN, WF)} and skipped(r2)["elements"] == 1
    assert [skipped(r)["phase"] for r in (r0, r1, r2)] == [P0, P1, P2]
    s.close()


def test_1_고정_같은_위상에서_함께_서_있는_쌍은_phase_를_줘도_잡는다(tmp_path):
    s = mk(tmp_path / "a.dobim", walls=(WE, WN))
    ok(s.run("wall.create", {"id": WF, "axis": SAME, **WALL}))
    ok(s.run("phase.set", {"ids": [WF], "created": P1}))                                       # WN·WF 둘 다 신설에서 짓는다
    r = chk(s, phase=P1)
    assert ov(r) == {P(WE, WN), P(WE, WF), P(WN, WF)} and dup(r) == {P(WE, WN, WF)}
    s.close()


# ---------------------------------------------------------------- 2. 항목별 규약(145.2 의 표)
def mk_items(path):
    """위상 [기존, 신설]. 짧은 벽 셋(신설에서 짓는다·신설에서 철거·속성 없음)과 위 레벨 높이 이상에 놓인 벽 둘(신설에서 짓는다·신설에서 철거)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("level.create", {"id": LV2, "name": "2F", "elevation": 3300}))
    for i, w in enumerate((SH_N, SH_D, SH_B)):
        ok(s.run("wall.create", {"id": w, "axis": [0, 1000 * (i + 1), 5, 1000 * (i + 1)], "level": LV, "thickness": 100, "height": 3000}))
    for i, w in enumerate((OF_N, OF_D)):
        ok(s.run("wall.create", {"id": w, "axis": [9000, 1000 * (i + 1), 9000, 1000 * (i + 1) + 3000], "level": LV, "thickness": 200, "height": 2000, "base_offset": 3500}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.set", {"ids": [SH_N, OF_N], "created": P1}))
    ok(s.run("phase.set", {"ids": [SH_D, OF_D], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [SH_B], "clear": True}))
    return s


def found(r, check):
    return {i for it in r["items"] if it["check"] == check for i in it["ids"]}


def test_2_짧은_벽과_레벨_밖_벽은_그_위상_끝에_없는_벽을_점검하지_않는다(tmp_path):
    s = mk_items(tmp_path / "a.dobim")
    cks = ("short_wall", "off_level")
    r = chk(s, checks=cks)                                                                      # phase 없음: 요소는 하나도 빼지 않는다(이전과 같다)
    assert found(r, "short_wall") == {SH_N, SH_D, SH_B} and found(r, "off_level") == {OF_N, OF_D}
    assert "skipped_by_phase" not in r
    r = chk(s, checks=cks, phase=P0)                                                            # 기존 끝: 철거되는 벽은 아직 서 있고 신설에서 짓는 벽은 없다
    assert found(r, "short_wall") == {SH_D, SH_B} and found(r, "off_level") == {OF_D}
    assert skipped(r) == {"phase": P0, "elements": 2}                                           # 점검한 항목에 쌍 항목이 없으면 항목별 키는 없다
    r = chk(s, checks=cks, phase=P1)
    assert found(r, "short_wall") == {SH_N, SH_B} and found(r, "off_level") == {OF_N} and skipped(r)["elements"] == 2
    s.close()


def test_2_고아와_중복은_점검_묶음에서_빠진_요소를_보지_않는다(tmp_path, monkeypatch):
    """orphan 은 kinds_ids 전체를 읽는다: phase 가 빼는 요소는 들어가지 않는다(기본은 모두 들어간다)."""
    s = mk(tmp_path / "a.dobim")
    seen = []
    real = CC._orphan
    monkeypatch.setattr(CC, "_orphan", lambda ctx, kinds_ids: (seen.append(list(kinds_ids["wall"])), real(ctx, kinds_ids))[1])
    chk(s, checks=("orphan",))
    chk(s, checks=("orphan",), phase=P1)
    assert seen == [sorted([WE, WD, WN, WF]), sorted([WE, WN])]
    s.close()


def test_2_판정은_간섭_검토와_같다_쌍이_clash_check_와_일치한다(tmp_path):
    """새 판정을 만들지 않는다: 위상마다 model.check 의 겹친 벽 쌍은 같은 phase 로 부른 clash.check 의 간섭 쌍과 같다(같은 자리 벽끼리라 서로 겹친다)."""
    s = mk(tmp_path / "a.dobim")
    for ph in (P0, P1, P2):
        r = ok(s.run("clash.check", {"a": {"categories": ["walls"]}, "phase": ph}))
        pairs = {frozenset((p["a"]["id"], p["b"]["id"])) for p in r["pairs"]}
        assert pairs == ov(chk(s, phase=ph)), ph
        hid = SOP.phase_clash(s.eng.g, ph)[0]
        assert {w for w in (WE, WD, WN, WF) if not hid(w)} == {x for p in pairs for x in p}      # 남은 요소는 schedopt.phase_clash 의 요소 판정과 같다
    s.close()


def test_2_실_항목_닫히지_않음은_그_위상_끝에_없는_실을_점검하지_않고_판정_기준은_실의_생성_위상이다(tmp_path):
    """space_unenclosed·space_redundant·space_stale 은 실마다 그 실의 생성 위상 기준으로 벽을 모은다(space.rebound 가 고칠 값과 같아야 한다: 133·134절). 그 기준은 바꾸지 않고
    phase 는 그 위상이 끝났을 때 남지 않은 실만 점검에서 뺀다. 신설에서 짓는 실의 벽을 신설에서 철거하면 닫히지 않음이다."""
    s, rid, MR = mk_room(tmp_path / "a.dobim")
    ok(s.run("phase.set", {"ids": [MR], "demolished": P1}))                                    # 실(신설에서 생성)의 오른쪽 벽을 신설에서 철거
    cks = ("space_unenclosed", "space_stale")
    assert chk(s, checks=cks)["counts"]["space_unenclosed"] == 1                               # 기본: 실의 기준(신설)에서 벽이 없다
    r = chk(s, checks=cks, phase=P1)
    assert r["counts"]["space_unenclosed"] == 1 and skipped(r) == {"phase": P1, "elements": 1}  # 신설 끝: 실은 서 있다, 철거 벽 MR 만 빠진다
    r = chk(s, checks=cks, phase=P0)
    assert r["counts"] == {"space_unenclosed": 0, "space_stale": 0} and skipped(r)["elements"] == 1   # 기존 끝: 신설에서 짓는 실이 아직 없다(점검하지 않는다)
    s.close()


def test_2_실_항목_중복_실도_위상_끝에_없는_실은_빠진다(tmp_path):
    from test_w2_space_redundant_stale import dup_pair
    s, a, b = dup_pair(tmp_path / "a.dobim", phases=True)                                      # 같은 영역을 차지한 실 둘(둘 다 신설에서 생성)
    red = lambda **kw: chk(s, checks=("space_redundant",), **kw)["counts"]["space_redundant"]   # noqa: E731
    assert (red(), red(phase=P1), red(phase=P0)) == (1, 1, 0)                                   # 기존 끝에는 두 실이 아직 없다
    ok(s.run("phase.set", {"ids": [b], "demolished": P1}))                                     # 한 실이 신설 끝에 없으면(임시) 그 실은 점검하지 않는다
    assert (red(), red(phase=P1)) == (1, 0)                                                    # 기본(실의 기준)은 그대로, 신설 끝에는 한 실뿐이라 중복이 아니다
    s.close()


def mk_open(path):
    """본관 벽 셋(MB·MT·ML)과 왼쪽 방(x 100~3000)의 오른쪽 변을 가운데 분리선(x=3000)이 덮는다. 방은 기존부터, 분리선은 기존에서 짓고 신설에서 철거한다."""
    from test_w2_space_separation import MB, MID, ML, MT, SEP, build, sep
    s = build(path, phases=True, walls=(MB, MT, ML))
    ok(s.run("space.create", {"id": F.SP1, "level": LV, "name": "왼쪽", "boundary": [[100, 100], [3000, 100], [3000, 3900], [100, 3900]], "height": 2800}))
    ok(s.run("phase.set", {"ids": [F.SP1], "created": P0}))
    sep(s)
    ok(s.run("phase.set", {"ids": [SEP], "created": P0}))
    ok(s.run("phase.set", {"ids": [SEP], "demolished": P1}))
    return s


def test_2_열린_경계는_그_위상_끝에_없는_분리선이_덮은_변을_열린_것으로_본다(tmp_path):
    s = mk_open(tmp_path / "a.dobim")
    n = lambda **kw: chk(s, checks=("space_open",), **kw)["counts"]["space_open"]               # noqa: E731
    assert n() == 0                                                                            # 기본: 기존 끝에는 분리선이 서 있어 변이 덮인다(함께 남는 위상이 있다)
    assert n(phase=P0) == 0                                                                    # 기존 끝: 분리선이 서 있다
    r = chk(s, checks=("space_open",), phase=P1)                                               # 신설 끝: 분리선이 헐렸다 -> 변이 열려 있다
    assert r["counts"]["space_open"] == 1 and r["items"][0]["ids"] == [F.SP1]
    assert skipped(r) == {"phase": P1, "elements": 0}                                          # 분리선은 점검 묶음 밖이라 요소 수에 세지 않는다(열린 경계가 쌍 판정으로 건너뛴다)
    s.close()


def test_2_열린_경계_신설에서_짓는_실의_철거_벽(tmp_path):
    """144 의 재현(철거 벽은 신설 실의 경계를 닫지 못한다)은 phase 를 줘도 같다. 벽이 기존 끝에는 서 있는 경우(기존 실)는 phase 로 보는 위상에 따라 달라진다."""
    s, rid, MR = mk_room(tmp_path / "a.dobim", room_phase=P0)
    ok(s.run("phase.set", {"ids": [MR], "demolished": P1}))
    n = lambda **kw: chk(s, checks=("space_open",), **kw)["counts"]["space_open"]               # noqa: E731
    assert (n(), n(phase=P0), n(phase=P1)) == (0, 0, 1)                                         # 기존 끝에는 벽이 있고 신설 끝에는 없다
    s.close()


# ---------------------------------------------------------------- 3. 옵션·응답·쪽나누기
def test_3_옵션과_함께_걸린다(tmp_path):
    s = mk_opts(tmp_path / "a.dobim")                                                           # 같은 자리: 기존 WE, A안 WA, B안 WB, 철거 WD, 신설 WN
    r = chk(s, phase=P1, options="all")
    assert ov(r) == {P(WE, WN), P(WE, WA), P(WE, WB), P(WN, WA), P(WN, WB)}                    # WA-WB 는 옵션이 뺀다, WD 는 신설 끝에 없다
    assert dup(r) == {P(WE, WN, WA), P(WE, WN, WB)}
    assert skipped(r) == {"overlap_wall": 0, "duplicate": 0, "phase": P1, "elements": 1}
    assert r["design_options"]["excluded"] == 0
    r = chk(s, phase=P1, options={SET: B})
    assert dup(r) == {P(WE, WN, WB)} and r["design_options"]["excluded"] == 1 and skipped(r)["elements"] == 1   # 옵션이 WA 를, 위상이 WD 를 뺀다(따로 센다)
    s.close()


def test_3_응답_모양은_간섭_검토와_같은_꼴이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = chk(s, phase=P1)
    assert list(r)[:2] == ["counts", "problems"] and list(skipped(r)) == ["overlap_wall", "duplicate", "phase", "elements"]
    assert skipped(r) == {"overlap_wall": 0, "duplicate": 0, "phase": P1, "elements": 2}      # 기본 규칙이 세는 쌍은 phase 로는 요소를 먼저 빼 0
    c = ok(s.run("clash.check", {"a": {"categories": ["walls"]}, "phase": P1}))
    assert list(c["skipped_by_phase"]) == ["pairs", "phase", "elements"] and c["skipped_by_phase"]["phase"] == P1 and c["skipped_by_phase"]["elements"] == 2
    assert chk(s, checks=("overlap_wall",), phase=P1)["skipped_by_phase"] == {"overlap_wall": 0, "phase": P1, "elements": 2}
    assert chk(s, checks=("short_wall",), phase=P1)["skipped_by_phase"] == {"phase": P1, "elements": 2}   # 점검하지 않은 쌍 항목은 키가 없다
    s.close()


def test_3_수준_인자와_쪽나누기와_읽기_전용(tmp_path):
    s = mk(tmp_path / "a.dobim")
    rev = ok(s.run("project.info", {}))["rev"]
    env = s.run("model.check", {"checks": ["overlap_wall", "duplicate"], "phase": P2, "limit": 2})
    assert env["ok"] and len(env["result"]["items"]) == 2 and env["page"]["next_cursor"] and env["result"]["problems"] == 4
    env2 = s.run("model.check", {"checks": ["overlap_wall", "duplicate"], "phase": P2, "limit": 2, "cursor": env["page"]["next_cursor"]})
    assert env2["ok"] and len(env2["result"]["items"]) == 2 and not env2["page"]["next_cursor"]
    r = chk(s, phase=P2, level=LV)
    assert r["problems"] == 4 and skipped(r)["elements"] == 1
    assert ok(s.run("project.info", {}))["rev"] == rev                                          # 읽기 전용
    s.close()


def test_3_위상_속성을_바꾸면_다음_점검이_따라간다(tmp_path):
    s = mk(tmp_path / "a.dobim", walls=(WE, WD))
    assert ov(chk(s, phase=P1)) == set() and skipped(chk(s, phase=P1))["elements"] == 1       # 신설 끝에는 WD 가 없다
    ok(s.run("phase.set", {"ids": [WD], "clear": True}))                                       # 철거 표시를 지우면 신설 끝에도 서 있다
    assert ov(chk(s, phase=P1)) == {P(WE, WD)}
    ok(s.run("history.undo", {}))
    assert ov(chk(s, phase=P1)) == set()
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)                          # 증분 == 전체
    s.close()


# ---------------------------------------------------------------- 4. 위상을 쓰지 않는 프로젝트·거절·임시 요소
def test_4_위상을_쓰지_않는_프로젝트에_phase_를_주면_간섭_검토와_같은_동작이다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False, walls=(WE, WN, WF))
    base = chk(s)
    r = chk(s, phase="신설")                                                                    # 첫 위상 이름(기본 "신설")
    assert {k: v for k, v in r.items() if k != "skipped_by_phase"} == base                      # 결과는 같고
    assert skipped(r) == {"overlap_wall": 0, "duplicate": 0, "phase": "신설", "elements": 0}  # 위상을 골랐다는 것만 알린다
    c = ok(s.run("clash.check", {"a": {"categories": ["walls"]}, "phase": "신설"}))
    assert c["skipped_by_phase"] == {"pairs": 0, "phase": "신설", "elements": 0}               # 간섭 검토도 같다
    assert "skipped_by_phase" not in base
    s.close()


def test_4_모르는_위상은_간섭_검토와_같은_오류다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    e = err(s.run("model.check", {"phase": "없는 위상"}), "PHASE_UNKNOWN")
    e2 = err(s.run("clash.check", {"a": {"categories": ["walls"]}, "phase": "없는 위상"}), "PHASE_UNKNOWN")
    assert (e["path"], e["details"]) == (e2["path"], e2["details"]) == ("/phase", {"phase": "없는 위상", "phases": [P0, P1, P2]})
    err(s.run("model.check", {"checks": ["short_wall"], "phase": "없는 위상"}), "PHASE_UNKNOWN")   # 위상이 거르지 않는 항목만 골라도 거절한다
    s.close()
    s = mk(tmp_path / "b.dobim", phases=False)
    err(s.run("model.check", {"phase": "없는 위상"}), "PHASE_UNKNOWN")                          # 위상을 쓰지 않는 프로젝트도 목록에 없는 이름은 거절한다
    for bad in ("", "x" * 65):
        assert s.run("model.check", {"phase": bad})["error"]["code"] == "SCHEMA_INVALID"
    s.close()


def test_4_임시_요소는_phase_로도_볼_수_없다(tmp_path):
    """같은 위상에서 짓고 헐린 임시 요소는 어느 위상 끝에도 남지 않는다: 면적·실 경계·간섭 검토와 같은 규약을 그대로 둔다(위상은 구간이라 같은 위상 안의 선후를 모른다).
    phase 없이는 요소 하나의 점검(짧은 벽)에는 들지만 phase 를 주면 어느 위상으로도 점검되지 않는다."""
    s = mk(tmp_path / "a.dobim", walls=(WE,))
    ok(s.run("wall.create", {"id": WT, "axis": [0, 5000, 5, 5000], **WALL}))                    # 5mm 짧은 임시 벽
    ok(s.run("phase.set", {"ids": [WT], "created": P1, "demolished": P1}))
    assert found(chk(s, checks=("short_wall",)), "short_wall") == {WT}
    for ph in (P0, P1, P2):
        r = chk(s, checks=("short_wall",), phase=ph)
        assert found(r, "short_wall") == set() and skipped(r)["elements"] == 1, ph
    s.close()


# ---------------------------------------------------------------- 5. 하위호환
def test_5_phase_를_주지_않으면_응답은_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = chk(s)
    assert skipped(r) == {"overlap_wall": 2, "duplicate": 2} and r["counts"] == {"overlap_wall": 4, "duplicate": 2}   # 144 의 값 그대로
    assert set(r) == {"counts", "problems", "skipped_by_phase", "items"}
    s.close()
    s = mk(tmp_path / "b.dobim", phases=False)
    assert set(chk(s)) == {"counts", "problems", "items"}
    s.close()


def test_5_기본_항목_여섯과_명령_수는_그대로다():
    from dobim_core import registry
    assert CC.CHECKS == ("short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open")
    assert len(registry.load()) == 448


def test_5_인자_설명이_짧다():
    from dobim_core import registry
    d = registry.load()["model.check"].args_model.model_json_schema()["properties"]["phase"]["description"]
    assert len(d) < 200


# ---------------------------------------------------------------- 6. 위상 인자를 가진 질의 명령의 이름·오류 코드(기능 2)
def test_6_위상_인자를_가진_명령은_같은_이름과_오류_코드를_쓴다(tmp_path):
    """phase.list 로 보는 위상 이름 하나를 받는 인자는 모두 phase 이고, 없는 이름은 모두 PHASE_UNKNOWN(경로 /phase, details.phases 가 목록)이다.
    model.check 의 phase 는 이 표의 간섭 검토·면적과 같은 뜻(그 위상이 끝났을 때 남은 요소)이다."""
    s = kit.Session(tmp_path / "a.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WE, "axis": SAME, **WALL}))
    ok(s.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": LV, "cut_height": 1200}))
    bad = "없는 위상"
    cases = [("model.check", {}), ("clash.check", {"a": {"categories": ["walls"]}}), ("area.legal", {"site_area_m2": 300}),
             ("schedule.rows", {"kind": "wall"}), ("schedule.categories", {}), ("schedule.table", {"category": "walls"}), ("schedule.takeoff", {}),
             ("schedule.compare", {"by": "phases", "table": {"category": "walls"}}), ("phase.work.set", {}), ("view.phase.set", {"id": F.V1})]
    for cmd, args in cases:
        e = err(s.run(cmd, {**args, "phase": bad}), "PHASE_UNKNOWN")
        assert e["path"] == "/phase" and e["details"]["phase"] == bad and e["details"]["phases"] == ["신설"], cmd
    for cmd, args in cases:   # 이름이 있으면 같은 인자로 거절하지 않는다(위상 목록의 첫 이름)
        r = s.run(cmd, {**args, "phase": "신설"})
        assert r["ok"] or r["error"]["code"] != "PHASE_UNKNOWN", (cmd, r)
    s.close()


# ---------------------------------------------------------------- 7. 200 개를 넘는 중복 묶음(기능 3)
def test_7_위상_구간으로_나눈_결과는_쌍마다_보는_방식과_같다():
    """_interval_cliques(위상 구간 정렬)가 _phase_cliques(Bron-Kerbosch)와 같은 부분 묶음·같은 쌍 수를 낸다: 무작위 구간으로 견준다."""
    rnd = random.Random(86)
    for _ in range(200):
        nph = rnd.randint(1, 6)
        n = rnd.randint(2, 40)
        part = [f"e{i:03d}" for i in range(n)]
        mask = {}
        for e in part:
            if rnd.random() < 0.1:
                mask[e] = 0                                   # 임시 요소: 어느 위상 끝에도 서 있지 않다
            else:
                lo, hi = sorted(rnd.sample(range(nph + 1), 2))   # 위상 [lo, hi) 끝에 서 있다
                mask[e] = ((1 << (hi - lo)) - 1) << lo

        def alive(e):
            return mask[e]

        def apart(x, y):
            return not (alive(x) & alive(y))
        apart.alive = alive
        want_cl, want_sk = CC._phase_cliques(part, apart)
        got_cl, got_n = CC._interval_cliques(part, apart)
        assert got_cl == want_cl and got_n == len(want_sk), (mask, got_cl, want_cl)


def test_7_구간이_아니면_나누지_않고_이전처럼_한_묶음이다():
    part = [f"e{i}" for i in range(3)]
    mask = {"e0": 0b101, "e1": 0b010, "e2": 0b111}             # e0 은 연속한 구간이 아니다
    fn = lambda x, y: not (mask[x] & mask[y])                  # noqa: E731
    fn.alive = lambda e: mask[e]
    assert CC._interval_cliques(part, fn) == ([part], 0)
    assert CC._interval_cliques(part, lambda x, y: False) == ([part], 0)   # 비트 판정이 없다


N_BIG = 210


def mk_big(path, options=False):
    """같은 자리 같은 매개변수의 벽 210 개: 속성 없음 100·신설에서 철거 60·신설에서 생성 50. 기존 끝에는 앞의 둘, 신설 끝에는 앞의 하나와 뒤의 하나가 서 있다."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ids = [kit.mkid("1", 1000 + i) for i in range(N_BIG)]
    for w in ids:
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.set", {"ids": ids[:100], "clear": True}))
    ok(s.run("phase.set", {"ids": ids[100:160], "demolished": P1}))
    ok(s.run("phase.set", {"ids": ids[160:], "created": P1}))
    return s, ids


def test_7_200_개를_넘는_중복_묶음도_위상으로_나눈다(tmp_path):
    """이전에는 묶음이 200 개를 넘으면 위상으로 나누지 않아 철거 벽과 새 벽이 한 묶음의 중복이었다."""
    s, ids = mk_big(tmp_path / "a.dobim")
    r = chk(s, checks=("duplicate",))
    assert r["counts"] == {"duplicate": 2}, r["counts"]
    items = sorted(r["items"], key=lambda i: i.get("n", len(i["ids"])))
    assert [i.get("n", len(i["ids"])) for i in items] == [150, 160]                            # {속성 없음 100 + 철거 60}, {속성 없음 100 + 신설 50}
    assert skipped(r) == {"duplicate": 60 * 50}                                                # 함께 서지 않는 쌍: 철거 60 x 신설 50
    r = chk(s, checks=("duplicate",), phase=P1)                                                # phase 로는 서 있는 요소가 모두 함께 있어 한 묶음(요소 수 제한과 무관)
    assert r["counts"] == {"duplicate": 1} and skipped(r)["elements"] == 60
    s.close()


# ---------------------------------------------------------------- 8. 파일 경로의 규약표가 문서와 같은 쪽을 가리킨다
def test_8_모듈_설명이_145절을_가리킨다():
    assert "145" in CC.__doc__
