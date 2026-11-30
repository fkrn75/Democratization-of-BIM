# SPDX-License-Identifier: MPL-2.0
"""W2 스물아홉 번째 PR(구조 기초 STR-05: 독립 기초·줄 기초·기초 슬래브).

1. 순수 형상(foundations.py): 회전 사각형·편심·띠 다각형·검사
2. 재현(이전 동작): 기둥·벽 밑 기초를 일반 솔리드(footing)로만 놓을 수 있었고 호스트를 따라가지 못했다
3. 독립 기초: 기둥 호스트(윗면 = 기둥 밑면, 편심, 레벨)·기둥 이동·회전·대칭·복사·삭제를 따라간다, 자유 독립 기초
4. 줄 기초: 벽 위치·길이·곡선·조인 모서리를 따라간다, 끝 연장·편심, 벽을 지우면 함께 지운다
5. 기초 유형(fndtype)·기초 슬래브(slab.use = foundation)
6. 출력: 도면(평면 숨은선·단면 채움·입면·증분 = 전체·GUI 장면)·일람표·태그·간섭 검토·IFC(IfcFooting·IfcFootingType·IFC4/IFC2X3 검증·왕복)
합성 데이터만 쓴다(실사용 재현 입력은 일반화한 좌표)."""
import sys
from math import cos, radians, sin, sqrt

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.validate
import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import foundations as FD
from dobim_core import kinds as K
from dobim_core import queries as Q

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

V, V2, V3 = F.V1, F.V2, "4" + "0" * 19 + "v3"
COL, COL2 = "9" + "0" * 19 + "c1", "9" + "0" * 19 + "c2"
FT_I, FT_S = "9" + "0" * 19 + "f1", "9" + "0" * 19 + "f2"
FD3 = "9" + "0" * 19 + "f3"
ICOL, IFT, IFD, IFS = ("3" + "0" * 19 + x for x in ("c1", "f1", "d1", "d2"))   # IFC 왕복용(첫 글자가 유효한 GlobalId)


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


def get(s, e):
    return ok(s.run("element.get", {"id": e}))


def file_errors(f) -> list:
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]


def same_as_full(s, views=(V,)):
    g = g_of(s)
    full = s3lib.RefGraph(s3lib._Inputs(s.eng))
    for v in views:
        assert g.q(D.view_lines, v) == full.q(D.view_lines, v)
        assert g.q(D.view_fills, v) == full.q(D.view_fills, v)


def col(s, cid=COL, pos=(3000, 2000), rot=0.0, level=F.LV1):
    a = {"id": cid, "family": "column.section", "type_values": {"section": "round"}, "level": level, "position": list(pos)}
    if rot:
        a["rotation"] = rot
    return ok(s.run("family.place", a))


@pytest.fixture
def fs(base):
    ok(base.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def iso(s, fid=F.FD1, host=COL, **kw):
    a = {"id": fid, "host": host, "width": 2000, "length": 1600, "thickness": 600}
    a.update(kw)
    return ok(s.run("foundation.isolated.create", a))


def strip(s, fid=F.FD2, host=F.W3, **kw):
    a = {"id": fid, "host": host, "width": 900, "thickness": 400}
    a.update(kw)
    return ok(s.run("foundation.strip.create", a))


def geom(s, f):
    return g_of(s).q(Q.foundation_geom, f)


def bbox(poly):
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def ctr(poly):
    b = bbox(poly)
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def same_poly(a, b, tol=1e-3) -> bool:
    """두 다각형의 꼭짓점 집합이 허용 오차 안에서 같다(시작 꼭짓점·순서와 무관)."""
    fa = [c for p in sorted((round(x, 2), round(y, 2)) for x, y in a) for c in p]
    fb = [c for p in sorted((round(x, 2), round(y, 2)) for x, y in b) for c in p]
    return fa == pytest.approx(fb, abs=max(tol, 0.02))


def snap(s):
    st = s.eng.st
    return {e: st.el[e]["params"] for k in ("foundation", "fndtype", "finst", "wall", "slab") for e in st.by_kind.get(k, ())}


# ---------------------------------------------------------------- 1. 순수 형상
def test_1_회전_사각형과_편심():
    poly = FD.rotated_rect(100.0, 200.0, 0.0, 2000.0, 1000.0)
    assert bbox(poly) == (-900.0, -300.0, 1100.0, 700.0) and FD.area(poly) == pytest.approx(2.0e6)
    p90 = FD.rotated_rect(0.0, 0.0, 90.0, 2000.0, 1000.0)                     # 폭(x)이 y 방향으로 간다
    assert bbox(p90) == pytest.approx((-500.0, -1000.0, 500.0, 1000.0))
    assert FD.isolated_center(3000.0, 2000.0, 90.0, [100.0, 0.0]) == pytest.approx((3000.0, 2100.0))   # 편심은 기둥 좌표계
    assert FD.isolated_center(3000.0, 2000.0, 0.0, [100.0, 50.0]) == (3100.0, 2050.0)


def test_1_띠_다각형과_검사():
    poly = FD.strip_straight(0.0, 0.0, 1.0, 0.0, 0.0, 6000.0, 100.0, 900.0)      # 편심 +100(왼쪽): v 는 -350 ~ 550
    assert bbox(poly) == (0.0, -350.0, 6000.0, 550.0) and FD.area(poly) == pytest.approx(6000.0 * 900.0)
    assert FD.valid_poly(poly) and not FD.valid_poly([(0.0, 0.0), (1.0, 1.0), (1.0, 0.0), (0.0, 1.0)])      # 자기 교차
    base = {"name": "F", "form": "isolated", "width": 2000.0, "length": 1000.0, "thickness": 500.0, "center": [0.0, 0.0]}
    assert FD.problem(base) is None
    assert "host" in FD.problem({k: v for k, v in base.items() if k != "center"})                                          # host 도 center 도 없다
    assert "center" in FD.problem(dict(base, host="x" * 22))                                                # host 가 있으면 center 는 쓰지 않는다
    assert FD.problem(dict(base, length=50.0)) and FD.problem(dict(base, thickness=10.0)) and FD.problem(dict(base, ecc=[1.0]))
    assert "length" in FD.problem({"name": "S", "form": "strip", "width": 900.0, "length": 100.0, "thickness": 400.0, "host": "x" * 22})


def test_1_행_검사는_잘못된_모양을_거절한다():
    assert K.row_params_error("foundation", {"name": "F", "form": "isolated", "width": 2000.0, "length": 1000.0, "thickness": 500.0, "center": [0.0, 0.0]}) is None
    assert K.row_params_error("foundation", {"name": "F", "form": "isolated", "width": 2000.0, "thickness": 500.0, "center": [0.0, 0.0]})            # length 없음
    assert K.row_params_error("foundation", {"name": "F", "form": "cone", "width": 2000.0, "thickness": 500.0})
    assert K.row_params_error("fndtype", {"name": "T", "form": "strip", "width": 900.0, "thickness": 400.0}) is None
    assert K.row_params_error("fndtype", {"name": "T", "form": "strip", "width": 900.0, "length": 900.0, "thickness": 400.0})                      # 줄 기초 유형에 length


# ---------------------------------------------------------------- 2. 재현(이전 동작)
def test_2_이전에는_솔리드_footing_만_놓을_수_있었고_기둥을_따라가지_않았다(fs):
    r = ok(fs.run("commands.search", {"query": "foundation"}))
    assert any(i["name"].startswith("foundation.") for i in r["items"])                                    # 새 명령이 레지스트리에 있다
    col(fs)
    ok(fs.run("solid.create", {"id": F.SO1, "level": F.LV1, "category": "footing", "form": "prism",
                               "polygon": [[2000, 1000], [4000, 1000], [4000, 3000], [2000, 3000]], "z0": -600, "z1": 0}))
    iso(fs)
    ok(fs.run("family.set", {"id": COL, "position": [3500, 2000]}))
    sp = get(fs, F.SO1)["params"]["polygon"]
    assert bbox(sp) == (2000.0, 1000.0, 4000.0, 3000.0)                                                    # 솔리드는 그대로(호스트를 모른다)
    assert bbox(geom(fs, F.FD1)[0]) == (2500.0, 1200.0, 4500.0, 2800.0)                                    # 기초는 기둥을 따라간다
    t = ok(fs.run("schedule.table", {"category": "generic", "fields": ["name", "ifc_class"]}))
    assert [x[1] for x in t["items"]] == ["IfcFooting"]                                                    # 솔리드 footing 은 이전처럼 일반 모델 범주


# ---------------------------------------------------------------- 3. 독립 기초
def test_3_독립_기초_만들기와_기둥_밑면(fs):
    col(fs)
    r = iso(fs)
    gm = geom(fs, F.FD1)
    assert bbox(gm[0]) == (2000.0, 1200.0, 4000.0, 2800.0) and gm[2] == 0.0 and gm[1] == -600.0 and gm[3] == F.LV1      # 기둥 밑면(레벨 높이) = 기초 윗면
    row = get(fs, F.FD1)
    assert row["kind"] == "foundation" and row["params"]["host"] == COL and "center" not in row["params"] and row["ifc_class"] == "IfcFooting"
    assert get(fs, F.FD1)["relations"] == {"on_level": [F.LV1]}                                                       # 호스트는 관계가 아니라 params 로 가리킨다
    # 기둥 밑 높이(elevation)를 올리면 기초 윗면이 따라 올라간다
    ok(fs.run("family.set", {"id": COL, "elevation": 300}))
    gm = geom(fs, F.FD1)
    assert (gm[1], gm[2]) == (-300.0, 300.0)
    # 윗면 높이 보정·편심·두께
    ok(fs.run("foundation.set", {"id": F.FD1, "top_offset": -50, "ecc": [100, -200], "thickness": 700}))
    gm = geom(fs, F.FD1)
    assert gm[2] == 250.0 and gm[1] == -450.0 and ctr(gm[0]) == (3100.0, 1800.0)
    assert ok(fs.run("model.validate", {}))["errors"] == 0
    lst = ok(fs.run("foundation.list", {}))["items"]
    assert len(lst) == 1 and lst[0]["form"] == "isolated" and lst[0]["valid"] and lst[0]["volume_m3"] == pytest.approx(2.0 * 1.6 * 0.7)
    assert r["id"] == F.FD1


def test_3_기둥을_옮기고_돌리면_기초가_따라간다(fs):
    col(fs)
    iso(fs, ecc=[100, 0])
    assert ctr(geom(fs, F.FD1)[0]) == (3100.0, 2000.0)
    ok(fs.run("family.set", {"id": COL, "position": [5000, 1000]}))
    assert ctr(geom(fs, F.FD1)[0]) == (5100.0, 1000.0)
    ok(fs.run("family.set", {"id": COL, "rotation": 90}))                                                  # 편심 [100, 0] 은 기둥 좌표계라 같이 돈다
    gm = geom(fs, F.FD1)
    assert ctr(gm[0]) == pytest.approx((5000.0, 1100.0)) and bbox(gm[0]) == pytest.approx((4200.0, 100.0, 5800.0, 2100.0))
    ok(fs.run("element.rotate", {"ids": [COL], "center": [0, 0], "angle": 90}))                              # 기둥만 골라 돌려도 기초가 같이 간다
    gm = geom(fs, F.FD1)
    assert ctr(gm[0]) == pytest.approx((-1100.0, 5000.0))
    ok(fs.run("history.undo", {}))
    assert ctr(geom(fs, F.FD1)[0]) == pytest.approx((5000.0, 1100.0))


def test_3_대칭하면_편심의_쪽이_거울상이다(fs):
    col(fs, rot=30)
    iso(fs, ecc=[100, 300])
    before = geom(fs, F.FD1)[0]
    ok(fs.run("element.mirror", {"ids": [COL], "axis": [0, 0, 1000, 0], "keep": False}))     # x 축에 대한 대칭(제자리)
    after = geom(fs, F.FD1)[0]
    assert same_poly(after, [(x, -y) for x, y in before])
    assert get(fs, F.FD1)["params"]["ecc"] == [100.0, -300.0] and get(fs, COL)["params"]["rotation"] == 330.0


def test_3_복사는_기초도_함께_복사한다(fs):
    col(fs)
    iso(fs, ecc=[0, 100], top_offset=-20)
    r = ok(fs.run("element.copy", {"ids": [COL], "dx": 5000, "dy": 0}))
    news = ok(fs.run("foundation.list", {}))["items"]
    assert len(news) == 2
    cp = next(x for x in news if x["id"] != F.FD1)
    assert cp["host"] != COL and cp["host"] in r["ids"] and cp["top_offset"] == -20.0 and cp["ecc"] == [0.0, 100.0]
    assert ctr(geom(fs, cp["id"])[0]) == (8000.0, 2100.0)
    assert ok(fs.run("model.validate", {}))["errors"] == 0
    # 다른 레벨로 복사하면 기초도 그 레벨이다
    ok(fs.run("element.copy", {"ids": [COL], "level": F.LV2}))
    lv2 = [x for x in ok(fs.run("foundation.list", {"level": F.LV2}))["items"]]
    assert len(lv2) == 1 and lv2[0]["top_z"] == 3300.0 - 20.0
    # 기초만 골라 복사·회전은 거절한다(호스트와 함께 고른다)
    assert err(fs.run("element.copy", {"ids": [F.FD1], "dx": 100}))["code"] == "CONSTRAINT"
    assert err(fs.run("element.rotate", {"ids": [F.FD1], "center": [0, 0], "angle": 10}))["code"] == "CONSTRAINT"
    # 호스트와 함께 고르면 된다
    ok(fs.run("element.rotate", {"ids": [COL, F.FD1], "center": [0, 0], "angle": 180}))
    assert ctr(geom(fs, F.FD1)[0]) == pytest.approx((-3000.0, -2100.0))
    # 원형 배열
    ok(fs.run("element.array_radial", {"ids": [COL], "center": [0, 0], "count": 2, "step": 90}))
    assert len(ok(fs.run("foundation.list", {}))["items"]) == 5


def test_3_기둥을_지우면_독립_기초는_그_자리에_남는다(fs):
    col(fs, rot=45)
    iso(fs, ecc=[100, 0], top_offset=-30)
    ok(fs.run("family.set", {"id": COL, "elevation": 200}))
    before = geom(fs, F.FD1)
    ok(fs.run("element.delete", {"id": COL}))
    p = get(fs, F.FD1)["params"]
    assert "host" not in p and "ecc" not in p and p["angle"] == 45.0 and p["top_offset"] == 170.0
    after = geom(fs, F.FD1)
    assert same_poly(after[0], before[0])
    assert (after[1], after[2]) == pytest.approx((before[1], before[2]))
    assert ok(fs.run("model.validate", {}))["errors"] == 0
    ok(fs.run("history.undo", {}))                                                                          # 되돌리면 기둥과 호스트 관계가 돌아온다
    assert get(fs, F.FD1)["params"]["host"] == COL
    ok(fs.run("family.set", {"id": COL, "position": [4000, 2000]}))
    assert ctr(geom(fs, F.FD1)[0])[0] > 4000.0


def test_3_자유_독립_기초(fs):
    ok(fs.run("foundation.isolated.create", {"id": F.FD1, "level": F.LV1, "center": [9000, 9000], "width": 1500, "length": 1800, "thickness": 500, "angle": 30}))
    gm = geom(fs, F.FD1)
    assert ctr(gm[0]) == pytest.approx((9000.0, 9000.0)) and gm[2] == 0.0 and gm[1] == -500.0
    ok(fs.run("foundation.move", {"id": F.FD1, "dx": 100, "dy": -200, "dz": -100}))
    gm = geom(fs, F.FD1)
    assert ctr(gm[0]) == pytest.approx((9100.0, 8800.0)) and gm[2] == -100.0
    ok(fs.run("element.rotate", {"ids": [F.FD1], "center": [9100, 8800], "angle": 60}))
    assert get(fs, F.FD1)["params"]["angle"] == 90.0 and ctr(geom(fs, F.FD1)[0]) == pytest.approx((9100.0, 8800.0))
    ok(fs.run("element.copy", {"ids": [F.FD1], "dx": 3000}))
    assert len(ok(fs.run("foundation.list", {}))["items"]) == 2
    ok(fs.run("foundation.set", {"id": F.FD1, "center": [0, 0], "angle": 0, "level": F.LV2}))
    assert geom(fs, F.FD1)[3] == F.LV2 and "angle" not in get(fs, F.FD1)["params"]
    # 호스트가 있는 기초의 평면 자리는 직접 못 바꾼다
    col(fs)
    iso(fs, FD3)
    assert err(fs.run("foundation.set", {"id": FD3, "center": [1, 1]}))["code"] == "CONSTRAINT"
    assert err(fs.run("foundation.move", {"id": FD3, "dx": 5}))["code"] == "CONSTRAINT"
    ok(fs.run("foundation.move", {"id": FD3, "dz": 40}))                                                  # 높이는 된다
    assert geom(fs, FD3)[2] == 40.0


# ---------------------------------------------------------------- 4. 줄 기초
def test_4_줄_기초는_벽을_따라간다(fs):
    r = strip(fs, host=F.W3)                                                                               # W3: (6000,4000) -> (0,4000)
    gm = geom(fs, F.FD2)
    assert bbox(gm[0]) == (0.0, 3550.0, 6000.0, 4450.0) and (gm[1], gm[2]) == (-400.0, 0.0) and gm[3] == F.LV1
    assert r["id"] == F.FD2 and get(fs, F.FD2)["params"]["host"] == F.W3
    ok(fs.run("wall.move", {"id": F.W3, "dx": 0, "dy": 1000}))                                              # 벽을 옮기면 같이
    assert bbox(geom(fs, F.FD2)[0]) == (0.0, 4550.0, 6000.0, 5450.0)
    ok(fs.run("wall.set", {"id": F.W3, "axis": [6000, 5000, -500, 5000]}))                                  # 길이·위치를 고치면 같이
    assert bbox(geom(fs, F.FD2)[0]) == (-500.0, 4550.0, 6000.0, 5450.0)
    ok(fs.run("wall.set", {"id": F.W3, "base_offset": -300}))                                               # 벽 바닥 오프셋 -> 기초 윗면
    gm = geom(fs, F.FD2)
    assert (gm[1], gm[2]) == (-700.0, -300.0)
    ok(fs.run("element.rotate", {"ids": [F.W3], "center": [0, 0], "angle": 90}))                              # 벽을 돌려도(기초는 호스트와 함께 간다)
    assert bbox(geom(fs, F.FD2)[0]) == pytest.approx((-5450.0, -500.0, -4550.0, 6000.0))
    ok(fs.run("foundation.set", {"id": F.FD2, "ecc": 100, "ext": [200, -100], "top_offset": 50}))
    assert ok(fs.run("model.validate", {}))["errors"] == 0
    for _ in range(3):
        ok(fs.run("history.undo", {}))
    assert bbox(geom(fs, F.FD2)[0]) == (-500.0, 4550.0, 6000.0, 5450.0)


def test_4_끝_연장과_편심(fs):
    strip(fs, host=F.W3, ecc=100, ext=[300, 200])                                                          # W3 방향: -x 쪽으로 진행, 왼쪽 = -y 쪽
    gm = geom(fs, F.FD2)
    # 진행 방향 (-1, 0): 왼쪽 법선 = (0, -1). 편심 +100 은 y = 4000 - 100 중심, 폭 900 -> y 3450 ~ 4350. u: -300 ~ 6000 + 200 -> x 6300 ~ -200
    assert bbox(gm[0]) == pytest.approx((-200.0, 3450.0, 6300.0, 4350.0))
    assert FD.area(gm[0]) == pytest.approx(6500.0 * 900.0)


def test_4_곡선_벽(fs):
    ok(fs.run("wall.arc", {"id": F.W4 if hasattr(F, "W4") else "1" + "0" * 20 + "9", "level": F.LV1, "center": [0, -10000], "radius": 3000, "start_angle": 0, "end_angle": 90}))
    w = "1" + "0" * 20 + "9"
    strip(fs, host=w)
    gm = geom(fs, F.FD2)
    assert FD.valid_poly(gm[0]) and len(gm[0]) > 6
    xs, ys = [p[0] for p in gm[0]], [p[1] for p in gm[0]]
    rs = [sqrt(x ** 2 + (y + 10000.0) ** 2) for x, y in gm[0]]
    assert min(rs) == pytest.approx(2550.0, abs=1e-3) and max(rs) == pytest.approx(3450.0, abs=1e-3)       # 폭 900 의 호 띠
    ok(fs.run("wall.arc_set", {"id": w, "center": [0, -10000], "radius": 4000, "start_angle": 0, "end_angle": 60}))   # 곡선을 고치면 기초도 따라간다
    rs = [sqrt(x ** 2 + (y + 10000.0) ** 2) for x, y in geom(fs, F.FD2)[0]]
    assert min(rs) == pytest.approx(3550.0, abs=1e-3) and max(rs) == pytest.approx(4450.0, abs=1e-3)
    # 반지름이 폭 반보다 작아져 띠가 접히면 거절한다
    e = err(fs.run("foundation.set", {"id": F.FD2, "width": 8000}))
    assert e["code"] == "CONSTRAINT"
    assert ok(fs.run("model.validate", {}))["errors"] == 0


def test_4_조인된_벽의_줄_기초는_모서리를_닫는다(fs):
    # W1: (0,0)->(6000,0), W2: (6000,0)->(6000,4000) 이 조인돼 있다. id 가 작은 W1 의 기초가 W2 기초 폭의 반만큼 더 나가 모서리를 닫는다
    strip(fs, F.FD1, host=F.W1, width=900)
    strip(fs, F.FD2, host=F.W2, width=700)
    a, b = bbox(geom(fs, F.FD1)[0]), bbox(geom(fs, F.FD2)[0])
    assert a == (0.0, -450.0, 6350.0, 450.0)                                                               # W2 기초 폭 700 의 반 = 350 만큼 더 나간다
    assert b == (5650.0, 0.0, 6350.0, 4000.0)                                                              # 축선 교점에서 시작
    # 바깥 모서리(6350, -450)는 W1 기초가 덮고, 안쪽 모서리 (5650, 450) 는 두 띠가 겹친다
    # W2 에 기초가 없으면 W2 벽 두께(200)의 반
    ok(fs.run("element.delete", {"id": F.FD2}))
    assert bbox(geom(fs, F.FD1)[0]) == (0.0, -450.0, 6100.0, 450.0)
    # 기초가 있는 벽을 지우면 줄 기초도 같이 지워진다(되돌리면 돌아온다)
    strip(fs, F.FD2, host=F.W2, width=700)
    r = ok(fs.run("element.delete", {"id": F.W1}))
    assert F.FD1 in r["deleted"]
    assert F.FD1 not in fs.eng.st.el and F.FD2 in fs.eng.st.el
    ok(fs.run("history.undo", {}))
    assert F.FD1 in fs.eng.st.el and bbox(geom(fs, F.FD1)[0]) == (0.0, -450.0, 6350.0, 450.0)


def test_4_벽을_나누면_줄_기초도_나뉜다(fs):
    strip(fs, host=F.W3, ext=[100, 200])                                                                    # W3: (6000,4000) -> (0,4000)
    whole = geom(fs, F.FD2)[0]
    r = ok(fs.run("wall.split", {"id": F.W3, "at": 2000}))
    nid = r["new"]
    lst = {x["host"]: x for x in ok(fs.run("foundation.list", {}))["items"]}
    assert set(lst) == {F.W3, nid}
    a, b = bbox(geom(fs, F.FD2)[0]), bbox(geom(fs, lst[nid]["id"])[0])
    assert a == (4000.0, 3550.0, 6100.0, 4450.0) and b == (-200.0, 3550.0, 4000.0, 4450.0)               # 시작 연장은 W, 끝 연장은 새 벽의 기초
    assert get(fs, F.FD2)["params"]["ext"] == [100.0, 0.0] and get(fs, lst[nid]["id"])["params"]["ext"] == [0.0, 200.0]
    assert FD.area(geom(fs, F.FD2)[0]) + FD.area(geom(fs, lst[nid]["id"])[0]) == pytest.approx(FD.area(whole))
    assert ok(fs.run("model.validate", {}))["errors"] == 0
    ok(fs.run("history.undo", {}))                                                                          # 되돌리면 기초 하나로
    assert len(ok(fs.run("foundation.list", {}))["items"]) == 1 and geom(fs, F.FD2)[0] == whole


def test_4_호스트마다_기초는_하나다(fs):
    col(fs)
    iso(fs)
    e = err(fs.run("foundation.isolated.create", {"id": FD3, "host": COL, "width": 1000, "length": 1000, "thickness": 300}))
    assert e["code"] == "CONSTRAINT" and "이미" in e["message"]
    strip(fs)
    assert err(fs.run("foundation.strip.create", {"id": FT_S, "host": F.W3, "width": 500, "thickness": 300}))["code"] == "CONSTRAINT"


# ---------------------------------------------------------------- 5. 유형·기초 슬래브
def test_5_기초_유형(fs):
    col(fs)
    ok(fs.run("fndtype.create", {"id": FT_I, "name": "F1", "form": "isolated", "width": 2000, "length": 2400, "thickness": 600, "material": "C24"}))
    ok(fs.run("fndtype.create", {"id": FT_S, "name": "WF1", "form": "strip", "width": 900, "thickness": 400}))
    assert err(fs.run("fndtype.create", {"name": "F1", "form": "isolated", "width": 1000, "length": 1000, "thickness": 300}))["code"] == "CONSTRAINT"    # 이름 유일
    assert err(fs.run("fndtype.create", {"name": "X", "form": "isolated", "width": 1000, "thickness": 300}))["code"] == "CONSTRAINT"                    # length 필요
    ok(fs.run("foundation.isolated.create", {"id": F.FD1, "host": COL, "type": FT_I}))
    ok(fs.run("foundation.strip.create", {"id": F.FD2, "host": F.W3, "type": FT_S}))
    p = get(fs, F.FD1)["params"]
    assert (p["width"], p["length"], p["thickness"], p["ftype"]) == (2000.0, 2400.0, 600.0, FT_I)
    assert get(fs, F.FD1)["material"] == "C24" and get(fs, F.FD2)["material"] is None                                  # 유형 재료가 기초 재료가 된다
    # 유형 치수와 직접 치수는 함께 못 준다 / 형식이 다른 유형은 못 쓴다
    assert err(fs.run("foundation.isolated.create", {"id": FD3, "level": F.LV1, "center": [0, 0], "type": FT_I, "width": 1000}))["code"] == "CONSTRAINT"
    assert err(fs.run("foundation.isolated.create", {"id": FD3, "level": F.LV1, "center": [0, 0], "type": FT_S}))["code"] == "CONSTRAINT"
    # 유형을 고치면 그 유형의 기초가 따라간다
    r = ok(fs.run("fndtype.set", {"id": FT_I, "width": 2200, "thickness": 700}))
    assert r["foundations"] == 1 and get(fs, F.FD1)["params"]["width"] == 2200.0 and geom(fs, F.FD1)[1] == -700.0
    ok(fs.run("fndtype.set", {"id": FT_I, "material": ""}))                                                 # 유형 재료를 떼면 기초 재료도 뗀다
    assert get(fs, F.FD1)["material"] is None and next(x for x in ok(fs.run("fndtype.list", {}))["items"] if x["id"] == FT_I)["foundations"] == 1
    # 유형이 있는 기초의 치수는 직접 못 고친다 / 유형을 떼면 된다
    assert err(fs.run("foundation.set", {"id": F.FD1, "width": 100}))["code"] == "CONSTRAINT"
    ok(fs.run("foundation.set", {"id": F.FD1, "detach_type": True}))
    ok(fs.run("foundation.set", {"id": F.FD1, "width": 1800}))
    assert "ftype" not in get(fs, F.FD1)["params"] and get(fs, F.FD1)["params"]["width"] == 1800.0
    # 유형 지우기 보호
    assert err(fs.run("element.delete", {"id": FT_S}))["code"] == "CONSTRAINT"
    assert err(fs.run("fndtype.delete", {"id": FT_S}))["code"] == "CONSTRAINT"
    r = ok(fs.run("fndtype.delete", {"id": FT_S, "detach": True}))
    assert r["detached"] == 1 and "ftype" not in get(fs, F.FD2)["params"]
    ok(fs.run("history.undo", {}))
    assert get(fs, F.FD2)["params"]["ftype"] == FT_S
    assert ok(fs.run("model.validate", {}))["errors"] == 0
    assert FT_I in {x["id"] for x in ok(fs.run("fndtype.list", {}))["items"]}


def test_5_기초_슬래브(fs):
    ok(fs.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 800, "top_offset": -300, "use": "foundation"}))
    assert get(fs, F.S1)["params"]["use"] == "foundation"
    t = ok(fs.run("schedule.table", {"category": "foundations", "fields": ["name", "area", "volume", "thickness"], "units": "m"}))
    assert [x[0] for x in t["items"]] == ["S-" + F.S1[-6:]] and t["items"][0][2] == pytest.approx(24.0 * 0.8)
    assert err(fs.run("slab.create", {"level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "use": "foundation", "fall": {"dir": 0, "pct": 2}}))["code"] in ("CONSTRAINT", "SCHEMA_INVALID")
    # 평면: 기초 슬래브는 바닥 아래라 외곽이 숨은선(파선)이다(일반 슬래브는 절단 높이 아래에서 외곽을 그리지 않는다)
    ln = g_of(fs).q(D.slab_lines, V, F.S1)
    assert ln and all(x[0] == "proj" for x in ln) and sum(sqrt((x[3] - x[1]) ** 2 + (x[4] - x[2]) ** 2) for x in ln) < 20000.0
    same_as_full(fs)
    ok(fs.run("slab.set", {"id": F.S1, "use": "floor"}))
    assert not g_of(fs).q(D.slab_lines, V, F.S1)
    assert "use" not in get(fs, F.S1)["params"] and not ok(fs.run("schedule.table", {"category": "foundations", "fields": ["name"]}))["items"]
    ok(fs.run("slab.set", {"id": F.S1, "use": "foundation"}))
    assert get(fs, F.S1)["params"]["use"] == "foundation"
    # 도면의 슬래브·구멍·개구부 처리는 그대로다(기초 슬래브도 슬래브)
    ok(fs.run("slab.set", {"id": F.S1, "openings": [[[1000, 1000], [2000, 1000], [2000, 2000], [1000, 2000]]]}))
    assert ok(fs.run("model.validate", {}))["errors"] == 0


# ---------------------------------------------------------------- 6. 거절 사례
def test_6_거절_사례(fs):
    col(fs)
    assert err(fs.run("foundation.isolated.create", {"host": F.W1, "width": 1000, "length": 1000, "thickness": 300}))["code"] in ("CONSTRAINT", "NOT_FOUND")   # 벽은 독립 기초 호스트가 아니다
    assert err(fs.run("foundation.isolated.create", {"host": COL, "center": [0, 0], "width": 1000, "length": 1000, "thickness": 300}))["code"] == "SCHEMA_INVALID"
    assert err(fs.run("foundation.isolated.create", {"width": 1000, "length": 1000, "thickness": 300}))["code"] == "SCHEMA_INVALID"
    assert err(fs.run("foundation.isolated.create", {"host": COL, "width": 1000, "thickness": 300}))["code"] == "CONSTRAINT"
    assert err(fs.run("foundation.isolated.create", {"host": COL, "width": 10, "length": 1000, "thickness": 300}))["code"] == "SCHEMA_INVALID"
    assert err(fs.run("foundation.isolated.create", {"host": COL, "level": F.LV1, "width": 1000, "length": 1000, "thickness": 300}))["code"] == "SCHEMA_INVALID"
    assert err(fs.run("foundation.strip.create", {"host": COL, "width": 900, "thickness": 400}))["code"] in ("CONSTRAINT", "NOT_FOUND")                   # 기둥은 줄 기초 호스트가 아니다
    assert err(fs.run("foundation.strip.create", {"host": "9" * 22, "width": 900, "thickness": 400}))["code"] in ("NOT_FOUND", "CONSTRAINT")
    assert err(fs.run("foundation.strip.create", {"host": F.W3, "width": 900}))["code"] == "CONSTRAINT"
    ok(fs.run("view.create", {"id": F.V2, "name": "B", "type": "section", "p1": [1500, -1000], "p2": [1500, 5000]}))
    iso(fs)
    assert err(fs.run("foundation.set", {"id": F.FD1, "ext": [1, 1]}))["code"] == "CONSTRAINT"                # 연장은 줄 기초만
    assert err(fs.run("foundation.set", {"id": F.FD1, "ecc": 5}))["code"] == "CONSTRAINT"                      # 독립 기초 편심은 [ex, ey]
    assert err(fs.run("foundation.set", {"id": F.FD1, "length": 20}))["code"] == "SCHEMA_INVALID"
    assert err(fs.run("foundation.set", {"id": F.FD1}))["code"] == "SCHEMA_INVALID"
    assert err(fs.run("foundation.set", {"id": F.FD1, "type": F.W1}))["code"] in ("NOT_FOUND", "CONSTRAINT")
    assert err(fs.run("fndtype.set", {"id": F.FD1, "width": 100}))["code"] in ("NOT_FOUND", "CONSTRAINT")
    assert err(fs.run("fndtype.delete", {"id": F.W1}))["code"] in ("NOT_FOUND", "CONSTRAINT")
    strip(fs)
    assert err(fs.run("foundation.set", {"id": F.FD2, "length": 100}))["code"] == "CONSTRAINT"
    assert err(fs.run("foundation.set", {"id": F.FD2, "ecc": [1, 2]}))["code"] == "CONSTRAINT"
    # 호스트가 아닌 요소에 호스트 id 로 쓰는 일이 없게: 모델 검사
    assert ok(fs.run("model.validate", {}))["errors"] == 0


# ---------------------------------------------------------------- 7. 저장
def test_7_저장하고_다시_열기(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for name, args in F.SCRIPT:
            ok(s.run(name, args))
        col(s)
        ok(s.run("fndtype.create", {"id": FT_I, "name": "F1", "form": "isolated", "width": 2000, "length": 2400, "thickness": 600}))
        ok(s.run("foundation.isolated.create", {"id": F.FD1, "host": COL, "type": FT_I, "ecc": [50, 0]}))
        strip(s, ext=[100, 100])
        before = snap(s)
        lst = ok(s.run("foundation.list", {}))["items"]
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert snap(s) == before and ok(s.run("foundation.list", {}))["items"] == lst
        assert ok(s.run("model.validate", {}))["errors"] == 0
        ok(s.run("family.set", {"id": COL, "position": [4000, 2000]}))                                     # 다시 열어도 따라간다
        assert ctr(geom(s, F.FD1)[0])[0] == pytest.approx(4050.0)
    finally:
        s.close()


# ---------------------------------------------------------------- 8. 도면
def test_8_평면_숨은선과_단면_입면(fs):
    col(fs)
    iso(fs)
    strip(fs, host=F.W3)
    ok(fs.run("view.create", {"id": V3, "name": "S", "type": "elevation", "dir": "S"}))
    ok(fs.run("view.create", {"id": V2, "name": "SEC", "type": "section", "p1": [1000, -1500], "p2": [1000, 6000]}))
    g = g_of(fs)
    assert g.q(D.scope_found, V) == (F.FD1, F.FD2)
    # 평면: 절단 높이(1200) 위쪽이 아니라 아래 기초라 외곽 숨은선(파선, 모두 proj)
    lines = g.q(D.found_lines, V, F.FD1)
    assert lines and all(x[0] == "proj" for x in lines)
    xs = sorted({x[1] for x in lines} | {x[3] for x in lines})
    assert xs[0] == pytest.approx(2000.0) and xs[-1] == pytest.approx(4000.0)
    assert sum(sqrt((x[3] - x[1]) ** 2 + (x[4] - x[2]) ** 2) for x in lines) < 2 * (2000.0 + 1600.0)      # 파선이라 외곽 둘레보다 짧다
    assert g.q(D.found_fills, V, F.FD1) == ()                                                               # 절단면이 지나지 않으니 채움 없음
    # 입면(남쪽): 기초 모서리가 레벨 아래 연직선·수평선으로
    el = g.q(D.view_lines, V3)
    assert any(x[0] == "proj" and x[1] == 2000.0 and x[2] == -600.0 and x[4] == 0.0 for x in el) or any(x[2] == -600.0 for x in el)
    # 단면(x = 1000 은 기초 밖이라 W3 기초(y 3550~4450)만): 절단 채움은 폭 900, 높이 400 의 사각형
    fl = g.q(D.found_fills, V2, F.FD2)
    assert len(fl) == 1 and abs(D._area2(list(fl[0]))) / 2.0 == pytest.approx(900.0 * 400.0)
    assert g.q(D.found_fills, V2, F.FD1) == ()
    # 절단 높이가 기초를 지나게 하면(cut_height -200) 평면도 절단선·채움
    ok(fs.run("view.set", {"id": V, "cut_height": -200}))
    g = g_of(fs)
    fl = g.q(D.found_fills, V, F.FD1)
    assert len(fl) == 1 and abs(D._area2(list(fl[0]))) / 2.0 == pytest.approx(2000.0 * 1600.0)
    assert any(x[0] == "cut" for x in g.q(D.found_lines, V, F.FD1))
    ok(fs.run("view.set", {"id": V, "cut_height": 1200}))
    same_as_full(fs, (V, V2, V3))
    ok(fs.run("family.set", {"id": COL, "position": [3500, 2500]}))                                        # 기둥을 옮기면 증분 = 전체
    same_as_full(fs, (V, V2, V3))
    ok(fs.run("foundation.set", {"id": F.FD2, "ecc": 100, "ext": [100, 100]}))
    same_as_full(fs, (V, V2, V3))
    ok(fs.run("history.undo", {}))
    ok(fs.run("history.undo", {}))
    same_as_full(fs, (V, V2, V3))
    # GUI 장면: 기초가 요소별로 들어간다
    from dobim_core import scene as SC
    sc = g_of(fs).q(SC.view_scene, V)
    assert {t[1] for t in sc if t[0] == "foundation"} == {F.FD1, F.FD2}
    # 다른 레벨의 평면에는 안 보인다
    ok(fs.run("view.create", {"id": F.VC1, "name": "2F", "type": "plan", "level": F.LV2, "cut_height": 1200}))
    assert g_of(fs).q(D.scope_found, F.VC1) == ()


def test_8_기초가_앞에_있으면_뒤의_선을_가린다(fs):
    # 단면 뷰에서 기초(지하)는 보는 쪽 앞에서 뒤의 선을 가린다(수직 각기둥 가림 조각)
    ok(fs.run("foundation.isolated.create", {"id": F.FD1, "level": F.LV1, "center": [1000, 1000], "width": 2000, "length": 2000, "thickness": 1000, "top_offset": 0}))
    ok(fs.run("view.create", {"id": V2, "name": "SEC", "type": "section", "p1": [-2000, 500], "p2": [4000, 500]}))
    g = g_of(fs)
    pcs = g.q(D._found_vpieces, V2, F.FD1)
    assert pcs and all(p[0] == -1000.0 and p[1] == 0.0 for p in pcs)
    same_as_full(fs, (V2,))


# ---------------------------------------------------------------- 9. 일람표·태그
def test_9_일람표와_재료_물량(fs):
    col(fs)
    ok(fs.run("fndtype.create", {"id": FT_I, "name": "F1", "form": "isolated", "width": 2000, "length": 2400, "thickness": 600, "material": "C24"}))
    ok(fs.run("foundation.isolated.create", {"id": F.FD1, "host": COL, "type": FT_I}))
    strip(fs)
    t = ok(fs.run("schedule.table", {"category": "foundations", "fields": ["name", "type", "form", "width", "length", "thickness", "area", "volume", "host"], "units": "m"}))
    rows = {x[1]: x for x in t["items"]}
    assert len(rows) == 2 and rows["F1"][3] == 2.0 and rows["F1"][4] == 2.4 and rows["F1"][5] == 0.6 and rows["F1"][7] == pytest.approx(2.0 * 2.4 * 0.6)
    sf = next(x for x in t["items"] if x[2] == "strip")
    assert sf[7] == pytest.approx(6.0 * 0.9 * 0.4) and sf[6] == pytest.approx(6.0 * 0.9)
    cats = ok(fs.run("schedule.categories", {}))
    assert {"category": "foundations", "count": 2} == {k: v for k, v in next(c for c in cats["items"] if c["category"] == "foundations").items() if k in ("category", "count")}
    tk = ok(fs.run("schedule.takeoff", {"categories": ["foundations"], "by_level": False}))["items"]                  # 재료 물량: C24 와 미지정
    assert {x[2]: x[3] for x in tk} == {"C24": 1, "(미지정)": 1} and sum(x[5] for x in tk) == pytest.approx(2.0 * 2.4 * 0.6 + 6.0 * 0.9 * 0.4)
    st = ok(fs.run("model.stats", {}))["counts"]
    assert st["foundation"] == 2 and st["fndtype"] == 1


def test_9_태그(fs):
    col(fs)
    iso(fs)
    strip(fs)
    t1 = ok(fs.run("annot.tag.create", {"id": F.TG1, "view": V, "target": F.FD1, "fields": ["name", "form", "width", "thickness"]}))
    g = g_of(fs)
    st = g.q(AN.annot_state, F.TG1)
    assert st[:2] == ("tag", "ok") and st[2] == f"FD-{F.FD1[-6:]} 독립 2000 600"
    a0 = g.q(AN.tag_anchor, F.FD1)
    ok(fs.run("family.set", {"id": COL, "position": [4000, 2000]}))                                         # 기둥을 옮기면 태그도 따라간다
    a1 = g_of(fs).q(AN.tag_anchor, F.FD1)
    assert (a1[0] - a0[0], a1[1] - a0[1]) == pytest.approx((1000.0, 0.0))
    r = ok(fs.run("annot.tag.all", {"view": V, "kinds": ["foundation"], "fields": ["name", "volume"]}))
    assert len(r["created"] if "created" in r else r.get("items", [])) >= 1
    assert err(fs.run("annot.tag.create", {"view": V, "target": F.FD1, "fields": ["width", "bogus"]}))["code"] == "CONSTRAINT"
    ok(fs.run("element.delete", {"id": F.FD1}))                                                             # 대상을 지우면 고아
    assert g_of(fs).q(AN.annot_state, F.TG1)[:2] == ("tag", "orphan")
    assert t1["id"] == F.TG1


# ---------------------------------------------------------------- 10. 간섭 검토
def test_10_간섭_검토는_호스트_접합을_뺀다(fs):
    col(fs)
    iso(fs, top_offset=100)                                                                                  # 기초가 기둥 밑을 100mm 파고든다(관통)
    r = ok(fs.run("clash.check", {"a": {"categories": ["foundations"]}, "b": {"categories": ["columns"]}}))
    assert r["count"] == 0                                                                                    # 호스트와는 의도된 접합
    r = ok(fs.run("clash.check", {"a": {"categories": ["foundations"]}, "b": {"categories": ["columns"]}, "include_connected": True}))
    assert r["count"] == 1 and r["pairs"][0]["depth_mm"] == pytest.approx(100.0, abs=1.0)
    # 줄 기초 호스트 벽·조인된 벽의 줄 기초와도 의도된 접합
    strip(fs, F.FD2, host=F.W1)
    strip(fs, FD3, host=F.W2)
    r = ok(fs.run("clash.check", {"a": {"categories": ["foundations"]}}))
    assert r["count"] == 0
    r = ok(fs.run("clash.check", {"a": {"categories": ["foundations"]}, "include_connected": True}))
    assert r["count"] >= 1
    # 호스트가 아닌 요소와는 보고한다: 기초 밑을 지나는 솔리드
    ok(fs.run("solid.create", {"id": F.SO1, "level": F.LV1, "category": "duct", "form": "member", "start": [-1000, 2000, -300], "end": [8000, 2000, -300],
                               "section": {"shape": "rect", "width": 200, "depth": 200}}))
    r = ok(fs.run("clash.check", {"a": {"ids": [F.SO1]}, "b": {"categories": ["foundations"]}}))
    assert r["count"] >= 1 and {x["b"]["category"] for x in r["pairs"]} == {"foundations"}


# ---------------------------------------------------------------- 11. IFC
def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"])


def test_11_IFC_기초(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("family.place", {"id": ICOL, "family": "column.section", "type_values": {"section": "round"}, "level": F.LV1, "position": [3000, 2000]}))
        ok(b.run("fndtype.create", {"id": IFT, "name": "F1", "form": "isolated", "width": 2000, "length": 2400, "thickness": 600, "material": "C24"}))
        ok(b.run("foundation.isolated.create", {"id": IFD, "host": ICOL, "type": IFT, "ecc": [100, 0]}))
        ok(b.run("foundation.strip.create", {"id": IFS, "host": F.W3, "width": 900, "thickness": 400, "ext": [100, 100]}))
        ok(b.run("slab.create", {"id": "3" + "0" * 19 + "s9", "level": F.LV1, "boundary": [[10000, 0], [14000, 0], [14000, 4000], [10000, 4000]], "thickness": 700,
                                 "top_offset": -300, "use": "foundation"}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert file_errors(f) == []
        pad, stp = f.by_guid(IFD), f.by_guid(IFS)
        assert pad.is_a("IfcFooting") and pad.PredefinedType == "PAD_FOOTING" and stp.is_a("IfcFooting") and stp.PredefinedType == "STRIP_FOOTING"
        assert [r.RelatingStructure.Name for r in pad.ContainedInStructure] == ["1F"] and [r.RelatingStructure.Name for r in stp.ContainedInStructure] == ["1F"]
        ty = f.by_type("IfcFootingType")[0]
        assert ty.is_a("IfcFootingType") and ty.PredefinedType == "PAD_FOOTING" and ty.Name == "F1" and [r.RelatedObjects[0].GlobalId for r in ty.Types] == [IFD]
        assert {r.RelatingType.GlobalId for r in pad.IsTypedBy} == {ty.GlobalId} and not stp.IsTypedBy
        slab = f.by_guid("3" + "0" * 19 + "s9")
        assert slab.is_a("IfcSlab") and slab.PredefinedType == "BASESLAB"
        # IFC 형상이 도면(foundation_geom)과 같다: 세계 좌표 경계 상자
        st = ifcopenshell.geom.settings()
        st.set("use-world-coords", True)
        for x in (pad, stp):
            vs = ifcopenshell.geom.create_shape(st, x).geometry.verts
            got = [fn(vs[k::3]) * 1000.0 for k in range(3) for fn in (min, max)]
            q = ok(b.run("foundation.list", {}))["items"]
            row = next(i for i in q if i["id"] == x.GlobalId)
            xs, ys = [p[0] for p in row["polygon"]], [p[1] for p in row["polygon"]]
            want = [min(xs), max(xs), min(ys), max(ys), row["bottom_z"], row["top_z"]]
            assert got == pytest.approx(want, abs=1e-2), (x.Name, got, want)
        assert ifcopenshell.util.element.get_material(pad).Name == "C24"                                       # 유형 재료가 IFC 재료가 된다
        # IFC2X3: 기초 유형(IfcFootingType)은 없다(손실로 알린다). 기초 PredefinedType 은 그대로
        r3 = destructive(b, "ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"] and {"class": "IfcFootingType", "loss": "IFC2x3 에 없는 클래스(유형과 유형 지정 관계를 뺀다)", "count": 1} in r3["result"]["losses"]
        f3 = ifcopenshell.open(str(tmp_path / "t3.ifc"))
        assert file_errors(f3) == [] and f3.by_guid(IFD).PredefinedType == "PAD_FOOTING" and "IfcFootingType" not in {e.is_a() for e in f3}
        assert not [r for r in f3.by_type("IfcRelDefinesByType") if any(x.is_a("IfcFooting") for x in r.RelatedObjects)]
        assert f3.by_guid(IFS).is_a("IfcFooting") and f3.by_guid("3" + "0" * 19 + "s9").PredefinedType == "BASESLAB"
        # 가져오기 왕복: 해시·IFC 바이트가 같다
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["detached"] == 0, r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        ok(b.run("family.set", {"id": ICOL, "position": [5000, 2000]}, project="imp.dobim"))                  # 가져온 기초도 기둥을 따라간다
        li = ok(b.run("foundation.list", {"form": "isolated"}, project="imp.dobim"))["items"]
        assert li[0]["host"] == ICOL and sum(p[0] for p in li[0]["polygon"]) / 4.0 == pytest.approx(5100.0)
        # 고치고 되돌리기·지우기가 IFC 를 원래대로 돌린다
        ok(b.run("fndtype.set", {"id": IFT, "thickness": 900}))
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        ok(b.run("element.delete", {"id": IFD}))
        f4 = ifcopenshell.open(str(b.export("t4.ifc")))
        assert not [x for x in f4.by_type("IfcFooting") if x.GlobalId == IFD] and not f4.by_type("IfcFootingType")[0].Types
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        ok(b.run("element.delete", {"id": F.W3}))                                                             # 벽을 지우면 줄 기초도 같이
        f5 = ifcopenshell.open(str(b.export("t5.ifc")))
        assert not [x for x in f5.by_type("IfcFooting") if x.GlobalId == IFS]
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        # 기초가 없으면 IFC 에 기초가 없다
        for e in (IFD, IFS):
            ok(b.run("element.delete", {"id": e}))
        ok(b.run("fndtype.delete", {"id": IFT}))
        f6 = ifcopenshell.open(str(b.export("t6.ifc")))
        assert not f6.by_type("IfcFooting") and not f6.by_type("IfcFootingType") and file_errors(f6) == []
    finally:
        b.close()


def test_11_호스트를_읽을_수_없으면_형상도_IFC_몸체도_없다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        aw = "3" + "0" * 19 + "w9"
        ok(b.run("wall.arc", {"id": aw, "level": F.LV1, "center": [0, -10000], "radius": 3000, "start_angle": 0, "end_angle": 90}))
        ok(b.run("foundation.strip.create", {"id": IFS, "host": aw, "width": 900, "thickness": 400}))
        h = b.hashes()
        f = ifcopenshell.open(str(b.export("a.ifc")))
        assert f.by_guid(IFS).Representation is not None
        ok(b.run("wall.arc_set", {"id": aw, "center": [0, -10000], "radius": 300, "start_angle": 0, "end_angle": 90}))      # 반지름이 기초 폭의 반(450)보다 작아져 띠가 접힌다
        lst = ok(b.run("foundation.list", {}))["items"]
        assert lst[0]["valid"] is False and "polygon" not in lst[0]
        f = ifcopenshell.open(str(b.export("b.ifc")))
        assert f.by_guid(IFS).Representation is None and file_errors(f) == []
        assert ok(b.run("model.validate", {}))["errors"] == 0
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        assert ifcopenshell.open(str(b.export("c.ifc"))).by_guid(IFS).Representation is not None
    finally:
        b.close()


# ---------------------------------------------------------------- 12. 하위호환
def test_12_기초를_쓰지_않으면_그대로다(fs):
    st0 = ok(fs.run("model.stats", {}))["counts"]
    assert "foundation" not in st0 and "fndtype" not in st0
    h0 = fs.eng.hashes()
    ok(fs.run("fndtype.create", {"id": FT_I, "name": "F1", "form": "isolated", "width": 2000, "length": 2400, "thickness": 600, "material": "C24"}))
    ok(fs.run("foundation.isolated.create", {"id": F.FD1, "level": F.LV1, "center": [9000, 9000], "type": FT_I}))
    strip(fs)
    assert fs.eng.ifc_hash() != h0["ifc"]
    ok(fs.run("element.delete", {"id": F.FD1}))
    ok(fs.run("element.delete", {"id": F.FD2}))
    ok(fs.run("fndtype.delete", {"id": FT_I}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}   # 기초를 지우면 의도·IFC·파생값이 모두 처음과 같다
    assert "foundation" not in ok(fs.run("model.stats", {}))["counts"]
    assert not ok(fs.run("foundation.list", {}))["items"] and not ok(fs.run("fndtype.list", {}))["items"]
