# SPDX-License-Identifier: MPL-2.0
"""W2 여든여덟 번째 PR(실 분리선의 점 일부 편집·원호 분리선, baseline.md 147절).

실 분리선(spacesep)은 통째로(pts 전체 교체)만 고칠 수 있어, 꺾인 분리선의 점 하나만 옮기거나 점을 더하고 빼려면 지우고 새로 그려야 했다(id·위상·옵션 소속·실 연결이 끊긴다).
1. spacesep.set 의 점 일부 편집(op move·add·remove + at + to): 재현 / 옮기기 / 끼우기 / 빼기 / 닫힌 선 / 오류 코드·경로 / 실 경계(만들기와 같은 검사·reach_axes) /
   낡은 실 안내(warn_stale)·space.rebound ids / 실행 취소 / 위상·옵션·레벨 유지 / 그림 / IFC·왕복·전체 재생
2. 원호 분리선: arc_through 로 호를 꺾은선 점으로 펴 저장한다(만들기·고치기): 모양 / 실 나눔 / 거절 / 하위호환
합성 데이터만 쓴다."""
from math import hypot, isclose

import pytest

import kit
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import scene as SC
from dobim_core import spacesep as SS
from test_w2_space_sep_usability import FACE, stale_warn, warns
from test_w2_space_separation import (BOX, LEFT, LV, LV2, MB, OA, OB, P0, P1, RIGHT, SEP, SEP2, SET, VP, S, areas, bad, box_of, build, build_ifc, check, file_errors, g_of, lines_of, make_rooms, ok,  # noqa: E402
                                      plan, rebound, rooms, s3lib, sep)

import ifcopenshell  # noqa: E402

PL3 = [[3000, 0], [3000, 2000], [3000, 4000]]          # 본관을 가운데서 가르는 점 셋 분리선(끝은 벽 축선에 닿는다)
BENT = [[3000, 0], [3500, 2000], [3000, 4000]]         # 가운데 점을 오른쪽으로 옮긴 꺾은선


def pts_of(s, sid=SEP):
    return s.eng.st.el[sid]["params"]["pts"]


def edit(s, sid=SEP, **kw):
    r = s.run("spacesep.set", {"id": sid, **kw})
    assert r["ok"], r
    s.eng.sync()
    return r


def err(r, code, path=None):
    e = bad(r)
    assert e["code"] == code, e
    if path is not None:
        assert e["path"] == path, e
    return e


def fresh_rooms(pts, tmp_path, name="ref.dobim"):
    """같은 점으로 새로 그린 분리선의 실 경계(편집한 결과와 견주는 기준: 지우고 다시 그린 것과 같아야 한다)."""
    t = build(tmp_path / name)
    sep(t, pts=pts)
    make_rooms(t)
    out = rooms(t), areas(t)
    t.close()
    return out


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_점_하나만_고치려면_분리선을_지우고_새로_그려야_했다(tmp_path):
    """main 에서는 op·at·to 가 알 수 없는 인자(SCHEMA_INVALID)라 점 하나를 옮기려면 pts 전체를 다시 줘야 했고, 점 빼기·끼우기는 같은 방식으로만 됐다."""
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    r = edit(s, op="move", at=1, to=[3500, 2000])                                    # 이전: SCHEMA_INVALID
    assert r["ok"] and r["result"] == {"id": SEP, "changed": True}
    assert pts_of(s) == [[3000.0, 0.0], [3500.0, 2000.0], [3000.0, 4000.0]]
    s.close()


# ---------------------------------------------------------------- 2. 점 옮기기·끼우기·빼기
def test_2_점_하나를_옮긴다_나머지는_그대로다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3, name="거실 가름")
    before = dict(s.eng.st.el[SEP])
    ok(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 0, "to": [3000, 100]}))   # 첫 점을 벽 면까지
    p = pts_of(s)
    assert p == [[3000.0, 100.0], [3000.0, 2000.0], [3000.0, 4000.0]]
    assert s.eng.st.el[SEP]["params"]["name"] == "거실 가름" and s.eng.st.el[SEP]["kind"] == "spacesep" and s.eng.st.el[SEP]["origin"] == before["origin"]
    assert s.eng.st.out[("on_level", SEP)] == [LV]
    ok(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 2, "to": [3000.5, 3900]}))
    assert pts_of(s)[2] == [3000.5, 3900.0]
    s.close()


def test_2_같은_자리로_옮기면_바뀌지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    rev = s.eng.rev
    assert ok(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 1, "to": [3000, 2000]})) == {"id": SEP, "changed": False} and s.eng.rev == rev
    s.close()


def test_2_두_점_사이에_점을_끼운다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    ok(s.run("spacesep.set", {"id": SEP, "op": "add", "at": 1, "to": [3300, 1000]}))     # 0 번과 1 번 사이
    assert pts_of(s) == [[3000.0, 0.0], [3300.0, 1000.0], [3000.0, 2000.0], [3000.0, 4000.0]]
    ok(s.run("spacesep.set", {"id": SEP, "op": "add", "at": 3, "to": [3200, 3000]}))     # 마지막 점 앞(끝에 이어 붙이는 것은 아니다)
    assert pts_of(s)[-2:] == [[3200.0, 3000.0], [3000.0, 4000.0]] and len(pts_of(s)) == 5
    s.close()


def test_2_점을_뺀다_남는_점이_둘_미만이면_거절한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    ok(s.run("spacesep.set", {"id": SEP, "op": "remove", "at": 1}))
    assert pts_of(s) == [[3000.0, 0.0], [3000.0, 4000.0]]
    e = err(s.run("spacesep.set", {"id": SEP, "op": "remove", "at": 0}), "CONSTRAINT", "/at")   # 점 둘에서 하나를 빼면 하나가 남는다
    assert "2개 미만" in e["message"] and len(pts_of(s)) == 2
    s.close()


def test_2_끝점을_빼면_다음_점이_끝이_된다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[3000, 0], [3000, 2000], [3000, 4000]])
    ok(s.run("spacesep.set", {"id": SEP, "op": "remove", "at": 0}))
    assert pts_of(s) == [[3000.0, 2000.0], [3000.0, 4000.0]]
    s.close()


def test_2_닫힌_분리선은_첫_점과_마지막_점이_같은_점이다(tmp_path):
    sq = [[1000, 1000], [2000, 1000], [2000, 2000], [1000, 2000], [1000, 1000]]
    s = build(tmp_path / "a.dobim")
    sep(s, pts=sq)
    ok(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 0, "to": [900, 900]}))    # 첫 점을 옮기면 마지막 점도 같이 옮겨 닫힘이 유지된다
    assert pts_of(s)[0] == pts_of(s)[-1] == [900.0, 900.0] and SS.is_closed(pts_of(s))
    ok(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 4, "to": [800, 800]}))    # 마지막 점을 옮겨도 같다
    assert pts_of(s)[0] == pts_of(s)[-1] == [800.0, 800.0]
    ok(s.run("spacesep.set", {"id": SEP, "op": "remove", "at": 0}))                    # 첫 점을 빼면 다음 점이 시작이자 끝이 된다
    assert pts_of(s) == [[2000.0, 1000.0], [2000.0, 2000.0], [1000.0, 2000.0], [2000.0, 1000.0]]
    err(s.run("spacesep.set", {"id": SEP, "op": "remove", "at": 1}), "CONSTRAINT", "/at")   # 삼각형에서 더 빼면 닫을 수 없다
    ok(s.run("spacesep.set", {"id": SEP, "op": "add", "at": 2, "to": [2500, 1500]}))
    assert SS.is_closed(pts_of(s)) and len(pts_of(s)) == 5
    ok(s.run("spacesep.set", {"id": SEP, "op": "remove", "at": 2}))                    # 안쪽 점 빼기
    assert pts_of(s) == [[2000.0, 1000.0], [2000.0, 2000.0], [1000.0, 2000.0], [2000.0, 1000.0]]
    s.close()


def test_2_열린_선의_끝을_다른_끝에_겹치면_닫힌_선이_된다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[1000, 1000], [2000, 1000], [2000, 2000], [1000, 2000]])
    ok(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 3, "to": [1000, 1000]}))
    assert SS.is_closed(pts_of(s))
    s.close()


# ---------------------------------------------------------------- 3. 오류 코드·경로(만들기와 같은 검사)
def test_3_잘못된_인자_조합은_스키마_오류다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    for args in ({"op": "move", "to": [0, 0]},                               # at 없음
                 {"op": "move", "at": 1},                                    # to 없음
                 {"op": "add", "at": 1},
                 {"op": "remove", "at": 1, "to": [0, 0]},                    # remove 에 to
                 {"at": 1},                                                  # op 없이 at
                 {"to": [1, 1], "name": "x"},                                # op 없이 to
                 {"op": "move", "at": 1, "to": [0, 0], "pts": PL3},          # 통째 교체와 함께
                 {"op": "swap", "at": 1, "to": [0, 0]},
                 {"op": "move", "at": -1, "to": [0, 0]},
                 {"op": "move", "at": 1, "to": [1e8, 0]},                    # 좌표 범위
                 {"op": "move", "at": 1, "to": [0, 0, 0]},
                 {"op": "move", "at": 1, "to": [0, 0], "arc_through": [1, 1]},
                 {"arc_through": [1, 1]},                                    # pts 없이 호
                 {}):
        r = s.run("spacesep.set", {"id": SEP, **args})
        err(r, "SCHEMA_INVALID")
    assert pts_of(s) == [[3000.0, 0.0], [3000.0, 2000.0], [3000.0, 4000.0]]
    s.close()


def test_3_점_번호가_범위_밖이면_거절한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    err(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 3, "to": [0, 0]}), "CONSTRAINT", "/at")
    err(s.run("spacesep.set", {"id": SEP, "op": "remove", "at": 3}), "CONSTRAINT", "/at")
    err(s.run("spacesep.set", {"id": SEP, "op": "add", "at": 0, "to": [0, 0]}), "CONSTRAINT", "/at")     # 첫 점 앞에는 끼우지 않는다
    err(s.run("spacesep.set", {"id": SEP, "op": "add", "at": 3, "to": [0, 0]}), "CONSTRAINT", "/at")     # 마지막 점 뒤에도(이웃한 두 점 사이만)
    assert pts_of(s) == [[3000.0, 0.0], [3000.0, 2000.0], [3000.0, 4000.0]]
    s.close()


def test_3_이웃한_점이_1mm_안이면_만들기와_같은_코드로_거절한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    err(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 1, "to": [3000, 0.5]}), "CONSTRAINT", "/to")      # 첫 점과 0.5mm
    err(s.run("spacesep.set", {"id": SEP, "op": "add", "at": 1, "to": [3000, 0.2]}), "CONSTRAINT", "/to")
    assert bad(s.run("spacesep.create", {"level": LV, "pts": [[3000, 0], [3000, 0.5]]}))["code"] == "CONSTRAINT"   # 만들기도 같은 코드
    # 빼서 이웃이 된 두 점이 1mm 안이면 거절한다(경로는 /at)
    sep(s, SEP2, [[0, 0], [1000, 0], [0.4, 0.2], [0, 1000]])
    t = s.run("spacesep.set", {"id": SEP2, "op": "remove", "at": 1})
    err(t, "CONSTRAINT", "/at")
    assert pts_of(s, SEP2) == [[0.0, 0.0], [1000.0, 0.0], [0.4, 0.2], [0.0, 1000.0]]
    s.close()


def test_3_점_수_상한_64를_넘기는_끼우기는_거절한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[100.0 * k, (k % 2) * 300.0] for k in range(SS.PTS_MAX)])
    err(s.run("spacesep.set", {"id": SEP, "op": "add", "at": 1, "to": [50, 150]}), "CONSTRAINT")
    assert len(pts_of(s)) == SS.PTS_MAX
    s.close()


def test_3_분리선이_아닌_요소와_없는_id(tmp_path):
    s = build(tmp_path / "a.dobim")
    assert bad(s.run("spacesep.set", {"id": MB, "op": "remove", "at": 0}))["code"] in ("CONSTRAINT", "NOT_FOUND", "KIND_MISMATCH")
    assert bad(s.run("spacesep.set", {"id": kit.mkid("9", 77), "op": "remove", "at": 0}))["code"] in ("CONSTRAINT", "NOT_FOUND", "KIND_MISMATCH")
    s.close()


def test_3_자기_교차는_만들기가_받아_주는_만큼_편집도_받는다(tmp_path):
    """새 판정을 만들지 않는다: spacesep.create 는 자기 교차(나비 모양)를 거절하지 않으므로 편집 결과도 같은 검사(spacesep.params_problem)만 받는다."""
    s = build(tmp_path / "a.dobim")
    assert ok(s.run("spacesep.create", {"level": LV, "pts": [[0, 0], [1000, 1000], [1000, 0], [0, 1000]]}))
    sep(s, pts=[[0, 0], [1000, 0], [1000, 1000]])
    ok(s.run("spacesep.set", {"id": SEP, "op": "add", "at": 2, "to": [0, 500]}))      # 자기 교차 모양
    assert len(pts_of(s)) == 4
    s.close()


# ---------------------------------------------------------------- 4. 실 경계: 만들기와 같은 입력
def test_4_편집한_분리선의_실_경계는_새로_그린_것과_같다(tmp_path):
    ref_rooms, ref_areas = fresh_rooms(BENT, tmp_path)
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    edit(s, op="move", at=1, to=[3500, 2000])
    r = make_rooms(s)
    assert len(r["created"]) == 2 and "separation_open" not in r
    assert rooms(s) == ref_rooms and areas(s) == ref_areas and isclose(sum(areas(s)), 22.04, abs_tol=1e-9)
    assert areas(s) != [11.02, 11.02]
    s.close()


def test_4_끼운_점과_뺀_점도_새로_그린_것과_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[3000, 0], [3000, 4000]])
    edit(s, op="add", at=1, to=[3600, 2000])
    ref_rooms, ref_areas = fresh_rooms([[3000, 0], [3600, 2000], [3000, 4000]], tmp_path)
    make_rooms(s)
    assert rooms(s) == ref_rooms and areas(s) == ref_areas
    t = build(tmp_path / "b.dobim")
    sep(t, pts=[[3000, 0], [3600, 2000], [3000, 2100], [3000, 4000]])
    edit(t, op="remove", at=2)
    rr, ra = fresh_rooms([[3000, 0], [3600, 2000], [3000, 4000]], tmp_path, "ref2.dobim")
    make_rooms(t)
    assert rooms(t) == rr and areas(t) == ra
    s.close(), t.close()


def test_4_편집한_끝도_벽_면까지_그으면_축선까지_이어_나눈다(tmp_path):
    """reach_axes(141절)는 저장된 점이 아니라 실 경계를 구할 때만 쓰는 파생 입력이라 점 편집 뒤에도 그대로 적용된다."""
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[3000, 500], [3000, 2000], [3000, 3500]])                              # 두 끝이 벽에서 떨어져 나뉘지 않는다
    assert len(make_rooms(s)["created"]) == 1
    for sid in list(s.eng.st.by_kind["space"]):
        ok(s.run("space.delete", {"id": sid}))
    edit(s, op="move", at=0, to=FACE[0])                                               # 벽 면(몸체 안)까지
    edit(s, op="move", at=2, to=FACE[1])
    r = make_rooms(s)
    assert len(r["created"]) == 2 and "separation_open" not in r and rooms(s) == sorted([LEFT, RIGHT])
    assert pts_of(s) == [[3000.0, 100.0], [3000.0, 2000.0], [3000.0, 3900.0]]           # 저장된 점은 그대로
    s.close()


def test_4_끝을_벽에서_떼면_열린_끝으로_진단한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    edit(s, op="move", at=2, to=[3000, 3000])                                           # 위 끝이 벽(y=4000)에서 1000mm
    r = make_rooms(s)
    assert len(r["created"]) == 1 and r["separation_open"] == [{"id": SEP, "point": [3000.0, 3000.0]}]
    s.close()


def test_4_위상과_옵션_소속은_편집_뒤에도_그대로다(tmp_path):
    s = build(tmp_path / "a.dobim", phases=True)
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    sep(s, pts=PL3)
    ok(s.run("phase.set", {"ids": [SEP], "created": P0}))
    ok(s.run("phase.set", {"ids": [SEP], "demolished": P1}))
    ok(s.run("dopt.assign", {"ids": [SEP], "set": SET, "option": OB}))
    for op in ({"op": "move", "at": 1, "to": [3400, 2000]}, {"op": "add", "at": 1, "to": [3200, 1000]}, {"op": "remove", "at": 1}):
        ok(s.run("spacesep.set", {"id": SEP, **op}))
    got = str(ok(s.run("element.get", {"id": SEP})))
    assert P0 in got and P1 in got and OB in got and "PhaseCreated" in got and "PhaseDemolished" in got
    assert s.eng.st.out[("on_level", SEP)] == [LV] and s.eng.st.el[SEP]["origin"] == "authored"
    # 철거 위상 기준 경계 판정이 편집 뒤에도 같다: 신설이 끝나면 분리선은 없다
    ok(s.run("phase.work.set", {"phase": P1}))
    assert len(make_rooms(s)["created"]) == 1
    s.close()


# ---------------------------------------------------------------- 5. 낡은 실 안내(warn_stale)·space.rebound ids
def test_5_점을_고친_뒤_다시_계산할_실이_있으면_경고_한_줄을_더한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    make_rooms(s)
    sep(s, pts=PL3)
    for op in ({"op": "move", "at": 1, "to": [3400, 2000]}, {"op": "add", "at": 1, "to": [3200, 1000]}, {"op": "remove", "at": 1}):
        r = s.run("spacesep.set", {"id": SEP, **op})
        assert r["ok"] and len(stale_warn(r)) == 1, op
        w = stale_warn(r)[0]
        assert "space.rebound" in w and "fill" in w and LV in w and "1개" in w
    r = s.run("spacesep.set", {"id": SEP, "op": "move", "at": 0, "to": [3000, 0]})      # 같은 자리: 바뀐 것이 없다
    assert r["ok"] and r["result"]["changed"] is False and stale_warn(r) == []
    s.close()


def test_5_실이_없거나_멀면_알리지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    assert stale_warn(s.run("spacesep.set", {"id": SEP, "op": "move", "at": 1, "to": [3400, 2000]})) == []   # 실이 하나도 없다
    t = build(tmp_path / "b.dobim")
    make_rooms(t)
    sep(t, SEP, [[7000, 0], [7000, 2000], [7000, 4000]])                                  # 건물 밖
    assert stale_warn(t.run("spacesep.set", {"id": SEP, "op": "move", "at": 1, "to": [7500, 2000]})) == []
    s.close(), t.close()


def test_5_space_rebound_ids_가_편집한_분리선이_닿은_실을_고친다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    make_rooms(s)                                                                         # 왼쪽·오른쪽 실 둘
    left, right = sorted(s.eng.st.by_kind["space"])
    edit(s, op="move", at=1, to=[3500, 2000])
    c = check(s)
    assert c["counts"]["space_stale"] == 2                                                # model.check 도 낡음을 안다
    r = rebound(s, ids=[SEP])
    assert r["expanded"] == {SEP: sorted([left, right])} and r["changed_count"] == 2 and r["targets"] == 2
    assert check(s)["counts"]["space_stale"] == 0
    ref_rooms, ref_areas = fresh_rooms(BENT, tmp_path)
    assert rooms(s) == ref_rooms and areas(s) == ref_areas
    s.close()


def test_5_space_rebound_level_과_fill_도_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    make_rooms(s)                                                                          # 실 하나(22.04)
    sep(s, pts=PL3)
    edit(s, op="move", at=1, to=[3500, 2000])
    r = rebound(s, level=LV, fill=True)
    assert r["changed_count"] == 1 and len(r["created"]) == 1
    assert sorted(areas(s)) == fresh_rooms(BENT, tmp_path)[1]
    s.close()


# ---------------------------------------------------------------- 6. 실행 취소 한 번
def test_6_실행_취소_한_번으로_돌아온다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    orig = [list(q) for q in pts_of(s)]
    for op in ({"op": "move", "at": 1, "to": [3400, 2000]}, {"op": "add", "at": 1, "to": [3200, 1000]}, {"op": "remove", "at": 1}):
        edit(s, **op)
        assert pts_of(s) != orig
        ok(s.run("history.undo"))
        assert pts_of(s) == orig, op
        ok(s.run("history.redo"))
        assert pts_of(s) != orig
        ok(s.run("history.undo"))
        assert pts_of(s) == orig
    s.close()


def test_6_dry_run_은_저장하지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    rev = s.eng.rev
    r = s.run("spacesep.set", {"id": SEP, "op": "remove", "at": 1}, dry_run=True)
    assert r["ok"] and r["dry_run"] and s.eng.rev == rev and pts_of(s) == [[3000.0, 0.0], [3000.0, 2000.0], [3000.0, 4000.0]]
    s.close()


# ---------------------------------------------------------------- 7. 그림
def test_7_평면_그림은_새로_그린_분리선과_같고_증분은_전체와_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    plan(s)
    sep(s, pts=PL3)
    edit(s, op="move", at=1, to=[3500, 2000])
    edit(s, op="add", at=2, to=[3200, 3000])
    t = build(tmp_path / "b.dobim")
    plan(t)
    sep(t, pts=[[3000, 0], [3500, 2000], [3200, 3000], [3000, 4000]])
    assert lines_of(s, VP) == lines_of(t, VP)
    segs = {tuple(sorted(((ln[1], ln[2]), (ln[3], ln[4])))) for ln in lines_of(s, VP) if ln[0] == "hatch" and ln[1] != ln[3]}   # 선분의 방향은 정규화된다
    assert segs == {((3000.0, 0.0), (3500.0, 2000.0)), ((3200.0, 3000.0), (3500.0, 2000.0)), ((3000.0, 4000.0), (3200.0, 3000.0))}   # 점 넷 = 선분 셋
    s.eng._touch_pending()
    full = s3lib.RefGraph(s3lib._Inputs(s.eng))
    g = s.eng.g
    assert g.q(D.view_lines, VP) == full.q(D.view_lines, VP) and g.q(SC.view_scene, VP) == full.q(SC.view_scene, VP)
    s.close(), t.close()


# ---------------------------------------------------------------- 8. IFC·왕복·전체 재생
def test_8_IFC_왕복과_검증(tmp_path):
    b = S.Bench(tmp_path)
    try:
        build_ifc(b)
        ok(b.run("spacesep.set", {"id": "3" + "0" * 19 + "s1", "op": "add", "at": 1, "to": [3500, 2000]}))
        ok(b.run("spacesep.set", {"id": "3" + "0" * 19 + "s1", "op": "move", "at": 0, "to": [3000, 100]}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert file_errors(f) == []
        x = f.by_guid("3" + "0" * 19 + "s1")
        poly = x.Representation.Representations[0].Items[0].Elements[0]
        assert [tuple(p.Coordinates) for p in poly.Points] == [(3000.0, 100.0), (3500.0, 2000.0), (3000.0, 4000.0)]
        r3 = b.destructive("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        assert file_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_8_전체_재생과_새로_열기와_IFC_검증이_같다(tmp_path):
    s = build(tmp_path / "a.dobim", phases=True)
    sep(s, pts=PL3)
    sep(s, SEP2, [[3000, 2000], [6000, 2000]])
    make_rooms(s)
    edit(s, op="move", at=1, to=[3400, 2000])
    edit(s, op="add", at=1, to=[3200, 1000])
    edit(s, SEP2, op="add", at=1, to=[4500, 2100])
    ok(s.run("history.undo"))
    ok(s.run("history.redo"))
    s.eng.sync()
    r = kit.full_check(s, tmp_path, validate=True)
    assert r["ok"], r["diffs"]
    s.close()


# ---------------------------------------------------------------- 9. 원호 분리선
ARC_P = [[3000, 0], [3000, 4000]]
ARC_T = [4000, 2000]                                  # 현 4000, 호 높이 1000: 반지름 2500


def arc_sep(s, sid=SEP, **kw):
    r = s.run("spacesep.create", {"id": sid, "level": LV, "pts": ARC_P, "arc_through": ARC_T, **kw})
    s.eng.sync()
    return r


def test_9_원호를_꺾은선_점으로_펴서_저장한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    r = arc_sep(s)
    assert r["ok"] and r["result"] == {"id": SEP}
    p = pts_of(s)
    assert p[0] == [3000.0, 0.0] and p[-1] == [3000.0, 4000.0]                               # 시작·끝은 준 점 그대로
    assert 2 <= len(p) <= SS.PTS_MAX and set(s.eng.st.el[SEP]["params"]) == {"name", "pts"}   # 호 정보는 저장하지 않는다(저장 형식은 그대로)
    cx, cy, rad = 1500.0, 2000.0, 2500.0                                                      # (3000,0)·(3000,4000)·(4000,2000)을 지나는 원
    assert all(abs(hypot(x - cx, y - cy) - rad) < 1e-3 for x, y in p)                         # 모든 점이 원 위에 있다
    assert max(x for x, _y in p) <= 4000.0 + 1e-3 and any(abs(x - 4000.0) < 12 for x, _y in p)
    # 이웃한 두 점의 현-호 거리(= 반지름 - 현의 거리)는 2mm 이하(도면 조각과 같은 허용 오차)
    for a, b in zip(p, p[1:]):
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        assert rad - hypot(mx - cx, my - cy) <= 2.0 + 1e-6
    s.close()


def test_9_펴는_조각은_곡선_벽의_도면_조각과_같다(tmp_path):
    from dobim_core import arcgeom as AG
    ai = AG.info([3000.0, 0.0, 3000.0, 4000.0], ARC_T)
    s = build(tmp_path / "a.dobim")
    arc_sep(s)
    assert len(pts_of(s)) == AG.facet_n(ai) + 1
    s.close()


def test_9_원호_분리선도_실을_나누고_면적_합이_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    arc_sep(s)
    r = make_rooms(s)
    assert len(r["created"]) == 2 and "separation_open" not in r
    a = areas(s)
    assert isclose(sum(a), 22.04, abs_tol=1e-9) and 13.6 < max(a) < 13.9                    # 왼쪽 11.02 + 호가 부풀린 쪽(약 2.8 ㎡)
    t = build(tmp_path / "b.dobim")
    sep(t, pts=pts_of(s))                                                                    # 같은 점의 꺾은선으로 그린 것과 같은 경계
    make_rooms(t)
    assert rooms(t) == rooms(s)
    s.close(), t.close()


def test_9_고치기에도_주고_점_편집으로_더_다듬을_수_있다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=PL3)
    assert ok(s.run("spacesep.set", {"id": SEP, "pts": ARC_P, "arc_through": ARC_T})) == {"id": SEP, "changed": True}
    n = len(pts_of(s))
    assert n > 10 and pts_of(s)[0] == [3000.0, 0.0]
    ok(s.run("spacesep.set", {"id": SEP, "op": "move", "at": n // 2, "to": [4500, 2000]}))   # 펴진 점 하나를 더 옮긴다
    assert pts_of(s)[n // 2] == [4500.0, 2000.0] and len(pts_of(s)) == n
    s.close()


def test_9_잘못된_호는_거절한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    err(s.run("spacesep.create", {"level": LV, "pts": PL3, "arc_through": ARC_T}), "CONSTRAINT", "/pts")            # 시작·끝 둘이어야 한다
    err(s.run("spacesep.create", {"level": LV, "pts": ARC_P, "arc_through": [3000, 2000]}), "CONSTRAINT", "/arc_through")   # 한 직선 위
    err(s.run("spacesep.create", {"level": LV, "pts": ARC_P, "arc_through": [3000.4, 2000]}), "CONSTRAINT", "/arc_through")  # 현에서 1mm 미만(거의 직선)
    err(s.run("spacesep.create", {"level": LV, "pts": [[3000, 0], [3000.5, 0]], "arc_through": [3000.2, 5]}), "CONSTRAINT")    # 시작·끝 1mm 미만
    err(s.run("spacesep.create", {"level": LV, "pts": [[1000 * 0.9848077530122080, 173.64817766693033], [1000 * 0.9848077530122080, -173.64817766693033]],
                                  "arc_through": [-1000, 0]}), "CONSTRAINT", "/arc_through")                          # 340도 호는 점이 64개를 넘는다
    err(s.run("spacesep.create", {"level": LV, "pts": ARC_P, "arc_through": [4000]}), "SCHEMA_INVALID")
    assert not s.eng.st.by_kind.get("spacesep")
    s.close()


# ---------------------------------------------------------------- 10. 하위호환
def test_10_새_인자를_주지_않으면_이전과_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    assert sep(s) == {"id": SEP}
    assert s.eng.st.el[SEP]["params"] == {"name": f"SEP-{SEP[-6:]}", "pts": [[3000.0, 0.0], [3000.0, 4000.0]]}
    assert ok(s.run("spacesep.set", {"id": SEP, "pts": [[3500, 0], [3500, 4000]], "name": "칸"})) == {"id": SEP, "changed": True}
    assert ok(s.run("spacesep.set", {"id": SEP, "name": "칸"})) == {"id": SEP, "changed": False}
    err(s.run("spacesep.set", {"id": SEP}), "SCHEMA_INVALID")
    err(s.run("spacesep.set", {"id": SEP, "pts": [[0, 0], [0, 0.2]]}), "CONSTRAINT", "/pts")      # 통째 교체의 오류 경로는 그대로 /pts
    s.close()


def test_10_레지스트리_개수와_요약_길이(tmp_path):
    from dobim_core import registry
    reg = registry.load()
    assert len(reg) == 448 and "spacesep.create" in reg and "spacesep.set" in reg                 # 새 명령 없음
    assert len(reg["spacesep.create"].summary) <= 220 and len(reg["spacesep.set"].summary) <= 220
    assert len(reg["spacesep.set"].examples) == 4 and len(reg["spacesep.create"].examples) == 2
    for name in ("spacesep.set", "spacesep.create"):
        for ex in reg[name].examples:
            reg[name].args_model.model_validate(ex)


def test_10_순수_함수_edit_points와_arc_points():
    p = [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0]]
    assert SS.edit_points(p, "move", 1, [5, 5]) == [[0.0, 0.0], [5.0, 5.0], [10.0, 10.0]] and p[1] == [10.0, 0.0]    # 입력은 바꾸지 않는다
    assert SS.edit_points(p, "add", 1, [5, 0]) == [[0.0, 0.0], [5.0, 0.0], [10.0, 0.0], [10.0, 10.0]]
    assert SS.edit_points(p, "remove", 2) == [[0.0, 0.0], [10.0, 0.0]]
    with pytest.raises(SS.PointEditError) as e:
        SS.edit_points(p[:2], "remove", 0)
    assert e.value.path == "/at"
    a = SS.arc_points((0, 0), (2000, 0), (1000, 500))
    assert a[0] == [0.0, 0.0] and a[-1] == [2000.0, 0.0] and len(a) > 5
    assert SS.arc_points((0, 0), (2000, 0), (1000, 500)) == a                                         # 결정적(같은 입력 같은 출력)
