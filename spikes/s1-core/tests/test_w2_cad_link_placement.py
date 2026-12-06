# SPDX-License-Identifier: MPL-2.0
"""W2 쉰세 번째 PR(106.8 후속: CAD 링크 배치 보강 — 중심 맞춤·오프셋·회전, 뷰 복제 시 링크 복사).

1. 재현(이전 동작): 배치 값이 없는 링크는 저장 키·그림 항목·응답이 이전과 같고, 상세 복제는 링크를 복사하지 않았으며, 종속 뷰는 부모 링크를 이어받지 않았다
2. 배치(중심 맞춤·오프셋·회전): 변환 순서(원본 -> 맞춤 -> 회전 -> 오프셋)·기준점·단위·층 고르기와 무관한 중심·정규형·검사
3. 편집·상태: cad.set·cad.list·cad.reload·원본 갱신(stale)·실행 취소/다시 하기·증분 그래프 == 기준 그래프
4. 출력: SVG 가 미리 변환한 도면과 같은 바이트·장면·집기·cad.explode
5. 저장·IFC·정의 검사: 다시 열기·IFC4·IFC2X3 왕복·가장 큰 정의(한글 층 이름 IFC 상한)
6. 뷰 복제 with_links·cad.copy_to_view·종속 뷰
합성 데이터만 쓴다."""
import json
import random
from math import cos, hypot, radians, sin

import pytest

import kit  # noqa: F401
from dobim_core import cadlink as CL
from dobim_core import drafting as DR
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewdefs as VD
from test_w2_cad_import import (CIRCLE, LINE, LWP, MM, TEXT, S, _defs, _ifc_errors, dxf, err, export, hashes, items, lines, link, ok, params, put, ref, reopen, rich)

V = F.V1
OLD_KEYS = {"name", "view", "path", "sha256", "bytes", "unit", "align", "rev"}


@pytest.fixture
def vb(base):
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def rot(p, a, deg):
    """점 p 를 점 a 둘레로 deg 도(반시계) 돌린다(시험용 독립 계산)."""
    c, s = cos(radians(deg)), sin(radians(deg))
    dx, dy = p[0] - a[0], p[1] - a[1]
    return (a[0] + dx * c - dy * s, a[1] + dx * s + dy * c)


def lk(s, path="a.dxf", **kw):
    """cad.link 를 인자 그대로 부른다(link() 는 첫 인자가 파일 이름이라 링크 이름 name 을 줄 수 없다)."""
    return ok(s.run("cad.link", {"view": V, "path": path, **kw}))


def seg(its, layer="CAD-WALL", k=0):
    return lines(its, layer)[k]


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_배치_값이_없는_링크는_저장_키와_그림_항목이_이전과_같다(vb):
    r = link(vb, text=rich())
    p = params(vb, r["id"])
    assert set(p) == OLD_KEYS and p["align"] == "internal"                                                                  # offset·rotation 키가 없다(저장 행·해시·IFC 정의가 이전과 같다)
    assert "offset" not in r and "rotation" not in r
    its = items(vb, r["id"])
    assert seg(its) == (0.0, 0.0, 6000.0, 0.0) and [it for it in its if it[0] == "circle"][0][5:] == (2000.0, 1500.0, 150.0)   # 원점 맞춤 그대로
    lst = ok(vb.run("cad.list", {}))["items"][0]
    assert set(lst) == {"id", "name", "view", "path", "unit", "align", "layers", "rev", "status", "prims"}                  # 배치가 없으면 응답 키도 이전과 같다
    ok(vb.run("coords.set", {"east": 1000.0, "north": 2000.0, "north_angle": 30.0}))
    s = link(vb, "s.dxf", dxf(LINE("A", (1000, 2000), (2000, 2000)), TEXT("A", (1000, 2000), 250, "N", 10), header=MM), align="shared")["id"]
    assert set(params(vb, s)) == OLD_KEYS
    sit = items(vb, s)
    t = next(it for it in sit if it[0] == "text")
    assert seg(sit, "CAD-A") == pytest.approx((0.0, 0.0, 1000 * cos(radians(30)), -1000 * sin(radians(30))), abs=1e-3) and t[9] == pytest.approx((10.0 - 30.0) % 360.0, abs=1e-3)


def test_1_재현_상세_복제는_링크를_복사하지_않았고_옵션이_없으면_지금도_같다(vb):
    a = link(vb, text=rich())["id"]
    ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [10, 10]]}))
    r = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing"}))
    assert set(r) == {"id", "mode", "source", "name", "copied"} and r["copied"] == {"dim": 0, "tag": 0, "draft": 1}          # 응답 모양이 이전과 같다(link 키 없음)
    assert sorted(vb.eng.st.by_kind["cadlink"]) == [a]
    assert [i for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == r["id"]] == []                              # 새 뷰에 링크가 없다
    plain = ok(vb.run("view.duplicate", {"id": V}))
    assert set(plain) == {"id", "mode", "source", "name"}


def test_1_종속_뷰는_부모_링크를_이어받고_cad_copy_to_view_로_직접_둔_링크도_함께_보인다(vb):
    """112(W2 쉰세 번째 PR)에서는 종속 뷰가 부모 링크를 이어받지 않았다. 쉰여섯 번째 PR(baseline.md 115절)이 규칙을 바꿨다: 이어받아 자기 자르기로 자른다. 직접 둔 링크는 그대로 보인다."""
    a = link(vb, text=rich())["id"]
    dep = ok(vb.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-500, -500, 3500, 2500]}))["id"]
    vb.eng.sync()
    assert [it for it in vb.eng.g.q(DR.view_drafts, dep) if it[1] == a] and vb.eng.g.q(DR.view_cad_status, dep) == ()   # 종속 뷰가 부모 링크 선(자른 것)을 그린다
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]                                                         # 종속 뷰에 직접 링크를 둔다
    assert items(vb, c) == [it[:1] + (c,) + it[2:] for it in items(vb, a)] and [it for it in vb.eng.g.q(DR.view_drafts, dep) if it[1] == c]   # 직접 둔 링크는 자르지 않고 그대로(둘 다 보인다)
    assert [it for it in vb.eng.g.q(DR.view_drafts, dep) if it[1] == a]


# ---------------------------------------------------------------- 2. 배치
def test_2_중심_맞춤은_원본_범위의_중심을_뷰_원점에_놓는다(vb):
    r = link(vb, text=rich(), align="center")
    its = items(vb, r["id"])
    assert r["align"] == "center" and r["extents_mm"] == [-3000.0, -1500.0, 3000.0, 1500.0]
    assert seg(its) == (-3000.0, -1500.0, 3000.0, -1500.0) and [it for it in its if it[0] == "circle"][0][5:] == (-1000.0, 0.0, 150.0)   # 원 반지름은 그대로
    assert set(params(vb, r["id"])) == OLD_KEYS                                                                              # 중심 맞춤만으로는 키가 늘지 않는다(align 값만 다르다)


def test_2_중심은_단위를_환산한_뒤의_범위_중심이고_보일_층과_무관하다(vb):
    src = dxf(LINE("A", (0, 0), (10, 0)), LINE("B", (0, 0), (0, 4)), header=[("$INSUNITS", 70, 1)])
    a = link(vb, "i.dxf", src, align="center")["id"]
    assert sorted(lines(items(vb, a))) == sorted([(-127.0, -50.8, 127.0, -50.8), (-127.0, -50.8, -127.0, 50.8)])
    b = link(vb, "i.dxf", None, align="center", layers=["A"])["id"]                                                           # 층을 A 만 골라도 중심은 같다(층을 껐다 켜도 도면이 움직이지 않는다)
    assert lines(items(vb, b)) == [(-127.0, -50.8, 127.0, -50.8)]
    r = rich()
    c = link(vb, "r.dxf", r, align="center", layers=["COL"])["id"]
    assert [it for it in items(vb, c) if it[0] == "circle"][0][5:7] == (-1000.0, 0.0)


def test_2_오프셋은_뷰_좌표_mm_로_마지막에_더한다(vb):
    a = link(vb, text=rich(), offset=[100, -50.25])["id"]
    assert params(vb, a)["offset"] == [100.0, -50.25] and seg(items(vb, a)) == (100.0, -50.25, 6100.0, -50.25)
    assert [it for it in items(vb, a) if it[0] == "text"][0][4:6] == (200.0, 49.75)


def test_2_회전은_맞춰진_기준점_둘레_반시계_도다(vb):
    a = link(vb, "r.dxf", rich(), rotation=90)["id"]                                                                         # internal: 도면 원점 둘레
    its = items(vb, a)
    assert seg(its) == (0.0, 0.0, 0.0, 6000.0) and [it for it in its if it[0] == "text"][0][4:6] == (-100.0, 100.0) and [it for it in its if it[0] == "text"][0][9] == 90.0   # 글 회전각도 같이 돈다
    b = link(vb, "r.dxf", None, rotation=30)["id"]
    x, y = seg(items(vb, b))[2:]
    assert (x, y) == pytest.approx((6000 * cos(radians(30)), 3000.0), abs=1e-3) and hypot(x, y) == pytest.approx(6000.0, abs=1e-3)   # 길이를 바꾸지 않는다
    c = link(vb, "r.dxf", None, align="center", rotation=90)["id"]                                                           # center: 범위 중심 둘레(= 원점)
    assert seg(items(vb, c)) == pytest.approx((1500.0, -3000.0, 1500.0, 3000.0), abs=1e-3)
    assert [it for it in items(vb, c) if it[0] == "circle"][0][5:7] == pytest.approx((0.0, -1000.0), abs=1e-3)
    d = link(vb, "r.dxf", None, align="center", rotation=90)["id"]
    assert [it for it in items(vb, d) if it[0] == "text"][0][9] == 90.0


def test_2_변환_순서는_원본_맞춤_회전_오프셋이다(vb):
    a = link(vb, "l.dxf", dxf(LINE("A", (0, 0), (6000, 0)), header=MM), align="center", rotation=90, offset=[100, 200])["id"]
    assert seg(items(vb, a), "CAD-A") == pytest.approx((100.0, -2800.0, 100.0, 3200.0), abs=1e-3)                            # 중심(3000,0) -> 원점, 90도 돌리고, 마지막에 (100,200)
    b = link(vb, "l.dxf", None, rotation=90, offset=[100, 200])["id"]
    assert seg(items(vb, b), "CAD-A") == pytest.approx((100.0, 200.0, 100.0, 6200.0), abs=1e-3)                              # 오프셋은 돌리지 않는다(뷰 좌표)


@pytest.mark.parametrize("angle", [0.0, 30.0, -45.0, 90.0])
def test_2_shared_맞춤의_회전은_도면_원점이_놓인_자리_둘레다(vb, angle):
    ok(vb.run("coords.set", {"east": 1000.0, "north": 2000.0, "north_angle": angle}))
    src = dxf(LINE("A", (1000, 2000), (2000, 2500)), TEXT("A", (1500, 2100), 250, "N", 20), header=MM)
    plain = link(vb, "s.dxf", src, align="shared")["id"]
    placed = link(vb, "s.dxf", None, align="shared", rotation=40, offset=[10, -20])["id"]
    p0, p1 = items(vb, plain), items(vb, placed)
    from dobim_core import coords as PC
    eff = PC.effective(vb.eng.st.el[PC.ID]["params"] if PC.ID in vb.eng.st.el else None)
    anchor = PC.to_internal(eff, 0.0, 0.0)[:2]                                                                               # 도면 원점이 놓인 자리
    a, b = seg(p0, "CAD-A")[:2], seg(p0, "CAD-A")[2:]
    want = [(q[0] + 10, q[1] - 20) for q in (rot(a, anchor, 40), rot(b, anchor, 40))]
    got = seg(p1, "CAD-A")
    assert (got[0], got[1]) == pytest.approx(want[0], abs=0.01) and (got[2], got[3]) == pytest.approx(want[1], abs=0.01)
    t0, t1 = next(it for it in p0 if it[0] == "text"), next(it for it in p1 if it[0] == "text")
    assert t1[9] == pytest.approx((t0[9] + 40.0) % 360.0, abs=1e-3)                                                          # 글 회전각에 회전을 더한다


def test_2_저장_형식은_정규형이다_0_이면_키가_없다(vb):
    a = link(vb, text=rich(), offset=[0.0004, -0.0], rotation=0.00001)["id"]
    assert set(params(vb, a)) == OLD_KEYS                                                                                    # 반올림하면 0 이므로 키를 두지 않는다
    b = ok(vb.run("cad.link", {"view": V, "path": "a.dxf", "offset": [-0.0, 5], "rotation": -90}))
    p = params(vb, b["id"])
    assert p["offset"] == [0.0, 5.0] and "-0.0" not in json.dumps(p) and p["rotation"] == 270.0 and b["rotation"] == 270.0   # -90 도는 270 도로 정규화
    c = link(vb, "a.dxf", None, rotation=360)["id"]
    assert "rotation" not in params(vb, c)
    d = link(vb, "a.dxf", None, rotation=1.23456789, offset=[1.23456, 2.0004])["id"]
    assert params(vb, d)["rotation"] == 1.2346 and params(vb, d)["offset"] == [1.235, 2.0]                                   # 소수 4자리·3자리
    for bad in ({"offset": [1e8, 0]}, {"offset": [1]}, {"offset": [1, 2, 3]}, {"rotation": 361}, {"rotation": -361}, {"offset": "x"}, {"rotation": "x"}):
        err(vb.run("cad.link", {"view": V, "path": "a.dxf", **bad}), "SCHEMA_INVALID")


def test_2_범위_검사는_변환한_좌표로_한다_멀리_있는_도면은_중심_맞춤으로_놓을_수_있다(vb):
    far = dxf(LINE("A", (210_000_000, 450_000_000), (210_006_000, 450_000_000)), header=MM)
    put(vb, "far.dxf", far)
    assert err(vb.run("cad.link", {"view": V, "path": "far.dxf"}))["path"] == "/align"                                      # internal 은 이전처럼 거절
    r = ok(vb.run("cad.link", {"view": V, "path": "far.dxf", "align": "center"}))                                           # 중심 맞춤은 원점 근처로 온다
    assert r["extents_mm"] == [-3000.0, 0.0, 3000.0, 0.0] and lines(items(vb, r["id"])) == [(-3000.0, 0.0, 3000.0, 0.0)]
    e = err(vb.run("cad.link", {"view": V, "path": "far.dxf", "align": "center", "offset": [9_999_000, 0]}))               # 오프셋이 상한을 밀어내면 거절
    assert e["path"] == "/align" and "상한" in e["message"]
    put(vb, "a.dxf", rich())
    a = ok(vb.run("cad.link", {"view": V, "path": "a.dxf"}))["id"]
    err(vb.run("cad.set", {"id": a, "offset": [9_999_999, 0]}))                                                             # cad.set 도 같은 검사


def test_2_링크_정의_검사는_배치_키의_정규형을_본다():
    good = {"name": "a", "view": "8" * 22, "path": "a.dxf", "sha256": "a" * 64, "bytes": 10, "unit": "mm", "align": "center", "rev": 1}
    assert CL.params_error(good) is None and CL.params_error({**good, "offset": [1.5, 0], "rotation": 12.5}) is None and CL.params_error({**good, "offset": [0, -2]}) is None
    for bad in ({"offset": [0, 0]}, {"offset": [0.0, -0.0]}, {"offset": [1]}, {"offset": [1, 2, 3]}, {"offset": ["a", 1]}, {"offset": [True, 1]}, {"offset": [1e8, 0]}, {"offset": [float("nan"), 0]},
                {"offset": (1, 2)}, {"offset": {"x": 1}}, {"rotation": 0}, {"rotation": 0.0}, {"rotation": 360}, {"rotation": -1}, {"rotation": "90"}, {"rotation": True}, {"rotation": float("inf")},
                {"rotation": 10 ** 400}, {"offset": [10 ** 400, 0]}, {"extra": 1}, {"align": "left"}):
        assert CL.params_error({**good, **bad}) is not None, bad
    old = {**good, "align": "internal"}
    assert CL.params_error(old) is None and CL.params_error({**old, "layers": ["A"]}) is None                                 # 이전 저장 형식은 그대로 받는다


# ---------------------------------------------------------------- 3. 편집·상태
def test_3_cad_set_은_배치를_바꾸고_0_으로_없앤다_주지_않은_쪽은_그대로다(vb):
    a = link(vb, text=rich())["id"]
    r = ok(vb.run("cad.set", {"id": a, "offset": [100, 200]}))
    assert r["offset"] == [100.0, 200.0] and "rotation" not in r and seg(items(vb, a)) == (100.0, 200.0, 6100.0, 200.0)
    ok(vb.run("cad.set", {"id": a, "rotation": 90}))
    assert params(vb, a)["offset"] == [100.0, 200.0] and params(vb, a)["rotation"] == 90.0 and seg(items(vb, a)) == pytest.approx((100.0, 200.0, 100.0, 6200.0), abs=1e-3)
    ok(vb.run("cad.set", {"id": a, "align": "center"}))
    assert params(vb, a)["align"] == "center" and seg(items(vb, a)) == pytest.approx(rot_line((-3000.0, -1500.0), (3000.0, -1500.0), 90, (100.0, 200.0)), abs=1e-3)
    ok(vb.run("cad.set", {"id": a, "offset": [0, 0]}))
    assert "offset" not in params(vb, a) and params(vb, a)["rotation"] == 90.0
    ok(vb.run("cad.set", {"id": a, "rotation": 0, "align": "internal"}))
    assert set(params(vb, a)) == OLD_KEYS and seg(items(vb, a)) == (0.0, 0.0, 6000.0, 0.0)                                   # 모두 지우면 이전 저장 형식 그대로
    err(vb.run("cad.set", {"id": a}), "SCHEMA_INVALID")
    err(vb.run("cad.set", {"id": a, "rotation": 400}), "SCHEMA_INVALID")


def rot_line(p, q, deg, off):
    a, b = rot(p, (0.0, 0.0), deg), rot(q, (0.0, 0.0), deg)
    return (a[0] + off[0], a[1] + off[1], b[0] + off[0], b[1] + off[1])


def test_3_cad_list_는_배치한_링크만_배치_값과_변환된_범위를_낸다(vb):
    put(vb, "a.dxf", rich())
    a = lk(vb, name="plain")["id"]
    b = lk(vb, align="center", offset=[1000, 0], rotation=90, name="placed")["id"]
    c = lk(vb, align="center", name="centered")["id"]
    env = vb.run("cad.list", {})
    rows = {x["id"]: x for x in ok(env)["items"]}
    assert set(rows[a]) == {"id", "name", "view", "path", "unit", "align", "layers", "rev", "status", "prims"}
    assert rows[b]["offset"] == [1000.0, 0.0] and rows[b]["rotation"] == 90.0 and rows[b]["align"] == "center" and rows[b]["extents_mm"] == pytest.approx([1000 - 1500.0, -3000.0, 1000 + 1500.0, 3000.0], abs=1e-3)
    assert rows[c]["extents_mm"] == [-3000.0, -1500.0, 3000.0, 1500.0] and "offset" not in rows[c]
    assert len(json.dumps(env, ensure_ascii=False).encode()) < 6000


def test_3_cad_reload_는_배치를_그대로_두고_원본이_바뀌면_중심은_새_파일을_따른다_stale_뒤에도_같은_배치(vb):
    a = link(vb, text=dxf(LINE("A", (0, 0), (6000, 0)), header=MM), align="center", rotation=90, offset=[100, 200])["id"]
    want = items(vb, a)
    assert seg(want, "CAD-A") == pytest.approx((100.0, -2800.0, 100.0, 3200.0), abs=1e-3)
    ok(vb.run("cad.reload", {"id": a}))                                                                                      # 같은 파일: 해시·rev 만 바뀐다
    assert params(vb, a)["rev"] == 2 and items(vb, a) == want
    put(vb, "a.dxf", dxf(LINE("A", (0, 0), (2000, 0)), header=MM))                                                           # 원본이 바뀌었다(stale)
    s2 = reopen(vb)
    try:
        assert s2.eng.g.q(DR.cad_state, a)[0] == "stale" and items(s2, a) == [] and params(s2, a)["rotation"] == 90.0 and params(s2, a)["offset"] == [100.0, 200.0]   # 그리지 않아도 배치는 그대로
        ok(s2.run("cad.reload", {"id": a}))
        assert seg(items(s2, a), "CAD-A") == pytest.approx((100.0, -800.0, 100.0, 1200.0), abs=1e-3)                          # 같은 회전·오프셋, 중심은 새 파일의 중심(1000,0)
        assert params(s2, a)["rotation"] == 90.0 and params(s2, a)["offset"] == [100.0, 200.0] and params(s2, a)["align"] == "center"
    finally:
        s2.close()


def test_3_되돌리기_다시하기는_배치를_그대로_되돌린다(vb):
    a = link(vb, text=rich(), align="center", rotation=30, offset=[5, 6])["id"]
    h0, w0 = hashes(vb), items(vb, a)
    ok(vb.run("cad.set", {"id": a, "rotation": 45, "offset": [0, 0]}))
    ok(vb.run("cad.reload", {"id": a}))
    h1, w1 = hashes(vb), items(vb, a)
    assert w1 != w0
    ok(vb.run("history.undo", {}))
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and items(vb, a) == w0 and params(vb, a)["rotation"] == 30.0 and params(vb, a)["offset"] == [5.0, 6.0]
    ok(vb.run("history.redo", {}))
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h1 and items(vb, a) == w1
    r = vb.run("cad.link", {"view": V, "path": "a.dxf", "align": "center", "rotation": 10, "offset": [1, 2]}, dry_run=True)
    assert r["ok"] and hashes(vb) == h1                                                                                       # dry_run 은 아무것도 남기지 않는다


def test_3_무작위_편집_뒤에도_증분_그래프는_기준_그래프와_같다(vb):
    a = link(vb, text=rich())["id"]
    rnd = random.Random(53)
    for _ in range(30):
        args = {"id": a}
        for k, gen in (("align", lambda: rnd.choice(["internal", "center"])), ("offset", lambda: [rnd.choice([0, 100, -250.5]), rnd.choice([0, 7])]),
                       ("rotation", lambda: rnd.choice([0, 15, 90, 180, 359.5])), ("unit", lambda: rnd.choice(["mm", "cm", "in"]))):
            if rnd.random() < 0.5:
                args[k] = gen()
        if len(args) == 1:
            args["rotation"] = rnd.choice([0, 33])
        r = vb.run("cad.set", args)
        if not r["ok"]:
            assert r["error"]["code"] == "CONSTRAINT"                                                                         # 범위를 넘으면 거절(상태는 그대로)
            continue
        vb.eng.sync()
        assert vb.eng.g.q(DR.cad_items, a) == ref(vb).q(DR.cad_items, a) and list(vb.eng.g.q(DR.view_drafts, V)) == items(vb, a)


# ---------------------------------------------------------------- 4. 출력
def _premade(rot_deg_unused=None):
    """link() 의 배치(center, 회전 90, 오프셋 [100, 200])를 좌표에 미리 적용한 같은 도면."""
    def m(x, y):
        return (-(y - 1500) + 100, (x - 3000) + 200)
    ln = [m(0, 0), m(6000, 0)]
    rect = [m(0, 0), m(4000, 0), m(4000, 3000), m(0, 3000)]
    c = m(2000, 1500)
    t = m(100, 100)
    return dxf(LINE("A", ln[0], ln[1]), LWP("A", rect, closed=True), CIRCLE("A", c, 150), TEXT("A", t, 250, "T", 90), header=MM)


def test_4_SVG_는_미리_변환한_도면과_같은_바이트다(vb):
    src = dxf(LINE("A", (0, 0), (6000, 0)), LWP("A", [(0, 0), (4000, 0), (4000, 3000), (0, 3000)], closed=True), CIRCLE("A", (2000, 1500), 150), TEXT("A", (100, 100), 250, "T"), header=MM)
    put(vb, "x.dxf", src)
    rid = lk(vb, "x.dxf", align="center", rotation=90, offset=[100, 200], name="x")["id"]
    _, svg1 = export(vb, "p1.svg")
    assert b"CAD-A" in svg1
    ok(vb.run("cad.unlink", {"id": rid}))
    put(vb, "y.dxf", _premade())
    ok(vb.run("cad.link", {"id": rid, "view": V, "path": "y.dxf", "name": "x"}))
    _, svg2 = export(vb, "p2.svg")
    assert svg1 == svg2                                                                                                       # 변환한 좌표로 그린다(같은 id·이름이면 바이트가 같다)
    _, d2 = export(vb, "p2.dxf")
    ok(vb.run("cad.unlink", {"id": rid}))
    lk(vb, "x.dxf", align="center", rotation=90, offset=[100, 200], name="x", id=rid)
    _, d1 = export(vb, "p1.dxf")
    assert d1 == d2                                                                                                           # DXF 출력도 같다


def test_4_장면과_집기는_변환한_좌표를_쓴다(vb):
    rid = link(vb, text=dxf(LINE("A", (0, 2000), (6000, 2000)), header=MM), rotation=90)["id"]
    sc = ok(vb.run("view.scene", {"id": V}))
    row = next(x for x in sc["items"] if x["id"] == rid)
    assert row["kind"] == "draft" and row["bb"] == pytest.approx([-2000.0, 0.0, -2000.0, 6000.0], abs=0.1)
    pk = ok(vb.run("view.pick", {"id": V, "x": -2000.0, "y": 3000.0, "tol": 50.0}))
    assert [(h["id"], h["kind"]) for h in pk["items"]] == [(rid, "draft")]
    assert ok(vb.run("view.pick", {"id": V, "x": 3000.0, "y": 2002.0, "tol": 50.0}))["items"] == []                          # 옛 자리에는 없다


def test_4_explode_는_배치한_좌표로_푼다(vb):
    src = dxf(LINE("A", (0, 0), (6000, 0)), CIRCLE("A", (1000, 0), 150), TEXT("A", (100, 100), 250, "T", 10), header=MM)
    rid = link(vb, "e.dxf", src, align="center", rotation=90, offset=[10, 20])["id"]
    want = items(vb, rid)
    ok(vb.run("cad.explode", {"id": rid}))
    ps = [params(vb, i) for i in vb.eng.st.by_kind["draft"]]
    ln = next(p for p in ps if p["shape"] == "line")
    assert [v for q in ln["pts"] for v in q] == pytest.approx(list(seg(want, "CAD-A")), abs=1e-3)
    ci = next(p for p in ps if p["shape"] == "circle")
    assert ci["pts"][0] == pytest.approx([it for it in want if it[0] == "circle"][0][5:7], abs=1e-3)
    tx = next(p for p in ps if p["shape"] == "text")
    assert tx["a0"] == pytest.approx([it for it in want if it[0] == "text"][0][9], abs=1e-3) and tx["a0"] == pytest.approx(100.0, abs=1e-3)


# ---------------------------------------------------------------- 5. 저장·IFC·정의 검사
def test_5_저장하고_다시_열어도_배치가_이어진다(vb):
    a = link(vb, text=rich(), align="center", rotation=33.5, offset=[12.5, -7])["id"]
    want, h = items(vb, a), hashes(vb)
    s2 = reopen(vb)
    try:
        assert hashes(s2) == h and items(s2, a) == want and params(s2, a)["rotation"] == 33.5 and ok(s2.run("model.validate", {}))["errors"] == 0
    finally:
        s2.close()


def test_5_IFC_왕복은_배치를_정의로_되살리고_해시와_바이트가_같다_가장_큰_정의도_상한_안이다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        (tmp_path / "a.dxf").write_text(rich(), encoding="utf-8", newline="")
        ko = sorted("층" * 238 + f"{i:02d}" for i in range(11))                                                                  # 한글 층 이름 11개(정의 텍스트에서 글자당 6자: 상한 안에서 가장 큰 쪽)
        (tmp_path / "ko.dxf").write_text(dxf(*[LINE(n, (0, i), (10, i)) for i, n in enumerate(ko)], header=MM), encoding="utf-8", newline="")
        asc = sorted(f"L{i:03d}" + "x" * 95 for i in range(100))                                                               # ASCII 층 이름 100개(12,000자 안)
        (tmp_path / "asc.dxf").write_text(dxf(*[LINE(n, (0, i), (10, i)) for i, n in enumerate(asc)], header=MM), encoding="utf-8", newline="")
        a = ok(b.run("cad.link", {"view": V, "path": "a.dxf", "align": "center", "rotation": 90, "offset": [100, 200]}))["id"]
        k = ok(b.run("cad.link", {"view": V, "path": "ko.dxf", "layers": ko, "rotation": 12.5, "offset": [-5, 5]}))["id"]
        s = ok(b.run("cad.link", {"view": V, "path": "asc.dxf", "layers": asc, "align": "center", "rotation": 1, "offset": [1, 1]}))["id"]
        h = b.hashes()
        out = b.export("t.ifc")
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {x: v for x, v in b.hashes("imp.dobim").items() if x != "rev"} == {x: v for x, v in h.items() if x != "rev"}
        for e in (a, k, s):
            assert b.run("element.get", {"id": e}, project="imp.dobim")["result"]["params"] == b.run("element.get", {"id": e})["result"]["params"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes() and ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        f = ifcopenshell.open(str(out))
        assert _ifc_errors(f) == []                                                                                           # IFC4 검증 오류 0
        defs = _defs(f, "cadlink")
        assert sorted(defs) == sorted([a, k, s]) and defs[a]["params"]["offset"] == [100.0, 200.0] and defs[a]["params"]["rotation"] == 90.0 and defs[a]["params"]["align"] == "center"
        assert all(len(VD.def_text(e, {"kind": "cadlink", "family_id": "cad.link", "params": defs[e]["params"]})) <= VD.MAX_DEF_CHARS for e in defs)
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []                                    # IFC2X3 검증 오류 0
        e, e0 = b.env.engine("imp.dobim"), b.env.engine("p.dobim")                                                           # 가져온 프로젝트에서도 같이 그린다
        e.sync()
        e0.sync()
        for x in (a, k, s):
            assert e.g.q(DR.cad_items, x) == e0.g.q(DR.cad_items, x) and e.g.q(DR.cad_items, x)
    finally:
        b.close()


def test_5_가장_큰_정의_한글_층_이름이_IFC_정의_상한을_넘으면_만들지_않는다(vb):
    many = sorted("층" * 238 + f"{i:02d}" for i in range(12))
    put(vb, "big.dxf", dxf(*[LINE(n, (0, i), (10, i)) for i, n in enumerate(many)], header=MM))
    e = err(vb.run("cad.link", {"view": V, "path": "big.dxf", "layers": many}))                                                # 12,000자 안이지만 IFC 정의 텍스트로는 상한을 넘는다(이전에는 만들어졌으나 IFC 로 되살릴 수 없었다)
    assert "IFC 정의 텍스트 상한" in e["message"]
    lid = ok(vb.run("cad.link", {"view": V, "path": "big.dxf", "layers": many[:11], "offset": [1, 2], "rotation": 3}))["id"]   # 11개까지는 된다(배치 값을 더해도)
    assert len(VD.def_text(lid, vb.eng.st.el[lid])) <= VD.MAX_DEF_CHARS
    ok(vb.run("cad.set", {"id": lid, "offset": [-1234567.891, 7654321.123], "rotation": 359.9999}))                            # 값이 가장 긴 배치도 상한 안
    assert len(VD.def_text(lid, vb.eng.st.el[lid])) <= VD.MAX_DEF_CHARS
    full = {**vb.eng.st.el[lid]["params"], "layers": many[:11]}
    assert len(VD.def_text(lid, {"kind": "cadlink", "family_id": "cad.link", "params": full})) - len(json.dumps(full, sort_keys=True, ensure_ascii=True, separators=(",", ":"))) <= VD.MAX_DEF_CHARS - CL.DEF_ESC_MAX   # 감싸개 여유가 맞다


def test_5_변조하거나_올바르지_않은_배치_정의는_되살리지_않는다():
    eid = "9" * 22
    good = {"name": "a", "view": "8" * 22, "path": "sub/a.dxf", "sha256": "a" * 64, "bytes": 10, "unit": "mm", "align": "center", "rev": 1, "offset": [1.5, -2.0], "rotation": 45.5}

    def parse(p):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": "cadlink", "family_id": "cad.link", "params": p}))
    assert parse(good)["params"] == good
    old = {k: v for k, v in good.items() if k not in ("offset", "rotation")}
    assert parse({**old, "align": "internal"})["params"]["align"] == "internal"                                               # 이전 정의 그대로 읽는다
    for bad in ({**good, "offset": [0, 0]}, {**good, "offset": [1]}, {**good, "offset": "a"}, {**good, "offset": [1e9, 0]}, {**good, "rotation": 0}, {**good, "rotation": 360}, {**good, "rotation": -5},
                {**good, "rotation": "1"}, {**good, "align": "centre"}):
        with pytest.raises(ValueError):
            parse(bad)
    t = VD.def_text(eid, {"kind": "cadlink", "family_id": "cad.link", "params": good})
    with pytest.raises(ValueError):
        VD.parse_def(eid, t.replace('"rotation":45.5', '"rotation":46.5'))                                                   # 변조(check 불일치)
    assert K.row_params_error("cadlink", good) is None


# ---------------------------------------------------------------- 6. 뷰 복제 with_links·cad.copy_to_view
def test_6_상세_복제_with_links_는_링크를_배치까지_복사한다(vb):
    a = link(vb, text=rich(), align="center", rotation=90, offset=[100, 200], layers=["COL", "WALL"], name="배치")["id"]
    ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [10, 10]]}))
    h0 = hashes(vb)
    r = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "with_links": True, "name": "링크 상세"}))
    assert r["copied"] == {"dim": 0, "tag": 0, "draft": 1, "link": 1}
    new = [i for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == r["id"]]
    assert len(new) == 1 and new[0] != a and vb.eng.st.out[("annot_of", new[0])] == [r["id"]]
    assert {**params(vb, new[0]), "view": V} == params(vb, a)                                                                 # 뷰만 다르고 경로·해시·층·배치는 그대로
    assert [it[:1] + it[2:] for it in items(vb, new[0])] == [it[:1] + it[2:] for it in items(vb, a)] and params(vb, a)["view"] == V
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and sorted(vb.eng.st.by_kind["cadlink"]) == [a]
    ok(vb.run("history.redo", {}))
    assert len(vb.eng.st.by_kind["cadlink"]) == 2 and ok(vb.run("model.validate", {}))["errors"] == 0


def test_6_with_links_는_상세_복제에만_쓰고_링크가_없으면_0개다(vb):
    for mode, extra in (("plain", {}), ("dependent", {"crop": [0, 0, 100, 100]})):
        err(vb.run("view.duplicate", {"id": V, "mode": mode, "with_links": True, **extra}), "SCHEMA_INVALID")
    err(vb.run("view.duplicate", {"id": V, "with_links": True}), "SCHEMA_INVALID")
    r = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "with_links": True}))
    assert r["copied"] == {"dim": 0, "tag": 0, "draft": 0, "link": 0}
    link(vb, text=rich())
    r = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "with_links": False}))                                      # 명시적으로 끄면 이전과 같다
    assert "link" not in r["copied"] and not [i for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == r["id"]]


def test_6_with_callouts_와_함께_콜아웃_뷰의_링크도_복사한다(vb):
    a = link(vb, text=rich())["id"]
    c = ok(vb.run("view.callout", {"id": F.VC1, "parent": V, "rect": [0, 0, 500, 500], "name": "C1"}))["id"]
    b = ok(vb.run("cad.link", {"view": c, "path": "a.dxf", "offset": [5, 5]}))["id"]
    r = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "with_callouts": True, "with_links": True}))
    assert r["copied"]["callout"] == 1 and r["copied"]["link"] == 2
    views = {params(vb, i)["view"] for i in vb.eng.st.by_kind["cadlink"]}
    assert len(views) == 4 and {V, c} < views
    cc = next(v for v in vb.eng.st.by_kind["view"] if params(vb, v).get("parent") == r["id"])
    assert [params(vb, i) for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == cc][0]["offset"] == [5.0, 5.0]
    r2 = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "with_callouts": True}))                                  # with_links 없이는 콜아웃 뷰의 링크도 복사하지 않는다(이전과 같다)
    assert "link" not in r2["copied"] and len(vb.eng.st.by_kind["cadlink"]) == 4 and a and b


def test_6_뷰별_32개_상한은_복사에도_적용하고_넘으면_아무것도_만들지_않는다(vb):
    put(vb, "a.dxf", dxf(LINE("A", (0, 0), (1, 1)), header=MM))
    ok(vb.run("view.drafting", {"id": F.VD1, "name": "상세"}))
    src = [ok(vb.run("cad.link", {"view": V, "path": "a.dxf", "name": f"L{i}"}))["id"] for i in range(CL.LINKS_PER_VIEW)]
    for _ in range(CL.LINKS_PER_VIEW - 1):
        ok(vb.run("cad.link", {"view": F.VD1, "path": "a.dxf"}))
    ok(vb.run("cad.copy_to_view", {"id": src[0], "view": F.VD1}))                                                             # 32번째
    h = hashes(vb)
    assert "32개" in err(vb.run("cad.copy_to_view", {"id": src[1], "view": F.VD1}))["message"] and hashes(vb) == h
    d = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "with_links": True}))                                       # 새 뷰는 비어 있어 32개 모두 복사된다
    assert d["copied"]["link"] == CL.LINKS_PER_VIEW

def test_6_cad_copy_to_view_는_링크를_다른_뷰로_복사한다(vb):
    a = link(vb, text=rich(), align="center", rotation=15, offset=[3, 4], layers=["WALL"])["id"]
    ok(vb.run("view.create", {"id": F.V2, "name": "A-A 단면", "type": "section", "p1": [3000, -2000], "p2": [3000, 6000]}))
    h0 = hashes(vb)
    r = ok(vb.run("cad.copy_to_view", {"id": a, "view": F.V2}))
    n = r["id"]
    assert r["source"] == a and r["view"] == F.V2 and n != a and {**params(vb, n), "view": V} == params(vb, a) and params(vb, a)["view"] == V
    assert vb.eng.st.out[("annot_of", n)] == [F.V2] and items(vb, n)
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == {k: v for k, v in hashes(vb).items()} and n in vb.eng.st.el                                         # 같은 id 로 다시 된다(로그에 새 id 가 적힌다)
    n2 = ok(vb.run("cad.copy_to_view", {"id": a, "view": F.V2, "new_id": "7" * 22}))["id"]
    assert n2 == "7" * 22
    err(vb.run("cad.copy_to_view", {"id": a, "view": F.V2, "new_id": "7" * 22}))                                              # 이미 있는 id
    assert "이미" in err(vb.run("cad.copy_to_view", {"id": a, "view": V}))["message"]                                          # 같은 뷰
    err(vb.run("cad.copy_to_view", {"id": F.W1, "view": F.V2}))                                                               # 링크가 아님
    err(vb.run("cad.copy_to_view", {"id": a, "view": F.W1}), "NOT_FOUND")                                                     # 뷰가 아님
    err(vb.run("cad.copy_to_view", {"id": a, "view": "9" * 22}), "NOT_FOUND")
    sh = link(vb, "s.dxf", dxf(LINE("A", (0, 0), (1, 1)), header=MM), align="shared")["id"]
    assert err(vb.run("cad.copy_to_view", {"id": sh, "view": F.V2}))["path"] == "/align"                                      # shared 는 평면·배치도 뷰로만


def test_6_원본이_바뀌었어도_링크_기록은_복사하고_경고한다(vb):
    a = link(vb, text=rich())["id"]
    other = ok(vb.run("view.duplicate", {"id": V, "name": "사본뷰"}))["id"]
    (vb.path.parent / "a.dxf").write_text(dxf(LINE("A", (0, 0), (1, 1)), header=MM), encoding="utf-8")
    s2 = reopen(vb)
    try:
        r = s2.run("cad.copy_to_view", {"id": a, "view": other})
        assert r["ok"] and any("stale" in w for w in r["warnings"]) and items(s2, r["result"]["id"]) == []
    finally:
        s2.close()

def test_6_종속_뷰가_부모_링크를_이어받는다는_규칙을_고정한다_분리하면_링크를_복사한다(vb):
    """112 에서는 '이어받지 않는다'를 고정했고 detach 의 복사 수는 {dim, tag, draft} 뿐이었다. 쉰여섯 번째 PR(baseline.md 115절)에서 규칙을 바꿨다."""
    a = link(vb, text=rich())["id"]
    dep = ok(vb.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-500, -500, 3500, 2500]}))["id"]
    vb.eng.sync()
    assert any(it[1] == a for it in vb.eng.g.q(DR.view_drafts, dep))
    det = ok(vb.run("view.dependent.detach", {"id": dep}))                                                                    # 분리하면 이어받던 링크를 복사한다
    assert det["copied"] == {"dim": 0, "tag": 0, "draft": 0, "link": 1}
