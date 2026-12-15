# SPDX-License-Identifier: MPL-2.0
"""W2 여든한 번째 PR(실 분리선 = 방 분리선, baseline.md 140절).

실 경계는 벽으로만 정해져(132·133) 벽 없이 열린 공간(거실·주방, 로비·복도)을 방 둘로 나눌 수 없었다. 이번에 레벨 위의 폴리라인 요소 `spacesep`(IfcVirtualElement)을 두고
space.from_walls·space.rebound·model.check 가 그 선을 **두께 0 인 벽**처럼(같은 판정 viewphase.bound_pred) 경계 입력에 넣는다.
1. 만들기·고치기·지우기·되돌리기·복사·회전·대칭  2. 실 경계(나눔·면적 합·끝이 닿지 않음·허용 오차·섬)  3. 위상·옵션  4. 낡음·다시 계산  5. 그림·VG·일람표  6. IFC  7. 하위호환
합성 데이터만 쓴다."""
import sys
from math import isclose

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.validate
import pytest

import kit
from conftest import ROOT
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import phases as PH
from dobim_core import scene as SC
from dobim_core import spacesep as SS
from dobim_core import viewvg as VG

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

LV, LV2 = F.LV1, F.LV2
P0, P1 = "기존", "신설"
SET, OA, OB = "배치", "A안", "B안"
WALL = {"level": LV, "thickness": 200, "height": 3000}
MB, MR, MT, ML = (kit.mkid("1", n) for n in range(980, 984))
AX = {MB: [0, 0, 6000, 0], MR: [6000, 0, 6000, 4000], MT: [6000, 4000, 0, 4000], ML: [0, 4000, 0, 0]}   # 본관 6000 x 4000, 벽 두께 200: 안쪽 면 5800 x 3800 = 22.04 ㎡
SEP, SEP2, SEP3 = (kit.mkid("9", n) for n in (990, 991, 992))
VP, VS, VE, VR, VA, VP2 = (kit.mkid("4", n) for n in (981, 982, 983, 984, 985, 986))   # 평면·단면·입면·반사 천장·면적 평면·2F 평면
MID = [[3000, 0], [3000, 4000]]                                                         # 본관을 가운데서 가르는 분리선(벽 중심선에 닿는다)
BOX = ((100.0, 100.0), (100.0, 3900.0), (5900.0, 100.0), (5900.0, 3900.0))
LEFT = ((100.0, 100.0), (100.0, 3900.0), (3000.0, 100.0), (3000.0, 3900.0))             # 분리선 x=3000 의 왼쪽: 2900 x 3800 = 11.02 ㎡
RIGHT = ((3000.0, 100.0), (3000.0, 3900.0), (5900.0, 100.0), (5900.0, 3900.0))


def ok(r):
    assert r["ok"], r
    return r["result"]


def bad(r):
    assert not r["ok"], r
    return r["error"]


def build(path, phases=False, walls=(MB, MR, MT, ML)):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("level.create", {"id": LV2, "name": "2F", "elevation": 3300}))
    for w in walls:
        ok(s.run("wall.create", {"id": w, "axis": AX[w], **WALL}))
    if phases:
        ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(s.run("phase.add", {"name": P1}))
    s.eng.sync()
    return s


def sep(s, sid=SEP, pts=MID, level=LV, **kw):
    r = ok(s.run("spacesep.create", {"id": sid, "level": level, "pts": pts, **kw}))
    s.eng.sync()
    return r


def rooms(s):
    return sorted(tuple(sorted(tuple(map(float, q)) for q in r["params"]["boundary"])) for r in s.eng.st.el.values() if r["kind"] == "space")


def box_of(s, sid):
    return tuple(sorted(tuple(map(float, q)) for q in s.eng.st.el[sid]["params"]["boundary"]))


def areas(s):
    return sorted(ok(s.run("element.get", {"id": i}))["derived"]["area_m2"] for i in s.eng.st.by_kind.get("space", ()))


def make_rooms(s, **kw):
    r = ok(s.run("space.from_walls", {"level": LV, "all": True, **kw}))
    s.eng.sync()
    return r


def rebound(s, **kw):
    r = ok(s.run("space.rebound", kw))
    s.eng.sync()
    return r


def check(s, **kw):
    return ok(s.run("model.check", kw))


def g_of(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def lines_of(s, v):
    return g_of(s).q(D.view_lines, v)


SEPLINE = ("hatch", 3000.0, 0.0, 3000.0, 4000.0)   # 분리선의 평면 그림(가는 선 등급)


def plan(s, vid=VP, level=LV):
    ok(s.run("view.create", {"id": vid, "name": f"평면 {vid[-3:]}", "type": "plan", "level": level}))
    s.eng.sync()
    return vid


# ---------------------------------------------------------------- 1. 만들기·고치기·지우기·되돌리기·복사·회전·대칭
def test_1_만들기는_레벨_위_폴리라인_요소를_저장한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    assert sep(s) == {"id": SEP}
    row = s.eng.st.el[SEP]
    assert row["kind"] == "spacesep" and row["ifc_class"] == "IfcVirtualElement" and row["origin"] == "authored"
    assert row["params"] == {"name": f"SEP-{SEP[-6:]}", "pts": [[3000.0, 0.0], [3000.0, 4000.0]]}
    assert s.eng.st.out[("on_level", SEP)] == [LV]
    r = ok(s.run("spacesep.create", {"level": LV, "pts": [[0, 1000], [1000, 1000], [1000, 2000]], "name": "거실-주방"}))   # id·이름 지정, 꺾은선
    assert s.eng.st.el[r["id"]]["params"] == {"name": "거실-주방", "pts": [[0.0, 1000.0], [1000.0, 1000.0], [1000.0, 2000.0]]}
    assert ok(s.run("model.stats", {}))["counts"]["spacesep"] == 2
    s.close()


def test_1_잘못된_입력은_거절한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    assert bad(s.run("spacesep.create", {"level": LV, "pts": [[0, 0]]}))["code"] == "SCHEMA_INVALID"                       # 점 하나
    assert bad(s.run("spacesep.create", {"level": LV, "pts": [[0, 0]] * 65}))["code"] == "SCHEMA_INVALID"                   # 점 65개
    assert bad(s.run("spacesep.create", {"level": LV, "pts": [[0, 0], [0.5, 0]]}))["code"] == "CONSTRAINT"                   # 이웃한 점 1mm 미만
    assert bad(s.run("spacesep.create", {"level": LV, "pts": [[0, 0], [1000, 0], [0, 0]]}))["code"] == "CONSTRAINT"         # 닫히려면 점 4개 이상
    assert bad(s.run("spacesep.create", {"level": MB, "pts": MID}))["code"] in ("CONSTRAINT", "NOT_FOUND", "KIND_MISMATCH")  # 레벨이 아니다
    assert bad(s.run("spacesep.create", {"level": kit.mkid("3", 99), "pts": MID}))["code"] in ("CONSTRAINT", "NOT_FOUND")    # 없는 레벨
    assert bad(s.run("spacesep.create", {"level": LV, "pts": [[0, 0], [1e8, 0]]}))["code"] == "SCHEMA_INVALID"               # 좌표 범위
    sep(s)
    assert bad(s.run("spacesep.create", {"id": SEP, "level": LV, "pts": MID}))["code"] == "CONSTRAINT"                       # 이미 있는 id
    assert s.eng.st.by_kind["spacesep"] == {SEP}
    s.close()


def test_1_고치기와_지우기와_되돌리기(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s)
    assert ok(s.run("spacesep.set", {"id": SEP, "pts": [[3500, 0], [3500, 4000]], "name": "칸"})) == {"id": SEP, "changed": True}
    assert s.eng.st.el[SEP]["params"] == {"name": "칸", "pts": [[3500.0, 0.0], [3500.0, 4000.0]]}
    rev = s.eng.rev
    assert ok(s.run("spacesep.set", {"id": SEP, "pts": [[3500, 0], [3500, 4000]]})) == {"id": SEP, "changed": False} and s.eng.rev == rev   # 같은 값이면 바뀌지 않는다
    assert bad(s.run("spacesep.set", {"id": SEP}))["code"] == "SCHEMA_INVALID"
    assert bad(s.run("spacesep.set", {"id": SEP, "pts": [[0, 0], [0, 0.2]]}))["code"] == "CONSTRAINT"
    assert bad(s.run("spacesep.set", {"id": MB, "name": "x"}))["code"] in ("CONSTRAINT", "NOT_FOUND", "KIND_MISMATCH")                  # 벽은 실 분리선이 아니다
    ok(s.run("history.undo"))
    assert s.eng.st.el[SEP]["params"]["pts"] == [[3000.0, 0.0], [3000.0, 4000.0]]
    ok(s.run("history.redo"))
    assert s.eng.st.el[SEP]["params"]["pts"] == [[3500.0, 0.0], [3500.0, 4000.0]]
    ok(s.run("element.delete", {"id": SEP}))                                                      # 지우기는 공통 명령
    assert SEP not in s.eng.st.el and not s.eng.st.out.get(("on_level", SEP))
    ok(s.run("history.undo"))
    assert SEP in s.eng.st.el and s.eng.st.out[("on_level", SEP)] == [LV]
    s.close()


def test_1_복사_회전_대칭은_점을_같은_변환으로_옮긴다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s)
    c = ok(s.run("element.copy", {"ids": [SEP], "dx": 1000, "dy": 0}))
    new = s.eng.st.by_kind["spacesep"] - {SEP}
    assert len(new) == 1
    n = next(iter(new))
    assert s.eng.st.el[n]["params"]["pts"] == [[4000.0, 0.0], [4000.0, 4000.0]] and s.eng.st.out[("on_level", n)] == [LV]
    assert s.eng.st.el[n]["params"]["name"] == f"SEP-{n[-6:]}"                                   # 자동 이름은 새 id 를 따른다
    ok(s.run("element.rotate", {"ids": [SEP], "center": [3000, 2000], "angle": 90}))
    p = s.eng.st.el[SEP]["params"]["pts"]
    assert p == [[5000.0, 2000.0], [1000.0, 2000.0]]                                              # 세로선이 가로선이 된다
    ok(s.run("element.mirror", {"ids": [SEP], "axis": [0, 1000, 6000, 1000]}))
    assert s.eng.st.el[SEP]["params"]["pts"] == [[5000.0, 0.0], [1000.0, 0.0]]
    c2 = ok(s.run("element.copy", {"ids": [SEP], "level": LV2}))                                  # 다른 레벨로 복사
    on2 = [e for e in s.eng.st.by_kind["spacesep"] if s.eng.st.out[("on_level", e)] == [LV2]]
    assert len(on2) == 1 and c and c2
    s.close()


def test_1_위상을_가질_수_있는_종류다():
    """모델 선은 기준 요소(REFERENCE_KINDS)라 위상·옵션 속성을 줄 수 없어 표시 방식으로는 철거된 분리선을 경계에서 뺄 수 없다. 새 종류는 geometric 이라 phase.set·dopt.assign 을 받는다."""
    assert "spacesep" in PH.phaseable_kinds() and "spacesep" not in PH.REFERENCE_KINDS
    assert "modelline" in PH.REFERENCE_KINDS and "modelline" not in PH.phaseable_kinds()
    assert K.ELEMENT_KINDS["spacesep"].ifc and K.ELEMENT_KINDS["spacesep"].ifc_class == "IfcVirtualElement" and "spacesep" not in K.NON_IFC_KINDS
    assert "spacesep" in K.VG_CATS and "spacesep" not in K.VG_FILTER_CATS and "spacesep" in K.REL_KINDS["on_level"].src


# ---------------------------------------------------------------- 2. 실 경계
def test_2_분리선이_벽과_만나_닫히면_실이_나뉘고_면적_합이_같다(tmp_path):
    """재현: 벽이 없는 선으로는 열린 공간을 나눌 수 없었다(main 에는 실 분리선이 없다). 분리선을 더하면 같은 영역이 둘로 나뉘고 면적 합은 나누기 전과 같다(분리선은 두께 0)."""
    s = build(tmp_path / "a.dobim")
    whole = make_rooms(s)["created"]
    assert rooms(s) == [BOX] and areas(s) == [22.04]
    for sid in whole:
        ok(s.run("space.delete", {"id": sid}))
    sep(s)
    r = make_rooms(s)
    assert len(r["created"]) == 2 and r["skipped"] == [] and r["regions"] == 2 and "separation_open" not in r
    assert rooms(s) == sorted([LEFT, RIGHT])                                                       # 분리선 쪽 경계는 선 위치 x=3000 그대로
    a = areas(s)
    assert a == [11.02, 11.02] and isclose(sum(a), 22.04, abs_tol=1e-9)
    s.close()


def test_2_분리선_쪽_경계는_마감_중심_방식과_관계없이_선_위치다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s)
    make_rooms(s, edge="center")
    assert rooms(s) == sorted([((0.0, 0.0), (0.0, 4000.0), (3000.0, 0.0), (3000.0, 4000.0)), ((3000.0, 0.0), (3000.0, 4000.0), (6000.0, 0.0), (6000.0, 4000.0))])
    for sid in list(s.eng.st.by_kind["space"]):
        ok(s.run("space.delete", {"id": sid}))
    make_rooms(s, edge="inner")
    xs = sorted({x for b in rooms(s) for x, _y in b})
    assert xs == [100.0, 3000.0, 5900.0]                                                           # 벽 쪽은 안쪽 면(100·5900), 분리선 쪽은 3000 한 값
    s.close()


def test_2_끝이_벽에_닿지_않으면_나뉘지_않고_진단한다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[3000, 0], [3000, 3500]])                                                          # 위 끝이 벽(y=4000)에서 500mm 떨어졌다
    r = make_rooms(s)
    assert len(r["created"]) == 1 and rooms(s) == [BOX]
    assert r["separation_open"] == [{"id": SEP, "point": [3000.0, 3500.0]}]
    assert any("닿지 않은" in w for w in s.run("space.from_walls", {"level": LV, "all": True})["warnings"])
    rb = rebound(s)                                                                                # 다시 계산도 같은 진단
    assert rb["separation_open"] == [{"id": SEP, "point": [3000.0, 3500.0]}] and rb["changed"] == []
    ok(s.run("spacesep.set", {"id": SEP, "pts": [[3000, 0], [3000, 4000]]}))                       # 끝을 벽까지 이으면 나뉜다
    s.eng.sync()
    assert "separation_open" not in rebound(s) and len(rooms(s)) == 1
    assert "separation_open" not in make_rooms(s) and len(rooms(s)) == 2
    s.close()


def test_2_허용_오차는_벽_끝과_같은_1mm다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[3000, 0.5], [3000, 3999.5]])                                                      # 두 끝이 벽 축선에서 0.5mm
    assert len(make_rooms(s)["created"]) == 2
    t = build(tmp_path / "b.dobim")
    sep(t, pts=[[3000, 150], [3000, 3850]])                                                        # 벽 몸체(축선에서 두께/2 + 1mm = 101mm) 밖 150mm 라 닿지 않는다(W2 여든두 번째 PR: 몸체 안 끝은 축선까지 이어 본다 -> 이전의 2mm 는 몸체 안이라 나뉜다)
    r = make_rooms(t)
    assert len(r["created"]) == 1 and len(r["separation_open"]) == 2
    s.close(), t.close()


def test_2_분리선_둘이_만나_셋으로_나누고_꺾은선도_된다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s)
    sep(s, SEP2, [[3000, 2000], [6000, 2000]])                                                    # 첫 선의 가운데에서 오른쪽 벽까지(분리선끼리 만난다)
    make_rooms(s)
    a = areas(s)
    assert len(a) == 3 and a == [5.51, 5.51, 11.02] and isclose(sum(a), 22.04, abs_tol=1e-9)
    t = build(tmp_path / "b.dobim")
    sep(t, pts=[[2000, 0], [2000, 2000], [6000, 2000]])                                           # 꺾은선 하나로 L 자 가름
    make_rooms(t)
    b = areas(t)
    assert len(b) == 2 and isclose(sum(b), 22.04, abs_tol=1e-9)
    s.close(), t.close()


def test_2_닫힌_분리선은_섬이_되어_안쪽_방과_바깥_방으로_나눈다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, pts=[[1000, 1000], [2000, 1000], [2000, 2000], [1000, 2000], [1000, 1000]])           # 벽에 닿지 않는 닫힌 선
    r = make_rooms(s)
    assert len(r["created"]) == 2 and "separation_open" not in r                                   # 닫힌 선은 끝이 없다
    a = areas(s)
    assert a == [1.0, 21.04] and isclose(sum(a), 22.04, abs_tol=1e-9)                              # 안쪽 1 ㎡ + 바깥 방(구멍 뺀 21.04)
    s.close()


def test_2_다른_레벨의_분리선은_이_레벨_실을_나누지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s, level=LV2)
    make_rooms(s)
    assert rooms(s) == [BOX]
    s.close()


# ---------------------------------------------------------------- 3. 위상·디자인 옵션: 벽과 같은 bound_pred
def test_3_철거된_분리선은_그_위상_실의_경계가_아니다(tmp_path):
    s = build(tmp_path / "a.dobim", phases=True)
    sep(s)                                                                                         # 새 요소는 신설에서 짓는다(작업 위상 = 마지막 위상)
    ok(s.run("phase.set", {"ids": [SEP], "created": P0}))                                          # 기존에서 짓고
    ok(s.run("phase.set", {"ids": [SEP], "demolished": P1}))                                       # 신설에서 철거한다
    ok(s.run("phase.work.set", {"phase": P0}))
    old = make_rooms(s)["created"]                                                                 # 기존이 끝났을 때 분리선이 서 있다 -> 둘
    ok(s.run("phase.work.set", {"phase": P1}))
    new = make_rooms(s)["created"]                                                                 # 신설이 끝났을 때 없다 -> 하나
    assert len(old) == 2 and len(new) == 1 and rooms(s) == sorted([LEFT, RIGHT, BOX])
    r = rebound(s)                                                                                 # 다른 위상의 겹침은 중복이 아니다
    assert r["changed"] == [] and r["unchanged"] == 3 and r["redundant"] == []
    ok(s.run("phase.set", {"ids": [SEP], "demolished": P0}))                                       # 기존에서 철거하는 것으로 고치면 기존 실도 합쳐진다
    r2 = rebound(s)
    assert sorted(c["id"] for c in r2["changed"]) == sorted(old) and r2["redundant"] == [{"level": LV, "ids": sorted(old)}]
    s.close()


def test_3_옵션_밖의_분리선은_경계가_아니다(tmp_path):
    s = build(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    sep(s)
    ok(s.run("dopt.assign", {"ids": [SEP], "set": SET, "option": OB}))                              # 분리선은 B안(주 옵션 A안이 아니다)
    main = make_rooms(s)["created"]                                                                # 작업 옵션 없음: 주 옵션 구성 -> 분리선 없다
    ok(s.run("dopt.work.set", {"set": SET, "option": OB}))
    bro = make_rooms(s)["created"]                                                                 # B안 구성 -> 분리선이 서 있다
    assert len(main) == 1 and len(bro) == 2 and rooms(s) == sorted([BOX, LEFT, RIGHT])
    s.close()


def test_3_새_분리선은_작업_위상으로_생성_위상이_표시된다(tmp_path):
    s = build(tmp_path / "a.dobim", phases=True)
    sep(s)
    assert ok(s.run("phase.list", {}))["phases"][1]["created"] >= 1
    marks = ok(s.run("element.get", {"id": SEP}))
    assert "PhaseCreated" in str(marks) and P1 in str(marks)
    s.close()


# ---------------------------------------------------------------- 4. 낡음·다시 계산 (자동 재계산은 하지 않는다: 133.2)
def test_4_분리선을_더하면_낡음으로_알리고_다시_계산과_만들기로_둘로_나뉜다(tmp_path):
    s = build(tmp_path / "a.dobim")
    (rid,) = make_rooms(s)["created"]
    assert check(s)["counts"]["space_stale"] == 0
    sep(s)
    assert box_of(s, rid) == BOX                                                                   # 자동으로 따라가지 않는다
    c = check(s)
    assert c["counts"]["space_stale"] == 1 and "22.04 -> 11.02" in c["items"][0]["msg"]
    r = rebound(s)
    assert r["changed"] == [{"id": rid, "before_m2": 22.04, "area_m2": 11.02}] and r["redundant"] == []
    assert check(s)["counts"]["space_stale"] == 0 and box_of(s, rid) in (LEFT, RIGHT)
    r2 = make_rooms(s)                                                                             # 남은 반쪽에 실을 만든다(이미 있는 반쪽은 건너뛴다)
    assert len(r2["created"]) == 1 and len(r2["skipped"]) == 1
    assert areas(s) == [11.02, 11.02] and isclose(sum(areas(s)), 22.04, abs_tol=1e-9)
    s.close()


def test_4_분리선을_옮기면_낡음이_알리고_다시_계산이_고친다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s)
    make_rooms(s)
    before = rooms(s)
    ok(s.run("spacesep.set", {"id": SEP, "pts": [[3500, 0], [3500, 4000]]}))
    s.eng.sync()
    assert rooms(s) == before                                                                       # 자동 재계산은 하지 않는다
    c = check(s)
    assert c["counts"]["space_stale"] == 2 and c["counts"]["space_redundant"] == 0
    r = rebound(s)
    assert r["changed_count"] == 2 and r["not_enclosed"] == [] and r["redundant"] == []
    assert areas(s) == [9.12, 12.92] and isclose(sum(areas(s)), 22.04, abs_tol=1e-9)               # 3400 x 3800 + 2400 x 3800
    assert check(s)["counts"]["space_stale"] == 0
    s.close()


def test_4_분리선을_지우면_두_실이_같은_영역이_되어_중복으로_알린다(tmp_path):
    s = build(tmp_path / "a.dobim")
    sep(s)
    a, b = make_rooms(s)["created"]
    ok(s.run("element.delete", {"id": SEP}))
    s.eng.sync()
    assert check(s)["counts"]["space_stale"] == 2
    r = rebound(s)
    assert r["changed_count"] == 2 and r["redundant"] == [{"level": LV, "ids": sorted([a, b])}]
    assert rooms(s) == [BOX, BOX]
    s.close()


def test_4_분리선_위의_실_경계는_열린_경계로_알리지_않는다(tmp_path):
    """model.check 의 space_open 은 경계 변을 같은 레벨 벽이 덮는지 본다. 분리선 위의 변은 분리선(두께 0)이 덮는다."""
    s = build(tmp_path / "a.dobim")
    sep(s)
    make_rooms(s)
    c = check(s)
    assert c["counts"]["space_open"] == 0 and c["problems"] == 0
    s.close()


def test_4_분리선이_없는_프로젝트의_응답은_이전과_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    r = make_rooms(s)
    assert set(r) == {"created", "skipped", "regions"}                                              # separation_open 키 없음
    rb = rebound(s)
    assert set(rb) == {"targets", "changed", "changed_count", "unchanged", "not_enclosed", "redundant"}
    c = check(s)
    assert set(c["counts"]) == {"short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open", "space_unenclosed", "space_redundant", "space_stale"}
    assert "spacesep" not in ok(s.run("model.stats", {}))["counts"]
    s.close()


# ---------------------------------------------------------------- 5. 그림·VG·일람표
def test_5_평면에_가는_선으로_그리고_단면_입면_반사_천장_면적_평면에는_그리지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    plan(s)
    ok(s.run("view.create", {"id": VS, "name": "단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))
    ok(s.run("view.create", {"id": VE, "name": "입면", "type": "elevation", "dir": "S"}))
    ok(s.run("view.rcp", {"id": VR, "name": "RCP", "level": LV}))
    ok(s.run("view.area_plan", {"id": VA, "name": "면적", "level": LV, "scheme": "gross"}))
    plan(s, VP2, LV2)
    s.eng.sync()
    before = {v: lines_of(s, v) for v in (VP, VS, VE, VR, VA, VP2)}
    assert SEPLINE not in before[VP]
    sep(s)
    after = {v: lines_of(s, v) for v in (VP, VS, VE, VR, VA, VP2)}
    assert SEPLINE in after[VP] and set(after[VP]) - set(before[VP]) == {SEPLINE}                   # 평면에만, 선 하나
    for v in (VS, VE, VR, VA, VP2):                                                                 # 다른 뷰의 선분은 그대로(2F 평면은 다른 레벨이라 안 보인다)
        assert after[v] == before[v], v
    s.close()


def test_5_VG_범주로_숨기고_다른_뷰는_그대로다(tmp_path):
    s = build(tmp_path / "a.dobim")
    plan(s)
    plan(s, VP2.replace("986", "987"))
    sep(s)
    g = g_of(s)
    assert SEPLINE in g.q(D.view_lines, VP)
    ok(s.run("view.vg.set", {"id": VP, "category": "spacesep", "color": "#ff00ff"}))               # 색 재정의: 그려진다(색이 있는 선은 재정의 항목으로 나온다)
    s.eng.sync()
    vg = g_of(s).q(VG.vg_view, VP)
    assert vg is not None and vg[5]["hidden"] == 0 and any(it[0] == "line" and it[1] == SEP and it[4] == "#ff00ff" for it in vg[3])
    ok(s.run("view.vg.set", {"id": VP, "category": "spacesep", "hidden": True}))                    # 기존 VG 로 숨긴다
    s.eng.sync()
    vg = g_of(s).q(VG.vg_view, VP)
    assert SEPLINE not in vg[0] and vg[5]["hidden"] == 1 and not any(it[1] == SEP for it in vg[3])
    assert any(it[0] == "spacesep" for it in g_of(s).q(SC.view_scene, VP2.replace("986", "987")))   # 다른 평면(VG 없음)은 그대로 낸다
    assert any(it[0] == "spacesep" for it in g_of(s).q(SC.view_scene, VP)) and not any(it[0] == "spacesep" for it in g_of(s).q(VG.shown_scene, VP))   # GUI 장면에서는 숨은 요소를 뺀다
    ok(s.run("view.vg.set", {"id": VP, "category": "spacesep", "hidden": False}))
    s.eng.sync()
    assert any(it[0] == "spacesep" for it in g_of(s).q(VG.shown_scene, VP))
    s.close()


def test_5_위상_필터가_분리선_그림에_걸린다(tmp_path):
    """분리선은 기준 요소가 아니라 위상 속성을 가지므로 뷰의 위상 필터를 다른 모델 요소처럼 받는다(기존 = 회색, 신설만 뷰에서는 숨는다)."""
    s = build(tmp_path / "a.dobim", phases=True)
    plan(s)
    sep(s)
    ok(s.run("phase.set", {"ids": [SEP], "created": P0}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "new"}))
    s.eng.sync()
    vg = g_of(s).q(VG.vg_view, VP)
    assert vg[5]["hidden"] == 5 and SEPLINE not in vg[0] and not any(it[1] == SEP for it in vg[3])   # 기존 벽 4개와 분리선 1개가 숨는다
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "all"}))
    s.eng.sync()
    vg = g_of(s).q(VG.vg_view, VP)
    assert vg[5]["hidden"] == 0 and any(it[0] == "line" and it[1] == SEP and it[4] == PH.GRAY for it in vg[3])
    s.close()


def test_5_일람표와_물량에_세지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim")
    w0 = ok(s.run("schedule.table", {"category": "walls", "fields": ["id"]}))
    sp0 = ok(s.run("schedule.table", {"category": "rooms", "fields": ["id"]}))
    sep(s)
    make_rooms(s)
    assert ok(s.run("schedule.table", {"category": "walls", "fields": ["id"]})) == w0
    assert len(ok(s.run("schedule.table", {"category": "rooms", "fields": ["id"]}))["items"]) == 2 and len(sp0["items"]) == 0
    c = ok(s.run("model.stats", {}))["counts"]
    assert c["wall"] == 4 and c["spacesep"] == 1
    s.close()


def test_5_증분_그림은_전체_계산과_같다(tmp_path):
    s = build(tmp_path / "a.dobim")
    plan(s)
    sep(s)
    ok(s.run("spacesep.set", {"id": SEP, "pts": [[2500, 0], [2500, 4000]]}))
    s.eng.sync()
    s.eng._touch_pending()
    full = s3lib.RefGraph(s3lib._Inputs(s.eng))
    g = s.eng.g
    assert g.q(D.view_lines, VP) == full.q(D.view_lines, VP) and g.q(SC.view_scene, VP) == full.q(SC.view_scene, VP)
    assert ("hatch", 2500.0, 0.0, 2500.0, 4000.0) in g.q(D.view_lines, VP)
    s.close()


# ---------------------------------------------------------------- 6. IFC 매핑과 왕복
def file_errors(f) -> list:
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]


IS = "3" + "0" * 19 + "s1"   # IFC 왕복용 id(GlobalId 첫 글자는 0~3)
IW4 = "1" + "0" * 20 + "4"


def build_ifc(b):
    S.build_authored(b)
    ok(b.run("wall.create", {"id": IW4, "level": F.LV1, "axis": [0, 4000, 0, 0], "thickness": 200, "height": 3000}))   # 기준 프로젝트의 열린 변을 닫는다
    ok(b.run("spacesep.create", {"id": IS, "level": F.LV1, "pts": [[3000, 0], [3000, 4000]], "name": "거실 가름"}))


def test_6_IFC_가상_요소로_내보내고_검증과_왕복이_된다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        build_ifc(b)
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert file_errors(f) == []
        x = f.by_guid(IS)
        assert x.is_a("IfcVirtualElement") and x.Name == "거실 가름" and x.ObjectType == SS.OBJECT_TYPE
        assert [r.RelatingStructure.Name for r in x.ContainedInStructure] == ["1F"]
        rep = x.Representation.Representations[0]
        assert rep.RepresentationType == "GeometricCurveSet" and rep.Items[0].is_a("IfcGeometricCurveSet")
        poly = rep.Items[0].Elements[0]
        assert poly.is_a("IfcPolyline") and [tuple(p.Coordinates) for p in poly.Points] == [(3000.0, 0.0), (3000.0, 4000.0)]
        assert not [e for e in f.by_type("IfcSpace")]                                               # 분리선은 공간이 아니다
        assert '"kind":"spacesep"' in ifcopenshell.util.element.get_psets(x)["DoBIM_Intent"]["Intent"]   # 의도(DoBIM_Intent)가 실려 가져올 때 종류를 되살린다
        r3 = b.destructive("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        f3 = ifcopenshell.open(str(tmp_path / "t3.ifc"))
        assert file_errors(f3) == [] and f3.by_guid(IS).is_a("IfcVirtualElement") and f3.by_guid(IS).ObjectType == SS.OBJECT_TYPE
        r = b.import_ifc("t.ifc", "imp.dobim")                                                     # 다시 가져오면 같은 실 분리선으로 되살아난다
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["detached"] == 0, r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        rr = ok(b.run("space.from_walls", {"level": F.LV1, "all": True}, project="imp.dobim"))      # 가져온 분리선이 경계로 쓰인다
        assert len(rr["created"]) == 2
    finally:
        b.close()


def test_6_의도가_없는_가상_요소는_외래로_남고_경계가_아니다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        build_ifc(b)
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        x = f.by_guid(IS)
        ps = [r.RelatingPropertyDefinition for r in x.IsDefinedBy if r.is_a("IfcRelDefinesByProperties") and r.RelatingPropertyDefinition.Name == "DoBIM_Intent"]
        assert len(ps) == 1
        ifcopenshell.api.pset.remove_pset(f, product=x, pset=ps[0])
        f.write(str(tmp_path / "foreign.ifc"))
        r = b.import_ifc("foreign.ifc", "fo.dobim")
        assert r["ok"], r
        assert IS in b.run("element.query", {"kind": "foreign"}, project="fo.dobim")["result"]["items"].__repr__()
        rr = ok(b.run("space.from_walls", {"level": F.LV1, "all": True}, project="fo.dobim"))
        assert len(rr["created"]) == 1                                                              # 외래 IfcVirtualElement 는 경계에 들지 않는다
    finally:
        b.close()


def test_6_전체_재생과_새로_열기와_IFC_검증이_같다(tmp_path):
    s = build(tmp_path / "a.dobim", phases=True)
    sep(s)
    sep(s, SEP2, [[3000, 2000], [6000, 2000]])
    make_rooms(s)
    ok(s.run("spacesep.set", {"id": SEP2, "pts": [[3000, 1500], [6000, 1500]]}))
    ok(s.run("element.copy", {"ids": [SEP], "dx": 500}))
    ok(s.run("history.undo"))
    ok(s.run("history.redo"))
    s.eng.sync()
    r = kit.full_check(s, tmp_path, validate=True)
    assert r["ok"], r["diffs"]
    s.close()


# ---------------------------------------------------------------- 7. 하위호환
def test_7_분리선이_없는_프로젝트의_도면은_분리선_선분이_없다(tmp_path):
    s = build(tmp_path / "a.dobim")
    plan(s)
    make_rooms(s)
    assert not [ln for ln in lines_of(s, VP) if ln[0] == "hatch" and ln[1] == ln[3] == 3000.0]
    assert not any(it[0] == "spacesep" for it in g_of(s).q(SC.view_scene, VP))
    s.close()


def test_7_명령_두_개가_레지스트리에_더해졌다():
    from dobim_core import registry
    reg = registry.load()
    assert "spacesep.create" in reg and "spacesep.set" in reg and len(reg) == 448
    assert len(reg["spacesep.create"].summary) <= 220 and len(reg["spacesep.set"].summary) <= 220   # 새 명령 요약은 짧게


def test_7_경계_입력은_벽_다음에_분리선_선분이_두께_0으로_들어간다():
    segs = SS.segments("A" * 22, {"name": "x", "pts": [[0, 0], [10, 0], [10, 10]]})
    assert segs == [("~" + "A" * 22, (0.0, 0.0), (10.0, 0.0), 0.0), ("~" + "A" * 22, (10.0, 0.0), (10.0, 10.0), 0.0)]
    assert SS.is_closed([[0, 0], [1, 0], [1, 1], [0, 0]]) and not SS.is_closed([[0, 0], [1, 0], [1, 1]])
    walls = [("W1", (0, 0), (100, 0), 200.0)]
    ends = SS.open_ends(walls + SS.segments("B" * 22, {"name": "y", "pts": [[50, 0], [50, 80]]}))
    assert ends == [("B" * 22, [50.0, 80.0])]                                                       # 벽에 닿은 끝은 열린 끝이 아니다
    assert SS.open_ends(walls) == []
