# SPDX-License-Identifier: MPL-2.0
"""W2 쉰여섯 번째 PR(112.9 후속: 종속 뷰의 CAD 링크 상속 — 항목 단위 자르기, 분리할 때 링크 복사).

1. 재현(이전 동작): 링크·종속 뷰가 없는 프로젝트와 부모 뷰 자신의 출력은 그대로(바이트 같음), 이어받지 않던 규칙이 바뀐 자리
2. 이어받기·자르기 규칙: 선분 단위 자르기(수평·수직·대각·경계 위·모서리 한 점·반올림)·원(안·밖·둘러싼 원·걸침·접함)·문자(삽입점)
3. 부모를 따라간다: 배치(오프셋·회전·중심·공유 좌표)·cad.set·cad.unlink·cad.reload·층 스타일·원본 상태 경고, 직접 둔 링크와 함께 보이기, 종속 뷰 여러 개
4. 출력: view.scene·view.pick·SVG·DXF·PDF·PNG
5. clip 링크(cad.link/cad.set 의 clip): 속한 뷰의 자르기로 자르기
6. view.dependent.detach(와 view.delete dependents=detach): 링크 복사·분리 전후 같은 모습·상한·한 번의 실행 취소
7. cad.list·저장·IFC 왕복·증분 그래프 == 기준 그래프
합성 데이터만 쓴다."""
import hashlib
import random
from math import hypot

import pytest

import kit  # noqa: F401
from dobim_core import cadlink as CL
from dobim_core import drafting as DR
from dobim_core import fixture as F
from dobim_core import kinds as K
from test_w2_cad_import import (CIRCLE, LINE, MM, TEXT, S, _defs, _ifc_errors, dxf, err, export, hashes, items, lines, link, ok, params, put, ref, reopen)

V = F.V1
CROP = [1000, 0, 3000, 2000]


@pytest.fixture
def vb(base):
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def grid_dxf():
    """자르기 [1000, 0, 3000, 2000] 와 걸치는 모양이 다른 선·원·문자를 한 층 A 에 둔 합성 도면(mm)."""
    return dxf(
        LINE("A", (0, 500), (6000, 500)),          # 수평: 양쪽이 밖 -> (1000, 500)-(3000, 500)
        LINE("A", (2000, -1000), (2000, 3000)),    # 수직: -> (2000, 0)-(2000, 2000)
        LINE("A", (0, 0), (4000, 4000)),           # 대각: -> (1000, 1000)-(2000, 2000)
        LINE("A", (1200, 1200), (1800, 1500)),     # 통째로 안: 항목 그대로
        LINE("A", (4000, 0), (5000, 100)),         # 통째로 밖: 버림
        LINE("A", (1000, -500), (1000, 2500)),     # 왼쪽 경계 위: 남는다 -> (1000, 0)-(1000, 2000)
        LINE("A", (3000, 2000), (4000, 3000)),     # 모서리 한 점에서만 닿는다: 버림
        LINE("A", (0, 0), (3000, 1000)),           # 반올림: 경계 x=1000 에서 y=333.3333.. -> 333.333
        CIRCLE("A", (2000, 1000), 200),            # 통째로 안: 원 그대로
        CIRCLE("A", (5000, 1000), 200),            # 밖: 버림
        CIRCLE("A", (2000, 1000), 5000),           # 영역을 둘러싼 큰 원(둘레는 영역과 만나지 않는다): 버림
        TEXT("A", (1500, 500), 250, "IN"),
        TEXT("A", (4000, 500), 250, "OUT"),
        TEXT("A", (1000, 0), 250, "ON"),           # 삽입점이 경계(모서리) 위: 남는다
        header=MM)


def mk_dep(s, crop=CROP, view=V, **kw):
    r = ok(s.run("view.duplicate", {"id": view, "mode": "dependent", "crop": crop, **kw}))
    s.eng.sync()
    return r["id"]


def dep_items(s, dep, a):
    """종속 뷰 dep 의 그림 항목 중 링크 a 의 것(부모의 링크 id 를 그대로 단다)."""
    s.eng.sync()
    return [it for it in s.eng.g.q(DR.view_drafts, dep) if it[1] == a]


def segs(its):
    return sorted(lines(its))


def all_cad(s, v):
    """뷰의 그림 항목 중 CAD 링크 층(CAD-)의 것, 링크 id 를 뺀 모양(분리 전후 비교용)."""
    s.eng.sync()
    return sorted((it[:1] + it[2:] for it in s.eng.g.q(DR.view_drafts, v) if it[2].startswith("CAD-")), key=repr)


def svg_of(s, v, name):
    return export(s, name, view=v)[1]


# ---------------------------------------------------------------- 1. 재현
def test_1_링크가_없으면_종속_뷰는_그림_항목도_경고도_없고_부모_출력은_그대로다(vb):
    svg0 = svg_of(vb, V, "p0.svg")
    dep = mk_dep(vb)
    assert [it for it in vb.eng.g.q(DR.view_drafts, dep) if it[2].startswith("CAD-")] == [] and vb.eng.g.q(DR.view_cad_status, dep) == ()
    assert svg_of(vb, V, "p1.svg") == svg0                                                                                   # 종속 뷰를 만들어도 부모 뷰 출력은 바이트 같다
    r = ok(vb.run("cad.list", {}))
    assert r["items"] == [] and "inherited" not in r                                                                         # 링크가 없으면 목록에 새 키가 없다


def test_1_종속_뷰가_없으면_링크_그림_항목과_cad_list_키는_이전과_같다(vb):
    a = link(vb, text=grid_dxf())["id"]
    its = items(vb, a)
    assert list(vb.eng.g.q(DR.view_drafts, V)) == its                                                                       # 부모(종속 뷰 없음) 항목은 cad_items 그대로
    row = ok(vb.run("cad.list", {}))["items"][0]
    assert set(row) == {"id", "name", "view", "path", "unit", "align", "layers", "rev", "status", "prims"}                  # inherited_by·clip 키가 없다
    assert set(params(vb, a)) == {"name", "view", "path", "sha256", "bytes", "unit", "align", "rev"}                        # clip 키가 없다(저장 행·해시·IFC 정의가 이전과 같다)


def test_1_부모_뷰_자신의_출력은_종속_뷰가_생겨도_같다(vb):
    a = link(vb, text=grid_dxf())["id"]
    svg0, d0 = svg_of(vb, V, "p0.svg"), export(vb, "p0.dxf")[1]
    its0 = items(vb, a)
    mk_dep(vb)
    mk_dep(vb, [-500, -500, 500, 500])
    assert items(vb, a) == its0 and list(vb.eng.g.q(DR.view_drafts, V)) == its0
    assert svg_of(vb, V, "p1.svg") == svg0 and export(vb, "p1.dxf")[1] == d0


# ---------------------------------------------------------------- 2. 자르기 규칙
def test_2_선분은_경계에서_잘리고_안은_그대로_밖은_버린다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    got = segs(dep_items(vb, dep, a))
    want = sorted([(1000.0, 500.0, 3000.0, 500.0),       # 수평
                   (2000.0, 0.0, 2000.0, 2000.0),        # 수직
                   (1000.0, 1000.0, 2000.0, 2000.0),     # 대각
                   (1200.0, 1200.0, 1800.0, 1500.0),     # 안
                   (1000.0, 0.0, 1000.0, 2000.0),        # 경계 위 선분은 남는다
                   (1000.0, 333.333, 3000.0, 1000.0)])   # 소수 3자리 반올림
    assert got == want                                                                                                       # 걸친 원이 없으므로(원은 안·밖·둘러싼 큰 원뿐) 선분은 위 여섯 개뿐이다


def test_2_안에_든_항목은_부모와_같은_튜플이고_모서리_한_점만_닿는_선은_버린다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    parent = items(vb, a)
    inside = next(it for it in parent if it[0] == "line" and it[5:] == (1200.0, 1200.0, 1800.0, 1500.0))
    assert inside in dep_items(vb, dep, a)                                                                                  # 통째로 안: 같은 튜플(같은 id·층·굵기·색)
    assert (3000.0, 2000.0, 4000.0, 3000.0) not in lines(dep_items(vb, dep, a)) and not [s for s in lines(dep_items(vb, dep, a)) if s[0] >= 3000.0 and s[1] >= 2000.0 and s[2] >= 3000.0]
    assert all(it[1] == a and it[2] == "CAD-A" for it in dep_items(vb, dep, a))                                              # id 는 부모 링크 id, 층 이름은 CAD-<원본 층>


def test_2_원은_안이면_원_그대로_밖이거나_둘러싸면_버린다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    circles = [it for it in dep_items(vb, dep, a) if it[0] == "circle"]
    assert [c[5:] for c in circles] == [(2000.0, 1000.0, 200.0)]                                                            # 안쪽 원만, 원으로 남는다(밖의 원·영역을 둘러싼 큰 원은 없다)


def test_2_문자는_삽입점이_영역_안이면_남고_경계_위도_남는다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    texts = sorted(it[7] for it in dep_items(vb, dep, a) if it[0] == "text")
    assert texts == ["IN", "ON"]


def test_2_걸친_원은_5도_간격_선분으로_풀어_자르고_접하기만_하면_버린다(vb):
    a = link(vb, text=dxf(CIRCLE("A", (3000, 1000), 500), CIRCLE("A", (3500, 1000), 500), header=MM))["id"]                # 둘째 원은 x=3000 에서 접한다
    dep = mk_dep(vb)
    got = dep_items(vb, dep, a)
    assert not [it for it in got if it[0] == "circle"] and got                                                              # 원 항목은 없고 선분이 남는다
    pts = [(it[5], it[6]) for it in got] + [(it[7], it[8]) for it in got]
    assert all(1000.0 - 1e-3 <= x <= 3000.0 + 1e-3 and -1e-3 <= y <= 2000.0 + 1e-3 for x, y in pts)                          # 모든 끝점이 자르기 안
    assert all(abs(hypot(x - 3000.0, y - 1000.0) - 500.0) < 0.5 for x, y in pts)                                             # 첫째 원(중심 3000, 1000)의 둘레 위(현 근사 오차 0.5mm 이내)
    assert max(x for x, _ in pts) == 3000.0 and len(got) in range(34, 40)                                                    # 왼쪽 반원: 5도 간격 약 36조각
    assert all(it[3] == 0.18 and it[4] == "#000000" and it[2] == "CAD-A" for it in got)                                      # 굵기·색·층은 원과 같다
    assert not [it for it in got if abs(it[5] - 3500.0) < 600 and it[5] > 3000.0]                                           # 접한 원은 아무것도 남기지 않는다(오른쪽에 점 하나도 없다)


def test_2_걸친_원이_영역_안_원호만_남는다_닫힌_원도_조각_사이가_이어진다(vb):
    a = link(vb, text=dxf(CIRCLE("A", (3000, 1000), 500), header=MM))["id"]
    dep = mk_dep(vb)
    got = sorted(dep_items(vb, dep, a), key=lambda it: (round(it[5], 3), round(it[6], 3)))
    ends = [(it[5], it[6]) for it in got] + [(it[7], it[8]) for it in got]
    from collections import Counter
    cnt = Counter(ends)
    assert sorted(v for v in cnt.values()) == [1, 1] + [2] * ((len(ends) - 2) // 2)                                         # 열린 호: 두 경계 점만 한 번씩, 나머지는 이웃과 이어진다


@pytest.mark.parametrize("crop,line,want", [
    ([0, 0, 100, 100], (-50, 50, 150, 50), (0.0, 50.0, 100.0, 50.0)),          # 가로 관통
    ([0, 0, 100, 100], (50, -50, 50, 150), (50.0, 0.0, 50.0, 100.0)),          # 세로 관통
    ([0, 0, 100, 100], (-100, -100, 200, 200), (0.0, 0.0, 100.0, 100.0)),      # 대각이 두 모서리를 지난다
    ([0, 0, 100, 100], (50, 50, 300, 50), (50.0, 50.0, 100.0, 50.0)),          # 한 끝만 안
    ([0, 0, 100, 100], (0, 0, 100, 0), (0.0, 0.0, 100.0, 0.0)),                # 아래 경계 위
    ([0, 0, 100, 100], (100, 0, 100, 100), (100.0, 0.0, 100.0, 100.0)),        # 오른쪽 경계 위
    ([0, 0, 100, 100], (-10, 80, 10, 100), (0.0, 90.0, 10.0, 100.0)),          # 위쪽 경계에서 끝나는 대각선
    ([-50, -50, 50, 50], (-80, 0, 80, 0), (-50.0, 0.0, 50.0, 0.0)),            # 음수 좌표 영역
])
def test_2_선분_자르기_수치_규칙(vb, crop, line, want):
    a = link(vb, text=dxf(LINE("A", (line[0], line[1]), (line[2], line[3])), header=MM))["id"]
    dep = mk_dep(vb, crop)
    got = lines(dep_items(vb, dep, a))
    assert len(got) == 1 and got[0] == pytest.approx(want, abs=1e-9)


@pytest.mark.parametrize("line", [(-10, 150, 10, 250), (101, 0, 101, 100), (0, 101, 100, 101), (100, 100, 200, 200), (-100, -100, 0, 0), (100, 0, 200, 100), (-50, 50, 0, 120)])
def test_2_완전히_밖이거나_모서리_한_점만_닿는_선은_남지_않는다(vb, line):
    a = link(vb, text=dxf(LINE("A", (line[0], line[1]), (line[2], line[3])), header=MM))["id"]
    dep = mk_dep(vb, [0, 0, 100, 100])
    assert lines(dep_items(vb, dep, a)) == []


def test_2_크기가_0이_되는_조각은_버린다_한_점으로_반올림되는_조각(vb):
    a = link(vb, text=dxf(LINE("A", (0, 0), (100.0004, 100.0004)), header=MM))["id"]
    dep = mk_dep(vb, [0, 0, 100, 100])
    assert lines(dep_items(vb, dep, a)) == [(0.0, 0.0, 100.0, 100.0)]                                                       # (100, 100) 에서 자르면 끝점이 100.0 으로 반올림된다
    b = link(vb, "b.dxf", dxf(LINE("A", (100, 100), (200, 300)), header=MM))["id"]
    assert lines(dep_items(vb, dep, b)) == []                                                                                # 모서리 한 점만 닿는 선은 길이 0 이라 버린다


def test_2_clip_items_는_입력을_바꾸지_않고_알_수_없는_항목은_그대로_둔다():
    from dobim_core.drafting import arc_points
    its = (("line", "x", "CAD-A", 0.18, "#000000", -10.0, 5.0, 10.0, 5.0), ("fill", "x", "CAD-A", "#000000", ((0, 0), (1, 1), (2, 0))))
    snap = tuple(its)
    out = CL.clip_items(its, [0.0, 0.0, 5.0, 10.0], arc_points)
    assert its == snap and out[0][5:] == (0.0, 5.0, 5.0, 5.0) and out[1] == its[1]


# ---------------------------------------------------------------- 3. 부모를 따라간다
def test_3_부모의_배치를_그대로_따른다_오프셋_회전_중심_맞춤(vb):
    src = dxf(LINE("A", (0, 0), (6000, 0)), header=MM)
    a = link(vb, "p.dxf", src, align="center", offset=[0, 1000], rotation=0)["id"]
    # 중심 맞춤 + 오프셋: 선은 (-3000, 1000)-(3000, 1000)
    dep = mk_dep(vb, [-1000, 0, 1000, 2000])
    assert lines(dep_items(vb, dep, a)) == [(-1000.0, 1000.0, 1000.0, 1000.0)]
    ok(vb.run("cad.set", {"id": a, "rotation": 90}))                                                                         # 90도 돌리면 세로선 x=0, y 는 -2000..4000 (중심 둘레)
    got = lines(dep_items(vb, dep, a))
    assert got == [pytest.approx((0.0, 0.0, 0.0, 2000.0), abs=1e-3)] or got == [(0.0, 0.0, 0.0, 2000.0)]
    assert [it for it in items(vb, a) if it[0] == "line"][0][5:] == pytest.approx((0.0, -2000.0, 0.0, 4000.0), abs=1e-3)   # 부모 선은 그대로 안 잘린 모습


def test_3_공유_좌표_정렬도_부모와_같은_자리다(vb):
    ok(vb.run("coords.set", {"east": 1000.0, "north": 2000.0, "north_angle": 30.0}))
    a = link(vb, "s.dxf", dxf(LINE("A", (1000, 2000), (3000, 2000)), TEXT("A", (1000, 2000), 250, "N", 10), header=MM), align="shared")["id"]
    parent = items(vb, a)
    dep = mk_dep(vb, [-100, -1500, 2000, 100])
    got = dep_items(vb, dep, a)
    p_line = lines(parent)[0]
    assert lines(got) == [pytest.approx(p_line, abs=1e-3)] and next(it for it in got if it[0] == "text")[9] == next(it for it in parent if it[0] == "text")[9]
    ok(vb.run("coords.set", {"east": 1000.0, "north": 2000.0, "north_angle": 0.0}))                                           # 공유 좌표 설정이 바뀌면 상속한 선도 다시 계산된다
    assert lines(dep_items(vb, dep, a)) == [pytest.approx((0.0, 0.0, 2000.0, 0.0), abs=1e-3)]                                  # 진북 0도: 도면 선 (1000, 2000)-(3000, 2000) 이 (0, 0)-(2000, 0)


def test_3_부모_링크를_고치면_종속_뷰도_따라간다_cad_set_unlink_reload(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), LINE("B", (0, 800), (6000, 800)), header=MM))["id"]
    dep = mk_dep(vb)
    assert segs(dep_items(vb, dep, a)) == [(1000.0, 500.0, 3000.0, 500.0), (1000.0, 800.0, 3000.0, 800.0)]
    ok(vb.run("cad.set", {"id": a, "layers": ["B"]}))                                                                        # 보일 층
    assert segs(dep_items(vb, dep, a)) == [(1000.0, 800.0, 3000.0, 800.0)]
    ok(vb.run("cad.set", {"id": a, "offset": [0, 100], "all_layers": True}))                                                 # 오프셋
    assert segs(dep_items(vb, dep, a)) == [(1000.0, 600.0, 3000.0, 600.0), (1000.0, 900.0, 3000.0, 900.0)]
    ok(vb.run("draft.layer.set", {"name": "CAD-A", "weight": "thick", "color": "#ff0000"}))                                   # 층 스타일도 따라간다
    assert {(it[3], it[4]) for it in dep_items(vb, dep, a) if it[2] == "CAD-A"} == {(0.5, "#ff0000")}
    put(vb, "a.dxf", dxf(LINE("A", (0, 1500), (6000, 1500)), header=MM))                                                     # 원본이 바뀌면 stale -> 종속 뷰도 그리지 않고 알린다
    ok(vb.run("cad.set", {"id": a, "name": "x"}))                                                                            # 같은 프로세스에서는 링크 행이 바뀔 때 파일 상태를 다시 본다(106.4)
    assert dep_items(vb, dep, a) == []
    st = vb.eng.g.q(DR.view_cad_status, dep)
    assert [(x[0], x[3]) for x in st] == [(a, "stale")] and st[0][4].startswith("부모 뷰 링크:")
    r = ok(vb.run("cad.reload", {"id": a}))                                                                                  # 다시 읽으면 새 파일의 선이 따라온다
    assert r["changed"] and segs(dep_items(vb, dep, a)) == [(1000.0, 1600.0, 3000.0, 1600.0)]
    ok(vb.run("cad.unlink", {"id": a}))                                                                                      # 지우면 종속 뷰에서도 사라진다
    assert dep_items(vb, dep, a) == [] and vb.eng.g.q(DR.view_cad_status, dep) == ()


def test_3_종속_뷰의_자르기를_바꾸면_그림이_따라간다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    dep = mk_dep(vb)
    ok(vb.run("view.set", {"id": dep, "crop": [2000, 0, 5000, 1000]}))
    assert lines(dep_items(vb, dep, a)) == [(2000.0, 500.0, 5000.0, 500.0)]
    ok(vb.run("view.set", {"id": dep, "crop": [7000, 0, 8000, 1000]}))
    assert dep_items(vb, dep, a) == []


def test_3_직접_둔_링크와_상속한_링크가_함께_보이고_id_순으로_그린다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    dep = mk_dep(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    own = dep_items(vb, dep, c)
    assert lines(own) == [(0.0, 500.0, 6000.0, 500.0)]                                                                       # 직접 둔 링크는 자르지 않고 그대로(112 규칙)
    assert lines(dep_items(vb, dep, a)) == [(1000.0, 500.0, 3000.0, 500.0)]                                                  # 상속한 링크는 자른다: 둘 다 보인다
    order = []
    for it in vb.eng.g.q(DR.view_drafts, dep):
        if it[2].startswith("CAD-") and (not order or order[-1] != it[1]):
            order.append(it[1])
    assert order == sorted([a, c])


def test_3_종속_뷰_여러_개는_각자_자르기로_이어받고_맞닿은_조각은_경계에서_이어진다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    d1 = mk_dep(vb, [0, 0, 3000, 1000])
    d2 = mk_dep(vb, [3000, 0, 6000, 1000])
    s1, s2 = lines(dep_items(vb, d1, a)), lines(dep_items(vb, d2, a))
    assert s1 == [(0.0, 500.0, 3000.0, 500.0)] and s2 == [(3000.0, 500.0, 6000.0, 500.0)]                                    # 이웃 자르기 경계(x=3000)에서 서로 이어진다
    assert sum(s[2] - s[0] for s in s1 + s2) == 6000.0                                                                       # 길이 합 = 원래 선 길이


def test_3_부모에_링크가_여러_개여도_모두_이어받는다(vb):
    a = link(vb, "a.dxf", dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    b = link(vb, "b.dxf", dxf(LINE("B", (0, 900), (6000, 900)), header=MM))["id"]
    dep = mk_dep(vb)
    assert lines(dep_items(vb, dep, a)) == [(1000.0, 500.0, 3000.0, 500.0)] and lines(dep_items(vb, dep, b)) == [(1000.0, 900.0, 3000.0, 900.0)]


def test_3_상속한_링크의_원본이_없으면_종속_뷰_내보내기도_경고한다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    dep = mk_dep(vb)
    (vb.path.parent / "a.dxf").unlink()
    ok(vb.run("cad.set", {"id": a, "name": "x"}))                                                                            # 행이 바뀌면 파일 상태를 다시 본다
    r, _ = export(vb, "w.svg", view=dep)
    assert any("부모 뷰 링크" in w and "missing" in w for w in r["warnings"]), r["warnings"]
    assert dep_items(vb, dep, a) == []


# ---------------------------------------------------------------- 4. 출력
def test_4_장면과_집기는_자른_선을_부모의_링크_id_로_본다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 2000), (6000, 2000)), header=MM))["id"]
    dep = mk_dep(vb, [1000, 1000, 3000, 3000])
    sc = ok(vb.run("view.scene", {"id": dep}))
    row = next(x for x in sc["items"] if x["id"] == a)
    assert row["kind"] == "draft" and row["bb"] == pytest.approx([1000.0, 2000.0, 3000.0, 2000.0], abs=0.01)
    pk = ok(vb.run("view.pick", {"id": dep, "x": 2000.0, "y": 2002.0, "tol": 50.0}))
    assert [(h["id"], h["kind"]) for h in pk["items"]] == [(a, "draft")]
    assert ok(vb.run("view.pick", {"id": dep, "x": 4000.0, "y": 2002.0, "tol": 50.0}))["items"] == []                         # 자르기 밖은 집지 않는다
    prow = next(x for x in ok(vb.run("view.scene", {"id": V}))["items"] if x["id"] == a)
    assert prow["bb"] == pytest.approx([0.0, 2000.0, 6000.0, 2000.0], abs=0.01)                                              # 부모 장면은 그대로 긴 선


def test_4_SVG_DXF_PDF_PNG_가_같은_자른_선을_그린다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    want = sorted(lines(dep_items(vb, dep, a)))
    r, svg = export(vb, "d.svg", view=dep)
    s = svg.decode("utf-8")
    assert f'<g class="draft" data-id="{a}" data-layer="CAD-A">' in s and "CAD-" in s
    assert s.count("OUT") == 0 and s.count(">IN<") >= 1 and ">ON<" in s                                                       # 자르기 밖 문자는 없다
    _, dx = export(vb, "d.dxf", view=dep)
    from dobim_core import cadio
    c = cadio.read(dx)
    got = {tuple(round(v, 3) for v in (p[2][0][0], p[2][0][1], p[2][-1][0], p[2][-1][1])) for p in c.prims if p[0] == "poly" and p[1] == "CAD-A"}
    assert all(w in got or (w[2], w[3], w[0], w[1]) in got for w in want)                                                     # DXF 에도 같은 선들이 있다(끝점이 모델 mm 그대로)
    assert export(vb, "d.pdf", view=dep)[1].startswith(b"%PDF")
    r2 = vb.run("view.export", {"id": dep, "path": "d.png", "overwrite": True})
    if not r2["ok"]:
        r2 = vb.run("view.export", {"id": dep, "path": "d.png", "overwrite": True}, confirm=r2["error"]["details"]["confirm_token"])
    assert r2["ok"], r2


def test_4_SVG_는_미리_자른_도면을_직접_링크한_것과_링크_선이_같다(vb):
    """종속 뷰가 이어받아 자른 선 = 같은 선을 미리 손으로 자른 DXF 를 같은 뷰 모양으로 링크했을 때의 선."""
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), LINE("A", (2000, -1000), (2000, 3000)), header=MM))["id"]
    dep = mk_dep(vb)
    inherited = segs(dep_items(vb, dep, a))
    put(vb, "pre.dxf", dxf(LINE("A", (1000, 500), (3000, 500)), LINE("A", (2000, 0), (2000, 2000)), header=MM))
    p = link(vb, "pre.dxf", view=V)["id"]
    assert segs(items(vb, p)) == inherited


# ---------------------------------------------------------------- 5. clip 링크
def test_5_clip_링크는_속한_뷰의_자르기로_선분_단위로_자른다(vb):
    ok(vb.run("view.set", {"id": V, "crop": CROP}))
    a = link(vb, text=grid_dxf())["id"]
    whole = items(vb, a)
    assert len(lines(whole)) >= 8 and (0.0, 500.0, 6000.0, 500.0) in lines(whole)                                            # clip 없이는 자르지 않는다(이전 동작)
    ok(vb.run("cad.set", {"id": a, "clip": True}))
    assert params(vb, a)["clip"] is True
    got = items(vb, a)
    assert (1000.0, 500.0, 3000.0, 500.0) in lines(got) and (0.0, 500.0, 6000.0, 500.0) not in lines(got)
    ok(vb.run("cad.set", {"id": a, "clip": False}))
    assert "clip" not in params(vb, a) and items(vb, a) == whole                                                             # 정규형: 거짓이면 키가 없다


def test_5_자르기가_없는_뷰에서는_clip_이_아무_효과가_없고_뷰에_자르기를_주면_따라간다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM), clip=True)["id"]
    assert lines(items(vb, a)) == [(0.0, 500.0, 6000.0, 500.0)] and params(vb, a)["clip"] is True
    ok(vb.run("view.set", {"id": V, "crop": [100, 0, 200, 1000]}))
    assert lines(items(vb, a)) == [(100.0, 500.0, 200.0, 500.0)]
    ok(vb.run("view.set", {"id": V, "clear_crop": True}))
    assert lines(items(vb, a)) == [(0.0, 500.0, 6000.0, 500.0)]


def test_5_clip_값_검사와_정규형(vb):
    a = link(vb, text=dxf(LINE("A", (0, 0), (10, 10)), header=MM))["id"]
    base = dict(params(vb, a))
    for bad in (False, 1, "yes", None, 0):
        assert K.row_params_error("cadlink", {**base, "clip": bad}) is not None
    assert K.row_params_error("cadlink", {**base, "clip": True}) is None
    assert not vb.run("cad.set", {"id": a, "clip": None})["ok"]                                                              # forbid_null: null 은 스키마가 거절한다


def test_5_cad_link_clip_응답과_cad_list(vb):
    ok(vb.run("view.set", {"id": V, "crop": CROP}))
    put(vb, "c.dxf", dxf(LINE("A", (0, 500), (6000, 500)), header=MM))
    r = ok(vb.run("cad.link", {"view": V, "path": "c.dxf", "clip": True}))
    assert r["clip"] is True
    row = ok(vb.run("cad.list", {}))["items"][0]
    assert row["clip"] is True
    r2 = ok(vb.run("cad.set", {"id": r["id"], "clip": False}))
    assert "clip" not in r2 and "clip" not in ok(vb.run("cad.list", {}))["items"][0]


# ---------------------------------------------------------------- 6. detach
def test_6_분리하면_이어받던_링크를_복사해_분리_전후_보이는_선이_같다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    before = all_cad(vb, dep)
    r = ok(vb.run("view.dependent.detach", {"id": dep}))
    assert r["copied"] == {"dim": 0, "tag": 0, "draft": 0, "link": 1}
    new = [i for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == dep]
    assert len(new) == 1 and new[0] != a and params(vb, new[0])["clip"] is True
    assert {k: v for k, v in params(vb, new[0]).items() if k not in ("view", "clip")} == {k: v for k, v in params(vb, a).items() if k != "view"}   # 배치·층·해시 그대로
    assert all_cad(vb, dep) == before and before                                                                             # 분리 전후 같은 선
    assert "dependent_of" not in params(vb, dep)
    assert lines(items(vb, a)) != [] and (0.0, 500.0, 6000.0, 500.0) in lines(items(vb, a))                                  # 부모 링크는 그대로


def test_6_배치를_가진_링크도_배치_그대로_복사하고_직접_둔_링크와_함께_분리한다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 0), (6000, 0)), CIRCLE("A", (3000, 0), 400), header=MM), align="center", offset=[500, 700], rotation=45)["id"]
    dep = mk_dep(vb, [-2000, -2000, 4000, 4000])
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]                                                         # 직접 둔 링크(자르지 않음)
    before = all_cad(vb, dep)
    r = ok(vb.run("view.dependent.detach", {"id": dep}))
    assert r["copied"]["link"] == 1
    mine = sorted(i for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == dep)
    assert len(mine) == 2 and c in mine
    cp = next(i for i in mine if i != c)
    assert params(vb, cp)["offset"] == [500.0, 700.0] and params(vb, cp)["rotation"] == 45.0 and params(vb, cp)["align"] == "center" and params(vb, cp)["clip"] is True
    assert "clip" not in params(vb, c)                                                                                       # 직접 둔 링크는 그대로(자르지 않는다)
    assert all_cad(vb, dep) == before


def test_6_링크가_없는_부모면_복사_수_모양이_이전과_같다(vb):
    dep = mk_dep(vb)
    assert ok(vb.run("view.dependent.detach", {"id": dep}))["copied"] == {"dim": 0, "tag": 0, "draft": 0}


def test_6_with_links_false_는_링크_없이_분리한다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    r = ok(vb.run("view.dependent.detach", {"id": dep, "with_links": False}))
    assert r["copied"] == {"dim": 0, "tag": 0, "draft": 0}
    assert [i for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == dep] == [] and all_cad(vb, dep) == []


def test_6_with_annots_false_와_with_links_true_는_따로_고른다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[1500, 1500], [2500, 1500]]}))
    dep = mk_dep(vb)
    r = ok(vb.run("view.dependent.detach", {"id": dep, "with_annots": False}))
    assert r["copied"] == {"dim": 0, "tag": 0, "draft": 0, "link": 1}


def test_6_분리는_한_번의_실행_취소_단위이고_다시_하기가_같은_id_를_만든다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    h0 = hashes(vb)
    ok(vb.run("view.dependent.detach", {"id": dep}))
    h1 = hashes(vb)
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and "dependent_of" in params(vb, dep)
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h1
    d2 = mk_dep(vb)
    h2 = hashes(vb)
    r = vb.run("view.dependent.detach", {"id": d2}, dry_run=True)
    assert r["ok"] and hashes(vb) == h2                                                                                      # dry_run 은 아무것도 남기지 않는다


def test_6_뷰마다_32개_상한을_넘으면_거절하고_아무것도_바꾸지_않는다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    b = link(vb, "b.dxf", dxf(LINE("A", (0, 900), (6000, 900)), header=MM))["id"]
    dep = mk_dep(vb)
    for k in range(31):                                                                                                      # 종속 뷰에 직접 둔 링크 31개 + 이어받던 2개 = 33 > 32
        ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))
    h = hashes(vb)
    e = err(vb.run("view.dependent.detach", {"id": dep}))
    assert "32" in e["message"] and "with_links=false" in e["hint"] and e["path"] == "/id"
    assert hashes(vb) == h and "dependent_of" in params(vb, dep)                                                             # 종속 뷰 그대로, 복사된 링크 없음
    ok(vb.run("view.dependent.detach", {"id": dep, "with_links": False}))                                                    # 링크 없이는 분리된다
    assert "dependent_of" not in params(vb, dep)


def test_6_정확히_상한이면_통과한다(vb):
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    b = link(vb, "b.dxf", dxf(LINE("A", (0, 900), (6000, 900)), header=MM))["id"]
    dep = mk_dep(vb)
    for k in range(30):                                                                                                      # 30 + 2 = 32
        ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))
    r = ok(vb.run("view.dependent.detach", {"id": dep}))
    assert r["copied"]["link"] == 2 and sum(1 for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == dep) == 32


def test_6_프로젝트_256개_상한을_넘으면_거절한다(vb, monkeypatch):
    monkeypatch.setattr(CL, "LINKS_MAX", 3)
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), header=MM))["id"]
    link(vb, "b.dxf", dxf(LINE("A", (0, 900), (6000, 900)), header=MM))
    dep = mk_dep(vb)
    h = hashes(vb)
    e = err(vb.run("view.dependent.detach", {"id": dep}))                                                                    # 2 + 2 > 3
    assert "프로젝트" in e["message"] and hashes(vb) == h


def test_6_부모를_지우며_종속_뷰를_굳히면_링크도_복사한다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    before = all_cad(vb, dep)
    r = ok(vb.run("view.delete", {"id": V, "dependents": "detach"}))
    assert r["detached"] == [dep]
    assert all_cad(vb, dep) == before and before and a not in vb.eng.st.el                                                    # 부모와 부모 링크는 지워졌고 종속 뷰는 같은 선을 그린다


def test_6_부모를_지우며_굳히다_상한을_넘으면_거절한다(vb, monkeypatch):
    monkeypatch.setattr(CL, "LINKS_MAX", 1)
    link(vb, text=grid_dxf())
    mk_dep(vb)
    h = hashes(vb)
    e = err(vb.run("view.delete", {"id": V, "dependents": "detach"}))
    assert e["path"] == "/dependents" and hashes(vb) == h


def test_6_부모를_종속_뷰와_함께_지우면_링크도_함께_지워진다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    ok(vb.run("view.delete", {"id": V, "dependents": "delete"}))
    assert a not in vb.eng.st.el and dep not in vb.eng.st.el and ok(vb.run("model.validate", {}))["errors"] == 0


def test_6_종속_뷰를_지우면_그림_질의_노드를_치우고_부모는_그대로다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    assert dep_items(vb, dep, a)
    its = items(vb, a)
    ok(vb.run("view.delete", {"id": dep}))
    vb.eng.sync()
    assert items(vb, a) == its and a in vb.eng.st.el and not any(k[0] is DR.cad_items_in and k[1] == dep for k in vb.eng.g.nodes)


# ---------------------------------------------------------------- 7. cad.list·저장·IFC·그래프
def test_7_cad_list_는_종속_뷰가_이어받는_링크를_알린다(vb):
    a = link(vb, text=grid_dxf())["id"]
    d1, d2 = mk_dep(vb), mk_dep(vb, [-100, -100, 100, 100])
    r = ok(vb.run("cad.list", {}))
    assert r["items"][0]["inherited_by"] == 2 and "inherited" not in r
    rd = ok(vb.run("cad.list", {"view": d1}))
    assert rd["items"] == [] and rd["inherited"] == [a]                                                                      # 종속 뷰에서 보면 이어받는 링크 id 를 알린다
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": d1}))["id"]
    rd = ok(vb.run("cad.list", {"view": d1}))
    assert [x["id"] for x in rd["items"]] == [c] and rd["inherited"] == [a] and "inherited_by" not in rd["items"][0]


def test_7_저장하고_다시_열어도_같고_clip_링크도_이어진다(vb):
    a = link(vb, text=grid_dxf())["id"]
    dep = mk_dep(vb)
    ok(vb.run("view.dependent.detach", {"id": mk_dep(vb, [0, 0, 500, 500])}))
    want, h = dep_items(vb, dep, a), hashes(vb)
    s2 = reopen(vb)
    try:
        assert hashes(s2) == h and dep_items(s2, dep, a) == want and ok(s2.run("model.validate", {}))["errors"] == 0
    finally:
        s2.close()


def test_7_IFC_왕복은_clip_링크를_되살리고_해시와_바이트가_같다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        (tmp_path / "a.dxf").write_text(grid_dxf(), encoding="utf-8", newline="")
        a = ok(b.run("cad.link", {"view": V, "path": "a.dxf", "offset": [10, 20]}))["id"]
        dep = ok(b.run("view.duplicate", {"id": V, "mode": "dependent", "crop": CROP}))["id"]
        dep2 = ok(b.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [0, 0, 500, 500]}))["id"]
        ok(b.run("view.dependent.detach", {"id": dep2}))                                                                       # clip 링크가 생긴다
        h = b.hashes()
        out = b.export("t.ifc")
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {x: v for x, v in b.hashes("imp.dobim").items() if x != "rev"} == {x: v for x, v in h.items() if x != "rev"}
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        f = ifcopenshell.open(str(out))
        assert _ifc_errors(f) == []                                                                                           # IFC4 검증 오류 0
        defs = _defs(f, "cadlink")
        assert sum(1 for d in defs.values() if d["params"].get("clip") is True) == 1 and a in defs
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []                                    # IFC2X3 검증 오류 0
        e, e0 = b.env.engine("imp.dobim"), b.env.engine("p.dobim")                                                           # 가져온 프로젝트에서도 같은 선을 그린다
        e.sync()
        e0.sync()
        assert e.g.q(DR.view_drafts, dep) == e0.g.q(DR.view_drafts, dep) and e.g.q(DR.view_drafts, dep2) == e0.g.q(DR.view_drafts, dep2)
        assert [it for it in e.g.q(DR.view_drafts, dep) if it[2].startswith("CAD-")]
    finally:
        b.close()


def test_7_무작위_편집_뒤에도_증분_그래프는_기준_그래프와_같다(vb):
    a = link(vb, text=grid_dxf())["id"]
    b = link(vb, "b.dxf", dxf(LINE("B", (0, 300), (6000, 700)), CIRCLE("B", (2500, 800), 600), header=MM))["id"]
    d1 = mk_dep(vb)
    d2 = mk_dep(vb, [2500, 500, 5000, 3000])
    rnd = random.Random(56)
    for _ in range(30):
        op = rnd.choice(["set", "crop", "crop2", "layer", "copy"])
        if op == "set":
            ok(vb.run("cad.set", {"id": rnd.choice([a, b]), "offset": [rnd.choice([0, 250.5, -400]), rnd.choice([0, 90])], "rotation": rnd.choice([0, 20, 135])}))
        elif op == "crop":
            ok(vb.run("view.set", {"id": d1, "crop": [rnd.choice([0, 500, 1500]), rnd.choice([0, 300]), rnd.choice([2500, 3500, 6000]), rnd.choice([1200, 2000])]}))
        elif op == "crop2":
            ok(vb.run("view.set", {"id": d2, "crop": [rnd.choice([1000, 2500]), 0, rnd.choice([4000, 5000]), rnd.choice([1000, 3000])]}))
        elif op == "layer":
            ok(vb.run("draft.layer.set", {"name": rnd.choice(["CAD-A", "CAD-B"]), "weight": rnd.choice(["thin", "thick"]), "linetype": rnd.choice(["continuous", "dashed"])}))
        else:
            r = vb.run("view.set", {"id": V, "cut_height": rnd.choice([1000, 1200, 1500])})
            assert r["ok"] or r["error"]["code"] == "CONSTRAINT"
        vb.eng.sync()
        rg = ref(vb)
        for v in (V, d1, d2):
            assert list(vb.eng.g.q(DR.view_drafts, v)) == list(rg.q(DR.view_drafts, v))
        assert vb.eng.g.q(DR.view_cad_status, d1) == rg.q(DR.view_cad_status, d1)


def test_7_점선_층은_부모가_마디를_나눈_뒤_자른다_분리_전후도_같다(vb):
    ok(vb.run("draft.layer.set", {"name": "CAD-A", "linetype": "dashed"}))
    a = link(vb, text=dxf(LINE("A", (0, 500), (6000, 500)), CIRCLE("A", (2000, 1000), 600), header=MM))["id"]
    dep = mk_dep(vb)
    got = dep_items(vb, dep, a)
    parent = items(vb, a)
    assert len(parent) > len(got) > 0 and all(it[0] == "line" for it in got)                                                  # 파선은 모두 선분
    keep = [s for s in lines(parent) if 1000.0 <= s[0] <= 3000.0 and 1000.0 <= s[2] <= 3000.0 and s[1] == s[3] == 500.0]
    assert all(s in lines(got) for s in keep)                                                                                # 안에 통째로 든 마디는 부모 그대로(마디 위상이 부모와 같다)
    before = all_cad(vb, dep)
    ok(vb.run("view.dependent.detach", {"id": dep}))
    assert all_cad(vb, dep) == before


def test_7_링크_하나가_수만_줄이어도_종속_뷰는_부모_항목을_다시_계산하지_않는다(vb, monkeypatch):
    rows = [LINE("L", (i % 100 * 60, i // 100 * 6), (i % 100 * 60 + 50, i // 100 * 6 + 3)) for i in range(5000)]
    a = link(vb, text=dxf(*rows, header=MM))["id"]
    d1, d2 = mk_dep(vb, [0, 0, 3000, 100]), mk_dep(vb, [3000, 0, 6000, 100])
    assert items(vb, a)                                                                                                        # 부모가 먼저 한 번 그린다
    calls = {"n": 0}
    orig = CL.items
    monkeypatch.setattr(CL, "items", lambda *x, **k: (calls.__setitem__("n", calls["n"] + 1), orig(*x, **k))[1])
    n1, n2 = len(dep_items(vb, d1, a)), len(dep_items(vb, d2, a))
    assert 0 < n1 < 5000 and 0 < n2 < 5000
    assert calls["n"] == 0                                                                                                     # 이미 부모가 그린 항목(캐시)을 쓴다
    ok(vb.run("view.set", {"id": d1, "crop": [0, 0, 2000, 100]}))
    assert len(dep_items(vb, d1, a)) < n1 and calls["n"] == 0                                                                  # 종속 뷰 자르기만 바꾸면 링크 항목은 다시 만들지 않는다
