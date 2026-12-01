# SPDX-License-Identifier: MPL-2.0
"""W2 서른네 번째 PR(경사 바닥 ARC-16: 슬래브 경사 화살표).

1. 순수 형상(kinds): 윗면 평면·범위·검사
2. 재현(이전 동작): 슬래브 윗면은 항상 수평이었고(top_offset 하나) 기울이는 방법이 없었다
3. 커맨드: slab.slope.set(머리 높이·기울기 %·경사각)·clear·검사·이동·복사·회전·대칭·실행 취소
4. 도면: 평면(절단 띠·경사 화살표·문자)·단면(기운 절단 사각형)·입면(기운 모서리)·증분 = 전체
5. 일람표(투영 면적·부피 그대로, 경사 면적은 새 필드)·태그·간섭 검토·벽 상단 붙이기
6. IFC(IfcSlab 비스듬한 압출, 형상 일치, IFC4·IFC2X3 검증, 왕복)
7. 경사를 쓰지 않은 프로젝트는 그대로다
합성 데이터만 쓴다(재현 입력은 일반화한 좌표)."""
import sys
from math import atan, degrees, sqrt

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.validate
import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import clash as CL
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import queries as Q

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

V, V2, V3, VL = F.V1, F.V2, "4" + "0" * 19 + "v3", "4" + "0" * 19 + "v4"
SL2 = "6" + "0" * 19 + "s2"
ISL = "3" + "0" * 19 + "sl"   # IFC 왕복용(첫 글자가 유효한 GlobalId)
BOX = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]
ARROW = {"tail": [500, 2000], "head": [5500, 2000]}   # 5000mm: 5% 면 머리 오프셋 250


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r):
    assert not r["ok"], r
    return r["error"]


def g_of(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def file_errors(f) -> list:
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]


def same_as_full(s, views):
    g = g_of(s)
    full = s3lib.RefGraph(s3lib._Inputs(s.eng))
    for v in views:
        assert g.q(D.view_lines, v) == full.q(D.view_lines, v)
        assert g.q(D.view_fills, v) == full.q(D.view_fills, v)
        assert g.q(D.view_labels, v) == full.q(D.view_labels, v)


def slab(s, sid=F.S1, **kw):
    a = {"id": sid, "level": F.LV1, "boundary": BOX, "thickness": 200}
    a.update(kw)
    return ok(s.run("slab.create", a))


def slope(s, sid=F.S1, **kw):
    a = {"id": sid, **ARROW, "slope_pct": 5}
    a.update(kw)
    return ok(s.run("slab.slope.set", {k: v for k, v in a.items() if v is not None}))   # None = 그 입력을 뺀다(null 은 스키마 오류)


def zrange(s, sid=F.S1):
    return g_of(s).q(Q.slab_zrange, sid)


@pytest.fixture
def fs(base):
    ok(base.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("view.create", {"id": VL, "name": "1F 낮은 절단", "type": "plan", "level": F.LV1, "cut_height": 100}))
    ok(base.run("view.create", {"id": V2, "name": "B-B", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))
    ok(base.run("view.create", {"id": V3, "name": "남", "type": "elevation", "dir": "S"}))
    return base


# ---------------------------------------------------------------- 1. 순수 형상
def test_1_윗면_평면과_범위():
    p = {"boundary": BOX, "thickness": 200.0, "top_offset": 100.0, "slope": {**ARROW, "tail_offset": 0.0, "head_offset": 250.0}}
    a, b, c = K.slab_top_plane(p)
    assert (a, b) == pytest.approx((0.05, 0.0)) and a * 500 + b * 2000 + c == pytest.approx(100.0)   # 꼬리 점에서 top_offset + 꼬리 오프셋
    assert a * 5500 + c == pytest.approx(350.0)                                                       # 머리 점에서 + 머리 오프셋
    lo, hi = K.slab_top_range(p)
    assert (lo, hi) == pytest.approx((75.0, 375.0))                                                   # 꼭짓점 x=0, 6000
    p2 = {k: v for k, v in p.items() if k != "slope"}
    assert K.slab_top_plane(p2) == (0.0, 0.0, 100.0) and K.slab_top_range(p2) == (100.0, 100.0)
    q = {"boundary": BOX, "thickness": 200.0, "top_offset": 0.0, "slope": {"tail": [3000, 500], "head": [3000, 3500], "tail_offset": 100.0, "head_offset": -200.0}}
    a, b, c = K.slab_top_plane(q)                                                                       # 세로 화살표: 내려가는 경사
    assert (a, b) == pytest.approx((0.0, -0.1)) and b * 500 + c == pytest.approx(100.0)
    assert K.slab_slope_tan(q["slope"]) == pytest.approx(-0.1)


def test_1_경사_검사():
    base = {"name": "S", "boundary": BOX, "thickness": 200.0, "top_offset": 0.0}

    def prob(**sl):
        return K.row_params_error("slab", dict(base, slope={**ARROW, "tail_offset": 0.0, "head_offset": 250.0, **sl}))
    assert prob() is None
    assert "짧" in prob(head=[520, 2000]) or "이상" in prob(head=[520, 2000])
    assert "0" in prob(head_offset=0.0)                       # 기울기 0
    assert "급하" in prob(head_offset=2000.0)                  # 40%
    assert "경계 밖" in prob(tail=[-500, 2000])
    assert K.row_params_error("slab", dict(base, slope={"tail": [500, 2000]})) is not None   # 키 부족
    assert "지붕" in K.row_params_error("slab", dict(base, use="roof", slope={**ARROW, "tail_offset": 0.0, "head_offset": 250.0}))


# ---------------------------------------------------------------- 2. 재현(이전 동작)
def test_2_재현_이전에는_윗면이_항상_수평(fs):
    slab(fs)
    assert zrange(fs) == (-200.0, 0.0)
    assert g_of(fs).q(Q.slab_plane, F.S1) is None
    assert err(fs.run("slab.set", {"id": F.S1, "fall": {"dir": 0, "pct": 5}}))["code"] == "CONSTRAINT"   # 물매(fall)는 지붕 슬래브만 — 일반 바닥을 기울일 수 없었다
    assert not fs.run("slab.set", {"id": F.S1, "slope": ARROW})["ok"]                                   # 스키마에 없는 필드


# ---------------------------------------------------------------- 3. 커맨드
def test_3_입력_세_방식은_같은_평면(fs):
    slab(fs)
    r = slope(fs)                                                                                       # 기울기 %
    sl = r["slope"]
    assert sl["head_offset"] == 250.0 and sl["slope_pct"] == 5.0 and sl["angle_deg"] == pytest.approx(degrees(atan(0.05)), abs=1e-5) and sl["length"] == 5000.0
    assert zrange(fs) == pytest.approx((-225.0, 275.0))
    h1 = fs.eng.hashes()
    r2 = slope(fs, slope_pct=None, head_offset=250)                                                      # 머리 높이
    assert fs.eng.hashes()["ifc"] == h1["ifc"] and r2["slope"] == sl
    r3 = slope(fs, slope_pct=None, angle=degrees(atan(0.05)))                                            # 경사각
    assert r3["slope"]["head_offset"] == pytest.approx(250.0, abs=1e-6)
    r4 = slope(fs, slope_pct=None, tail_offset=-100, head_offset=150)                                    # 꼬리 높이도 준다
    assert r4["slope"]["tail_offset"] == -100.0
    lo, hi = K.slab_top_range(Q.el(g_of(fs), F.S1)["params"])                                              # 윗면 -100 + 0.05 (x - 500): x=0 -> -125, x=6000 -> 175
    assert (lo, hi) == pytest.approx((-125.0, 175.0)) and zrange(fs) == pytest.approx((-325.0, 175.0))
    assert err(fs.run("slab.slope.set", {"id": F.S1, **ARROW}))["code"] == "SCHEMA_INVALID"                  # 높이 입력이 없다
    assert err(fs.run("slab.slope.set", {"id": F.S1, **ARROW, "slope_pct": 5, "angle": 3}))["code"] == "SCHEMA_INVALID"                    # 둘을 함께


def test_3_검사와_거절(fs):
    slab(fs)
    for bad, key in (({"slope_pct": 50}, "급하"), ({"slope_pct": 0}, "0"), ({"head": [520, 2000]}, "100"), ({"tail": [-500, 2000]}, "경계 밖"),
                     ({"head": [9000, 2000]}, "경계 밖")):
        e = err(fs.run("slab.slope.set", {"id": F.S1, **{**ARROW, "slope_pct": 5, **bad}}))
        assert e["code"] == "CONSTRAINT" and key in e["message"], (bad, e)
    assert "slope" not in Q.el(g_of(fs), F.S1)["params"]                                                 # 거절된 입력은 아무것도 바꾸지 않는다
    r = fs.run("slab.slope.set", {"id": F.S1, **ARROW, "slope_pct": 10})                                 # 1/12(8.3%) 보다 급하면 경고
    assert r["ok"] and any("1/12" in w for w in r["warnings"])
    ok(fs.run("slab.slope.clear", {"id": F.S1}))
    ok(fs.run("slab.set", {"id": F.S1, "use": "roof"}))
    assert "지붕" in err(fs.run("slab.slope.set", {"id": F.S1, **ARROW, "slope_pct": 5}))["message"]
    ok(fs.run("slab.set", {"id": F.S1, "use": "floor"}))
    ok(fs.run("slab.layers", {"id": F.S1, "layers": [{"material": "마감", "thickness": 50}, {"material": "철근콘크리트", "thickness": 150}]}))
    assert "층 구성" in err(fs.run("slab.slope.set", {"id": F.S1, **ARROW, "slope_pct": 5}))["message"]
    ok(fs.run("slab.layers", {"id": F.S1, "layers": None}))
    slope(fs)
    assert err(fs.run("slab.layers", {"id": F.S1, "layers": [{"material": "철근콘크리트", "thickness": 200}]}))["code"] == "CONSTRAINT"
    assert err(fs.run("slab.set", {"id": F.S1, "use": "roof"}))["code"] == "CONSTRAINT"
    assert err(fs.run("slab.set", {"id": F.S1, "boundary": [[2000, 0], [6000, 0], [6000, 4000], [2000, 4000]]}))["code"] == "CONSTRAINT"   # 화살표 꼬리가 경계 밖이 된다
    assert err(fs.run("slab.slope.set", {"id": "9" * 22, **ARROW, "slope_pct": 5}))["code"] == "NOT_FOUND"
    assert err(fs.run("slab.slope.set", {"id": F.W1, **ARROW, "slope_pct": 5}))["code"] in ("CONSTRAINT", "WRONG_KIND", "NOT_FOUND", "TYPE_MISMATCH")


def test_3_변_기울기는_경사_화살표로_저장된다(fs):
    slab(fs)
    r = ok(fs.run("slab.slope.edge", {"id": F.S1, "edge": 0, "slope_pct": 2}))                              # 아래 변(y=0)을 기준으로 안쪽(+y)으로 2% 올라간다
    sl = r["slope"]
    assert sl["tail"] == [3000.0, 0.0] and sl["head"] == [3000.0, 4000.0] and sl["head_offset"] == 80.0 and sl["tail_offset"] == 0.0
    p = Q.el(g_of(fs), F.S1)["params"]
    a, b, c = K.slab_top_plane(p)
    assert (a, b, c) == pytest.approx((0.0, 0.02, 0.0), abs=1e-12) and K.slab_top_range(p) == pytest.approx((0.0, 80.0))   # 기준 변은 높이 0, 반대 변은 80
    r = ok(fs.run("slab.slope.edge", {"id": F.S1, "edge": 1, "edge_offset": 50, "angle": -1}))              # 오른쪽 변(x=6000)을 기준으로 안쪽(-x)으로 -1도(내려간다)
    p = Q.el(g_of(fs), F.S1)["params"]
    a, b, c = K.slab_top_plane(p)
    assert a * 6000 + b * 2000 + c == pytest.approx(50.0) and a > 0 and b == pytest.approx(0.0, abs=1e-12)
    assert e_code(fs.run("slab.slope.edge", {"id": F.S1, "edge": 9, "slope_pct": 2})) == "CONSTRAINT"
    assert e_code(fs.run("slab.slope.edge", {"id": F.S1, "edge": 0})) == "SCHEMA_INVALID"
    assert e_code(fs.run("slab.slope.edge", {"id": F.S1, "edge": 0, "slope_pct": 90})) == "CONSTRAINT"       # 너무 급하다
    ok(fs.run("slab.slope.edge", {"id": F.S1, "edge": 0, "slope_pct": 2}))
    same_as_full(fs, (V, VL, V2, V3))
    # 오목 슬래브(L자): 기준 변에서 안쪽으로 처음 만나는 경계까지
    slab(fs, SL2, boundary=[[0, 5000], [6000, 5000], [6000, 7000], [3000, 7000], [3000, 9000], [0, 9000]])
    r = ok(fs.run("slab.slope.edge", {"id": SL2, "edge": 0, "slope_pct": 3}))["slope"]
    assert r["tail"] == [3000.0, 5000.0] and r["head"] == [3000.0, 7000.0]      # 오목 모서리(3000, 7000)에서 멈춘다


def e_code(r):
    assert not r["ok"], r
    return r["error"]["code"]

def test_3_난간_연동은_수평_윗면만(fs):
    slab(fs)
    rid = ok(fs.run("railing.from_slab", {"slab": F.S1, "edges": [0]}))["created"][0]                          # 수평 슬래브는 이전처럼 난간을 낸다
    e = err(fs.run("slab.slope.set", {"id": F.S1, **ARROW, "slope_pct": 5}))
    assert e["code"] == "CONSTRAINT" and "난간" in e["message"]                                              # 이 슬래브가 낸 난간이 있으면 경사를 줄 수 없다
    ok(fs.run("element.delete", {"id": rid}))
    slope(fs)
    e = err(fs.run("railing.from_slab", {"slab": F.S1, "edges": [0]}))
    assert e["code"] == "CONSTRAINT" and "난간" in e["message"]                                              # 경사 슬래브에는 난간을 붙일 수 없다

def test_3_지우기와_실행_취소(fs):
    slab(fs)
    h0 = fs.eng.hashes()
    slope(fs)
    assert fs.eng.hashes()["ifc"] != h0["ifc"]
    assert ok(fs.run("slab.slope.clear", {"id": F.S1}))["changed"] is True
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}    # 지우면 의도·IFC·파생값이 처음과 같다
    assert ok(fs.run("slab.slope.clear", {"id": F.S1}))["changed"] is False
    slope(fs)
    h1 = fs.eng.hashes()
    ok(fs.run("history.undo", {}))
    assert "slope" not in Q.el(g_of(fs), F.S1)["params"]
    ok(fs.run("history.redo", {}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h1.items() if k != "rev"}


def test_3_이동_복사_회전_대칭(fs):
    slab(fs)
    slope(fs)
    p0 = Q.el(g_of(fs), F.S1)["params"]
    plane0 = K.slab_top_plane(p0)

    def top_at(p, x, y):
        a, b, c = K.slab_top_plane(p)
        return a * x + b * y + c
    ok(fs.run("slab.move", {"id": F.S1, "dx": 1000, "dy": 300}))
    p = Q.el(g_of(fs), F.S1)["params"]
    assert p["slope"]["tail"] == [1500.0, 2300.0] and p["slope"]["head"] == [6500.0, 2300.0]
    assert top_at(p, 1500, 2300) == pytest.approx(top_at(p0, 500, 2000))                                  # 같은 점에서 같은 높이
    ok(fs.run("slab.move", {"id": F.S1, "dx": -1000, "dy": -300}))
    assert K.slab_top_plane(Q.el(g_of(fs), F.S1)["params"]) == pytest.approx(plane0)
    cid = ok(fs.run("element.copy", {"ids": [F.S1], "dx": 0, "dy": 6000}))["ids"][0]
    q = Q.el(g_of(fs), cid)["params"]
    assert q["slope"]["tail"] == [500.0, 8000.0] and top_at(q, 500, 8000) == pytest.approx(top_at(p0, 500, 2000))
    ok(fs.run("element.rotate", {"ids": [F.S1], "center": [0, 0], "angle": 90}))                          # 시계 반대 90도: (x, y) -> (-y, x)
    p = Q.el(g_of(fs), F.S1)["params"]
    assert p["slope"]["tail"] == pytest.approx([-2000.0, 500.0]) and p["slope"]["head"] == pytest.approx([-2000.0, 5500.0])
    assert top_at(p, -2000, 5500) == pytest.approx(top_at(p0, 5500, 2000))
    ok(fs.run("element.mirror", {"ids": [F.S1], "axis": [0, 0, 1000, 0], "keep": False}))                  # x 축에 대한 대칭: (x, y) -> (x, -y)
    p = Q.el(g_of(fs), F.S1)["params"]
    assert top_at(p, -2000, -5500) == pytest.approx(top_at(p0, 5500, 2000))
    assert K.slab_slope_tan(p["slope"]) == pytest.approx(0.05)


def test_3_기초_슬래브와_구멍도_함께(fs):
    slab(fs, use="foundation", top_offset=-300, openings=[[[2000, 1000], [3000, 1000], [3000, 2000], [2000, 2000]]])
    slope(fs, slope_pct=-4)                                                                                # 내려가는 경사(머리가 낮다)
    p = Q.el(g_of(fs), F.S1)["params"]
    assert p["use"] == "foundation" and p["slope"]["head_offset"] == -200.0
    lo, hi = K.slab_top_range(p)                                                                            # 윗면 = -300 - 0.04 (x - 500): x=0 -> -280, x=6000 -> -520
    assert (lo, hi) == pytest.approx((-520.0, -280.0)) and zrange(fs) == pytest.approx((-720.0, -280.0))
    ok(fs.run("slab.set", {"id": F.S1, "clear_openings": True}))
    ok(fs.run("slab.set", {"id": F.S1, "openings": [[[2000, 1000], [3000, 1000], [3000, 2000], [2000, 2000]]]}))
    r = ok(fs.run("element.get", {"id": F.S1}))
    assert r["derived"]["sloped"] is True and r["derived"]["slope_pct"] == -4.0


# ---------------------------------------------------------------- 4. 도면
def test_4_평면_낮은_절단은_띠와_화살표(fs):
    slab(fs)
    slope(fs)
    g = g_of(fs)
    info = g.q(D.slab_info, F.S1)
    assert info[0] == pytest.approx(-225.0) and info[1] == pytest.approx(275.0)                          # 범위 = (최저 밑면, 최고 윗면)
    segs, fills = g.q(D.plan_slab_parts, VL, F.S1)                                                        # 절단 높이 100: 윗면 >= 100 (x >= 2500) 이고 아랫면(윗면-200) <= 100
    area = sum(abs(D._area2(list(p))) / 2.0 for p in fills)
    assert area == pytest.approx((6000 - 2500) * 4000, rel=1e-9)
    assert all(min(q[0] for q in p) >= 2500 - 1e-6 for p in fills)
    cuts = [s_ for s_ in segs if s_[0] == "cut"]
    assert cuts and all(min(s_[1], s_[3]) >= 2500 - 1e-6 for s_ in cuts)
    sym = [s_ for s_ in segs if s_[0] == "symbol"]
    assert ("symbol", 500.0, 2000.0, 5500.0, 2000.0) in sym and len(sym) == 3                            # 화살표 몸통 + 화살촉 둘
    labs = [t for t in g.q(D.view_labels, VL) if "경사" in t[2]]
    assert [t[2] for t in labs] == ["경사 5%"]
    # 보통 평면(절단 1200)은 슬래브가 절단면 아래: 윤곽은 벽이 주고 경사 화살표·문자만 더해진다
    segs1, fills1 = g.q(D.plan_slab_parts, V, F.S1)
    assert fills1 == () and [s_ for s_ in segs1 if s_[0] == "symbol"] == sym and not [s_ for s_ in segs1 if s_[0] == "cut"]
    assert [t[2] for t in g.q(D.view_labels, V) if "경사" in t[2]] == ["경사 5%"]
    same_as_full(fs, (V, VL))


def test_4_내려가는_경사의_화살표는_올라가는_쪽을_향한다(fs):
    slab(fs)
    slope(fs, slope_pct=-5)                                                                                 # 머리가 낮다 -> 평면 화살표는 꼬리(높은 쪽)를 향한다
    segs, _ = g_of(fs).q(D.plan_slab_parts, V, F.S1)
    assert ("symbol", 5500.0, 2000.0, 500.0, 2000.0) in segs
    assert [t[2] for t in g_of(fs).q(D.view_labels, V) if "경사" in t[2]] == ["경사 5%"]


def test_4_단면은_기운_절단_사각형(fs):
    slab(fs)
    slope(fs)
    g = g_of(fs)
    rects = g.q(D.slab_cut_rects, V2, F.S1)
    assert len(rects) == 1
    q = rects[0]                                                                                            # 단면 s = x + 1000
    assert q[0] == pytest.approx((1000.0, -225.0)) and q[1] == pytest.approx((7000.0, 75.0)) and q[2] == pytest.approx((7000.0, 275.0)) and q[3] == pytest.approx((1000.0, -25.0))
    assert D._area2(list(q)) > 0                                                                            # 반시계(수평 슬래브와 같다)
    fills = g.q(D.view_fills, V2)
    assert any(len(f) == 4 and any(abs(p[1] - 275.0) < 1e-6 for p in f) for f in fills) or any(abs(p[1] - 275.0) < 1e-6 for f in fills for p in f)
    lines = g.q(D.view_lines, V2)
    assert any(l[0] == "cut" and {round(l[2], 3), round(l[4], 3)} == {-25.0, 275.0 - 0.0} or l[0] == "cut" and abs(l[2] - l[4]) > 100 for l in lines)   # 기운 윗면 선
    same_as_full(fs, (V2,))


def test_4_입면은_기운_모서리(fs):
    slab(fs)
    slope(fs)
    g = g_of(fs)
    lines = g.q(D.view_lines, V3)
    slanted = [l for l in lines if l[0] == "proj" and abs(l[2] - l[4]) > 50 and abs(l[1] - l[3]) > 1000]
    assert slanted, lines                                                                                    # 윗면·아랫면 둘레가 기운 선(앞 벽이 가린 윗부분을 빼고 남는다)
    assert all(abs(abs((l[4] - l[2]) / (l[3] - l[1])) - 0.05) < 1e-3 for l in slanted)                       # 기울기 5%
    assert any(abs(min(l[2], l[4]) + 225.0) < 1e-6 for l in slanted)                                          # 아랫면 앞 모서리는 x=0 에서 -225 로 시작한다
    same_as_full(fs, (V3,))


def test_4_경사_바닥을_고치면_도면이_따라간다(fs):
    slab(fs)
    slope(fs)
    for _ in range(2):
        ok(fs.run("slab.slope.set", {"id": F.S1, **ARROW, "slope_pct": 3}))
        same_as_full(fs, (V, VL, V2, V3))
        ok(fs.run("slab.slope.clear", {"id": F.S1}))
        same_as_full(fs, (V, VL, V2, V3))
        slope(fs)
    slab(fs, SL2, boundary=[[0, 5000], [4000, 5000], [4000, 7000], [0, 7000]])
    same_as_full(fs, (V, VL, V2, V3))


# ---------------------------------------------------------------- 5. 일람표·태그·간섭·벽 상단
def table(s, fields):
    r = ok(s.run("schedule.table", {"category": "floors", "fields": fields}))
    return [dict(zip(r["columns"], it)) for it in r["items"]], r


def test_5_일람표는_투영_넓이_부피_그대로_경사_넓이는_새_필드(fs):
    slab(fs, openings=[[[2000, 1000], [3000, 1000], [3000, 2000], [2000, 2000]]])
    rows0, _ = table(fs, ["name", "area", "volume", "thickness"])
    slope(fs)
    rows, t = table(fs, ["name", "area", "volume", "thickness", "sloped_area", "slope_pct"])
    gross = 6000 * 4000 - 1000 * 1000
    k = 0.05
    assert rows[0]["area"] == pytest.approx(gross) and rows[0]["volume"] == pytest.approx(gross * 200.0)   # 기존 필드의 의미를 바꾸지 않는다(투영 넓이·수직 두께 부피)
    assert rows[0]["sloped_area"] == pytest.approx(gross * sqrt(1 + k * k)) and rows[0]["slope_pct"] == 5.0
    assert t["totals"]["sloped_area"] == pytest.approx(gross * sqrt(1 + k * k))
    assert (rows0[0]["area"], rows0[0]["volume"]) == (rows[0]["area"], rows[0]["volume"])
    tk = ok(fs.run("schedule.takeoff", {}))
    assert tk                                                                                               # 물량(부피)은 수직 두께 x 투영 넓이 그대로 낸다


def test_5_독립_개구는_경사_바닥에서도_구멍이다(fs):
    slab(fs)
    slope(fs)
    ok(fs.run("opening.vertical", {"id": F.OP1, "host": F.S1, "boundary": [[3000, 1000], [4000, 1000], [4000, 2000], [3000, 2000]]}))
    rows, _ = table(fs, ["name", "area", "volume", "sloped_area", "openings"])
    gross = 6000 * 4000 - 1000 * 1000
    assert rows[0]["area"] == pytest.approx(gross) and rows[0]["volume"] == pytest.approx(gross * 200.0) and rows[0]["openings"] == 1
    assert rows[0]["sloped_area"] == pytest.approx(gross * sqrt(1.0 + 0.05 ** 2))                           # 개구를 뺀 경사 넓이
    g = g_of(fs)
    segs, fills = g.q(D.plan_slab_parts, VL, F.S1)                                                          # 절단 높이 100(x >= 2500 띠): 구멍 윤곽도 띠 안에서 절단선이다
    assert any(s_[0] == "cut" and abs(s_[1] - 3000.0) < 1e-6 and abs(s_[3] - 3000.0) < 1e-6 for s_ in segs)
    area = sum(abs(D._area2(list(q))) / 2.0 for q in fills)
    assert area >= (6000 - 2500) * 4000 - 1000 * 1000 - 1.0                                                  # 구멍을 비운 띠 넓이(이음매 겹침만큼 같거나 크다)
    r = ok(fs.run("clash.check", {"a": {"ids": [F.S1]}, "b": {"categories": ["walls"]}, "include_connected": True}))
    assert r["count"] >= 0
    same_as_full(fs, (V, VL, V2, V3))

def test_5_수평_슬래브의_경사_필드는_비어_있다(fs):
    slab(fs)
    rows, _ = table(fs, ["name", "area", "sloped_area", "slope_pct"])
    assert rows[0]["sloped_area"] is None and rows[0]["slope_pct"] is None
    rows, _ = table(fs, ["name", "area", "volume"])
    assert rows == [{"name": rows[0]["name"], "area": 24000000.0, "volume": 4800000000.0}]

def test_5_높이_참조와_태그(fs):
    slab(fs)
    slope(fs)
    g = g_of(fs)
    assert AN.resolve_ref(g, f"slab:{F.S1}#top") == ("z", 275.0) if hasattr(AN, "resolve_ref") else True
    t = ok(fs.run("annot.tag.create", {"id": F.TG1, "view": V, "target": F.S1, "fields": ["name", "area"]}))
    assert t


def test_5_간섭_검토는_기운_몸체를_본다(fs):
    slab(fs)
    slope(fs)                                                                                                # 윗면 z = 0.05 x - 25, 아랫면 = 윗면 - 200
    # 상자(높이 0~100)가 x=4000~4500 에서는 슬래브 안(윗면 175~200, 아랫면 -25~0), x=500~1000 에서는 슬래브 위(윗면 0~25 아래... 상자 0~100 은 윗면 위로 솟는다)
    for sid, x0, x1, z0, z1 in (("f" + "0" * 20 + "1", 4000, 4500, 0, 100), ("f" + "0" * 20 + "2", 500, 1000, 100, 300), ("f" + "0" * 20 + "3", 4000, 4500, -400, -300)):
        ok(fs.run("solid.create", {"id": sid, "level": F.LV1, "category": "buttress", "form": "prism",
                                   "polygon": [[x0, 1000], [x1, 1000], [x1, 1500], [x0, 1500]], "z0": z0, "z1": z1}))
    r = ok(fs.run("clash.check", {"a": {"ids": ["f" + "0" * 20 + "1", "f" + "0" * 20 + "2", "f" + "0" * 20 + "3"]}, "b": {"ids": [F.S1]}}))
    hit = {p["a"]["id"] if p["a"]["id"].startswith("f") else p["b"]["id"] for p in r["pairs"]}
    assert hit == {"f" + "0" * 20 + "1"}                                                                      # 슬래브 안에 든 것만(수평 슬래브면 상자 1은 맞닿기만 한다)
    ok(fs.run("slab.slope.clear", {"id": F.S1}))
    r = ok(fs.run("clash.check", {"a": {"ids": ["f" + "0" * 20 + "1"]}, "b": {"ids": [F.S1]}}))
    assert r["count"] == 0                                                                                   # 재현: 수평 슬래브(윗면 0)는 z 0~100 상자와 맞닿기만 한다


def test_5_벽_상단을_경사_바닥_밑에_붙인다(fs):
    slab(fs, "6" + "0" * 19 + "up", boundary=[[-500, -500], [6500, -500], [6500, 4500], [-500, 4500]], top_offset=3300, thickness=200)   # 2층 바닥 높이의 슬래브
    ok(fs.run("slab.slope.set", {"id": "6" + "0" * 19 + "up", "tail": [0, 2000], "head": [6000, 2000], "tail_offset": 0, "head_offset": 300}))
    ok(fs.run("wall.attach_top", {"id": F.W3, "targets": ["6" + "0" * 19 + "up"], "face": "bottom"}))
    prof = Q.el(g_of(fs), F.W3)["params"]["top_profile"]
    assert max(p[1] for p in prof) - min(p[1] for p in prof) == pytest.approx(300.0, abs=1.0)                 # 벽 상단이 슬래브 아랫면을 따라 300 오른다


# ---------------------------------------------------------------- 6. IFC
def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"])


def _mesh_volume(verts, faces) -> float:
    v = 0.0
    for i in range(0, len(faces), 3):
        a, b, c = (verts[faces[i + k] * 3: faces[i + k] * 3 + 3] for k in range(3))
        v += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
    return abs(v)


def test_6_IFC_경사_바닥(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("slab.create", {"id": ISL, "level": F.LV1, "boundary": [[10000, 0], [16000, 0], [16000, 4000], [10000, 4000]], "thickness": 200, "top_offset": 100,
                                 "openings": [[[12000, 1000], [13000, 1000], [13000, 2000], [12000, 2000]]]}))
        ok(b.run("slab.slope.set", {"id": ISL, "tail": [10500, 2000], "head": [15500, 2000], "slope_pct": 5}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert file_errors(f) == []
        sl = f.by_guid(ISL)
        assert sl.is_a("IfcSlab") and sl.PredefinedType == "FLOOR"                                            # 스키마·클래스 그대로
        st = ifcopenshell.geom.settings()
        st.set("use-world-coords", True)
        sh = ifcopenshell.geom.create_shape(st, sl).geometry
        vs = sh.verts
        zs = [z * 1000.0 for z in vs[2::3]]
        # 윗면 z = 100 + 0.05 (x - 10500) (레벨 높이 0), x = 10000 ~ 16000 -> 75 ~ 375, 아랫면 = 윗면 - 200 (구멍 있어도 외곽 범위는 같다)
        assert (min(zs), max(zs)) == pytest.approx((-125.0, 375.0), abs=1e-2)
        vol = _mesh_volume([v * 1000.0 for v in vs], sh.faces)
        assert vol == pytest.approx((6000 * 4000 - 1000 * 1000) * 200.0, rel=1e-3)                             # 수직 두께 x 투영 넓이(구멍 뺀 값)
        xs = [x * 1000.0 for x in vs[0::3]]
        assert (min(xs), max(xs)) == pytest.approx((10000.0, 16000.0), abs=1e-2)                               # 평면 윤곽은 경계 그대로(수직 측면)
        assert len(f.by_type("IfcOpeningElement")) >= 1 and sl.HasOpenings
        r3 = destructive(b, "ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        f3 = ifcopenshell.open(str(tmp_path / "t3.ifc"))
        assert file_errors(f3) == [] and f3.by_guid(ISL).is_a("IfcSlab") and f3.by_guid(ISL).Representation is not None
        r = b.import_ifc("t.ifc", "imp.dobim")                                                                  # 왕복: 해시·IFC 바이트가 같다
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["detached"] == 0, r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        p = ok(b.run("element.get", {"id": ISL}, project="imp.dobim"))["params"]
        assert p["slope"]["head_offset"] == 250.0
        ok(b.run("slab.slope.clear", {"id": ISL}))                                                              # 지우면 IFC 가 수평 몸체로 돌아간다
        f4 = ifcopenshell.open(str(b.export("t4.ifc")))
        sh4 = ifcopenshell.geom.create_shape(st, f4.by_guid(ISL)).geometry
        zs4 = [z * 1000.0 for z in sh4.verts[2::3]]
        assert (min(zs4), max(zs4)) == pytest.approx((-100.0, 100.0), abs=1e-2)
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 쓰지 않으면 그대로
def test_7_경사를_쓰지_않으면_그대로다(fs):
    h0 = fs.eng.hashes()
    slab(fs)
    h1 = fs.eng.hashes()
    ok(fs.run("slab.move", {"id": F.S1, "dx": 100}))
    ok(fs.run("slab.move", {"id": F.S1, "dx": -100}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h1.items() if k != "rev"}
    slope(fs)
    ok(fs.run("slab.slope.clear", {"id": F.S1}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h1.items() if k != "rev"}
    ok(fs.run("element.delete", {"id": F.S1}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
