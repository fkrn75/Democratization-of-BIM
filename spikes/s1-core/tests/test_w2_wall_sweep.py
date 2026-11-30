# SPDX-License-Identifier: MPL-2.0
"""W2 서른한 번째 PR(벽 스윕·리빌 ARC-10: 걸레받이·코니스·몰딩과 홈).

1. 순수 형상(wallsweeps.py): 프로파일 검사·개구부 자르기·다면체 부피
2. 재현(이전 동작): 벽에 걸레받이·홈을 달 방법이 없었다. 일반 솔리드(solid.create sweep)로 손으로 그리면 벽을 옮겨도 따라오지 않았다
3. 스윕·리빌 인스턴스: 호스트 벽(길이·위치·곡선·높이·두께)을 따라가고 문·창 개구부에서 끊긴다, 끝 연장, 모서리 연귀·맞댐
4. 리빌: 벽 속으로 판 홈, 일람표 부피가 줄어든다
5. 벽 유형 스윕·리빌: 그 유형의 모든 벽에 붙고, 인스턴스가 유형 항목을 대체한다
6. 편집: 복사·대칭·분할·삭제·실행 취소
7. 출력: 도면(평면·단면·입면·증분 = 전체·GUI 장면)·태그·IFC(IfcCovering·IfcOpeningElement RECESS·IFC4/IFC2X3 검증·왕복)
합성 데이터만 쓴다(실사용 재현 입력은 일반화한 좌표)."""
import sys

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
from dobim_core import kinds as K
from dobim_core import queries as Q
from dobim_core import scene as SC
from dobim_core import schedules as SCH
from dobim_core import wallsweep_q as WQ
from dobim_core import wallsweeps as WS

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

V, V2, V3 = F.V1, F.V2, "4" + "0" * 19 + "v3"
SW2, SW3, RV2 = "9" + "0" * 19 + "s2", "9" + "0" * 19 + "s3", "9" + "0" * 19 + "r2"
ISW, IRV = ("3" + "0" * 19 + x for x in ("s1", "r1"))   # IFC 왕복용(첫 글자가 유효한 GlobalId)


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


def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"])


def same_as_full(s, views=(V,)):
    g = g_of(s)
    full = s3lib.RefGraph(s3lib._Inputs(s.eng))
    for v in views:
        assert g.q(D.view_lines, v) == full.q(D.view_lines, v)
        assert g.q(D.view_fills, v) == full.q(D.view_fills, v)


@pytest.fixture
def fs(base):
    ok(base.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def sweep(s, sid=F.WSW1, host=F.W3, **kw):
    a = {"id": sid, "host": host, "face": "interior", "depth": 20, "height": 120}
    a.update(kw)
    return ok(s.run("wall.sweep.create", a))


def reveal(s, rid=F.WRV1, host=F.W3, **kw):
    a = {"id": rid, "host": host, "face": "interior", "depth": 15, "height": 25, "z": 1000}
    a.update(kw)
    return ok(s.run("wall.reveal.create", a))


def segs(s, sid=F.WSW1, host=F.W3, mode="sweep"):
    return g_of(s).q(WQ.item_geom, host, f"{mode}:{sid}")


def allv(sg):
    return [v for s_ in sg for v in s_["verts"]]


def box(vs):
    xs, ys, zs = [v[0] for v in vs], [v[1] for v in vs], [v[2] for v in vs]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def xr(sg):
    """조각마다 x 범위(작은 것부터)."""
    return sorted((round(min(v[0] for v in s_["verts"]), 3), round(max(v[0] for v in s_["verts"]), 3)) for s_ in sg)


def vol(sg):
    return sum(WS.mesh_volume(s_["verts"], s_["faces"]) for s_ in sg)


def typed(s, tid=F.WT1, walls=(F.W3,), **kw):
    a = {"id": tid, "name": "칸막이 200", "thickness": 200}
    a.update(kw)
    ok(s.run("walltype.create", a))
    if walls:
        ok(s.run("wall.type.set", {"ids": list(walls), "type": tid}))
    return tid


def items(s, w=F.W3):
    return g_of(s).q(WQ.wall_items, w)


# ---------------------------------------------------------------- 1. 순수 형상
def test_01_순수_프로파일_검사():
    chk = lambda p: WS.item_problem(p, type_entry=False)   # noqa: E731
    base = {"mode": "sweep", "face": "interior", "depth": 20.0, "height": 120.0, "host": "x" * 22, "name": "a"}
    assert chk(base) is None
    assert chk({**base, "mode": "x"}) and chk({**base, "face": "up"}) and chk({**base, "depth": 0.5}) and chk({**base, "height": 1e6})
    assert chk({k: v for k, v in base.items() if k != "depth"}) and chk({**base, "profile": [[0, 0], [10, 0], [10, 10]]})   # 사각과 다각형을 함께 줄 수 없다
    prof = {k: v for k, v in base.items() if k not in ("depth", "height")}
    assert chk({**prof, "profile": [[0, 0], [10, 0], [10, 10]]}) is None
    assert chk({**prof, "profile": [[0, 0], [10, 0], [-1, 10]]}) and chk({**prof, "profile": [[0, 0], [10, 10], [10, 0], [0, 10]]})   # d < 0, 자기 교차
    assert chk({**prof, "profile": [[0, 0], [0.2, 0], [0, 5]]})   # 벽면에서 1mm 도 안 나온다
    assert chk({**base, "use": "skirting"}) is None and chk({**base, "mode": "reveal", "use": "skirting"})
    assert chk({**base, "ext": [1, 2, 3]}) and chk({**base, "anchor": "mid"}) and chk({**base, "off": True})   # off 는 replaces 와 함께만
    assert WS.item_problem({k: v for k, v in base.items() if k != "host"}, type_entry=True) is None
    assert WS.item_problem({k: v for k, v in base.items() if k not in ("host", "name")}, type_entry=True)             # 유형 항목은 이름이 필수
    assert WS.reveal_fit({**base, "mode": "reveal", "depth": 195.0}, 200.0) and WS.reveal_fit({**base, "mode": "reveal", "depth": 150.0}, 200.0) is None


def test_01_순수_개구부_자르기와_부피():
    assert WS.cut_intervals(0, 100, [(40, 60)]) == [(0, 40, False, True), (60, 100, True, False)]
    assert WS.cut_intervals(0, 100, [(-10, 20), (90, 120)]) == [(20, 90, True, True)]
    assert WS.cut_intervals(0, 100, [(1, 98)]) == []                                  # 5mm 보다 짧은 조각은 버린다
    assert WS.cut_intervals(0, 100, [(40, 60), (50, 70)]) == [(0, 40, False, True), (70, 100, True, False)]
    ring = lambda u: [(u, 0, 0), (u, 20, 0), (u, 20, 120), (u, 0, 120)]   # noqa: E731
    v, f = WS.mesh_from_rings([ring(0), ring(1000)])
    assert WS.signed_volume(v, f) == pytest.approx(20 * 120 * 1000) and len(v) == 8 and len(f) == 6
    v2, f2 = WS.mesh_from_rings([ring(1000), ring(0)])                               # 반대로 줘도 면 방향이 바깥을 향하게 맞춘다
    assert WS.signed_volume(v2, f2) == pytest.approx(20 * 120 * 1000)
    assert WS.part_key("걸레받이") == WS.part_key("걸레받이") != WS.part_key("코니스")


# ---------------------------------------------------------------- 2. 재현(이전 동작)
def test_02_재현_일반_솔리드_스윕은_벽을_따라오지_않았다(fs):
    # 이전: 벽에 단 몰딩을 일반 솔리드 스윕(경로 + 프로파일)으로 그렸다. 경로는 좌표로 굳어 벽을 옮겨도 그대로다
    ok(fs.run("solid.create", {"id": F.SO1, "level": F.LV1, "category": "covering", "form": "sweep", "path": [[6000, 3900], [0, 3900]],
                               "profile": [[0, 0], [20, 0], [20, 120], [0, 120]]}))
    before = [list(v) for v in Q.el(g_of(fs), F.SO1)["params"]["path"]]
    ok(fs.run("wall.set", {"id": F.W3, "axis": [6000, 4500, 0, 4500]}))                                                  # 벽을 500 밀어도
    assert [list(v) for v in Q.el(g_of(fs), F.SO1)["params"]["path"]] == before                                          # 솔리드는 제자리다(이전 한계)
    # 이제: 스윕 인스턴스는 호스트에서 매번 읽어 벽을 따라간다
    sweep(fs)
    assert box(allv(segs(fs)))[1] == pytest.approx(4380.0) and box(allv(segs(fs)))[4] == pytest.approx(4400.0)
    ok(fs.run("wall.set", {"id": F.W3, "axis": [6000, 5000, 0, 5000]}))
    b = box(allv(segs(fs)))
    assert b[1] == pytest.approx(4880.0) and b[4] == pytest.approx(4900.0)


# ---------------------------------------------------------------- 3. 스윕 인스턴스
def test_03_스윕은_벽_면에서_나오고_문_개구부에서_끊긴다(fs):
    r = sweep(fs)
    assert r["pieces"] == 2 and r["mode"] == "sweep"
    sg = segs(fs)
    # W3 = (6000,4000) -> (0,4000), 두께 200, 왼쪽(+v)은 -y(방 안): 안쪽 면 y = 3900, 스윕은 면에서 20 안쪽(y 3880..3900)으로 나온다
    b = box(allv(sg))
    assert (b[1], b[4], b[2], b[5]) == pytest.approx((3880.0, 3900.0, 0.0, 120.0))
    assert xr(sg) == [(0.0, 2500.0), (3500.0, 6000.0)]                                  # 문 D2(u 2500~3500, 높이 2100)가 걸레받이를 끊는다
    assert vol(sg) == pytest.approx(20 * 120 * 5000)
    assert all(WS.signed_volume(s_["verts"], s_["faces"]) > 0 for s_ in sg)
    # 바깥 면은 y 4100 바깥으로 나온다
    sweep(fs, SW2, face="exterior")
    b2 = box(allv(segs(fs, SW2)))
    assert (b2[1], b2[4]) == pytest.approx((4100.0, 4120.0))
    # 높이를 벽 윗면 기준으로(코니스): 문(높이 2100)은 코니스를 끊지 못한다
    sweep(fs, SW3, anchor="top", z=-150, height=150, depth=40)
    c = segs(fs, SW3)
    assert len(c) == 1 and box(allv(c))[2] == pytest.approx(2850.0) and box(allv(c))[5] == pytest.approx(3000.0)
    lst = ok(fs.run("wall.sweep.list", {"host": F.W3}))["items"]
    assert [x["mode"] for x in lst] == ["sweep"] * 3 and all(x["valid"] and x["source"] == "row" for x in lst)


def test_03_스윕이_벽을_따라간다_길이_높이_두께_문_이동(fs):
    sweep(fs, F.WSW1, anchor="top", z=-100, height=100, depth=30)                              # 코니스
    sweep(fs, SW2, z=0, height=100)                                                              # 걸레받이
    assert box(allv(segs(fs)))[5] == pytest.approx(3000.0)
    ok(fs.run("wall.set", {"id": F.W3, "height": 3600}))                                         # 높이를 바꾸면 윗면 기준 코니스가 따라 올라간다
    c = box(allv(segs(fs)))
    assert (c[2], c[5]) == pytest.approx((3500.0, 3600.0))
    assert box(allv(segs(fs, SW2)))[5] == pytest.approx(100.0)                                 # 밑면 기준은 그대로
    ok(fs.run("wall.set", {"id": F.W3, "thickness": 300}))                                       # 두께를 바꾸면 면이 물러나고 스윕이 따라 물러난다
    b = box(allv(segs(fs, SW2)))
    assert (b[1], b[4]) == pytest.approx((3830.0, 3850.0))
    ok(fs.run("door.set", {"id": F.D2, "offset": 1500}))                                          # 문을 옮기면 끊김이 따라 옮겨진다(u 1000~2000 = x 4000~5000)
    assert xr(segs(fs, SW2)) == [(0.0, 4000.0), (5000.0, 6000.0)]
    ok(fs.run("element.delete", {"id": F.D2}))                                                    # 문을 지우면 이어진다
    assert len(segs(fs, SW2)) == 1 and xr(segs(fs, SW2)) == [(0.0, 6000.0)]
    ok(fs.run("wall.set", {"id": F.W3, "axis": [6000, 4000, 1000, 4000]}))                       # 길이를 줄이면 스윕도 준다
    assert xr(segs(fs, SW2)) == [(1000.0, 6000.0)]
    same_as_full(fs)


def test_03_창_개구부와_높이_조건(fs):
    ok(fs.run("family.place", {"id": "9" + "0" * 19 + "w1", "family": "window.fixed", "host": F.W3, "offset": 4500}))
    win = [o for o in g_of(fs).q(D.wall_openings, F.W3) if o[0] > 3600]                           # 문 D2(u 2500~3500) 말고 창 하나
    assert len(win) == 1 and win[0][2] > 50.0
    z0, z1 = win[0][2], win[0][3]
    sweep(fs, SW2, z=z0, height=min(100.0, z1 - z0 - 1.0), depth=20)                              # 창 높이 범위에 걸친 띠: 문·창이 모두 끊는다
    assert len(segs(fs, SW2)) == 3 and not [1 for s_ in segs(fs, SW2) for v in s_["verts"] if win[0][0] + 1 < 6000.0 - v[0] < win[0][1] - 1]
    sweep(fs, SW3, z=0, height=50, depth=20)                                                     # 창 아래(0~50): 창은 못 끊고 문만 끊는다
    assert len(segs(fs, SW3)) == 2

def test_03_끝_연장과_후퇴(fs):
    sweep(fs, ext=[300, -200])
    # W3 의 시작(u 0 = x 6000)은 300 더 나가고, 끝(u 6000 = x 0)은 200 물러난다
    x = xr(segs(fs))
    assert x[0][0] == pytest.approx(200.0) and x[-1][1] == pytest.approx(6300.0)
    ok(fs.run("wall.sweep.set", {"id": F.WSW1, "ext": [0, 0]}))
    assert "ext" not in get(fs, F.WSW1)["params"] and xr(segs(fs))[0][0] == pytest.approx(0.0)


def test_03_L_조인_모서리는_연귀_또는_맞댐(fs):
    # W1(0,0)-(6000,0) 과 W2(6000,0)-(6000,4000) 은 L 조인(바깥 모서리 (6100,-100), 안쪽 모서리 (5900,100))
    sweep(fs, F.WSW1, host=F.W1, face="interior")
    sweep(fs, SW2, host=F.W2, face="interior")
    w1 = [v for v in segs(fs, F.WSW1, F.W1)[-1]["verts"] if abs(v[2]) < 1e-6]
    assert sorted((round(v[0], 3), round(v[1], 3)) for v in w1 if v[0] > 5000) == [(5880.0, 120.0), (5900.0, 100.0)]    # 같은 프로파일이라 연귀(맞각)
    w2 = [v for v in segs(fs, SW2, F.W2)[0]["verts"] if abs(v[2]) < 1e-6]
    assert sorted((round(v[0], 3), round(v[1], 3)) for v in w2 if v[1] < 1000) == [(5880.0, 120.0), (5900.0, 100.0)]    # 이어지는 같은 점
    # 바깥 모서리: 면선이 모서리(6100, -100)까지 간다. 상대 벽(W2)에 바깥 스윕이 없으면 맞대고, 있으면 d = 20 에서 (6120, -120)까지 연귀로 자른다
    sweep(fs, SW3, host=F.W1, face="exterior")
    ex = [v for v in segs(fs, SW3, F.W1)[-1]["verts"] if abs(v[2]) < 1e-6 and v[0] > 6000]
    assert sorted((round(v[0], 3), round(v[1], 3)) for v in ex) == [(6100.0, -120.0), (6100.0, -100.0)]
    sweep(fs, RV2, host=F.W2, face="exterior")
    ex = [v for v in segs(fs, SW3, F.W1)[-1]["verts"] if abs(v[2]) < 1e-6 and v[0] > 6000]
    assert sorted((round(v[0], 3), round(v[1], 3)) for v in ex) == [(6100.0, -100.0), (6120.0, -120.0)]
    # 상대 벽에 같은 프로파일이 없으면 맞댄다(모서리 점에서 직각으로 끊는다)
    ok(fs.run("wall.sweep.set", {"id": SW2, "height": 100}))
    w1b = [v for v in segs(fs, F.WSW1, F.W1)[-1]["verts"] if abs(v[2]) < 1e-6 and v[0] > 5000]
    assert sorted((round(v[0], 3), round(v[1], 3)) for v in w1b) == [(5900.0, 100.0), (5900.0, 120.0)]
    assert not [1 for v in allv(segs(fs, F.WSW1, F.W1)) if v[0] > 5900.0 + 1e-6]                       # 안쪽 면선은 상대 벽 몸체로 파고들지 않는다
    same_as_full(fs)


def test_03_곡선_벽에도_단다(fs):
    aw = "3" + "0" * 19 + "w9"
    ok(fs.run("wall.arc", {"id": aw, "level": F.LV1, "center": [0, -10000], "radius": 3000, "start_angle": 0, "end_angle": 90, "thickness": 200, "height": 3000}))
    sweep(fs, F.WSW1, host=aw, face="interior")            # 호의 왼쪽(+v)은 중심 쪽(반시계 호)이다
    sg = segs(fs, F.WSW1, aw)
    assert len(sg) == 1 and len(sg[0]["verts"]) > 8                                               # 호를 현으로 나눈 고리가 여럿이다
    for x, y, z in sg[0]["verts"]:
        r = ((x - 0.0) ** 2 + (y + 10000.0) ** 2) ** 0.5
        assert r == pytest.approx(2900.0, abs=0.01) or r == pytest.approx(2880.0, abs=0.01)         # 안쪽 면(r - 100)과 20 더 안쪽
    sweep(fs, SW2, host=aw, face="exterior", z=500)
    for x, y, z in segs(fs, SW2, aw)[0]["verts"]:
        r = ((x - 0.0) ** 2 + (y + 10000.0) ** 2) ** 0.5
        assert r == pytest.approx(3100.0, abs=0.01) or r == pytest.approx(3120.0, abs=0.01)
    assert vol(segs(fs, F.WSW1, aw)) == pytest.approx(20 * 120 * 2890.0 * 3.14159265 / 2.0, rel=0.02)
    ok(fs.run("wall.arc_set", {"id": aw, "center": [0, -10000], "radius": 3200, "start_angle": 0, "end_angle": 90}))   # 곡선 벽을 고치면 따라간다
    assert segs(fs, F.WSW1, aw)
    same_as_full(fs)


def test_03_검증과_거절(fs):
    assert err(fs.run("wall.sweep.create", {"host": F.W3, "face": "interior", "depth": 20}))["code"] in ("CONSTRAINT", "SCHEMA_INVALID")      # 높이가 없다
    assert err(fs.run("wall.sweep.create", {"host": F.W3, "face": "interior", "depth": 20, "height": 100, "profile": [[0, 0], [5, 0], [5, 5]]}))["code"] in ("CONSTRAINT", "SCHEMA_INVALID")
    assert err(fs.run("wall.sweep.create", {"host": F.D1, "depth": 20, "height": 100}))["code"] in ("CONSTRAINT", "NOT_FOUND")             # 벽이 아니다
    assert err(fs.run("wall.sweep.create", {"host": F.W3, "depth": 20, "height": 100, "bogus": 1}))["code"] == "SCHEMA_INVALID"
    assert err(fs.run("wall.sweep.create", {"host": F.W3, "depth": 20, "height": 100, "replaces": "없는 항목"}))["code"] == "NOT_FOUND"
    assert err(fs.run("wall.sweep.create", {"host": F.W3, "depth": 20, "height": 100, "off": True}))["code"] == "CONSTRAINT"                 # off 는 replaces 와 함께
    assert err(fs.run("wall.reveal.create", {"host": F.W3, "depth": 195, "height": 20}))["code"] == "CONSTRAINT"                          # 두께 200 - 10 보다 깊다
    sweep(fs)
    assert err(fs.run("wall.reveal.set", {"id": F.WSW1, "depth": 10}))["code"] == "CONSTRAINT"                                              # 모드가 다르다
    assert err(fs.run("wall.sweep.set", {"id": F.WSW1}))["code"] == "SCHEMA_INVALID"                                                         # 바꿀 필드가 없다
    assert err(fs.run("wall.sweep.create", {"id": F.WSW1, "host": F.W3, "depth": 20, "height": 100}))["code"] == "CONSTRAINT"                # 이미 있는 id
    ok(fs.run("wall.sweep.set", {"id": F.WSW1, "profile": [[0, 0], [30, 0], [10, 60], [0, 60]], "material": "원목"}))
    p = get(fs, F.WSW1)["params"]
    assert "depth" not in p and p["profile"] == [[0.0, 0.0], [30.0, 0.0], [10.0, 60.0], [0.0, 60.0]] and p["material"] == "원목"
    assert vol(segs(fs)) == pytest.approx((30 + 10) / 2.0 * 60 * 5000)                         # 사다리꼴 단면
    ok(fs.run("wall.sweep.set", {"id": F.WSW1, "depth": 25, "height": 90}))                       # 사각으로 되돌린다
    assert "profile" not in get(fs, F.WSW1)["params"]
    ok(fs.run("wall.sweep.set", {"id": F.WSW1, "clear": ["material"]}))
    assert "material" not in get(fs, F.WSW1)["params"]
    ok(fs.run("wall.sweep.delete", {"id": F.WSW1}))
    assert err(fs.run("wall.sweep.delete", {"id": F.WSW1}))["code"] == "NOT_FOUND"


# ---------------------------------------------------------------- 4. 리빌
def test_04_리빌은_벽_속으로_판다(fs):
    r = reveal(fs)
    assert r["mode"] == "reveal"
    sg = segs(fs, F.WRV1, mode="reveal")
    b = box(allv(sg))
    assert (b[1], b[4], b[2], b[5]) == pytest.approx((3900.0, 3915.0, 1000.0, 1025.0))         # 안쪽 면 3900 에서 벽 속(+y)으로 15
    assert vol(sg) == pytest.approx(15 * 25 * 5000) and xr(sg) == [(0.0, 2500.0), (3500.0, 6000.0)]   # z 1000~1025 는 문 높이(2100) 안이라 문 폭에서 끊긴다
    # 두께를 줄여 홈이 두께를 못 남기면 형상이 없다(목록은 valid false)
    ok(fs.run("wall.set", {"id": F.W3, "thickness": 20}))
    assert segs(fs, F.WRV1, mode="reveal") == ()
    assert ok(fs.run("wall.sweep.list", {"mode": "reveal"}))["items"][0]["valid"] is False
    ok(fs.run("wall.set", {"id": F.W3, "thickness": 200}))
    assert segs(fs, F.WRV1, mode="reveal")
    # 바깥 면에서도 판다(y 4100 에서 안쪽으로)
    reveal(fs, RV2, face="exterior")
    b2 = box(allv(segs(fs, RV2, mode="reveal")))
    assert (b2[1], b2[4]) == pytest.approx((4085.0, 4100.0))


def test_04_리빌은_벽_부피를_줄이고_스윕은_더한다(fs):
    nm = Q.el(g_of(fs), F.W3)["params"]["name"]

    def row():
        s = ok(fs.run("schedule.table", {"category": "walls", "fields": ["name", "volume", "area", "sweep_volume", "reveal_volume"], "units": "m"}))
        return {r[0]: dict(zip(s["columns"], r)) for r in s["items"]}[nm]
    r0 = row()
    reveal(fs)
    sweep(fs, material="원목")
    r1 = row()
    assert r1["volume"] == pytest.approx(r0["volume"] - 15 * 25 * 5000 / 1e9) and r1["area"] == pytest.approx(r0["area"])           # 홈 부피만큼 줄고 면적은 그대로
    assert r1["reveal_volume"] == pytest.approx(15 * 25 * 5000 / 1e9) and r1["sweep_volume"] == pytest.approx(20 * 120 * 5000 / 1e9)
    t = ok(fs.run("schedule.takeoff", {"categories": ["walls"], "by_level": False}))
    assert any(x[2] == "원목" and abs(x[5] - 20 * 120 * 5000 / 1e9) < 1e-9 for x in t["items"])                                                           # 스윕은 재료마다 부피가 더해진다
    ok(fs.run("wall.reveal.delete", {"id": F.WRV1}))                                                                                    # 지우면 처음으로
    ok(fs.run("wall.sweep.delete", {"id": F.WSW1}))
    assert row()["volume"] == pytest.approx(r0["volume"])


# ---------------------------------------------------------------- 5. 벽 유형 스윕·리빌
def test_05_벽_유형_항목은_그_유형의_모든_벽에_붙는다(fs):
    tid = typed(fs, walls=(F.W3, F.W1))
    r = ok(fs.run("walltype.sweep.set", {"type": tid, "name": "걸레받이", "mode": "sweep", "face": "interior", "depth": 15, "height": 100, "use": "skirting"}))
    assert r["replaced"] is False and r["walls"] == 2
    ok(fs.run("walltype.sweep.set", {"type": tid, "name": "홈", "mode": "reveal", "face": "exterior", "depth": 10, "height": 20, "z": 1500}))
    for w in (F.W3, F.W1):
        its = items(fs, w)
        assert [i["name"] for i in its] == ["걸레받이", "홈"] and all(i["src"][0] == "type" for i in its)
        assert g_of(fs).q(WQ.item_geom, w, its[0]["key"])
    lst = ok(fs.run("wall.sweep.list", {}))["items"]
    assert len(lst) == 4 and {x["source"] for x in lst} == {"type"}
    assert ok(fs.run("walltype.list", {}))["items"][0]["sweeps"] == [{"name": "걸레받이", "mode": "sweep", "face": "interior"}, {"name": "홈", "mode": "reveal", "face": "exterior"}]
    # 유형을 고치면 다시 계산한다(같은 이름은 항목을 바꾼다)
    ok(fs.run("walltype.sweep.set", {"type": tid, "name": "걸레받이", "mode": "sweep", "face": "interior", "depth": 15, "height": 150, "use": "skirting"}))
    key = items(fs)[0]["key"]
    assert box(allv(g_of(fs).q(WQ.item_geom, F.W3, key)))[5] == pytest.approx(150.0)
    assert items(fs, F.W2) == ()                                                                   # 유형이 없는 벽에는 없다
    ok(fs.run("walltype.sweep.delete", {"type": tid, "name": "홈"}))
    assert [i["name"] for i in items(fs)] == ["걸레받이"]
    assert err(fs.run("walltype.sweep.delete", {"type": tid, "name": "홈"}))["code"] == "NOT_FOUND"
    same_as_full(fs)


def test_05_인스턴스가_유형_항목을_대체한다(fs):
    tid = typed(fs)
    ok(fs.run("walltype.sweep.set", {"type": tid, "name": "걸레받이", "mode": "sweep", "face": "interior", "depth": 15, "height": 100}))
    ok(fs.run("walltype.sweep.set", {"type": tid, "name": "코니스", "mode": "sweep", "face": "interior", "depth": 30, "height": 100, "anchor": "top", "z": -100}))
    assert [i["name"] for i in items(fs)] == ["걸레받이", "코니스"]
    sweep(fs, F.WSW1, depth=25, height=200, replaces="걸레받이", name="높은 걸레받이")           # 인스턴스가 우선: 그 벽의 걸레받이만 바뀐다
    assert [(i["name"], i["src"][0]) for i in items(fs)] == [("코니스", "type"), ("높은 걸레받이", "row")]
    ok(fs.run("wall.sweep.create", {"id": SW2, "host": F.W3, "depth": 1, "height": 1, "replaces": "코니스", "off": True}))   # 대신 설 것 없이 뗀다
    assert [(i["name"], i["src"][0]) for i in items(fs)] == [("높은 걸레받이", "row")]
    ok(fs.run("wall.sweep.delete", {"id": SW2}))                                                  # 행을 지우면 유형 항목이 돌아온다
    ok(fs.run("wall.sweep.delete", {"id": F.WSW1}))
    assert [i["name"] for i in items(fs)] == ["걸레받이", "코니스"]
    # 복제·고치기가 항목을 보존한다. 유형을 지우면(떼고) 항목은 사라진다
    d = ok(fs.run("walltype.duplicate", {"id": tid, "name": "복제"}))
    assert [x["name"] for x in Q.el(g_of(fs), d["id"])["params"]["sweeps"]] == ["걸레받이", "코니스"]
    ok(fs.run("walltype.set", {"id": tid, "name": "칸막이 200 B"}))
    assert [i["name"] for i in items(fs)] == ["걸레받이", "코니스"]
    ok(fs.run("walltype.delete", {"id": tid, "detach": True}))
    assert items(fs) == ()
    ok(fs.run("history.undo", {}))
    assert [i["name"] for i in items(fs)] == ["걸레받이", "코니스"]


def test_05_유형_검증(fs):
    tid = typed(fs, walls=())
    base = {"type": tid, "name": "a", "mode": "sweep", "face": "interior", "depth": 10, "height": 10}
    assert err(fs.run("walltype.sweep.set", {**base, "mode": "reveal", "depth": 195}))["code"] == "CONSTRAINT"       # 유형 두께 200 에 맞지 않는 홈
    assert err(fs.run("walltype.sweep.set", {**base, "type": F.W1}))["code"] == "NOT_FOUND"
    for i in range(WS.ITEMS_MAX):
        ok(fs.run("walltype.sweep.set", {**base, "name": f"n{i}"}))
    assert err(fs.run("walltype.sweep.set", {**base, "name": "초과"}))["code"] == "CONSTRAINT"


# ---------------------------------------------------------------- 6. 편집
def test_06_복사_대칭_분할_삭제(fs):
    sweep(fs, ext=[100, 200], name="몰딩")
    reveal(fs)
    # 복사: 호스트 벽과 함께 고르면 행도 복사된다. 호스트 없이 행만 고르면 거절
    assert err(fs.run("element.copy", {"ids": [F.WSW1], "dx": 0, "dy": 5000}))["code"] == "CONSTRAINT"
    ok(fs.run("element.copy", {"ids": [F.W3], "dx": 0, "dy": 5000}))
    new = [e for e in ok(fs.run("wall.sweep.list", {}))["items"] if e["host"] != F.W3]
    assert len(new) == 2 and {x["mode"] for x in new} == {"sweep", "reveal"} and all(x["valid"] for x in new)
    # 대칭: 축선이 뒤집혀 끝 연장 [시작, 끝] 이 바뀐다. 면(왼쪽)의 뜻은 그대로다
    ok(fs.run("element.mirror", {"ids": [F.W3], "axis": [3000, 0, 3000, 1000]}))
    assert get(fs, F.WSW1)["params"]["ext"] == [200.0, 100.0] and get(fs, F.WSW1)["params"]["face"] == "interior"
    # 분할: 시작 쪽 조각은 그대로 호스트이고 끝 쪽은 새 벽의 새 행이 된다(끝 연장은 새 쪽이 가진다)
    sweep(fs, SW2, host=F.W2, face="interior", ext=[10, 20])
    r = ok(fs.run("wall.split", {"id": F.W2, "at": 1500}))
    rows = ok(fs.run("wall.sweep.list", {"host": r["new"]}))["items"]
    assert len(rows) == 1 and rows[0]["ext"] == [0.0, 20.0] and get(fs, SW2)["params"]["ext"] == [10.0, 0.0]
    # 벽을 지우면 달린 스윕·리빌도 함께 지운다
    n0 = len(ok(fs.run("wall.sweep.list", {}))["items"])
    d = ok(fs.run("element.delete", {"id": F.W3}))
    assert F.WSW1 in d["deleted"] and F.WRV1 in d["deleted"]
    assert len(ok(fs.run("wall.sweep.list", {}))["items"]) == n0 - 2
    ok(fs.run("history.undo", {}))
    assert len(ok(fs.run("wall.sweep.list", {}))["items"]) == n0
    assert ok(fs.run("model.validate", {}))["errors"] == 0


# ---------------------------------------------------------------- 7. 도면
def test_07_평면_단면_입면_표현(fs):
    ok(fs.run("view.set", {"id": V, "view_depth": 1500}))                                      # 걸레받이(z 0~120)가 보이는 깊이 안
    ok(fs.run("view.create", {"id": V2, "name": "SEC", "type": "section", "p1": [3000, 3000], "p2": [3000, 5000], "depth": 4000}))
    ok(fs.run("view.create", {"id": V3, "name": "ELEV", "type": "elevation", "dir": "S"}))
    l0 = (g_of(fs).q(D.view_lines, V), g_of(fs).q(D.view_fills, V), g_of(fs).q(D.view_lines, V2), g_of(fs).q(D.view_fills, V2), g_of(fs).q(D.view_lines, V3))
    sweep(fs, depth=40, height=120)
    reveal(fs, face="exterior", z=1000)
    sweep(fs, SW3, anchor="top", z=-100, height=100, depth=40)                                  # 절단 높이(1200) 위의 코니스: 평면에 그리지 않는다
    g = g_of(fs)
    # 평면: 걸레받이(절단 높이 아래)는 투영선, 코니스는 없다, 절단 높이를 지나지 않아 채움은 늘지 않는다
    assert [k for _w, k in g.q(D.DS.scope_sweeps, V)] == [f"sweep:{F.WSW1}"]
    assert len(g.q(D.view_lines, V)) > len(l0[0]) and len(g.q(D.view_fills, V)) == len(l0[1])
    # 절단 높이를 걸레받이 안(60)으로 내리면 절단선·절단 채움이 생긴다
    ok(fs.run("view.set", {"id": V, "cut_height": 60}))
    g = g_of(fs)
    assert len(g.q(D.view_fills, V)) >= len(l0[1]) + 2                                            # 문에 끊긴 걸레받이 조각 둘
    # 단면: 걸레받이·코니스의 프로파일 단면이 잘려 채움으로 보인다(리빌은 윤곽선만)
    assert len(g.q(D.view_fills, V2)) > len(l0[3]) and len(g.q(D.view_lines, V2)) > len(l0[2])
    cut_fill = [p for p in g.q(D.view_fills, V2) if p not in l0[3]]
    assert any(abs(max(q[0] for q in p) - min(q[0] for q in p) - 40.0) < 0.01 or abs(max(q[1] for q in p) - min(q[1] for q in p) - 40.0) < 0.01 for p in cut_fill)   # 스윕 두께(40)가 보인다
    # 입면(남): 스윕 선이 보인다
    assert len(g.q(D.view_lines, V3)) > len(l0[4])
    same_as_full(fs, (V, V2, V3))
    # 장면: 인스턴스 행은 제 id 로, 지우면 사라진다
    scn = g.q(SC.view_scene, V2)
    assert {(k, e) for k, e, *_ in scn} >= {("wallsweep", F.WSW1), ("wallsweep", SW3)}
    ok(fs.run("wall.sweep.delete", {"id": F.WSW1}))
    assert ("wallsweep", F.WSW1) not in {(k, e) for k, e, *_ in g_of(fs).q(SC.view_scene, V2)}
    same_as_full(fs, (V, V2, V3))


def test_07_유형_항목은_벽의_장면에_더해지고_증분이_전체와_같다(fs):
    ok(fs.run("view.create", {"id": V2, "name": "SEC", "type": "section", "p1": [3000, 3000], "p2": [3000, 5000], "depth": 4000}))
    tid = typed(fs)
    ok(fs.run("walltype.sweep.set", {"type": tid, "name": "걸레받이", "mode": "sweep", "face": "interior", "depth": 40, "height": 120}))
    g = g_of(fs)
    assert len(g.q(D.view_fills, V2)) >= 1
    scn = {(k, e): (ln, fl) for k, e, ln, fl, *_ in g.q(SC.view_scene, V2)}
    assert ("wall", F.W3) in scn and not [1 for k, e in scn if k == "wallsweep"]
    same_as_full(fs, (V, V2))
    ok(fs.run("walltype.sweep.delete", {"type": tid, "name": "걸레받이"}))
    same_as_full(fs, (V, V2))


def test_07_스윕이_없으면_도면이_그대로다(fs):
    ok(fs.run("view.create", {"id": V2, "name": "SEC", "type": "section", "p1": [3000, 3000], "p2": [3000, 5000], "depth": 4000}))
    g = g_of(fs)
    a = (g.q(D.view_lines, V), g.q(D.view_fills, V), g.q(D.view_lines, V2), g.q(D.view_fills, V2))
    assert g.q(WQ.any_sweeps) is False and g.q(D.DS.scope_sweeps, V) == () and g.q(WQ.sweep_walls) == ()
    sweep(fs)
    ok(fs.run("wall.sweep.delete", {"id": F.WSW1}))
    g = g_of(fs)
    assert (g.q(D.view_lines, V), g.q(D.view_fills, V), g.q(D.view_lines, V2), g.q(D.view_fills, V2)) == a


# ---------------------------------------------------------------- 8. 태그
def test_08_태그(fs):
    ok(fs.run("view.create", {"id": V2, "name": "SEC", "type": "section", "p1": [3000, 3000], "p2": [3000, 5000], "depth": 4000}))
    sweep(fs, material="원목")
    t = ok(fs.run("annot.tag.create", {"id": F.TG1, "view": V, "target": F.WSW1, "fields": ["name", "mode", "depth"]}))
    assert t["id"] == F.TG1
    anchor = AN.tag_anchor(g_of(fs), F.WSW1)
    assert 0.0 <= anchor[0] <= 6000.0 and 3800.0 <= anchor[1] <= 4000.0
    assert err(fs.run("annot.tag.create", {"view": V, "target": F.WSW1, "fields": ["width", "bogus"]}))["code"] == "CONSTRAINT"
    for f in ("level", "material", "length", "volume", "height", "z", "face"):
        ok(fs.run("annot.tag.create", {"view": V, "target": F.WSW1, "fields": [f]}))
    ok(fs.run("annot.tag.create", {"view": V2, "target": F.WSW1, "fields": ["name"]}))                # 단면 뷰: 그려진 스윕에 단다
    reveal(fs, z=500)                                                                                    # 일괄: 평면 뷰에서 아직 태그 없는 리빌에
    r = ok(fs.run("annot.tag.all", {"view": V, "kinds": ["wallsweep"], "fields": ["name"]}))
    assert [x["target"] for x in r["tags"]] == [F.WRV1]
    ok(fs.run("wall.sweep.delete", {"id": F.WSW1}))                                                      # 지우면 고아
    assert g_of(fs).q(AN.annot_state, F.TG1)[:2] == ("tag", "orphan")


# ---------------------------------------------------------------- 9. IFC
def test_09_IFC_스윕_리빌_부속(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("wall.sweep.create", {"id": ISW, "host": F.W1, "face": "interior", "depth": 20, "height": 120, "use": "skirting", "material": "원목"}))
        ok(b.run("wall.reveal.create", {"id": IRV, "host": F.W1, "face": "exterior", "depth": 15, "height": 25, "z": 1000}))
        ok(b.run("walltype.create", {"id": F.WT1, "name": "칸막이 200", "thickness": 200}))
        ok(b.run("wall.type.set", {"ids": [F.W3], "type": F.WT1}))
        ok(b.run("walltype.sweep.set", {"type": F.WT1, "name": "코니스", "mode": "sweep", "face": "interior", "depth": 40, "height": 100, "anchor": "top", "z": -100,
                                        "material": "석고"}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert file_errors(f) == []
        wall = f.by_guid(F.W1)
        cov = [c for r in wall.HasCoverings for c in r.RelatedCoverings]
        assert [(c.is_a(), c.PredefinedType) for c in cov] == [("IfcCovering", "SKIRTINGBOARD")]
        ops = [r.RelatedOpeningElement for r in wall.HasOpenings if r.RelatedOpeningElement.Name.endswith("reveal:" + IRV)]
        assert [(o.is_a(), o.PredefinedType) for o in ops] == [("IfcOpeningElement", "RECESS")]
        assert ifcopenshell.util.element.get_material(cov[0]).Name == "원목"
        w3 = f.by_guid(F.W3)                                                                        # 벽 유형에서 온 코니스도 부속이다(MOLDING)
        c3 = [c for r in w3.HasCoverings for c in r.RelatedCoverings]
        assert [(c.is_a(), c.PredefinedType) for c in c3] == [("IfcCovering", "MOLDING")] and ifcopenshell.util.element.get_material(c3[0]).Name == "석고"
        # IFC 형상 = 도면 형상: 걸레받이 조각들의 세계 좌표 경계 상자(y 100~120, z 0~120)
        st = ifcopenshell.geom.settings()
        st.set("use-world-coords", True)
        vs = ifcopenshell.geom.create_shape(st, cov[0]).geometry.verts
        got = [fn(vs[k::3]) * 1000.0 for k in range(3) for fn in (min, max)]
        assert got[2:] == pytest.approx([100.0, 120.0, 0.0, 120.0], abs=0.5)
        # IFC2X3: IfcCoveringTypeEnum 에 SKIRTINGBOARD·MOLDING 이, IfcOpeningElement 에 PredefinedType 이 없다(원래 값은 ObjectType 으로)
        r3 = destructive(b, "ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        f3 = ifcopenshell.open(str(tmp_path / "t3.ifc"))
        assert file_errors(f3) == []
        c2 = [c for r in f3.by_guid(F.W1).HasCoverings for c in r.RelatedCoverings]
        assert [c.is_a() for c in c2] == ["IfcCovering"] and "SKIRTINGBOARD" in (c2[0].ObjectType or "")
        # 왕복: 해시·IFC 바이트가 같다(인스턴스 행·유형 항목 모두 되살아난다)
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["detached"] == 0, r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        li = ok(b.run("wall.sweep.list", {}, project="imp.dobim"))["items"]
        assert sorted((x["mode"], x["source"]) for x in li) == [("reveal", "row"), ("sweep", "row"), ("sweep", "type")]
        ok(b.run("wall.set", {"id": F.W1, "axis": [0, 0, 3000, 0]}, project="imp.dobim"))             # 가져온 스윕도 벽을 따라간다(조인이 풀려 길이 3000 - 문 900)
        assert max(x["length_m"] for x in ok(b.run("wall.sweep.list", {"host": F.W1}, project="imp.dobim"))["items"]) < 3.0
        # 고치고 되돌리기·지우기가 IFC 를 원래대로 돌린다
        ok(b.run("wall.sweep.set", {"id": ISW, "height": 200, "material": "합판"}))
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        ok(b.run("walltype.sweep.set", {"type": F.WT1, "name": "코니스", "mode": "sweep", "face": "interior", "depth": 50, "height": 100, "anchor": "top", "z": -100}))
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        ok(b.run("element.delete", {"id": ISW}))
        f4 = ifcopenshell.open(str(b.export("t4.ifc")))
        assert not [c for r in f4.by_guid(F.W1).HasCoverings for c in r.RelatedCoverings] and not [x for x in f4.by_type("IfcRelCoversBldgElements") if not x.RelatedCoverings]
        assert file_errors(f4) == []
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        # 모두 지우면 IFC 에 스윕·리빌이 없다
        ok(b.run("element.delete", {"id": ISW}))
        ok(b.run("element.delete", {"id": IRV}))
        ok(b.run("walltype.sweep.delete", {"type": F.WT1, "name": "코니스"}))
        f5 = ifcopenshell.open(str(b.export("t5.ifc")))
        assert not f5.by_type("IfcCovering") and not f5.by_type("IfcRelCoversBldgElements") and file_errors(f5) == []
        assert not [o for o in f5.by_type("IfcOpeningElement") if getattr(o, "PredefinedType", None) == "RECESS"]
    finally:
        b.close()


def test_09_개구부에서_끊긴_조각은_부속_하나에_몸체_여럿이다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("wall.sweep.create", {"id": ISW, "host": F.W1, "face": "interior", "depth": 20, "height": 120}))       # 문 D1 이 W1 걸레받이를 끊는다
        f = ifcopenshell.open(str(b.export("t.ifc")))
        cov = [c for r in f.by_guid(F.W1).HasCoverings for c in r.RelatedCoverings][0]
        assert len(cov.Representation.Representations[0].Items) == 2 and cov.Representation.Representations[0].RepresentationType == "Brep"
        ok(b.run("element.delete", {"id": F.D1}))                                                    # 문을 지우면 한 몸체로 이어진다
        f = ifcopenshell.open(str(b.export("t2.ifc")))
        cov = [c for r in f.by_guid(F.W1).HasCoverings for c in r.RelatedCoverings][0]
        assert len(cov.Representation.Representations[0].Items) == 1 and file_errors(f) == []
    finally:
        b.close()


def test_09_호스트_이동도_IFC가_따라간다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("wall.sweep.create", {"id": ISW, "host": F.W3, "face": "interior", "depth": 20, "height": 120}))
        st = ifcopenshell.geom.settings()
        st.set("use-world-coords", True)

        def ymax(path):
            f = ifcopenshell.open(str(path))
            c = [c for r in f.by_guid(F.W3).HasCoverings for c in r.RelatedCoverings][0]
            vs = ifcopenshell.geom.create_shape(st, c).geometry.verts
            return max(vs[1::3]) * 1000.0
        assert ymax(b.export("a.ifc")) == pytest.approx(3900.0, abs=0.5)
        ok(b.run("wall.set", {"id": F.W3, "axis": [6000, 4600, 0, 4600]}))
        assert ymax(b.export("b.ifc")) == pytest.approx(4500.0, abs=0.5)
    finally:
        b.close()


# ---------------------------------------------------------------- 10. 하위호환
def test_10_스윕을_쓰지_않으면_그대로다(fs):
    st0 = ok(fs.run("model.stats", {}))["counts"]
    assert "wallsweep" not in st0
    h0 = fs.eng.hashes()
    sweep(fs)
    reveal(fs)
    tid = typed(fs)
    ok(fs.run("walltype.sweep.set", {"type": tid, "name": "코니스", "mode": "sweep", "face": "interior", "depth": 40, "height": 100}))
    assert fs.eng.ifc_hash() != h0["ifc"] and ok(fs.run("model.stats", {}))["counts"]["wallsweep"] == 2
    ok(fs.run("wall.sweep.delete", {"id": F.WSW1}))
    ok(fs.run("wall.reveal.delete", {"id": F.WRV1}))
    ok(fs.run("walltype.delete", {"id": tid, "detach": True}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}   # 지우면 의도·IFC·파생값이 모두 처음과 같다
    assert "wallsweep" not in ok(fs.run("model.stats", {}))["counts"] and not ok(fs.run("wall.sweep.list", {}))["items"]


def test_10_벽_유형은_스윕_없이_이전_모양_그대로다(fs):
    tid = typed(fs, walls=())
    assert "sweeps" not in Q.el(g_of(fs), tid)["params"] and "sweeps" not in ok(fs.run("walltype.list", {}))["items"][0]
    ok(fs.run("walltype.set", {"id": tid, "name": "다른 이름"}))
    assert "sweeps" not in Q.el(g_of(fs), tid)["params"]


def test_10_종류_표와_일람표_필드():
    assert "wallsweep" in K.ELEMENT_KINDS and "wallsweep" in K.TAG_TARGET_KINDS and "wallsweep" in K.NON_IFC_KINDS
    assert SCH.CATEGORY_FIELDS["walls"][-4:] == ("sweep_length", "sweep_volume", "reveal_length", "reveal_volume")
