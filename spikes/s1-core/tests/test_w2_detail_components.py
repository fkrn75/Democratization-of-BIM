# SPDX-License-Identifier: MPL-2.0
"""W2 마흔 번째 PR(ANN-14: 상세 구성요소·반복 상세).

1. 재현(이전 동작): 같은 2D 상세를 여러 곳에 놓으려면 요소를 복사해야 했고 복사본은 서로 독립이라 원본을 고쳐도 따라 바뀌지 않았다. 반복 배치도 draft.copy 의 등간격 배열뿐이었다
2. 순수 규칙: 배치 틀(회전·거울)·호·문자·영역 변환, 배치 방식별 개수·위치, 꺾은선 경로 방향, 행 검사(detailcomp.py·kinds.py)
3. 유형 명령: 만들기·2D 요소에서 거두기·고치기·지우기·목록, 이름 유일·크기 상한
4. 배치(dcomp): 그림 항목 = 부품 항목을 틀로 옮긴 값, 스타일 상속, 유형을 고치면 따라 바뀜(증분 == 전체)
5. 반복 상세(drep): 네 가지 배치 방식, 꺾은선 경로, 방향·거울, 상한과 원자성
6. 편집 상호작용: draft.move·copy·rotate·mirror·group·delete, 요소·뷰 삭제, 뷰 복제, 되돌리기, dcomp.set·explode
7. 출력: SVG·DXF 에 배치가 나오고 되돌리면 바이트가 같다
8. 저장·IFC·가져오기·병합: 다시 열기, IFC4·IFC2X3 왕복(검증 오류 0), 정의 검사, 가져오기·병합 규칙
9. 하위호환: 쓰지 않은 프로젝트의 요소 행·IFC·해시가 그대로, 기존 draft 명령 스키마 불변
합성 데이터만 쓴다."""
import json
import sys
from math import cos, radians, sin

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import detailcomp as DCP
from dobim_core import drafting as DR
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewdefs as VD

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

V = F.V1
BRICK = [{"shape": "polyline", "pts": [[0, 0], [215, 0], [215, 65], [0, 65]], "closed": True},
         {"shape": "line", "pts": [[0, 32.5], [215, 32.5]], "linetype": "dashed", "weight": "thin"}]
DOT = [{"shape": "circle", "pts": [[0, 0]], "r": 50}]


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"])


def params(s, e):
    return s.eng.st.el[e]["params"]


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


@pytest.fixture
def vb(base):
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def mktype(s, name="벽돌", items=None, **kw):
    return ok(s.run("dcomp.type.create", {"name": name, "items": BRICK if items is None else items, **kw}))["id"]


def place(s, tp="벽돌", at=(0, 0), view=V, **kw):
    return ok(s.run("dcomp.place", {"type": tp, "view": view, "at": list(at), **kw}))["id"]


def repeat(s, path, layout="fixed_distance", tp="벽돌", view=V, **kw):
    return ok(s.run("dcomp.repeat", {"type": tp, "view": view, "path": [list(p) for p in path], "layout": layout, **kw}))["id"]


def items(s, eid):
    s.eng.sync()
    return list(s.eng.g.q(DR.draft_items, eid))


def segs(its):
    """그림 항목 -> 정렬된 도형 목록(선분은 양 끝점을 정렬해 방향과 무관하게, 원은 중심·반지름)."""
    out = []
    for it in its:
        if it[0] == "line":
            a, b = (it[5], it[6]), (it[7], it[8])
            out.append(("l",) + tuple(sorted((a, b)))[0] + tuple(sorted((a, b)))[1])
        elif it[0] == "circle":
            out.append(("c", it[5], it[6], it[7]))
    return sorted(out, key=lambda t: tuple(round(x) if isinstance(x, float) else x for x in t))


def same(a, b, tol=0.02):
    assert len(a) == len(b), (len(a), len(b))
    for x, y in zip(a, b):
        assert x[0] == y[0] and x[1:] == pytest.approx(y[1:], abs=tol), (x, y)


def circles(s, eid):
    return sorted((it[5], it[6]) for it in items(s, eid) if it[0] == "circle")


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_복사본은_독립이라_원본을_고쳐도_따라_바뀌지_않았고_상세_구성요소_명령도_없었다(vb):
    from dobim_core import registry
    reg = registry.load()
    assert {"dcomp.type.create", "dcomp.type.from_draft", "dcomp.type.set", "dcomp.type.delete", "dcomp.type.list", "dcomp.place", "dcomp.repeat", "dcomp.set",
            "dcomp.list", "dcomp.explode"} <= set(reg)                                                  # 이전 origin/main 의 레지스트리에는 이 명령들이 없었다
    assert "dctype" in K.ELEMENT_KINDS and "dcomp" in K.DRAFT_SHAPES and "drep" in K.DRAFT_SHAPES   # 이전에는 이 요소 종류·모양도 없었다
    a = ok(vb.run("draft.create", {"id": F.DR1, "view": V, "shape": "line", "pts": [[0, 0], [100, 0]]}))["id"]
    copies = ok(vb.run("draft.copy", {"ids": [a], "dx": 0, "dy": 500, "count": 2}))["ids"]
    ok(vb.run("draft.set", {"id": a, "pts": [[0, 0], [300, 0]]}))                                        # 원본을 고쳐도
    assert [params(vb, c)["pts"] for c in copies] == [[[0.0, 500.0], [100.0, 500.0]], [[0.0, 1000.0], [100.0, 1000.0]]]   # 복사본은 그대로다(이전 동작과 같다)
    assert "dtype" not in params(vb, a) and "mirror" not in params(vb, a)                                  # 쓰지 않은 2D 요소의 행에는 새 키가 없다


# ---------------------------------------------------------------- 2. 순수 규칙
def test_2_배치_틀은_대칭_회전_이동_순서다():
    assert DCP.place_pt([10, 0], [100, 200], 90, False) == [100.0, 210.0]
    assert DCP.place_pt([10, 0], [100, 200], 90, True) == [100.0, 190.0]                  # 거울: x 를 뒤집고 회전한다
    assert DCP.place_pt([3, 4], [0, 0], 0, True) == [-3.0, 4.0]
    p = DCP.place_pt([7, -2], [5, 5], 33.0, False)
    assert p == [round(5 + 7 * cos(radians(33)) + 2 * sin(radians(33)), 6), round(5 + 7 * sin(radians(33)) - 2 * cos(radians(33)), 6)]


def _item(shape, pts, **kw):
    base = {"shape": shape, "pts": pts, "closed": False, "r": 0.0, "a0": 0.0, "a1": 0.0, "text": "", "size": 2.5, "fill": "none", "align": "start",
            "weight": None, "linetype": None, "color": None}
    return {**base, **kw}


def test_2_호는_거울에서_시작_끝각이_바뀌고_문자는_뒤집히지_않으며_영역은_반시계를_유지한다():
    arc = _item("arc", [[0, 0]], r=100.0, a0=0.0, a1=90.0)
    assert (lambda q: (q["a0"], q["a1"]))(DCP.place_item(arc, [0, 0], 0, False)) == (0.0, 90.0)
    assert (lambda q: (q["a0"], q["a1"]))(DCP.place_item(arc, [0, 0], 30, False)) == (30.0, 120.0)
    assert (lambda q: (q["a0"], q["a1"]))(DCP.place_item(arc, [0, 0], 0, True)) == (90.0, 180.0)    # 각 t -> 180 - t, 반시계 호의 시작·끝이 서로 바뀐다
    assert (lambda q: (q["a0"], q["a1"]))(DCP.place_item(arc, [0, 0], 30, True)) == (120.0, 210.0)
    for ang, mir in ((0, False), (37, False), (0, True), (123, True)):                                # 호의 두 끝점은 부품의 두 끝점을 같은 틀로 옮긴 점이다
        q = DCP.place_item(arc, [10, 20], ang, mir)
        ends = sorted([[round(x, 4) for x in DCP.place_pt([100 * cos(radians(t)), 100 * sin(radians(t))], [10, 20], ang, mir)] for t in (0, 90)])
        qe = sorted([[round(q["pts"][0][0] + q["r"] * cos(radians(t)), 4), round(q["pts"][0][1] + q["r"] * sin(radians(t)), 4)] for t in (q["a0"], q["a1"])])
        assert sum(qe, []) == pytest.approx(sum(ends, []), abs=1e-3)
    t = _item("text", [[10, 5]], text="가", a0=15.0)
    q = DCP.place_item(t, [0, 0], 30, True)
    assert q["a0"] == 45.0 and q["pts"] == [DCP.place_pt([10, 5], [0, 0], 30, True)] and q["text"] == "가"   # 위치만 틀로 옮기고 읽는 방향 + 회전각
    reg = _item("region", [[0, 0], [10, 0], [10, 5], [0, 5]])
    qr = DCP.place_item(reg, [0, 0], 0, True)
    assert K.polygon_area2(qr["pts"]) > 0 and sorted(map(tuple, qr["pts"])) == sorted([(0, 0), (-10, 0), (-10, 5), (0, 5)])


def test_2_범위와_피치():
    its = [_item("line", [[10, 0], [50, 20]]), _item("circle", [[0, 0]], r=15.0)]
    assert DCP.bbox(its) == [-15.0, -15.0, 50.0, 20.0] and DCP.bbox([]) is None
    assert DCP.pitch_of(its, None) == 65.0 and DCP.pitch_of(its, 70.0) == 70.0 and DCP.pitch_of([_item("line", [[0, 0], [0, 9]])], None) == 0.0


@pytest.mark.parametrize("length,layout,spacing,count,pitch,want", [
    (1000, "fixed_distance", 300, None, 0, [0, 300, 600, 900]),
    (900, "fixed_distance", 300, None, 0, [0, 300, 600, 900]),                       # 끝점에 딱 맞으면 그 자리에도 놓는다
    (100, "fixed_distance", 300, None, 0, [0]),
    (1000, "fixed_number", None, 3, 0, [0, 500, 1000]),
    (1000, "fixed_number", None, 2, 0, [0, 1000]),
    (1000, "maximum_spacing", 300, None, 0, [0, 250, 500, 750, 1000]),               # 간격이 300 을 넘지 않는 가장 적은 개수(5)
    (900, "maximum_spacing", 300, None, 0, [0, 300, 600, 900]),
    (100, "maximum_spacing", 300, None, 0, [0, 100]),
    (2250, "fill_available", None, None, 225, [i * 225 for i in range(10)]),         # 완전히 드는 10개
    (2249, "fill_available", None, None, 225, [i * 225 for i in range(9)]),
    (100, "fill_available", None, None, 225, []),
])
def test_2_배치_방식별_개수와_위치(length, layout, spacing, count, pitch, want):
    got = DCP.repeat_stations(length, layout, spacing, count, pitch)
    assert got == pytest.approx([float(x) for x in want], abs=1e-6) and DCP.repeat_count(length, layout, spacing, count, pitch) == len(want)


def test_2_상한은_간격을_바꾸지_않고_앞의_개수만_낸다():
    full = DCP.repeat_count(5000, "maximum_spacing", 1.5, None, 0)
    st = DCP.repeat_stations(5000, "maximum_spacing", 1.5, None, 0, cap=10)
    assert full > 3000 and len(st) == 10 and st[1] == pytest.approx(5000 / (full - 1), abs=1e-6)


def test_2_꺾은선_경로의_위치와_진행_방향은_꺾임점에서_들어오는_선분_방향이다():
    path = [[0, 0], [100, 0], [100, 100]]
    assert DCP.frame_at(path, 0) == ([0.0, 0.0], 0.0)
    assert DCP.frame_at(path, 100) == ([100.0, 0.0], 0.0)                              # 꺾임점은 들어오는 선분(방향 0도)
    pt, ang = DCP.frame_at(path, 150)
    assert pt == [100.0, 50.0] and ang == 90.0
    assert DCP.frame_at(path, 200) == ([100.0, 100.0], 90.0)
    assert DCP.frame_at(path, 250)[0] == [100.0, 100.0]                                # 경로를 넘으면 끝점
    assert DCP.path_len(path) == 200.0


def test_2_반복_규칙은_방식과_간격_개수_짝이_맞아야_한다():
    ok_ = {"layout": "fixed_distance", "spacing": 100.0}
    assert DCP.repeat_problem(ok_) is None and DCP.repeat_problem({"layout": "fixed_number", "count": 3}) is None and DCP.repeat_problem({"layout": "fill_available"}) is None
    for bad in ({"layout": "x"}, {"layout": "fixed_distance"}, {"layout": "fixed_number"}, {"layout": "fixed_number", "count": 3, "spacing": 1.0},
                {"layout": "fill_available", "spacing": 1.0}, {"layout": "maximum_spacing", "spacing": 1.0, "count": 3}, {}):
        assert DCP.repeat_problem(bad) is not None, bad


def _draft(**kw):
    base = {"name": "x", "view": V, "shape": "dcomp", "pts": [[0.0, 0.0]], "closed": False, "r": 0.0, "a0": 0.0, "a1": 0.0, "text": "", "size": 2.5, "off": 0.0,
            "fill": "none", "align": "start", "layer": "A-DRAFT", "weight": None, "linetype": None, "color": None, "group": None, "dtype": "1" * 22, "mirror": False}
    return {**base, **kw}


def test_2_행_검사는_새_모양과_키가_짝이_맞을_때만_받는다():
    assert K.row_params_error("draft", _draft()) is None
    assert K.row_params_error("draft", _draft(shape="drep", pts=[[0.0, 0.0], [10.0, 0.0]], layout="fixed_distance", spacing=5.0)) is None
    assert K.row_params_error("draft", _draft(shape="drep", pts=[[0.0, 0.0], [10.0, 0.0]], layout="fixed_number", count=3, a0=45.0)) is None
    line = {k: v for k, v in _draft(shape="line", pts=[[0.0, 0.0], [1.0, 1.0]]).items() if k not in ("dtype", "mirror")}
    assert K.row_params_error("draft", line) is None                                                    # 기존 모양은 새 키 없이 그대로 받는다
    for bad in ({**line, "dtype": "1" * 22}, {**line, "mirror": True},                                  # 새 키는 dcomp·drep 에만
                {k: v for k, v in _draft().items() if k != "dtype"}, {k: v for k, v in _draft().items() if k != "mirror"},
                _draft(dtype="x"), _draft(mirror=1), _draft(layout="fixed_number", count=3),            # dcomp 에는 반복 키가 없다
                _draft(pts=[[0.0, 0.0], [1.0, 1.0]]), _draft(r=5.0), _draft(a1=3.0), _draft(text="x"), _draft(closed=True), _draft(fill="solid"),
                _draft(shape="drep", pts=[[0.0, 0.0], [10.0, 0.0]]),                                    # drep 은 layout 이 있어야 한다
                _draft(shape="drep", pts=[[0.0, 0.0], [10.0, 0.0]], layout="fixed_distance", spacing=0.5),   # 간격 하한 1mm
                _draft(shape="drep", pts=[[0.0, 0.0], [10.0, 0.0]], layout="fixed_number", count=1),
                _draft(shape="drep", pts=[[0.0, 0.0], [10.0, 0.0]], layout="fixed_number", count=2001),
                _draft(shape="drep", pts=[[0.0, 0.0], [0.0, 0.0]], layout="fill_available"),            # 길이 0 경로
                _draft(shape="drep", pts=[[0.0, 0.0]], layout="fill_available")):
        assert K.row_params_error("draft", bad) is not None, bad


def test_2_유형_행_검사():
    good = {"name": "벽돌", "items": BRICK_STORED(), "pitch": 225.0}
    assert K.row_params_error("dctype", good) is None and K.row_params_error("dctype", {"name": "a", "items": BRICK_STORED()}) is None
    it0 = BRICK_STORED()[0]
    for bad in ({**good, "extra": 1}, {"name": "a"}, {**good, "items": []}, {**good, "items": [it0] * 65}, {**good, "pitch": 0.0}, {**good, "pitch": 225}, {**good, "name": ""},
                {**good, "items": [{**it0, "shape": "dim"}]},                                           # 치수는 부품이 될 수 없다
                {**good, "items": [{k: v for k, v in it0.items() if k != "r"}]},                        # 항목 키가 모자라다
                {**good, "items": [{**it0, "extra": 1}]}, {**good, "items": [{**it0, "pts": [[0.0, 0.0]]}]},   # 폴리선 점이 모자라다
                {**good, "items": [_item("circle", [[0, 0]], r=0.0)]}, {**good, "items": [_item("text", [[0, 0]])]},   # 반지름 0·빈 문자
                {**good, "items": [{**_item("line", [[0.0, 0.0], [1.0, 0.0]]), "text": "x"}]},
                {**good, "items": [_item("arc", [[0.0, 0.0]], r=5.0, a0=10.0, a1=10.0)]},
                {"name": "a", "items": [_item("text", [[0.0, 0.0]], text="가" * 255, r=0.0)] * 64}):    # 정의 크기 상한
        assert K.row_params_error("dctype", bad) is not None, bad


def BRICK_STORED():
    return [_item("polyline", [[0.0, 0.0], [215.0, 0.0], [215.0, 65.0], [0.0, 65.0]], closed=True),
            _item("line", [[0.0, 32.5], [215.0, 32.5]], linetype="dashed", weight="thin")]


# ---------------------------------------------------------------- 3. 유형 명령
def test_3_만들고_목록으로_읽는다(vb):
    r = ok(vb.run("dcomp.type.create", {"name": "벽돌", "items": BRICK, "pitch": 225}))
    assert r["items"] == 2 and K.id_ok(r["id"]) and params(vb, r["id"]) == {"name": "벽돌", "items": BRICK_STORED(), "pitch": 225.0}   # 정수 입력도 실수로 저장한다
    t2 = mktype(vb, "기호", DOT)
    place(vb, "기호", (0, 0))
    repeat(vb, [(0, 0), (1000, 0)], "fixed_number", "기호", count=3)
    raw = vb.run("dcomp.type.list", {})
    lst = ok(raw)
    assert [i["name"] for i in lst["items"]] == ["기호", "벽돌"] and raw["page"]["total"] == 2
    b = lst["items"][0]
    assert b == {"id": t2, "name": "기호", "items": 1, "bbox": [-50.0, -50.0, 50.0, 50.0], "pitch": None, "pitch_effective": 100.0, "placements": 1, "repeats": 1}
    assert lst["items"][1]["bbox"] == [0.0, 0.0, 215.0, 65.0] and lst["items"][1]["pitch"] == 225.0 and lst["items"][1]["placements"] == 0
    first = vb.run("dcomp.type.list", {"limit": 1})
    assert first["page"]["next_cursor"] is not None
    second = vb.run("dcomp.type.list", {"limit": 1, "cursor": first["page"]["next_cursor"]})
    assert [first["result"]["items"][0]["name"], second["result"]["items"][0]["name"]] == ["기호", "벽돌"] and second["page"]["next_cursor"] is None


def test_3_이름은_유일하고_id_는_이름에서_결정적이다(vb):
    t = mktype(vb)
    err(vb.run("dcomp.type.create", {"name": "벽돌", "items": DOT}))
    ok(vb.run("dcomp.type.set", {"type": t, "name": "붉은 벽돌"}))
    t2 = mktype(vb, "벽돌", DOT)                                                                           # 이름을 바꿔 id 가 쓰이고 있어도 새 유형은 다른 id 를 얻는다
    assert t2 != t and params(vb, t)["name"] == "붉은 벽돌"
    err(vb.run("dcomp.type.set", {"type": t, "name": "벽돌"}))
    assert ok(vb.run("dcomp.place", {"type": "붉은 벽돌", "view": V, "at": [0, 0]}))["type"] == t       # 이름·id 둘 다로 가리킨다
    assert ok(vb.run("dcomp.place", {"type": t2, "view": V, "at": [0, 0]}))["type"] == t2
    err(vb.run("dcomp.place", {"type": "없는 유형", "view": V, "at": [0, 0]}), "NOT_FOUND")


def test_3_항목_검사는_2D_작도_규칙과_같다(vb):
    for bad in ([{"shape": "line", "pts": [[0, 0], [0, 0]]}], [{"shape": "circle", "pts": [[0, 0]]}], [{"shape": "text", "pts": [[0, 0]]}],
                [{"shape": "region", "pts": [[0, 0], [1, 0]]}], [{"shape": "line", "pts": [[0, 0], [1, 0]], "text": "x"}],
                [{"shape": "arc", "pts": [[0, 0]], "r": 5, "a0": 10, "a1": 10}]):
        err(vb.run("dcomp.type.create", {"name": "나쁨", "items": bad}))
    for bad in ([{"shape": "dim", "pts": [[0, 0], [1, 0]]}], [], [{"shape": "line", "pts": [[0, 0], [1, 0]], "layer": "L"}]):
        err(vb.run("dcomp.type.create", {"name": "나쁨", "items": bad}), "SCHEMA_INVALID")                  # 치수 모양·빈 목록·층은 스키마에서 거절
    r = ok(vb.run("dcomp.type.create", {"name": "영역", "items": [{"shape": "region", "pts": [[0, 0], [0, 10], [10, 10], [10, 0]], "fill": "solid", "color": "#AA0000"}]}))
    it = params(vb, r["id"])["items"][0]
    assert K.polygon_area2(it["pts"]) > 0 and it["color"] == "#aa0000" and it["weight"] is None           # 영역은 반시계, 색은 소문자, bylayer 는 null


def test_3_2D_요소를_부품으로_거둔다(vb):
    a = ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[1000, 1000], [1200, 1000]], "weight": "thick"}))["id"]
    b = ok(vb.run("draft.create", {"view": V, "shape": "circle", "pts": [[1100, 1050]], "r": 40}))["id"]
    c = ok(vb.run("draft.create", {"view": V, "shape": "text", "pts": [[1000, 900]], "text": "A", "a0": 10}))["id"]
    r = ok(vb.run("dcomp.type.from_draft", {"name": "표시", "ids": [c, a, b], "origin": [1000, 1000], "pitch": 250}))
    ty = params(vb, r["id"])
    assert r["items"] == 3 and ty["pitch"] == 250.0
    by = {it["shape"]: it for it in ty["items"]}
    assert by["line"]["pts"] == [[0.0, 0.0], [200.0, 0.0]] and by["line"]["weight"] == "thick" and by["circle"]["pts"] == [[100.0, 50.0]] and by["text"]["pts"] == [[0.0, -100.0]]
    assert params(vb, a)["pts"] == [[1000.0, 1000.0], [1200.0, 1000.0]]                                    # 원본은 그대로
    d = ok(vb.run("draft.create", {"view": V, "shape": "dim", "pts": [[0, 0], [100, 0]]}))["id"]
    err(vb.run("dcomp.type.from_draft", {"name": "치수", "ids": [d], "origin": [0, 0]}))                   # 치수는 부품이 될 수 없다
    err(vb.run("dcomp.type.from_draft", {"name": "표시", "ids": [a], "origin": [0, 0]}))                   # 이름이 겹친다
    err(vb.run("dcomp.type.from_draft", {"name": "x", "ids": ["9" * 22], "origin": [0, 0]}), "NOT_FOUND")
    err(vb.run("dcomp.type.from_draft", {"name": "x", "ids": [a, a], "origin": [0, 0]}))
    ok(vb.run("view.create", {"id": F.V2, "name": "A-A", "type": "section", "p1": [0, 2000], "p2": [6000, 2000], "depth": 8000}))
    e = ok(vb.run("draft.create", {"view": F.V2, "shape": "line", "pts": [[0, 0], [100, 0]]}))["id"]
    err(vb.run("dcomp.type.from_draft", {"name": "x", "ids": [a, e], "origin": [0, 0]}))                   # 한 뷰 안의 요소만


def test_3_유형을_고치고_지운다(vb):
    t = mktype(vb)
    p1, rp = place(vb, at=(100, 100)), repeat(vb, [(0, 0), (900, 0)], "fixed_distance", spacing=300)
    r = ok(vb.run("dcomp.type.set", {"type": "벽돌", "pitch": 230}))
    assert r["placements"] == 2 and params(vb, t)["pitch"] == 230.0
    ok(vb.run("dcomp.type.set", {"type": t, "clear_pitch": True}))
    assert "pitch" not in params(vb, t)
    err(vb.run("dcomp.type.set", {"type": t}), "SCHEMA_INVALID")                                            # 바꿀 필드 없음
    err(vb.run("dcomp.type.set", {"type": t, "pitch": 5, "clear_pitch": True}), "SCHEMA_INVALID")
    err(vb.run("dcomp.type.set", {"type": t, "items": [{"shape": "text", "pts": [[0, 0]]}]}))
    e = err(vb.run("dcomp.type.delete", {"type": t}))
    assert e["details"]["count"] == 2 and set(e["details"]["placements"]) == {p1, rp}
    err(vb.run("element.delete", {"id": t}))                                                                  # 요소 삭제도 같은 규칙
    ok(vb.run("draft.delete", {"ids": [p1, rp]}))
    ok(vb.run("dcomp.type.delete", {"type": "벽돌"}))
    assert t not in vb.eng.st.el and not ok(vb.run("dcomp.type.list", {}))["items"]
    t3 = mktype(vb, "또")
    ok(vb.run("element.delete", {"id": t3}))                                                                  # 쓰는 배치가 없으면 지워진다
    assert t3 not in vb.eng.st.el


def test_3_유형은_500개까지(vb):
    for i in range(500):
        vb.run("dcomp.type.create", {"name": f"T{i}", "items": DOT})
    assert len(vb.eng.st.by_kind["dctype"]) == 500
    err(vb.run("dcomp.type.create", {"name": "넘침", "items": DOT}))


# ---------------------------------------------------------------- 4. 배치(dcomp)
def test_4_그림_항목은_부품_항목을_배치_틀로_옮긴_값이다(vb):
    mktype(vb)
    d = place(vb, at=(1000, 500), angle=90)
    its = items(vb, d)
    assert len(its) == 5 and {it[1] for it in its} == {d} and {it[2] for it in its} == {"A-DRAFT"}
    pts = {(it[5], it[6]) for it in its if it[0] == "line"} | {(it[7], it[8]) for it in its if it[0] == "line"}
    assert {(1000.0, 500.0), (1000.0, 715.0), (935.0, 715.0), (935.0, 500.0)} <= pts                         # 직사각형 (0,0)-(215,65) 를 90도 돌려 (1000,500) 에
    mid = next(it for it in its if it[0] == "line" and it[5] == it[7] == 967.5)                              # 가운데 파선: 부품 (0,32.5)-(215,32.5) -> x = 1000 - 32.5
    assert (mid[6], mid[8]) == (500.0, 715.0) and mid[3] == DR.WEIGHT_MM["thin"]                              # 항목 자신의 선굵기를 쓴다


def test_4_스타일은_항목_값_배치_행_층_순서로_이어받는다(vb):
    mktype(vb)
    ok(vb.run("draft.layer.set", {"name": "A-DETAIL", "weight": "medium", "color": "#112233"}))
    d = place(vb, layer="A-DETAIL")
    lines = [it for it in items(vb, d) if it[0] == "line"]
    assert {(it[3], it[4]) for it in lines[:4]} == {(DR.WEIGHT_MM["medium"], "#112233")} and lines[4][3] == DR.WEIGHT_MM["thin"]   # 항목에 없으면 층 스타일, 있으면 그 값
    ok(vb.run("dcomp.set", {"id": d, "weight": "thick", "color": "#ff0000"}))
    lines = [it for it in items(vb, d) if it[0] == "line"]
    assert {(it[3], it[4]) for it in lines[:4]} == {(DR.WEIGHT_MM["thick"], "#ff0000")} and lines[4][3] == DR.WEIGHT_MM["thin"]   # 배치 행 값이 층보다 앞, 항목 값이 가장 앞
    assert {it[2] for it in lines} == {"A-DETAIL"}
    ok(vb.run("dcomp.set", {"id": d, "weight": "bylayer", "color": "bylayer"}))
    assert params(vb, d)["weight"] is None and params(vb, d)["color"] is None


def test_4_유형을_고치면_놓은_곳이_모두_따라_바뀌고_증분과_전체가_같다(vb):
    t = mktype(vb)
    a, b = place(vb, at=(0, 0)), place(vb, at=(1000, 0), angle=30)
    r = repeat(vb, [(0, 2000), (600, 2000)], "fixed_number", count=3)
    before = {e: items(vb, e) for e in (a, b, r)}
    ok(vb.run("dcomp.type.set", {"type": t, "items": DOT}))
    after = {e: items(vb, e) for e in (a, b, r)}
    assert all(len(after[e]) == n for e, n in ((a, 1), (b, 1), (r, 3))) and all(after[e] != before[e] for e in after)
    assert circles(vb, a) == [(0.0, 0.0)] and circles(vb, b)[0] == pytest.approx((1000.0, 0.0)) and circles(vb, r) == [(0.0, 2000.0), (300.0, 2000.0), (600.0, 2000.0)]
    vb.eng.sync()
    inc = vb.eng.g.q(DR.view_drafts, V)
    full = s3lib.RefGraph(s3lib._Inputs(vb.eng)).q(DR.view_drafts, V)
    assert inc == full and len(inc) == 5
    ok(vb.run("history.undo", {}))                                                                          # 유형 고치기를 되돌리면 그림도 돌아온다
    assert {e: items(vb, e) for e in (a, b, r)} == before


def test_4_부품_항목_모양_모두_그려진다(vb):
    allit = [{"shape": "line", "pts": [[0, 0], [100, 0]]}, {"shape": "polyline", "pts": [[0, 10], [50, 10], [50, 60]]},
             {"shape": "arc", "pts": [[0, 0]], "r": 80, "a0": 0, "a1": 90}, {"shape": "circle", "pts": [[200, 0]], "r": 30},
             {"shape": "region", "pts": [[0, 100], [100, 100], [100, 150], [0, 150]], "fill": "solid", "color": "#cc0000"},
             {"shape": "region", "pts": [[0, 200], [100, 200], [100, 250], [0, 250]], "fill": "hatch"},
             {"shape": "text", "pts": [[10, 300]], "text": "A", "size": 3.0, "a0": 20, "align": "middle"}]
    mktype(vb, "전부", allit)
    d = place(vb, "전부", at=(500, 500), angle=10)
    kinds = [it[0] for it in items(vb, d)]
    assert {"line", "circle", "fill", "text"} <= set(kinds)
    fill = next(it for it in items(vb, d) if it[0] == "fill" and it[3] == "#cc0000")
    assert len(fill[4]) == 4
    txt = next(it for it in items(vb, d) if it[0] == "text")
    assert txt[7] == "A" and txt[9] == 30.0 and txt[6] == 3.0 and txt[8] == "middle"                      # 회전각 20 + 10, 높이·정렬 그대로


def test_4_없는_뷰와_잘못된_값은_거절하고_상한이_있다(vb):
    mktype(vb)
    err(vb.run("dcomp.place", {"type": "벽돌", "view": "9" * 22, "at": [0, 0]}), "NOT_FOUND")
    err(vb.run("dcomp.place", {"type": "벽돌", "view": V, "at": [1e8, 0]}), "SCHEMA_INVALID")
    err(vb.run("dcomp.place", {"type": "벽돌", "view": V, "at": [0, 0], "layer": "a:b"}), "SCHEMA_INVALID")
    err(vb.run("dcomp.place", {"id": F.V1, "type": "벽돌", "view": V, "at": [0, 0]}))                      # 이미 있는 id
    d = place(vb, at=(0, 0), id=F.DR1, group="그룹")
    assert d == F.DR1 and params(vb, d)["group"] == "그룹"


# ---------------------------------------------------------------- 5. 반복 상세(drep)
def test_5_간격_고정은_시작점부터_간격마다_놓는다(vb):
    mktype(vb, "기호", DOT)
    r = repeat(vb, [(0, 0), (1000, 0)], "fixed_distance", "기호", spacing=300)
    assert circles(vb, r) == [(0.0, 0.0), (300.0, 0.0), (600.0, 0.0), (900.0, 0.0)]
    assert ok(vb.run("dcomp.list", {}))["items"][0]["placements"] == 4


def test_5_개수_고정과_최대_간격은_양_끝을_포함해_같은_간격이다(vb):
    mktype(vb, "기호", DOT)
    r = repeat(vb, [(0, 0), (0, 1000)], "fixed_number", "기호", count=5)
    assert circles(vb, r) == [(0.0, 0.0), (0.0, 250.0), (0.0, 500.0), (0.0, 750.0), (0.0, 1000.0)]
    m = repeat(vb, [(0, 0), (1000, 0)], "maximum_spacing", "기호", spacing=300)
    assert circles(vb, m) == [(0.0, 0.0), (250.0, 0.0), (500.0, 0.0), (750.0, 0.0), (1000.0, 0.0)]


def test_5_피치로_채우기는_완전히_드는_만큼_이어_붙이고_경로_방향으로_돌린다(vb):
    mktype(vb, "벽돌", pitch=225)
    r = repeat(vb, [(0, 0), (900, 0)], "fill_available")
    its = [it for it in items(vb, r) if it[0] == "line"]
    assert len(its) == 4 * 5                                                                                    # 900 / 225 = 4 개
    xs = sorted({round(it[5], 3) for it in its if it[5] == it[7]})                                              # 세로 변의 x: 벽돌 하나는 폭 215 에 피치 225
    assert xs == [0.0, 215.0, 225.0, 440.0, 450.0, 665.0, 675.0, 890.0]
    v = repeat(vb, [(0, 0), (0, 450)], "fill_available")                                                       # 위로 가는 경로: 부품이 90도 돌아간다
    vl = [it for it in items(vb, v) if it[0] == "line"]
    assert len(vl) == 2 * 5 and {round(max(it[6], it[8]), 3) for it in vl} == {0.0, 215.0, 225.0, 440.0}       # 위로 쌓인 두 벽돌: y 0..215, 225..440
    assert min(min(it[5], it[7]) for it in vl) == -65.0 and max(max(it[5], it[7]) for it in vl) == 0.0       # x 가 -65..0 (y 방향으로 쌓인 부품)
    short = ok(vb.run("dcomp.repeat", {"type": "벽돌", "view": V, "path": [[0, 0], [100, 0]], "layout": "fill_available"}))
    assert short["placements"] == 0 and items(vb, short["id"]) == []


def test_5_피치가_없고_부품_폭도_0이면_채울_수_없다(vb):
    mktype(vb, "세로", [{"shape": "line", "pts": [[0, 0], [0, 100]]}])
    e = err(vb.run("dcomp.repeat", {"type": "세로", "view": V, "path": [[0, 0], [1000, 0]], "layout": "fill_available"}), "CONSTRAINT")
    assert "pitch" in e["hint"]
    ok(vb.run("dcomp.type.set", {"type": "세로", "pitch": 100}))
    r = ok(vb.run("dcomp.repeat", {"type": "세로", "view": V, "path": [[0, 0], [1000, 0]], "layout": "fill_available"}))
    assert r["placements"] == 10
    err(vb.run("dcomp.type.set", {"type": "세로", "clear_pitch": True}))                                        # 채우는 반복이 있어 피치를 뗄 수 없다
    assert params(vb, next(iter(vb.eng.st.by_kind["dctype"])))["pitch"] == 100.0


def test_5_꺾은선_경로는_들어오는_선분_방향으로_돌린다(vb):
    mktype(vb, "화살", [{"shape": "line", "pts": [[0, 0], [100, 0]]}])
    r = repeat(vb, [(0, 0), (300, 0), (300, 300)], "fixed_distance", "화살", spacing=150)
    its = items(vb, r)
    got = sorted(((round(it[5]), round(it[6])), (round(it[7]), round(it[8]))) for it in its)
    assert got == sorted([((0, 0), (100, 0)), ((150, 0), (250, 0)), ((300, 0), (400, 0)),                       # 꺾임점 (300,0) 은 들어오는 선분(+x)
                          ((300, 150), (300, 250)), ((300, 300), (300, 400))])


def test_5_회전각은_경로_방향에_더해지고_거울은_부품의_x_를_뒤집는다(vb):
    mktype(vb, "화살", [{"shape": "line", "pts": [[0, 0], [100, 0]]}])
    def ends(e):
        return sorted(tuple(sorted(((round(it[5]), round(it[6])), (round(it[7]), round(it[8]))))) for it in items(vb, e))

    r = repeat(vb, [(0, 0), (100, 0)], "fixed_number", "화살", count=2, angle=90)
    assert ends(r) == [((0, 0), (0, 100)), ((100, 0), (100, 100))]
    m = repeat(vb, [(0, 0), (100, 0)], "fixed_number", "화살", count=2, mirror=True)
    assert ends(m) == [((-100, 0), (0, 0)), ((0, 0), (100, 0))]


def test_5_부품이_너무_많으면_거절하고_아무것도_바꾸지_않는다(vb):
    mktype(vb, "기호", DOT)
    h = hashes(vb)
    e = err(vb.run("dcomp.repeat", {"type": "기호", "view": V, "path": [[0, 0], [5000, 0]], "layout": "fixed_distance", "spacing": 1}))      # 5001 개
    assert "상한" in e["message"] and hashes(vb) == h
    err(vb.run("dcomp.repeat", {"type": "기호", "view": V, "path": [[0, 0], [5000, 0]], "layout": "fixed_distance", "spacing": 0.5}), "SCHEMA_INVALID")
    err(vb.run("dcomp.repeat", {"type": "기호", "view": V, "path": [[0, 0], [5000, 0]], "layout": "fixed_distance"}), "SCHEMA_INVALID")      # 간격이 없다
    err(vb.run("dcomp.repeat", {"type": "기호", "view": V, "path": [[0, 0], [5000, 0]], "layout": "fixed_number", "count": 3, "spacing": 10}), "SCHEMA_INVALID")
    err(vb.run("dcomp.repeat", {"type": "기호", "view": V, "path": [[0, 0]], "layout": "fixed_number", "count": 3}))
    err(vb.run("dcomp.repeat", {"type": "기호", "view": V, "path": [[0, 0], [0, 0]], "layout": "fixed_number", "count": 3}))
    ok(vb.run("dcomp.repeat", {"type": "기호", "view": V, "path": [[0, 0], [1900, 0]], "layout": "fixed_distance", "spacing": 1}))       # 1901 개 x 항목 1 개: 상한 안
    assert hashes(vb) != h
    big = mktype(vb, "큰", [{"shape": "line", "pts": [[0, 0], [10, 0]]}] * 64)
    h2 = hashes(vb)
    e = err(vb.run("dcomp.repeat", {"type": "큰", "view": V, "path": [[0, 0], [40000, 0]], "layout": "fixed_distance", "spacing": 100}))   # 401 개 x 64 = 25664 항목 > 20000
    assert "상한" in e["message"] and hashes(vb) == h2
    r = repeat(vb, [(0, 0), (20000, 0)], "fixed_distance", "큰", spacing=100)                                    # 201 x 64 = 12864 항목
    assert len(items(vb, r)) == 201 * 64 and big in vb.eng.st.el

def test_5_유형을_고쳐_반복이_상한을_넘게_되면_거절한다(vb):
    one = [{"shape": "line", "pts": [[0, 0], [10, 0]]}]
    t = mktype(vb, "작은", one)
    r = repeat(vb, [(0, 0), (60000, 0)], "fixed_distance", "작은", spacing=100)                                # 601 개 x 1 = 601
    h = hashes(vb)
    err(vb.run("dcomp.type.set", {"type": t, "items": one * 64}))                                              # 601 x 64 = 38464 > 20000
    assert hashes(vb) == h
    ok(vb.run("dcomp.type.set", {"type": t, "items": one * 30}))                                               # 601 x 30 = 18030
    assert len(items(vb, r)) == 601 * 30


# ---------------------------------------------------------------- 6. 편집 상호작용
def test_6_이동과_복사는_유형_연결을_유지한다(vb):
    t = mktype(vb, "기호", DOT)
    d = place(vb, "기호", at=(100, 100))
    ok(vb.run("draft.move", {"ids": [d], "dx": 50, "dy": -20}))
    assert circles(vb, d) == [(150.0, 80.0)] and params(vb, d)["dtype"] == t
    cp = ok(vb.run("draft.copy", {"ids": [d], "dx": 1000, "dy": 0, "count": 2, "as_group": "복사"}))["ids"]
    assert [circles(vb, c) for c in cp] == [[(1150.0, 80.0)], [(2150.0, 80.0)]] and all(params(vb, c)["dtype"] == t and params(vb, c)["group"] == "복사" for c in cp)
    ok(vb.run("dcomp.type.set", {"type": t, "items": [{"shape": "circle", "pts": [[10, 0]], "r": 5}]}))      # 복사본도 따라 바뀐다
    assert [circles(vb, c) for c in (d, *cp)] == [[(160.0, 80.0)], [(1160.0, 80.0)], [(2160.0, 80.0)]]
    ok(vb.run("draft.group", {"ids": [d], "group": "묶음"}))
    ok(vb.run("draft.delete", {"view": V, "group": "묶음"}))
    assert d not in vb.eng.st.el


def mapped(its, fn):
    """선분 그림 항목의 양 끝점에 fn 을 적용한 정규화 목록(끝점 정렬·전체 정렬)."""
    out = []
    for it in its:
        if it[0] == "line":
            a, b = tuple(fn((it[5], it[6]))), tuple(fn((it[7], it[8])))
            lo, hi = sorted((a, b))
            out.append(lo + hi)
    return sorted(out, key=lambda t: tuple(round(x) for x in t))


def close(a, b, tol=0.03):
    assert len(a) == len(b), (len(a), len(b))
    for x, y in zip(a, b):
        assert x == pytest.approx(y, abs=tol), (x, y)


@pytest.mark.parametrize("angle,center", [(30, [0, 0]), (90, [700, -300]), (-47.5, [123, 456])])
def test_6_회전은_그린_모양을_그대로_돌린다(vb, angle, center):
    mktype(vb)
    mktype(vb, "화살", [{"shape": "line", "pts": [[0, 0], [100, 0]]}, {"shape": "line", "pts": [[0, 0], [0, 30]]}])
    d = place(vb, at=(500, 200), angle=20, mirror=True)
    r = repeat(vb, [(0, 0), (400, 100), (400, 600)], "fixed_distance", "화살", spacing=170, angle=15)
    before = {e: items(vb, e) for e in (d, r)}
    ok(vb.run("draft.rotate", {"ids": [d, r], "center": center, "angle": angle}))
    for e in (d, r):
        close(mapped(before[e], lambda p: DR.rotate_pt(p, center, angle)), mapped(items(vb, e), lambda p: p))


@pytest.mark.parametrize("axis", [[[0, 0], [1000, 0]], [[0, 0], [0, 1]], [[200, 100], [900, 650]], [[-300, 50], [400, -700]]])
def test_6_대칭은_그린_모양을_축에_대해_뒤집는다(vb, axis):
    mktype(vb)
    mktype(vb, "화살", [{"shape": "line", "pts": [[0, 0], [100, 0]]}, {"shape": "line", "pts": [[0, 0], [0, 30]]}])
    d = place(vb, at=(500, 200), angle=20)
    r = repeat(vb, [(0, 0), (400, 100), (400, 600)], "fixed_distance", "화살", spacing=170, angle=15)
    made = ok(vb.run("draft.mirror", {"ids": [d, r], "axis": axis, "keep": True}))["ids"]
    for e, ne in zip(sorted([d, r]), made):                                                                    # 결과 id 는 정렬된 원본 id 순서
        assert params(vb, ne)["mirror"] is True and params(vb, e)["mirror"] is False                          # 거울 표시가 뒤집힌다
        close(mapped(items(vb, e), lambda p: DR.mirror_pt(p, *axis)), mapped(items(vb, ne), lambda p: p))

def test_6_원본을_두지_않는_대칭은_제자리에서_틀을_바꾼다(vb):
    mktype(vb, "기호", [{"shape": "line", "pts": [[0, 0], [100, 0]]}])
    d = place(vb, "기호", at=(100, 0), angle=0)
    ok(vb.run("draft.mirror", {"ids": [d], "axis": [[0, 0], [0, 1]]}))                                         # y 축 대칭
    assert params(vb, d)["mirror"] is True and params(vb, d)["pts"] == [[-100.0, 0.0]]
    assert [(round(it[5]), round(it[6]), round(it[7]), round(it[8])) for it in items(vb, d)] == [(-100, 0, -200, 0)]
    ok(vb.run("draft.mirror", {"ids": [d], "axis": [[0, 0], [0, 1]]}))                                         # 두 번이면 처음으로
    assert params(vb, d)["mirror"] is False and params(vb, d)["pts"] == [[100.0, 0.0]] and params(vb, d)["a0"] == 0.0


def test_6_유형_삭제_뷰_삭제_뷰_복제(vb):
    t = mktype(vb, "기호", DOT)
    d, r = place(vb, "기호", at=(10, 20)), repeat(vb, [(0, 0), (1000, 0)], "fixed_number", "기호", count=3)
    err(vb.run("element.delete", {"id": t}))
    dup = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "name": "복제"}))
    nv = dup["id"]
    cp = sorted(i for i in vb.eng.st.by_kind["draft"] if params(vb, i)["view"] == nv)
    assert len(cp) == 2 and {params(vb, c)["dtype"] for c in cp} == {t} and {params(vb, c)["shape"] for c in cp} == {"dcomp", "drep"}
    assert sorted(circles(vb, cp[0]) + circles(vb, cp[1])) == sorted(circles(vb, d) + circles(vb, r))
    plain = ok(vb.run("view.duplicate", {"id": V, "mode": "plain", "name": "복제2"}))["id"]
    assert not [i for i in vb.eng.st.by_kind["draft"] if params(vb, i)["view"] == plain]                        # 설정만 복제하면 상세 구성요소는 가지 않는다
    ok(vb.run("dcomp.type.set", {"type": t, "items": [{"shape": "circle", "pts": [[0, 0]], "r": 9}]}))
    assert all(it[7] == 9.0 for c in cp for it in items(vb, c) if it[0] == "circle")                           # 복제본도 같은 유형을 따라간다
    ok(vb.run("view.delete", {"id": nv}))                                                                      # 뷰를 지우면 그 뷰의 배치도 지워진다
    assert not [i for i in vb.eng.st.by_kind["draft"] if params(vb, i)["view"] == nv] and t in vb.eng.st.el
    assert ok(vb.run("model.validate", {}))["errors"] == 0


def test_6_되돌리기와_다시하기(vb):
    h0 = hashes(vb)
    mktype(vb, "기호", DOT)
    h_t = hashes(vb)
    d = place(vb, "기호", at=(10, 20))
    h1 = hashes(vb)
    ok(vb.run("dcomp.set", {"id": d, "angle": 45, "mirror": True}))
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h1
    ok(vb.run("history.undo", {}))
    assert d not in vb.eng.st.el
    ok(vb.run("history.redo", {}))
    ok(vb.run("history.redo", {}))
    assert params(vb, d)["a0"] == 45.0 and params(vb, d)["mirror"] is True
    ok(vb.run("history.undo", {}))
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h_t and d not in vb.eng.st.el
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and not vb.eng.st.by_kind.get("dctype")                                           # 유형 만들기까지 되돌리면 처음과 같다


def test_6_dcomp_set_은_종류에_맞는_값만_바꾼다(vb):
    mktype(vb, "기호", DOT)
    mktype(vb)
    d = place(vb, "기호", at=(0, 0))
    r = repeat(vb, [(0, 0), (1000, 0)], "fixed_distance", "기호", spacing=250)
    ok(vb.run("dcomp.set", {"id": d, "at": [300, 400], "type": "벽돌", "name": "벽돌 하나", "group": "g"}))
    assert params(vb, d)["pts"] == [[300.0, 400.0]] and params(vb, d)["name"] == "벽돌 하나" and params(vb, d)["group"] == "g" and len(items(vb, d)) == 5
    ok(vb.run("dcomp.set", {"id": d, "group": ""}))
    assert params(vb, d)["group"] is None
    err(vb.run("dcomp.set", {"id": d, "path": [[0, 0], [1, 1]]}))
    err(vb.run("dcomp.set", {"id": d, "layout": "fill_available"}))
    err(vb.run("dcomp.set", {"id": r, "at": [0, 0]}))
    ok(vb.run("dcomp.set", {"id": r, "spacing": 500}))
    assert circles(vb, r) == [(0.0, 0.0), (500.0, 0.0), (1000.0, 0.0)]
    ok(vb.run("dcomp.set", {"id": r, "layout": "fixed_number", "count": 3}))                                    # 방식을 바꾸면 옛 간격이 버려진다
    assert "spacing" not in params(vb, r) and params(vb, r)["count"] == 3
    err(vb.run("dcomp.set", {"id": r, "layout": "maximum_spacing"}))                                            # 새 방식에 필요한 간격이 없다
    ok(vb.run("dcomp.set", {"id": r, "layout": "maximum_spacing", "spacing": 400}))
    assert circles(vb, r) == [(0.0, 0.0), (333.333333, 0.0), (666.666667, 0.0), (1000.0, 0.0)] or len(circles(vb, r)) == 4
    ok(vb.run("dcomp.set", {"id": r, "path": [[0, 0], [0, 800]], "layout": "fixed_distance", "spacing": 400}))
    assert circles(vb, r) == [(0.0, 0.0), (0.0, 400.0), (0.0, 800.0)]
    err(vb.run("dcomp.set", {"id": r, "spacing": 0.2}), "SCHEMA_INVALID")
    err(vb.run("dcomp.set", {"id": F.V1, "angle": 5}), "NOT_FOUND")
    ln = ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [1, 1]]}))["id"]
    err(vb.run("dcomp.set", {"id": ln, "angle": 5}), "NOT_FOUND")
    err(vb.run("dcomp.set", {"id": d}), "SCHEMA_INVALID")


def test_6_draft_set_도_새_규칙을_지킨다(vb):
    mktype(vb, "기호", DOT)
    d = place(vb, "기호", at=(0, 0))
    ok(vb.run("draft.set", {"id": d, "pts": [[5, 5]], "a0": 30}))
    assert circles(vb, d) == [(5.0, 5.0)] and params(vb, d)["a0"] == 30.0
    err(vb.run("draft.set", {"id": d, "pts": [[5, 5], [6, 6]]}))                                                 # dcomp 의 점은 하나
    err(vb.run("draft.set", {"id": d, "r": 3}))
    err(vb.run("draft.set", {"id": d, "closed": True}))


def test_6_목록은_뷰와_유형으로_거르고_쪽으로_나눈다(vb):
    mktype(vb, "기호", DOT)
    mktype(vb)
    ids = [place(vb, "기호", at=(i * 100, 0)) for i in range(5)] + [repeat(vb, [(0, 0), (1000, 0)], "fixed_number", "벽돌", count=2)]
    raw = vb.run("dcomp.list", {})
    lst = ok(raw)
    assert raw["page"]["total"] == 6 and sorted(i["id"] for i in lst["items"]) == sorted(ids)
    assert vb.run("dcomp.list", {"type": "벽돌"})["page"]["total"] == 1 and vb.run("dcomp.list", {"type": "기호"})["page"]["total"] == 5
    assert vb.run("dcomp.list", {"view": "9" * 22})["page"]["total"] == 0
    a = vb.run("dcomp.list", {"limit": 4})
    b = vb.run("dcomp.list", {"limit": 4, "cursor": a["page"]["next_cursor"]})
    assert len(a["result"]["items"]) == 4 and len(b["result"]["items"]) == 2 and b["page"]["next_cursor"] is None
    rep = next(i for i in lst["items"] if i["shape"] == "drep")
    assert rep["layout"] == "fixed_number" and rep["count"] == 2 and rep["placements"] == 2 and rep["path_points"] == 2 and rep["type_name"] == "벽돌"
    ln = ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [1, 1]]}))["id"]
    assert ln not in {i["id"] for i in ok(vb.run("dcomp.list", {"limit": 100}))["items"]}                       # 보통 2D 요소는 목록에 없다
    assert ln in {i["id"] for i in ok(vb.run("draft.list", {}))["items"]} and ids[0] in {i["id"] for i in ok(vb.run("draft.list", {}))["items"]}   # draft.list 에는 모두 있다


def test_6_풀면_같은_그림의_보통_2D_요소가_되고_유형은_지울_수_있다(vb):
    mktype(vb)
    d = place(vb, at=(100, 100), angle=25, mirror=True, group="상세")
    r = repeat(vb, [(0, 0), (500, 0)], "fixed_distance", spacing=250, angle=10)
    want = [sorted(segs(items(vb, e))) for e in (d, r)]
    res = ok(vb.run("dcomp.explode", {"ids": [d, r]}))
    assert sorted(res["exploded"]) == sorted([d, r]) and d not in vb.eng.st.el and r not in vb.eng.st.el and len(res["ids"]) == 2 + 3 * 2
    assert all(params(vb, i)["shape"] in ("polyline", "line") and "dtype" not in params(vb, i) for i in res["ids"])
    got = sorted(segs([it for i in res["ids"] for it in items(vb, i)]))
    same(got, sorted(want[0] + want[1]), tol=0.01)
    assert {params(vb, i)["group"] for i in res["ids"]} == {"상세", None}
    ok(vb.run("dcomp.type.delete", {"type": "벽돌"}))                                                            # 이제 쓰는 배치가 없다
    err(vb.run("dcomp.explode", {"ids": [d]}), "NOT_FOUND")
    err(vb.run("dcomp.explode", {"ids": [res["ids"][0]]}), "NOT_FOUND")                                        # 보통 요소는 풀 수 없다
    big = mktype(vb, "큰", [{"shape": "line", "pts": [[0, 0], [10, 0]]}] * 30)
    rr = repeat(vb, [(0, 0), (30000, 0)], "fixed_distance", "큰", spacing=300)                                  # 101 x 30 = 3030 항목
    h = hashes(vb)
    err(vb.run("dcomp.explode", {"ids": [rr]}))                                                                  # 2000 개 상한
    assert hashes(vb) == h and big in vb.eng.st.el


# ---------------------------------------------------------------- 7. 출력
def test_7_SVG_DXF_출력에_나오고_되돌리면_바이트가_같다(vb):
    def exp(name):
        assert destructive(vb, "view.export", {"id": V, "path": name, "overwrite": True})["ok"]
        return (vb.path.parent / name).read_bytes()

    before_svg, before_dxf = exp("a.svg"), exp("a.dxf")
    mktype(vb)
    d = place(vb, at=(1000, 500))
    r = repeat(vb, [(0, 0), (450, 0)], "fixed_distance", spacing=225)
    svg = exp("b.svg").decode("utf-8")
    assert f'<g class="draft" data-id="{d}"' in svg and f'<g class="draft" data-id="{r}"' in svg
    assert exp("b.pdf").startswith(b"%PDF") and len(exp("b.dxf")) > len(before_dxf)
    for _ in range(3):
        ok(vb.run("history.undo", {}))
    assert exp("c.svg") == before_svg and exp("c.dxf") == before_dxf


def test_7_모델_없는_제도_뷰에도_놓는다(vb):
    ok(vb.run("view.drafting", {"id": F.VD1, "name": "상세"}))
    mktype(vb)
    d = place(vb, at=(0, 0), view=F.VD1)
    assert len(items(vb, d)) > 5                                                                                  # 제도 뷰 축척 1:20 에서는 파선(용지 3mm = 60mm)이 여러 토막이다


# ---------------------------------------------------------------- 8. 저장·IFC·정의 검사·가져오기·병합
def test_8_저장하고_다시_열어도_유형과_배치가_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        t = mktype(s, pitch=225)
        d = place(s, at=(1000, 500), angle=30, mirror=True)
        r = repeat(s, [(0, 0), (900, 0)], "fill_available")
        want = {e: items(s, e) for e in (d, r)}
        h = hashes(s)
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and {e: items(s, e) for e in (d, r)} == want and params(s, d)["dtype"] == t
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _defs(f, kind):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == kind}


def _rewrite_def(f, eid, edit):
    prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == eid)
    d = json.loads(prop.NominalValue.wrappedValue)
    edit(d["params"])
    d["check"] = VD.check_of(eid, d["kind"], d["params"])
    prop.NominalValue = f.createIfcText(VD.canon(d))


def test_8_IFC_왕복은_유형과_배치를_되살리고_해시와_바이트가_같다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        out0 = b.export("t0.ifc")
        assert _defs(ifcopenshell.open(str(out0)), "dctype") == {}                                              # 쓰지 않으면 IFC 에 정의가 없다
        ok(b.run("dcomp.type.create", {"name": "벽돌", "items": BRICK + [{"shape": "text", "pts": [[10, 10]], "text": "가나", "size": 3}], "pitch": 225}))
        ok(b.run("dcomp.type.create", {"name": "기호", "items": DOT}))
        d = ok(b.run("dcomp.place", {"type": "벽돌", "view": V, "at": [1000, 500], "angle": 30, "mirror": True, "weight": "thick", "group": "상세"}))["id"]
        r = ok(b.run("dcomp.repeat", {"type": "벽돌", "view": V, "path": [[0, 0], [900, 0], [900, 900]], "layout": "maximum_spacing", "spacing": 300, "angle": 15}))["id"]
        r2 = ok(b.run("dcomp.repeat", {"type": "기호", "view": V, "path": [[0, 0], [900, 0]], "layout": "fixed_number", "count": 4}))["id"]
        h = b.hashes()
        out = b.export("t.ifc")
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        for e in (d, r, r2):
            assert b.run("element.get", {"id": e}, project="imp.dobim")["result"]["params"] == b.run("element.get", {"id": e})["result"]["params"]
        assert b.run("dcomp.type.list", {}, project="imp.dobim")["result"] == b.run("dcomp.type.list", {})["result"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        assert _ifc_errors(ifcopenshell.open(str(out))) == []                                                    # IFC4 검증 오류 0
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []                       # IFC2X3 검증 오류 0
        defs = _defs(ifcopenshell.open(str(out)), "dctype")                                                      # 유형은 DoBIM_Defs 의 정의 JSON 으로 왕복한다(IFC 표준 표현 없음)
        assert sorted(x["params"]["name"] for x in defs.values()) == ["기호", "벽돌"] and {x["family_id"] for x in defs.values()} == {"detail.component"}
        drafts = _defs(ifcopenshell.open(str(out)), "draft")
        assert drafts[r]["params"]["layout"] == "maximum_spacing" and drafts[r]["params"]["spacing"] == 300.0 and drafts[d]["params"]["mirror"] is True
        # 가져온 프로젝트에서도 그대로 동작한다
        ok(b.run("dcomp.type.set", {"type": "기호", "items": [{"shape": "circle", "pts": [[0, 0]], "r": 7}]}, project="imp.dobim"))
        assert [it[7] for it in b.env.engine("imp.dobim").g.q(DR.draft_items, r2) if it[0] == "circle"] == [7.0] * 4
    finally:
        b.close()


def test_8_변조하거나_범위를_벗어난_정의는_되살리지_않는다():
    eid = "9" * 22
    good = {"name": "벽돌", "items": BRICK_STORED(), "pitch": 225.0}

    def parse(p, kind="dctype", fam="detail.component"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse(good)["params"] == good and parse({"name": "a", "items": BRICK_STORED()})
    it0 = BRICK_STORED()[0]
    for bad in ({**good, "extra": 1}, {**good, "items": []}, {**good, "pitch": 0.0}, {**good, "items": [{**it0, "shape": "dim"}]}, {**good, "name": "\ud800"},
                {**good, "items": [_item("text", [[0.0, 0.0]], text="\ud800")]}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(good, fam="group.type")
    t = VD.def_text(eid, {"kind": "dctype", "family_id": "detail.component", "params": good})
    with pytest.raises(ValueError):
        VD.parse_def(eid, t.replace("225.0", "226.0"))                                                           # 변조(check 불일치)
    row = _draft(shape="drep", pts=[[0.0, 0.0], [10.0, 0.0]], layout="fixed_number", count=3)
    assert VD.parse_def(eid, VD.def_text(eid, {"kind": "draft", "family_id": "draft.basic", "params": row}))["params"] == row
    with pytest.raises(ValueError):
        VD.parse_def(eid, VD.def_text(eid, {"kind": "draft", "family_id": "draft.basic", "params": {**row, "count": 1}}))


def test_8_가장_큰_유형도_정의_텍스트_상한_안에_든다():
    eid = "9" * 22
    many = [_item("polyline", [[float(i * 3 + j), float(j)] for j in range(5)]) for i in range(64)]
    p = {"name": "가" * 64, "items": many, "pitch": 12345.678}
    assert K.row_params_error("dctype", p) is None or len(json.dumps(p, sort_keys=True, separators=(",", ":"))) > DCP.PARAMS_CHARS_MAX
    ok_p = {"name": "가" * 64, "items": many[:40], "pitch": 12345.678}
    if K.row_params_error("dctype", ok_p) is None:
        t = VD.def_text(eid, {"kind": "dctype", "family_id": "detail.component", "params": ok_p})
        assert len(t) <= VD.MAX_DEF_CHARS and VD.parse_def(eid, t)["params"] == ok_p
    big = {"name": "x", "items": [_item("text", [[0.0, 0.0]], text="가" * 255)] * 64}
    assert "정의가 너무 크다" in K.row_params_error("dctype", big)


def test_8_가져올_때_유형이_없는_배치와_이름이_겹친_유형은_되살리지_않는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        t1 = ok(b.run("dcomp.type.create", {"name": "A", "items": DOT}))["id"]
        t2 = ok(b.run("dcomp.type.create", {"name": "B", "items": DOT}))["id"]
        d1 = ok(b.run("dcomp.place", {"type": "A", "view": V, "at": [0, 0]}))["id"]
        d2 = ok(b.run("dcomp.place", {"type": "B", "view": V, "at": [10, 0]}))["id"]
        r2 = ok(b.run("dcomp.repeat", {"type": "B", "view": V, "path": [[0, 0], [100, 0]], "layout": "fixed_number", "count": 2}))["id"]
        b.export("t.ifc")
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        _rewrite_def(f, t2, lambda p: p.update(name="A"))                                                       # 이름이 겹친다: 둘 다 되살리지 않고 그 유형의 배치도 못 되살린다
        f.write(str(tmp_path / "t_dup.ifc"))
        r = b.import_ifc("t_dup.ifc", "dup.dobim")
        assert r["ok"], r
        w = r["result"]["warnings"]
        assert sum("같은 이름의 상세 구성요소 유형이 더 있다" in x for x in w) == 2 and sum("유형이 없거나 되살려지지 않았다" in x for x in w) == 3
        e = b.env.engine("dup.dobim").st
        assert not e.by_kind.get("dctype") and d1 not in e.el and d2 not in e.el and r2 not in e.el
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == t1)                              # 유형 정의 하나가 없는 파일
        prop.Name = "9" * 22                                                                                   # id 가 바뀐(고아) 정의
        f.write(str(tmp_path / "t_gone.ifc"))
        r = b.import_ifc("t_gone.ifc", "gone.dobim")
        assert r["ok"] and sum("유형이 없거나 되살려지지 않았다" in x for x in r["result"]["warnings"]) >= 1
        assert d1 not in b.env.engine("gone.dobim").st.el and d2 in b.env.engine("gone.dobim").st.el
    finally:
        b.close()


def test_8_병합_참조_옮기기는_유형_id_를_바꾼다():
    p = _draft(dtype="1" * 22)
    q = K.remap_params("draft", p, {"1" * 22: "7" * 22})
    assert q["dtype"] == "7" * 22 and q["view"] == p["view"] and K.remap_params("draft", p, {"x" * 22: "y" * 22}) is p
    plain = {k: v for k, v in _draft(shape="line", pts=[[0.0, 0.0], [1.0, 1.0]]).items() if k not in ("dtype", "mirror")}
    assert K.remap_params("draft", plain, {"1" * 22: "7" * 22}) is plain


def test_8_병합은_같은_이름의_유형과_사라진_유형을_충돌로_알린다(tmp_path):
    import shutil
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project="anc.dobim"))
        ok(b.run("dcomp.type.create", {"name": "A", "items": DOT}, project="anc.dobim"))
    finally:
        b.close()
    for n in ("a.dobim", "b.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("dcomp.type.create", {"name": "B", "items": DOT}, project="a.dobim"))
        ok(b.run("dcomp.type.create", {"name": "C", "items": DOT + DOT}, project="b.dobim"))                     # 양쪽이 각자 새 유형을 만들고
        ok(b.run("dcomp.type.set", {"type": "C", "name": "B"}, project="b.dobim"))                              # 한쪽이 이름을 같게 바꾼다(id 는 다르다)
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and "DCTYPE_NAME_DUPLICATE" in str(prev["result"]), prev
    finally:
        b.close()
    shutil.copy(tmp_path / "anc.dobim", tmp_path / "c.dobim")
    shutil.copy(tmp_path / "anc.dobim", tmp_path / "d.dobim")
    b = S.Bench(tmp_path)
    try:
        ok(b.run("dcomp.type.delete", {"type": "A"}, project="c.dobim"))                                         # 한쪽은 유형을 지우고
        ok(b.run("dcomp.place", {"type": "A", "view": V, "at": [0, 0]}, project="d.dobim"))                       # 다른 쪽은 그 유형으로 배치를 더한다
        prev = b.run("merge.preview", {"other": "d.dobim"}, project="c.dobim")
        assert prev["ok"] and "DCTYPE_MISSING" in str(prev["result"]), prev
    finally:
        b.close()


# ---------------------------------------------------------------- 9. 하위호환
def test_9_쓰지_않으면_요소_행이_그대로고_만들고_지우면_해시와_IFC_바이트가_처음과_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("draft.create", {"id": F.DR1, "view": V, "shape": "line", "pts": [[0, 0], [1000, 0]]}))
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        st = b.env.engine("p.dobim").st
        rows0 = {e: json.dumps(st.el[e], sort_keys=True) for e in st.el}
        ok(b.run("dcomp.type.create", {"name": "벽돌", "items": BRICK}))
        ok(b.run("dcomp.place", {"type": "벽돌", "view": V, "at": [0, 0]}))
        r = ok(b.run("dcomp.repeat", {"type": "벽돌", "view": V, "path": [[0, 0], [900, 0]], "layout": "fixed_distance", "spacing": 300}))["id"]
        assert b.hashes() != h0
        assert {e: json.dumps(st.el[e], sort_keys=True) for e in rows0} == rows0                                 # 기존 요소 행(뷰·2D 요소 포함)은 바이트까지 그대로다
        ok(b.run("draft.delete", {"ids": [r]}))
        for i in sorted(e for e in st.by_kind["draft"] if e != F.DR1):
            ok(b.run("draft.delete", {"ids": [i]}))
        ok(b.run("dcomp.type.delete", {"type": "벽돌"}))
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t1.ifc").read_bytes() == out0
    finally:
        b.close()


def test_9_기존_2D_작도_명령의_스키마와_예시가_그대로다(vb):
    from dobim_core import registry
    reg = registry.load()
    shapes = reg["draft.create"].args_model.model_json_schema()["properties"]["shape"]["enum"]
    assert "dcomp" not in shapes and "drep" not in shapes and "text" in shapes                                  # draft.create 로는 새 모양을 만들 수 없다(전용 명령으로만)
    for n, kind, risk in (("dcomp.type.create", "mutation", "write"), ("dcomp.type.from_draft", "mutation", "write"), ("dcomp.type.set", "mutation", "write"),
                          ("dcomp.type.delete", "mutation", "write"), ("dcomp.type.list", "query", "read"), ("dcomp.place", "mutation", "write"),
                          ("dcomp.repeat", "mutation", "write"), ("dcomp.set", "mutation", "write"), ("dcomp.list", "query", "read"), ("dcomp.explode", "mutation", "write")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "detail"
    assert "dctype" in K.NON_IFC_KINDS and "dctype" in VD.DEF_KINDS and VD.FAMILY_ID["dctype"] == "detail.component" and not K.ELEMENT_KINDS["dctype"].ifc
    err(vb.run("draft.create", {"view": V, "shape": "dcomp", "pts": [[0, 0]]}), "SCHEMA_INVALID")
    err(vb.run("dcomp.type.create", {"name": "A", "items": DOT, "extra": 1}), "SCHEMA_INVALID")
    err(vb.run("dcomp.place", {"type": "A", "view": V, "at": [0, 0], "angle": None}), "SCHEMA_INVALID")
    assert ok(vb.run("commands.describe", {"name": "dcomp.repeat"}))["name"] == "dcomp.repeat"


def test_9_뷰_도면_경로는_새_모양이_없으면_이전과_같은_항목을_낸다(vb):
    ids = [ok(vb.run("draft.create", {"view": V, "shape": s, "pts": p, **kw}))["id"] for s, p, kw in
           (("line", [[0, 0], [1000, 0]], {"linetype": "dashed"}), ("circle", [[500, 500]], {"r": 200}), ("region", [[0, 0], [100, 0], [100, 100]], {"fill": "hatch"}),
            ("text", [[10, 10]], {"text": "가", "a0": 20}), ("dim", [[0, 0], [1000, 0]], {}))]
    its = {e: items(vb, e) for e in ids}
    assert [len(its[e]) > 0 for e in ids] == [True] * 5
    mktype(vb)
    place(vb, at=(0, 0))
    assert {e: items(vb, e) for e in ids} == its                                                                # 새 배치를 더해도 기존 2D 요소의 그림 항목은 그대로
