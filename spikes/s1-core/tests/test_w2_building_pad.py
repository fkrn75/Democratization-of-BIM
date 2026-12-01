# SPDX-License-Identifier: MPL-2.0
"""W2 서른다섯 번째 PR(건물 패드 ARC-42: 지형 위 패드 + 절토·성토).

1. 순수 기하(padgeom): 절·성토 수치 적분(정확한 경우·평면 지형 해석해·IDW 수렴)·겹침 판정·해치 자르기
2. 재현(이전 동작): 지형을 바꾸거나 절·성토를 내는 방법이 없었고 use=pad 는 거절됐다
3. 커맨드: pad.create·list·set·move·delete, 구멍, 경사, 호스트 대지 규칙, 거절 사례, 실행 취소
4. 지형 원본 보존: 표고점은 그대로이고 지우면 파생이 원래대로 돌아온다
5. 도면: 평면(윤곽·해치·문자)·배치도·대지 단면(지반선이 패드에서 꺾임)·GL·건물 외곽 불변·증분 = 전체
6. 일람표(pads 범주·새 필드·floors 불변)·간섭 제외·element.get
7. IFC(IfcSlab USERDEFINED/BUILDING_PAD, 형상 일치, IFC4·IFC2X3 검증 오류 0, 왕복)
8. 패드를 쓰지 않은 프로젝트는 그대로다
합성 데이터만 쓴다(재현 입력은 일반화한 좌표)."""
import sys

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.validate
import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import padgeom as PG
from dobim_core import padq as PQ
from dobim_core import queries as Q
from dobim_core import registry

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

V, V2 = F.V1, F.V2
VS = "4" + "0" * 19 + "vs"      # 대지 단면(with_site)
VSITE = "4" + "0" * 19 + "vt"    # 배치도
LOT = [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]]
FLAT = [[-6000, -6000, 600], [18000, -6000, 600], [18000, 14000, 600], [-6000, 14000, 600]]   # 어디서나 600
EASTWEST = [[-6000, -6000, 0], [18000, -6000, 1200], [18000, 14000, 1200], [-6000, 14000, 0]]   # 서쪽 0·동쪽 1200 비탈(x = 6000 에 대해 점대칭)
BOX = [[1000, 500], [5000, 500], [5000, 3500], [1000, 3500]]                                      # 4000 x 3000 = 12 m²
PAD2 = "6" + "0" * 19 + "p2"
IPD = "3" + "0" * 19 + "pd"   # IFC 왕복용(첫 글자가 유효한 GlobalId)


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


def site(s, terrain=None, **kw):
    a = {"id": F.SI1, "boundary": LOT, "name": "대지"}
    if terrain is not None:
        a["terrain"] = terrain
    a.update(kw)
    return ok(s.run("site.create", a))


def pad(s, pid=F.PD1, **kw):
    a = {"id": pid, "level": F.LV1, "boundary": BOX, "top_offset": -300, "thickness": 300}
    a.update(kw)
    return ok(s.run("pad.create", a))["pad"]


@pytest.fixture
def fs(base):
    ok(base.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("view.create", {"id": V2, "name": "B-B", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))
    return base


def with_views(s):
    ok(s.run("view.create", {"id": VS, "name": "대지 단면", "type": "section", "p1": [3000, -8000], "p2": [3000, 16000], "with_site": True, "scale": 200}))
    ok(s.run("view.create", {"id": VSITE, "name": "배치도", "type": "site", "scale": 200}))


# ---------------------------------------------------------------- 1. 순수 기하
RECT = ((0.0, 0.0), (10000.0, 0.0), (10000.0, 10000.0), (0.0, 10000.0))


def test_1_상수_지형의_절토_성토는_정확하다():
    area, cut, fill = PG.cut_fill(RECT, (), (0.0, 0.0, 300.0), lambda x, y: 800.0)
    assert (area, cut, fill) == pytest.approx((1e8, 1e8 * 500.0, 0.0), rel=1e-12)
    area, cut, fill = PG.cut_fill(RECT, (), (0.0, 0.0, 300.0), lambda x, y: 100.0)
    assert (area, cut, fill) == pytest.approx((1e8, 0.0, 1e8 * 200.0), rel=1e-12)


def test_1_오목_경계와_구멍의_넓이는_정확하다():
    ell = ((0.0, 0.0), (6000.0, 0.0), (6000.0, 2000.0), (2000.0, 2000.0), (2000.0, 6000.0), (0.0, 6000.0))   # L 자: 6000x6000 - 4000x4000
    hole = ((500.0, 500.0), (1500.0, 500.0), (1500.0, 1500.0), (500.0, 1500.0))
    area, cut, fill = PG.cut_fill(ell, (hole,), (0.0, 0.0, 0.0), lambda x, y: 10.0)
    assert area == pytest.approx(36e6 - 16e6 - 1e6, rel=1e-12) and cut == pytest.approx(area * 10.0, rel=1e-12) and fill == 0.0
    assert PG.net_area(ell, (hole,)) == pytest.approx(19e6)
    assert PG.centroid(RECT) == pytest.approx((5000.0, 5000.0))


def test_1_평면_지형은_해석해와_같다():
    # 지형 z = 0.1 x (0~1000), 패드 윗면 300: x > 3000 이 절토, x < 3000 이 성토
    area, cut, fill = PG.cut_fill(RECT, (), (0.0, 0.0, 300.0), lambda x, y: 0.1 * x)
    cut_exact = (0.05 * (1e8 - 9e6) - 300.0 * 7000.0) * 1e4
    fill_exact = (300.0 * 3000.0 - 0.05 * 9e6) * 1e4
    assert area == pytest.approx(1e8) and cut == pytest.approx(cut_exact, rel=5e-3) and fill == pytest.approx(fill_exact, rel=5e-3)
    # 기운 패드 윗면과 기운 지형: 두 평면의 차가 선형이라 부호가 안 바뀌면 정확하다
    area, cut, fill = PG.cut_fill(RECT, (), (0.0, 0.05, -100.0), lambda x, y: 0.0)
    assert fill == 0.0 or fill == pytest.approx(0.0, abs=1e-6) or fill > 0.0
    mean = 0.05 * 5000.0 - 100.0                                                                   # 윗면 평균 높이(지형 0 보다 높은 영역과 낮은 영역이 섞인다)
    assert (fill - cut) == pytest.approx(1e8 * mean, rel=1e-6)                                    # 순(성토 - 절토) = 평균 높이 차 x 넓이(선형 차의 적분)


def test_1_역가중_지형의_수치_적분은_세분해도_수렴한다():
    pts = [tuple(map(float, q)) for q in EASTWEST]
    poly = ((3000.0, -2000.0), (9000.0, -2000.0), (9000.0, 6000.0), (3000.0, 6000.0))
    gz = lambda x, y: PG.terrain_idw(pts, x, y)  # noqa: E731
    base = PG.cut_fill(poly, (), (0.0, 0.0, 600.0), gz)
    fine = PG.cut_fill(poly, (), (0.0, 0.0, 600.0), gz, nx=128, ny=128)
    assert base[0] == pytest.approx(48e6, rel=1e-12)
    for k in (1, 2):
        assert base[k] == pytest.approx(fine[k], rel=1e-2)                                         # 기본 격자와 4배 촘촘한 격자의 차 1% 안
    assert base[1] == pytest.approx(base[2], rel=2e-2)                                            # x = 6000 점대칭: 절토 = 성토
    assert base[1] > 0 and base[2] > 0
    again = PG.cut_fill(poly, (), (0.0, 0.0, 600.0), gz)
    assert again == base                                                                           # 결정적


def test_1_겹침_판정과_해치_자르기():
    a = ((0.0, 0.0), (4000.0, 0.0), (4000.0, 3000.0), (0.0, 3000.0))
    assert not PG.polys_overlap(a, ((4000.0, 0.0), (8000.0, 0.0), (8000.0, 3000.0), (4000.0, 3000.0)))   # 변만 맞닿음
    assert not PG.polys_overlap(a, ((5000.0, 0.0), (8000.0, 0.0), (8000.0, 3000.0), (5000.0, 3000.0)))   # 떨어짐
    assert PG.polys_overlap(a, ((3000.0, 1000.0), (8000.0, 1000.0), (8000.0, 5000.0), (3000.0, 5000.0)))  # 엇갈림
    assert PG.polys_overlap(a, ((1000.0, 1000.0), (2000.0, 1000.0), (2000.0, 2000.0), (1000.0, 2000.0)))  # 포함
    assert PG.polys_overlap(a, a)                                                                       # 같은 다각형
    assert PG.polys_overlap(a, ((0.0, 0.0), (4000.0, 0.0), (4000.0, 1500.0), (0.0, 1500.0)))            # 변을 공유하는 절반 포함
    hole = ((1000.0, 1000.0), (2000.0, 1000.0), (2000.0, 2000.0), (1000.0, 2000.0))
    segs = PG.clip_outside((0.0, 1500.0, 4000.0, 1500.0), (hole,))
    assert len(segs) == 2 and segs[0] == pytest.approx((0.0, 1500.0, 1000.0, 1500.0)) and segs[1] == pytest.approx((2000.0, 1500.0, 4000.0, 1500.0))


# ---------------------------------------------------------------- 2. 재현(이전 동작)
def test_2_재현_이전에는_패드가_없었고_지형_면은_바뀌지_않았다(fs):
    site(fs, FLAT)
    with_views(fs)
    assert "pad.create" in registry.REGISTRY                                                       # 이번 PR 이 더한 명령
    assert err(fs.run("slab.create", {"level": F.LV1, "boundary": BOX, "use": "pad"}))["code"] == "SCHEMA_INVALID"   # slab.create 는 use=pad 를 받지 않는다(pad.create 로)
    # 지반 아래 -300 에 놓은 보통 슬래브는 지형을 건드리지 않는다: 지반선은 끊김 없이 600 이고 GL 도 그대로다(패드와의 차이)
    ok(fs.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": BOX, "thickness": 300, "top_offset": -300}))
    g = g_of(fs)
    ground = [ln for ln in g.q(D.view_lines, VS) if ln[0] == "cut" and abs(ln[2] - 600.0) < 1e-6 and abs(ln[4] - 600.0) < 1e-6]
    assert sum(abs(ln[3] - ln[1]) for ln in ground) == pytest.approx(20000.0)
    assert "GL +600" in [t[2] for t in g.q(D.view_labels, VS)]
    assert not ok(fs.run("pad.list", {}))["items"]                                                    # 슬래브는 패드가 아니라 절·성토도 없다
    cats = {c["category"]: c["count"] for c in ok(fs.run("schedule.categories", {}))["items"]}
    assert cats["pads"] == 0 and cats["floors"] == 1


# ---------------------------------------------------------------- 3. 커맨드
def test_3_만들면_절토가_나온다(fs):
    site(fs, FLAT)
    r = pad(fs)
    assert r["site"] == F.SI1 and r["top_z"] == -300.0 and r["bottom_z"] == -600.0 and r["area_m2"] == 12.0 and r["openings"] == 0
    assert r["cut_m3"] == pytest.approx(12.0 * 0.9) and r["fill_m3"] == 0.0 and r["net_m3"] == pytest.approx(10.8)
    p = Q.el(g_of(fs), F.PD1)
    assert p["kind"] == "slab" and p["params"]["use"] == "pad" and p["params"]["top_offset"] == -300.0 and p["params"]["thickness"] == 300.0
    items = ok(fs.run("pad.list", {}))["items"]
    assert [i["id"] for i in items] == [F.PD1] and items[0]["cut_m3"] == pytest.approx(10.8)
    d = ok(fs.run("element.get", {"id": F.PD1}))["derived"]
    assert d["pad"] is True and d["site"] == F.SI1 and d["cut_m3"] == pytest.approx(10.8) and d["bottom"] == -600.0 and d["top"] == -300.0


def test_3_윗면이_지형보다_높으면_성토(fs):
    site(fs, FLAT)
    r = pad(fs, top_offset=200)                                                                     # 지형 600 > 윗면 200: 절토 400mm
    assert r["cut_m3"] == pytest.approx(12.0 * 0.4) and r["fill_m3"] == 0.0
    r = pad(fs, PAD2, boundary=[[7000, 500], [10000, 500], [10000, 3500], [7000, 3500]], top_offset=900)   # 지형 600 < 윗면 900: 성토 300mm(9 m²)
    assert r["fill_m3"] == pytest.approx(9.0 * 0.3) and r["cut_m3"] == 0.0 and r["net_m3"] == pytest.approx(-2.7)
    tot = ok(fs.run("schedule.table", {"category": "pads", "fields": ["name", "cut_volume", "fill_volume", "net_volume"], "units": "m"}))["totals"]
    assert tot["cut_volume"] == pytest.approx(4.8) and tot["fill_volume"] == pytest.approx(2.7) and tot["net_volume"] == pytest.approx(2.1)


def test_3_비탈_지형은_절토와_성토가_함께_나온다(fs):
    site(fs, EASTWEST)
    r = pad(fs, boundary=[[3000, -2000], [9000, -2000], [9000, 6000], [3000, 6000]], top_offset=600)
    assert r["cut_m3"] > 1.0 and r["fill_m3"] > 1.0 and r["cut_m3"] == pytest.approx(r["fill_m3"], rel=2e-2) and r["net_m3"] == pytest.approx(0.0, abs=0.1)
    assert r["area_m2"] == 48.0


def test_3_구멍은_절토에서_빠지고_지형_원본이_남는다(fs):
    site(fs, FLAT)
    hole = [[2000, 1000], [3000, 1000], [3000, 2000], [2000, 2000]]
    r = pad(fs, openings=[hole])
    assert r["area_m2"] == 11.0 and r["openings"] == 1 and r["cut_m3"] == pytest.approx(11.0 * 0.9)
    g = g_of(fs)
    pads = g.q(PQ.site_pads, F.SI1)
    assert PQ.PG.ground_z(g.q(PQ.site_terrain, F.SI1), pads, 2500.0, 1500.0) == pytest.approx(600.0)              # 구멍 안은 지형 원본
    assert PQ.PG.ground_z(g.q(PQ.site_terrain, F.SI1), pads, 4000.0, 1500.0) == -300.0             # 패드 안은 패드 윗면
    assert PQ.PG.ground_z(g.q(PQ.site_terrain, F.SI1), pads, 9000.0, 1500.0) == pytest.approx(600.0)              # 패드 밖
    ok(fs.run("pad.set", {"id": F.PD1, "clear_openings": True}))
    assert ok(fs.run("pad.list", {}))["items"][0]["cut_m3"] == pytest.approx(10.8)


def test_3_고치기와_이동과_삭제(fs):
    site(fs, FLAT)
    pad(fs)
    r = ok(fs.run("pad.set", {"id": F.PD1, "top_offset": -500, "thickness": 400, "name": "주차장"}))["pad"]
    assert r["name"] == "주차장" and r["top_z"] == -500.0 and r["bottom_z"] == -900.0 and r["cut_m3"] == pytest.approx(12.0 * 1.1)
    r = ok(fs.run("pad.move", {"id": F.PD1, "dx": 500, "dy": 200, "dz": 100}))["pad"]
    assert r["top_z"] == -400.0 and r["cut_m3"] == pytest.approx(12.0 * 1.0)
    assert Q.el(g_of(fs), F.PD1)["params"]["boundary"][0] == [1500.0, 700.0]
    r = ok(fs.run("pad.set", {"id": F.PD1, "boundary": [[0, 0], [2000, 0], [2000, 2000], [0, 2000]]}))["pad"]
    assert r["area_m2"] == 4.0 and r["cut_m3"] == pytest.approx(4.0 * 1.0)
    assert ok(fs.run("pad.delete", {"id": F.PD1}))["deleted"] == [F.PD1]
    assert ok(fs.run("pad.list", {}))["items"] == [] and F.PD1 not in fs.eng.st.el


def test_3_경사_패드는_slab_slope_가_그대로_된다(fs):
    site(fs, FLAT)
    pad(fs, top_offset=0, boundary=[[0, 0], [6000, 0], [6000, 4000], [0, 4000]])
    ok(fs.run("slab.slope.set", {"id": F.PD1, "tail": [500, 2000], "head": [5500, 2000], "tail_offset": 0, "head_offset": -500}))   # 서쪽 0 에서 동쪽 -500(내려가는 5000mm 에 10%)
    r = ok(fs.run("pad.list", {}))["items"][0]
    assert r["top_z"] == 50.0 and r["top_z_min"] == -550.0                                          # x = 0 -> +50, x = 6000 -> -550
    # 지형 600 과 윗면(0.1 x 변화): 윗면이 항상 지형보다 낮아 성토 없음, 절토 = 평균 깊이 x 넓이
    assert r["fill_m3"] == 0.0 and r["cut_m3"] == pytest.approx(24.0 * (600.0 + 250.0) / 1000.0, rel=1e-6)
    assert ok(fs.run("element.get", {"id": F.PD1}))["derived"]["sloped"] is True


def test_3_거절_사례(fs):
    site(fs, FLAT)
    pad(fs)
    cases = [("pad.create", {"id": PAD2, "level": F.LV1, "boundary": [[4000, 1000], [7000, 1000], [7000, 3000], [4000, 3000]]}, "겹친다"),     # 다른 패드와 겹침
             ("pad.create", {"id": PAD2, "level": F.LV1, "boundary": [[0, 0], [4000, 0], [4000, 2000], [1000, -1000], [0, 1500]]}, "교차"),                              # 자기 교차
             ("pad.create", {"id": PAD2, "level": "9" * 22, "boundary": [[7000, 0], [8000, 0], [8000, 1000]]}, ""),                                   # 없는 레벨
             ("pad.set", {"id": F.W1, "top_offset": 5}, ""),                                                                                          # 슬래브가 아니다
             ("pad.move", {"id": "9" * 22, "dx": 1}, "")]
    for name, args, key in cases:
        e = err(fs.run(name, args))
        assert e["code"] in ("CONSTRAINT", "NOT_FOUND", "WRONG_KIND", "SCHEMA_INVALID"), (name, e)
        assert key in e["message"], (name, e)
    ok(fs.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[7000, 0], [9000, 0], [9000, 2000], [7000, 2000]]}))
    e = err(fs.run("pad.set", {"id": F.S1, "top_offset": 5}))
    assert e["code"] == "CONSTRAINT" and "패드가 아니다" in e["message"]                                                                              # 일반 슬래브는 패드가 아니다
    ok(fs.run("pad.create", {"id": PAD2, "level": F.LV1, "boundary": [[5000, 500], [9000, 500], [9000, 3500], [5000, 3500]]}))                       # 변만 맞닿으면 허용
    e = err(fs.run("pad.move", {"id": PAD2, "dx": -500}))
    assert e["code"] == "CONSTRAINT" and "겹친다" in e["message"]
    assert Q.el(g_of(fs), PAD2)["params"]["boundary"][0] == [5000.0, 500.0]                                                                              # 거절된 입력은 아무것도 바꾸지 않는다


def test_3_대지가_없으면_경고하고_체적은_비운다(fs):
    r = ok(fs.run("pad.create", {"id": F.PD1, "level": F.LV1, "boundary": BOX, "top_offset": -300}))
    assert r["pad"]["site"] is None and r["pad"]["cut_m3"] is None and r["pad"]["fill_m3"] is None and r["pad"]["net_m3"] is None
    rr = fs.run("pad.set", {"id": F.PD1, "top_offset": -200})
    assert rr["ok"] and any("대지" in w for w in rr["warnings"])
    rows = ok(fs.run("schedule.table", {"category": "pads", "fields": ["name", "site", "cut_volume", "net_volume"]}))["items"]
    assert rows[0][1:] == [None, None, None]
    site(fs, FLAT, boundary=[[20000, 20000], [22000, 20000], [22000, 22000], [20000, 22000]])        # 패드가 대지 밖이면 호스트가 아니다
    assert ok(fs.run("pad.list", {}))["items"][0]["site"] is None


def test_3_실행_취소와_해시(fs):
    site(fs, FLAT)
    h0 = fs.eng.hashes()
    pad(fs)
    ok(fs.run("history.undo", {}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
    pad(fs)
    ok(fs.run("pad.delete", {"id": F.PD1}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}


def test_3_복사_회전_대칭은_일반_슬래브처럼_되고_겹치면_거절(fs):
    site(fs, FLAT)
    pad(fs)
    c = ok(fs.run("element.copy", {"ids": [F.PD1], "dx": 6000, "dy": 0, "new_ids": [PAD2]}))
    assert c["ids"] == [PAD2]
    items = {i["id"]: i for i in ok(fs.run("pad.list", {}))["items"]}
    assert set(items) == {F.PD1, PAD2} and items[PAD2]["cut_m3"] == pytest.approx(10.8) and items[PAD2]["top_z"] == -300.0
    assert Q.el(g_of(fs), PAD2)["params"]["use"] == "pad" and Q.el(g_of(fs), PAD2)["params"]["boundary"][0] == [7000.0, 500.0]
    e = err(fs.run("element.copy", {"ids": [F.PD1], "dx": 1000, "dy": 0}))                              # 복사본이 원본과 겹친다
    assert e["code"] == "CONSTRAINT" and "겹친다" in e["message"]
    ok(fs.run("element.rotate", {"ids": [F.PD1], "center": [3000, 2000], "angle": 90}))                 # 4000x3000 -> 3000x4000, 같은 중심
    r = ok(fs.run("pad.list", {}))["items"][0]
    assert r["cut_m3"] == pytest.approx(10.8) and r["area_m2"] == 12.0
    e = err(fs.run("slab.set", {"id": PAD2, "boundary": [[3000, 500], [10000, 500], [10000, 3500], [3000, 3500]]}))   # slab.* 로 고쳐도 같은 규칙
    assert e["code"] == "CONSTRAINT" and "겹친다" in e["message"]
    e = err(fs.run("slab.move", {"id": PAD2, "dx": -3500}))
    assert e["code"] == "CONSTRAINT" and "겹친다" in e["message"]


# ---------------------------------------------------------------- 4. 지형 원본 보존
def test_4_표고점은_그대로이고_지우면_원래대로(fs):
    site(fs, EASTWEST)
    with_views(fs)
    p0 = dict(Q.el(g_of(fs), F.SI1)["params"])
    sec0, site0 = g_of(fs).q(D.view_lines, VS), g_of(fs).q(D.view_lines, VSITE)
    labels0 = g_of(fs).q(D.view_labels, VS)
    h0 = fs.eng.hashes()
    pad(fs, boundary=[[3000, -2000], [9000, -2000], [9000, 6000], [3000, 6000]], top_offset=600)
    assert Q.el(g_of(fs), F.SI1)["params"] == p0                                                    # 지형 원본(표고점)은 바뀌지 않는다
    assert g_of(fs).q(D.view_lines, VS) != sec0 and g_of(fs).q(D.view_lines, VSITE) != site0         # 파생 표현은 바뀐다
    ok(fs.run("pad.delete", {"id": F.PD1}))
    g = g_of(fs)
    assert g.q(D.view_lines, VS) == sec0 and g.q(D.view_lines, VSITE) == site0 and g.q(D.view_labels, VS) == labels0
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}


# ---------------------------------------------------------------- 5. 도면
def test_5_대지_단면_지반선은_패드에서_꺾인다(fs):
    site(fs, FLAT)
    with_views(fs)
    pad(fs)                                                                                         # x = 3000 에서 y 500~3500 에 윗면 -300
    g = g_of(fs)
    lines = [ln for ln in g.q(D.view_lines, VS) if ln[0] == "cut"]
    flat_pad = [ln for ln in lines if abs(ln[2] + 300.0) < 1e-6 and abs(ln[4] + 300.0) < 1e-6]
    flat_gnd = [ln for ln in lines if abs(ln[2] - 600.0) < 1e-6 and abs(ln[4] - 600.0) < 1e-6]
    steps = [ln for ln in lines if abs(ln[1] - ln[3]) < 1e-6 and abs(max(ln[2], ln[4]) - 600.0) < 1e-6 and min(ln[2], ln[4]) <= -300.0 + 1e-6]   # 패드 경계의 수직 단차(패드 절단 윤곽의 수직 모서리와 이어져 한 선이 될 수 있다)
    assert sum(abs(ln[3] - ln[1]) for ln in flat_pad) == pytest.approx(3000.0)                       # 패드 구간 y 500~3500
    assert sum(abs(ln[3] - ln[1]) for ln in flat_gnd) == pytest.approx(20000.0 - 3000.0)            # 대지 구간 20000 중 패드 밖
    assert len(steps) == 2                                                                          # 패드 경계의 수직 단차 둘(600 -> -300)
    s_pad = sorted(round(x, 3) for ln in flat_pad for x in (ln[1], ln[3]))
    assert s_pad[0] == pytest.approx(s_pad[0]) and max(s_pad) - min(s_pad) == pytest.approx(3000.0)
    assert [t[2] for t in g.q(D.view_labels, VS) if t[2].startswith("GL")] == ["GL -300"]           # 건물(0..6000 x 0..4000) 중심이 패드 안: GL 은 패드 윗면
    same_as_full(fs, (VS,))


def test_5_패드가_절단선을_부분만_지나도_지반선이_이어진다(fs):
    site(fs, EASTWEST)
    with_views(fs)
    pad(fs, boundary=[[2000, 1000], [4000, 1000], [4000, 2000], [2000, 2000]], top_offset=100)      # 절단선 x = 3000 이 y 1000~2000 구간만 지난다
    g = g_of(fs)
    lines = [ln for ln in g.q(D.view_lines, VS) if ln[0] == "cut"]
    on_pad = [ln for ln in lines if abs(ln[2] - 100.0) < 1e-6 and abs(ln[4] - 100.0) < 1e-6]
    assert sum(abs(ln[3] - ln[1]) for ln in on_pad) == pytest.approx(1000.0)
    steps = [ln for ln in lines if abs(ln[1] - ln[3]) < 1e-6 and 300.0 < max(ln[2], ln[4]) < 1200.0 and min(ln[2], ln[4]) <= 100.0 + 1e-6]   # 지반선 단차(벽 절단선은 높이 3000 이라 빠진다)
    assert len(steps) == 2
    same_as_full(fs, (VS,))


def test_5_평면에_윤곽_해치_문자(fs):
    site(fs, FLAT)
    pad(fs)
    g = g_of(fs)
    segs, fills = g.q(D.plan_slab_parts, V, F.PD1)                                                  # 절단 1200 은 패드(-300) 위: 윤곽·해치·문자
    assert fills == ()
    proj = {(round(s_[1]), round(s_[2]), round(s_[3]), round(s_[4])) for s_ in segs if s_[0] == "proj"}
    assert {(1000, 500, 5000, 500), (5000, 500, 5000, 3500), (5000, 3500, 1000, 3500), (1000, 3500, 1000, 500)} <= proj
    hatch = [s_ for s_ in segs if s_[0] == "hatch"]
    assert hatch and all(1000 - 1e-6 <= min(s_[1], s_[3]) and max(s_[1], s_[3]) <= 5000 + 1e-6 and 500 - 1e-6 <= min(s_[2], s_[4]) and max(s_[2], s_[4]) <= 3500 + 1e-6 for s_ in hatch)
    assert all(abs((s_[4] - s_[2]) + (s_[3] - s_[1])) < 1e-6 for s_ in hatch)                       # 135도
    labs = [t[2] for t in g.q(D.view_labels, V) if "패드" in t[2] or "절토" in t[2]]
    assert labs == ["건물 패드 -300", "절토 10.80㎥ 성토 0.00㎥"]
    same_as_full(fs, (V, V2))


def test_5_평면_해치는_구멍을_비운다(fs):
    site(fs, FLAT)
    pad(fs, openings=[[[2000, 1000], [4000, 1000], [4000, 3000], [2000, 3000]]])
    segs, _ = g_of(fs).q(D.plan_slab_parts, V, F.PD1)
    hatch = [s_ for s_ in segs if s_[0] == "hatch"]
    assert hatch
    for s_ in hatch:                                                                                 # 어느 해치 선분도 구멍 안쪽을 지나지 않는다
        mx, my = (s_[1] + s_[3]) / 2.0, (s_[2] + s_[4]) / 2.0
        assert not (2000 < mx < 4000 and 1000 < my < 3000)
    assert any(s_[0] == "proj" and abs(s_[1] - 2000) < 1e-6 and abs(s_[3] - 4000) < 1e-6 for s_ in segs)   # 구멍 윤곽도 그린다


def test_5_절단_높이가_패드_두께_안이면_보통_슬래브처럼_절단선(fs):
    site(fs, FLAT)
    pad(fs, top_offset=100, thickness=300)                                                           # 두께 -200~100
    ok(fs.run("view.create", {"id": "4" + "0" * 19 + "vc", "name": "낮은 절단", "type": "plan", "level": F.LV1, "cut_height": 0}))
    segs, fills = g_of(fs).q(D.plan_slab_parts, "4" + "0" * 19 + "vc", F.PD1)
    assert len(fills) == 1 and sum(1 for s_ in segs if s_[0] == "cut") == 4 and not [s_ for s_ in segs if s_[0] == "hatch"]


def test_5_배치도에_패드_윤곽과_문자_건물_외곽은_그대로(fs):
    site(fs, FLAT)
    with_views(fs)
    g = g_of(fs)
    outline0 = g.q(D.building_outline)
    polys0 = g.q(D.building_polys)
    pad(fs)
    g = g_of(fs)
    assert g.q(D.building_outline) == outline0 and g.q(D.building_polys) == polys0                  # 패드는 건물 외곽에 들지 않는다
    lines = g.q(D.view_lines, VSITE)
    assert any(ln[0] == "proj" and abs(ln[1] - 1000) < 1e-6 and abs(ln[3] - 5000) < 1e-6 and abs(ln[2] - 500) < 1e-6 and abs(ln[4] - 500) < 1e-6 for ln in lines)
    assert any(ln[0] == "hatch" for ln in lines)
    texts = [t[2] for t in g.q(D.view_labels, VSITE)]
    assert "건물 패드 -300" in texts and "절토 10.80㎥ 성토 0.00㎥" in texts
    same_as_full(fs, (VSITE,))


def test_5_고치면_도면이_따라간다(fs):
    site(fs, FLAT)
    with_views(fs)
    pad(fs)
    for _ in range(2):
        ok(fs.run("pad.set", {"id": F.PD1, "top_offset": -100}))
        same_as_full(fs, (V, V2, VS, VSITE))
        ok(fs.run("pad.move", {"id": F.PD1, "dx": 300, "dy": 100}))
        same_as_full(fs, (V, V2, VS, VSITE))
        ok(fs.run("pad.set", {"id": F.PD1, "top_offset": -300, "boundary": BOX}))
    ok(fs.run("pad.delete", {"id": F.PD1}))
    same_as_full(fs, (V, V2, VS, VSITE))


def test_5_단면과_입면은_패드를_슬래브로_그린다(fs):
    site(fs, FLAT)
    pad(fs)
    ok(fs.run("view.create", {"id": "4" + "0" * 19 + "ve", "name": "남", "type": "elevation", "dir": "S"}))
    g = g_of(fs)
    rects = g.q(D.slab_cut_rects, V2, F.PD1)                                                         # B-B(y = 2000): x 1000~5000 에서 -600~-300
    assert len(rects) == 1 and min(q[1] for q in rects[0]) == pytest.approx(-600.0) and max(q[1] for q in rects[0]) == pytest.approx(-300.0)
    same_as_full(fs, (V2, "4" + "0" * 19 + "ve"))


# ---------------------------------------------------------------- 6. 일람표·간섭·태그
def test_6_일람표는_pads_범주이고_floors_는_그대로(fs):
    ok(fs.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200}))
    floors0 = ok(fs.run("schedule.table", {"category": "floors", "fields": ["name", "area", "volume"]}))
    site(fs, FLAT)
    pad(fs, openings=[[[2000, 1000], [3000, 1000], [3000, 2000], [2000, 2000]]])
    assert ok(fs.run("schedule.table", {"category": "floors", "fields": ["name", "area", "volume"]})) == floors0   # 기존 범주·필드 의미 불변
    t = ok(fs.run("schedule.table", {"category": "pads", "fields": ["name", "level", "elevation", "thickness", "area", "volume", "site", "cut_volume", "fill_volume", "net_volume", "openings"], "units": "m"}))
    row = dict(zip(t["columns"], t["items"][0]))
    assert row["area"] == pytest.approx(11.0) and row["volume"] == pytest.approx(11.0 * 0.3) and row["site"] == "대지" and row["elevation"] == -0.3
    assert row["cut_volume"] == pytest.approx(9.9) and row["fill_volume"] == 0.0 and row["net_volume"] == pytest.approx(9.9) and row["openings"] == 1
    cats = {c["category"]: c["count"] for c in ok(fs.run("schedule.categories", {}))["items"]}
    assert cats["pads"] == 1 and cats["floors"] == 1
    d = ok(fs.run("schedule.table", {"category": "pads"}))                                          # 기본 필드
    assert d["columns"] == ["name", "level", "elevation", "thickness", "area", "cut_volume", "fill_volume", "net_volume"]


def test_6_간섭_검토는_패드를_뺀다(fs):
    site(fs, FLAT)
    pad(fs, top_offset=0, thickness=3000, boundary=[[-500, -500], [6500, -500], [6500, 4500], [-500, 4500]])   # 벽 W1~W3 을 덮는 두꺼운 패드
    r = ok(fs.run("clash.check", {"a": {"ids": [F.PD1]}, "b": {"categories": ["walls"]}, "include_connected": True}))
    assert r["count"] == 0
    r = ok(fs.run("clash.check", {"a": {"categories": ["walls"]}, "include_connected": True}))
    assert all(F.PD1 not in (p["a"]["id"], p["b"]["id"]) for p in r["pairs"])


def test_6_태그는_일반_슬래브처럼_달린다(fs):
    site(fs, FLAT)
    pad(fs)
    t = ok(fs.run("annot.tag.create", {"id": F.TG1, "view": V, "target": F.PD1, "fields": ["name", "area"]}))
    assert t


# ---------------------------------------------------------------- 7. IFC
def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"])


def test_7_스키마에서_확인한_열거값():
    from ifcopenshell import ifcopenshell_wrapper as W
    for sch in ("IFC4", "IFC2X3"):
        decl = W.schema_by_name(sch).declaration_by_name("IfcSlabTypeEnum")
        assert "USERDEFINED" in decl.enumeration_items() and "BASESLAB" in decl.enumeration_items()   # 패드 전용 값은 없다 -> USERDEFINED + ObjectType
        cls = W.schema_by_name(sch).declaration_by_name("IfcSlab")
        assert any(a.name() == "PredefinedType" for a in cls.all_attributes()) and any(a.name() == "ObjectType" for a in cls.all_attributes())
    assert W.schema_by_name("IFC4").declaration_by_name("IfcGeographicElement") is not None            # IFC4 에만 있는 지형 요소: IFC2X3 에는 없어 쓰지 않았다
    with pytest.raises(Exception):
        W.schema_by_name("IFC2X3").declaration_by_name("IfcGeographicElement")


def test_7_IFC_패드_슬래브(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("site.create", {"id": F.SI1, "boundary": [[-20000, -20000], [40000, -20000], [40000, 40000], [-20000, 40000]], "name": "대지", "terrain": FLAT}))
        ok(b.run("pad.create", {"id": IPD, "level": F.LV1, "boundary": [[10000, 0], [16000, 0], [16000, 4000], [10000, 4000]], "top_offset": -300, "thickness": 300,
                                "openings": [[[12000, 1000], [13000, 1000], [13000, 2000], [12000, 2000]]]}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert file_errors(f) == []
        sl = f.by_guid(IPD)
        assert sl.is_a("IfcSlab") and sl.PredefinedType == "USERDEFINED" and sl.ObjectType == "BUILDING_PAD"
        st = ifcopenshell.geom.settings()
        st.set("use-world-coords", True)
        sh = ifcopenshell.geom.create_shape(st, sl).geometry
        zs = [z * 1000.0 for z in sh.verts[2::3]]
        xs = [x * 1000.0 for x in sh.verts[0::3]]
        assert (min(zs), max(zs)) == pytest.approx((-600.0, -300.0), abs=1e-2)                           # 도면·절토가 쓰는 윗면·밑면과 같다
        assert (min(xs), max(xs)) == pytest.approx((10000.0, 16000.0), abs=1e-2)
        assert len(f.by_type("IfcOpeningElement")) >= 1 and sl.HasOpenings
        others = [x for x in f.by_type("IfcSlab") if x.GlobalId != IPD]
        assert all(x.ObjectType != "BUILDING_PAD" and x.PredefinedType != "USERDEFINED" for x in others)  # 다른 슬래브는 그대로
        r3 = destructive(b, "ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        f3 = ifcopenshell.open(str(tmp_path / "t3.ifc"))
        assert file_errors(f3) == []
        s3 = f3.by_guid(IPD)
        assert s3.is_a("IfcSlab") and s3.PredefinedType == "USERDEFINED" and s3.ObjectType == "BUILDING_PAD" and s3.Representation is not None
        r = b.import_ifc("t.ifc", "imp.dobim")                                                           # 왕복: 해시·IFC 바이트가 같다
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["detached"] == 0, r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        p = ok(b.run("element.get", {"id": IPD}, project="imp.dobim"))
        assert p["params"]["use"] == "pad" and p["derived"]["pad"] is True and p["derived"]["cut_m3"] == pytest.approx(23.0 * 0.9)   # 가져온 패드가 절토를 낸다
        ok(b.run("pad.delete", {"id": IPD}))
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        ok(b.run("slab.set", {"id": IPD, "use": "floor"}))                                                # 일반 슬래브로 되돌리면 IFC 분류도 돌아간다
        f5 = ifcopenshell.open(str(b.export("t5.ifc")))
        assert f5.by_guid(IPD).PredefinedType == "FLOOR" and f5.by_guid(IPD).ObjectType is None
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 쓰지 않으면 그대로
def test_8_패드를_쓰지_않으면_그대로다(fs):
    h0 = fs.eng.hashes()
    site(fs, FLAT)
    with_views(fs)
    h1 = fs.eng.hashes()
    sec = g_of(fs).q(D.view_lines, VS)
    pad(fs)
    ok(fs.run("pad.delete", {"id": F.PD1}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h1.items() if k != "rev"}
    assert g_of(fs).q(D.view_lines, VS) == sec
    ok(fs.run("element.delete", {"id": F.SI1}))
    assert K.row_params_error("slab", {"name": "S", "boundary": BOX, "thickness": 200.0, "top_offset": 0.0, "use": "pad"}) is None
    assert K.row_params_error("slab", {"name": "S", "boundary": BOX, "thickness": 200.0, "top_offset": 0.0, "use": "park"}) is not None
    assert "지붕" in K.row_params_error("slab", {"name": "S", "boundary": BOX, "thickness": 200.0, "top_offset": 0.0, "use": "pad", "fall": {"dir": 0, "pct": 1}})   # 지붕 전용 입력은 패드에 못 둔다
