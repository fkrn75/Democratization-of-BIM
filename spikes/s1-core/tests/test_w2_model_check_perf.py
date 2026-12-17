# SPDX-License-Identifier: MPL-2.0
"""W2 아흔한 번째 PR(model.check 속도, baseline.md 150절): 응답은 바이트까지 그대로이고 열린 공간 경계(space_open)만 빨라졌다.

5만 요소 합성 모델에서 model.check 가 main 에서도 약 53초 걸렸고(#165 측정) 그 가운데 열린 공간 경계가 93% 였다(공간 x 변 x 같은 레벨 벽 전부를 훑었다: 8,650만 회).
레벨마다 선분을 한 번만 모아 격자 색인(commands_check._SegGrid)에 넣고, 경계 변마다 가까운 선분만 이전과 같은 판정(평행·거리·위상·옵션)에 건다.
이 시험은 "응답이 이전과 같다"를 보인다:
1. 경계 사례(고정 기대값): 허용치 경계의 틈·평행 각 0.5도 근처·두께/2 + tol 거리·끝이 겹치는 벽·같은 선 위 먼 벽·다른 레벨·분리선·짧은 변·위상·옵션
2. 옛 구현(아래 _space_open_ref: 이전 commands_check._space_open 그대로)과 새 구현의 응답이 같다: 무작위 모델 여럿 x 여러 인자(항목·레벨·tol·옵션·위상·뷰·쪽 나누기)
3. 격자 색인: 덮을 수 있는 선분은 후보에서 빠지지 않는다(무작위 선분·변) / 후보가 전체의 일부다 / 긴 선분·넓은 변의 대체 경로
build_random 은 tools 의 교차 프로세스 비교(main 과 브랜치의 응답 바이트 비교)도 쓴다. 합성 데이터만 쓴다."""
import itertools
import json
import random
from math import atan2, cos, floor, hypot, pi, radians, sin, tan

import pytest

import kit
from dobim_core import commands_check as CC
from dobim_core import fixture as F
from dobim_core import limits
from dobim_core import regions as RG

LVA, LVB, LVC = F.LV1, F.LV2, kit.mkid("3", 3)
P0, P1, P2 = "기존", "신설", "추후"
SET, OA, OB = "배치", "A안", "B안"
RECT = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]


# ---------------------------------------------------------------- 옛 구현(이전 commands_check._space_open 그대로)
def _space_open_ref(ctx, spaces, walls, tol, conflict=None, apart=None):
    st = ctx.st
    by_lv: dict = {}
    for w in walls:
        by_lv.setdefault(CC._lv(ctx, w), []).append(w)
    seps_lv: dict = {}
    for e in sorted(st.by_kind.get("spacesep", ())):
        pts = st.el[e]["params"]["pts"]
        seps_lv.setdefault(CC._lv(ctx, e), []).extend((e, [a[0], a[1], b[0], b[1]]) for a, b in zip(pts, pts[1:]))
    out = []
    for s in spaces:
        cand = by_lv.get(CC._lv(ctx, s), [])
        if conflict is not None:
            cand = [w for w in cand if not conflict(s, w)]
        segs = [(*CC._seg(st.el[w]["params"]), st.el[w]["params"]["thickness"] / 2.0, w) for w in cand]
        if seps_lv:
            segs += [(*ln, 0.0, e) for e, ln in seps_lv.get(CC._lv(ctx, s), ()) if conflict is None or not conflict(s, e)]
        pts = st.el[s]["params"]["boundary"]
        worst = 0.0
        for i in range(len(pts)):
            (ax, ay), (bx, by_) = pts[i][:2], pts[(i + 1) % len(pts)][:2]
            n = hypot(bx - ax, by_ - ay)
            if n <= tol:
                continue
            ux, uy = (bx - ax) / n, (by_ - ay) / n
            cover = []
            for x0, y0, x1, y1, half, wid in segs:
                lw = hypot(x1 - x0, y1 - y0)
                if lw <= 0 or abs(ux * (y1 - y0) - uy * (x1 - x0)) / lw > sin(CC.ANG_TOL):
                    continue
                reach = half + tol
                if max(abs(-uy * (x0 - ax) + ux * (y0 - ay)), abs(-uy * (x1 - ax) + ux * (y1 - ay))) > reach:
                    continue
                if apart is not None and apart(s, wid):
                    continue
                s0, s1 = sorted((ux * (x0 - ax) + uy * (y0 - ay), ux * (x1 - ax) + uy * (y1 - ay)))
                cover.append((s0 - tol, s1 + tol))
            cover.sort()
            pos, gap = 0.0, 0.0
            for s0, s1 in cover:
                if s0 > pos:
                    gap = max(gap, min(s0, n) - pos)
                pos = max(pos, s1)
                if pos >= n:
                    break
            gap = max(gap, n - pos)
            worst = max(worst, gap)
        if worst > tol:
            out.append(([s], f"경계가 벽으로 닫히지 않았다(가장 긴 틈 {worst:.0f}mm)"))
    return out


def ok(r):
    assert r["ok"], r
    return r["result"]


def resp(s, args):
    """응답 전체(오류 포함)를 JSON 문자열로: 바이트까지 견준다."""
    return json.dumps(s.run("model.check", args), sort_keys=True, ensure_ascii=False)


def both(s, mp, args):
    """새 구현과 옛 구현의 응답(JSON 문자열)."""
    new = resp(s, args)
    with mp.context() as m:
        m.setattr(CC, "_space_open", _space_open_ref)
        m.setattr(RG, "_split_points", _split_points_ref)   # 영역 찾기(space_unenclosed·space_stale)도 이전 구현
        old = resp(s, args)
    return new, old


def base_model(path, walls=(), spaces=(), seps=(), thick=200.0, boundary=RECT):
    """1F 레벨 하나, 공간 하나(boundary), 벽 목록 [(축선, 두께 또는 None)]."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LVA, "name": "1F", "elevation": 0}))
    for i, w in enumerate(walls):
        ax, th = (w, thick) if isinstance(w[0], (int, float)) else w
        ok(s.run("wall.create", {"id": kit.mkid("1", 100 + i), "level": LVA, "axis": list(ax), "thickness": th or thick, "height": 3000}))
    if boundary:
        ok(s.run("space.create", {"id": kit.mkid("6", 1), "level": LVA, "boundary": boundary, "name": "R1"}))
    for i, pts in enumerate(seps):
        ok(s.run("spacesep.create", {"id": kit.mkid("7", 1 + i), "level": LVA, "pts": pts}))
    return s


SIDES = [[6000, 0, 6000, 4000], [6000, 4000, 0, 4000], [0, 4000, 0, 0]]   # 아래 변을 뺀 세 변은 늘 닫혀 있다


def open_gap(s, **kw):
    """space_open 항목만: 열린 공간의 가장 긴 틈 mm(메시지에서) 또는 None(닫힘)."""
    r = ok(s.run("model.check", {"checks": ["space_open"], **kw}))
    if not r["items"]:
        return None
    assert len(r["items"]) == 1
    msg = r["items"][0]["msg"]
    return int(msg.split("틈 ")[1].split("mm")[0])


_SEQ = itertools.count()


def bottom_case(tmp_path, mp, bottom, tol=10.0, thick=200.0, **kw):
    """아래 변(0,0)-(6000,0) 의 덮개를 bottom 벽들로만 정하고 나머지 세 변은 닫은 모델. 새·옛 응답이 같음을 보이고 틈을 돌려준다."""
    s = base_model(tmp_path / f"b{next(_SEQ)}.dobim", walls=SIDES + list(bottom), thick=thick)
    new, old = both(s, mp, {"checks": ["space_open"], "tol": tol, **kw})
    assert new == old
    g = open_gap(s, tol=tol, **kw)
    s.close()
    return g


# ---------------------------------------------------------------- 1. 경계 사례(고정 기대값)
def test_1_닫힌_경계는_문제가_없다(tmp_path, monkeypatch):
    assert bottom_case(tmp_path, monkeypatch, [[0, 0, 6000, 0]]) is None


@pytest.mark.parametrize("end,gap", [(5990.0, None), (5980.0, None), (5979.0, 11), (5970.0, 20), (6000.0, None), (3000.0, 2990)])
def test_1_끝의_틈은_tol_넘을_때만_열린_경계다(tmp_path, monkeypatch, end, gap):
    """덮개는 벽 양 끝에 tol 씩 더해 보고 남은 틈이 tol 이하면 닫힌 것이다: 벽 끝에서 20mm 모자라면 닫힘, 21mm 모자라면 열림(틈 11mm)."""
    assert bottom_case(tmp_path, monkeypatch, [[0, 0, end, 0]]) == gap


def test_1_두_벽_사이_틈은_양쪽_tol_을_합쳐_본다(tmp_path, monkeypatch):
    assert bottom_case(tmp_path, monkeypatch, [[0, 0, 2990, 0], [3010, 0, 6000, 0]]) is None          # 사이 20mm = 2 x tol: 이어진다
    assert bottom_case(tmp_path, monkeypatch, [[0, 0, 2990, 0], [3011, 0, 6000, 0]]) is None          # 21mm 틈이어도 덮개 사이 1mm <= tol
    assert bottom_case(tmp_path, monkeypatch, [[0, 0, 2990, 0], [3050, 0, 6000, 0]]) == 40            # 덮개 사이 40mm > tol


@pytest.mark.parametrize("off,gap", [(110.0, None), (110.5, 6000), (-110.0, None), (-111.0, 6000), (0.0, None)])
def test_1_변_직선에서_두께_반_더하기_tol_안의_벽만_덮는다(tmp_path, monkeypatch, off, gap):
    """두께 200 -> 두께/2 + tol = 110mm. 벽 축선이 변의 직선에서 110mm 안이면 덮고 넘으면 못 덮는다(양쪽)."""
    assert bottom_case(tmp_path, monkeypatch, [[0, off, 6000, off]]) == gap


@pytest.mark.parametrize("deg,gap", [(0.0, None), (0.3, None), (0.49, None), (0.499, None), (0.501, 6000), (0.8, 6000), (-0.49, None), (-0.501, 6000), (90.0, 6000)])
def test_1_평행은_0점5도_안이다(tmp_path, monkeypatch, deg, gap):
    """각 판정은 sin(0.5도) 이하. 6000mm 벽이 0.5도 기울면 끝이 52mm 벗어나 두께 안(110)에 든다: 각만이 가른다."""
    x = 6000.0 * cos(radians(deg))
    y = 6000.0 * sin(radians(deg))
    # 벽 축선 [0,0] -> [x,y]. 90도는 세로 벽(덮지 못한다)
    assert bottom_case(tmp_path, monkeypatch, [[0, 0, round(x, 6), round(y, 6)]]) == gap


def test_1_같은_선_위의_먼_벽과_변_밖으로_넘친_벽(tmp_path, monkeypatch):
    far = [[7000, 0, 9000, 0], [-3000, 0, -500, 0]]                                                  # 같은 선이지만 변 밖: 덮지 못한다
    assert bottom_case(tmp_path, monkeypatch, far) == 6000
    assert bottom_case(tmp_path, monkeypatch, far + [[-5000, 0, 11000, 0]]) is None                  # 변을 넘어 덮는 벽은 닫는다
    assert bottom_case(tmp_path, monkeypatch, far + [[-5000, 0, 2000, 0], [1995, 0, 11000, 0]]) is None


def test_1_두께마다_도달_거리가_다르다(tmp_path, monkeypatch):
    s = base_model(tmp_path / "a.dobim", walls=SIDES + [([0, 160, 6000, 160], 300.0)])              # 두께 300 -> 160 안: 덮는다
    assert open_gap(s) is None
    s.close()
    s = base_model(tmp_path / "b.dobim", walls=SIDES + [([0, 161, 6000, 161], 300.0)])
    assert open_gap(s) == 6000
    s.close()


def test_1_tol_인자는_도달_거리와_틈에_함께_걸린다(tmp_path, monkeypatch):
    assert bottom_case(tmp_path, monkeypatch, [[0, 150, 6000, 150]], tol=10.0) == 6000
    assert bottom_case(tmp_path, monkeypatch, [[0, 150, 6000, 150]], tol=50.0) is None                # 도달 100 + 50 = 150
    assert bottom_case(tmp_path, monkeypatch, [[0, 0, 5000, 0]], tol=1000.0) is None                  # 틈 1000 이하
    assert bottom_case(tmp_path, monkeypatch, [[0, 0, 4000, 0]], tol=0.1) == 2000                     # 끝 틈 6000 - 4000 - 0.1 = 1999.9 -> 반올림 2000


def test_1_다른_레벨의_벽은_덮지_못한다(tmp_path, monkeypatch):
    s = base_model(tmp_path / "a.dobim", walls=SIDES)
    ok(s.run("level.create", {"id": LVB, "name": "2F", "elevation": 3300}))
    ok(s.run("wall.create", {"id": kit.mkid("1", 900), "level": LVB, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}))
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) == 6000
    s.close()


def test_1_분리선은_두께_0_벽으로_덮는다(tmp_path, monkeypatch):
    s = base_model(tmp_path / "a.dobim", walls=SIDES + [[3000, 0, 6000, 0]], seps=[[[0, 0], [3000, 0]]])
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) is None
    s.close()
    s = base_model(tmp_path / "b.dobim", walls=SIDES + [[3000, 0, 6000, 0]], seps=[[[0, 0], [2900, 0]]])   # 분리선이 모자란다: 덮개 끝 2910 과 벽 덮개 시작 2990 사이 80mm
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) == 80
    s.close()
    s = base_model(tmp_path / "c.dobim", walls=SIDES + [[3000, 0, 6000, 0]], seps=[[[0, 20], [3000, 20]]])   # 두께 0: 도달은 tol(10)뿐
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) == 2990
    s.close()


def test_1_짧은_변은_건너뛰고_다각형_변도_본다(tmp_path, monkeypatch):
    poly = [[0, 0], [6000, 0], [6000, 4000], [3005, 4000], [3000, 4000], [0, 4000]]                  # 5mm 짧은 변(tol 이하)이 낀 다각형
    s = base_model(tmp_path / "a.dobim", walls=[[0, 0, 6000, 0], [6000, 0, 6000, 4000], [6000, 4000, 0, 4000], [0, 4000, 0, 0]], boundary=poly)
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) is None
    s.close()
    diag = [[0, 0], [4000, 0], [0, 3000]]                                                           # 빗변(5000mm, 기울어 있다)
    s = base_model(tmp_path / "b.dobim", walls=[[0, 0, 4000, 0], [0, 0, 0, 3000]], boundary=diag)
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) == 5000
    ok(s.run("wall.create", {"id": kit.mkid("1", 7), "level": LVA, "axis": [4000, 0, 0, 3000], "thickness": 200, "height": 3000}))
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) is None
    s.close()


def test_1_곡선_벽과_공간_없는_모델(tmp_path, monkeypatch):
    s = base_model(tmp_path / "a.dobim", walls=SIDES)
    ok(s.run("wall.arc", {"id": kit.mkid("1", 8), "level": LVA, "points": [[0, 0], [3000, 300], [6000, 0]], "thickness": 200, "height": 3000}))
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old                                                                               # 곡선 벽은 호의 현(axis)으로 판정한다(이전과 같다)
    s.close()
    s = base_model(tmp_path / "b.dobim", walls=SIDES, boundary=None)
    r = ok(s.run("model.check", {"checks": ["space_open"]}))
    assert r["counts"] == {"space_open": 0} and r["items"] == []
    s.close()


def test_1_위상_철거_벽은_경계를_닫지_못한다(tmp_path, monkeypatch):
    """신설 공간 아래 변의 벽이 신설에서 철거되면 그 벽은 이 공간과 함께 남지 않아 닫지 못한다(분리선 포함)."""
    s = base_model(tmp_path / "a.dobim", walls=SIDES + [[0, 0, 6000, 0]])
    wb, sp = kit.mkid("1", 103), kit.mkid("6", 1)
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.set", {"ids": [sp], "created": P1}))
    ok(s.run("phase.set", {"ids": [wb], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [kit.mkid("1", 100), kit.mkid("1", 101), kit.mkid("1", 102)], "clear": True}))
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) == 6000
    new, old = both(s, monkeypatch, {"checks": ["space_open"], "phase": P0})                          # 기존 끝: 신설 공간은 남지 않아 점검에서 빠진다
    assert new == old
    s.close()


def test_1_옵션이_갈린_벽은_경계를_닫지_못한다(tmp_path, monkeypatch):
    s = base_model(tmp_path / "a.dobim", walls=SIDES + [[0, 0, 6000, 0]])
    wb, sp = kit.mkid("1", 103), kit.mkid("6", 1)
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    ok(s.run("dopt.assign", {"ids": [sp], "set": SET, "option": OA}))
    ok(s.run("dopt.assign", {"ids": [wb], "set": SET, "option": OB}))
    for args in ({"checks": ["space_open"]}, {"checks": ["space_open"], "options": "all"}, {"checks": ["space_open"], "options": {SET: OA}}):
        new, old = both(s, monkeypatch, args)
        assert new == old
    assert open_gap(s, options="all") == 6000                                                       # 다른 옵션 벽: 함께 있을 수 없어 닫지 못한다
    ok(s.run("dopt.assign", {"ids": [wb], "set": SET, "option": OA}))
    assert open_gap(s, options="all") is None
    s.close()


# ---------------------------------------------------------------- 2. 무작위 모델: 옛 구현·새 구현의 응답이 같다
def build_random(path, seed):
    """무작위 합성 모델(결정적): 방 격자 + 허용치·각·두께 경계의 벽 어긋남 + 겹침·중복·짧은 벽·곡선·문·공간(여러 모양·중복)·분리선·위상·옵션·뷰.
    명령이 거절되면(예: 분리선 끝이 벽에 닿지 않음) 건너뛴다(같은 시드면 어느 구현에서도 같은 모델이다)."""
    rng = random.Random(seed)
    dfx = 1.0 if seed < 100 else 0.12   # 결함 비율: 100 이상 시드는 거의 깨끗한 모델(영역 찾기가 방을 찾도록)
    s = kit.Session(path)
    n = {"1": 0, "2": 0, "6": 0, "7": 0}

    def nid(p):
        n[p] += 1
        return kit.mkid(p, n[p] + 10 * seed)

    def run(name, args):
        return s.run(name, args)

    run("level.create", {"id": LVA, "name": "1F", "elevation": 0})
    run("level.create", {"id": LVB, "name": "2F", "elevation": 3300})
    lvs = [LVA, LVB]
    if rng.random() < 0.3 * dfx:
        run("level.create", {"id": LVC, "name": "3F", "elevation": 6600})
        lvs.append(LVC)
    walls, spaces, seps, doors = [], [], [], []
    cw, ch = rng.choice([3000, 4000, 6000]), rng.choice([3000, 5000])
    for lv in lvs:
        g = rng.choice([1, 2, 3])
        for r in range(g):
            for c in range(g):
                x0, y0 = c * cw, r * ch
                rect = [[x0, y0], [x0 + cw, y0], [x0 + cw, y0 + ch], [x0, y0 + ch]]
                if rng.random() < 0.7:
                    j = rng.choice([0, 0, 0, 1, 6, 12, 40])
                    rect = [[x + rng.choice([-j, 0, j]), y + rng.choice([-j, 0, j])] for x, y in rect]
                if rng.random() < 0.15 * dfx:   # L 자·짧은 변이 낀 다각형
                    rect = rect[:2] + [[x0 + cw, y0 + ch / 2], [x0 + cw / 2, y0 + ch / 2], [x0 + cw / 2, y0 + ch], [x0, y0 + ch]]
                if rng.random() < 0.07 * dfx:
                    rect = rect[:3] + [[rect[2][0] - rng.choice([3, 9, 10, 11]), rect[2][1]]] + rect[3:]
                sid = nid("6")
                if run("space.create", {"id": sid, "level": lv, "boundary": rect, "name": f"R{sid[-4:]}"})["ok"]:
                    spaces.append(sid)
                    if rng.random() < 0.08 * dfx:   # 같은 자리의 중복 공간
                        sid2 = nid("6")
                        if run("space.create", {"id": sid2, "level": lv, "boundary": rect, "name": f"R{sid2[-4:]}"})["ok"]:
                            spaces.append(sid2)
        # 방 가장자리 벽(격자선마다)
        segs = []
        for r in range(g + 1):
            for c in range(g):
                segs.append(([c * cw, r * ch], [(c + 1) * cw, r * ch]))
        for c in range(g + 1):
            for r in range(g):
                segs.append(([c * cw, r * ch], [c * cw, (r + 1) * ch]))
        for p, q in segs:
            if rng.random() < 0.1 * dfx:
                continue   # 벽이 없는 변(열린 경계)
            th = rng.choice([100, 150, 200, 250])
            half = th / 2.0
            ux, uy = q[0] - p[0], q[1] - p[1]
            ln = hypot(ux, uy)
            ux, uy = ux / ln, uy / ln
            a0, a1 = 0.0, ln
            if rng.random() < 0.3 * dfx:
                a0 = rng.choice([0, 3, 9.9, 10, 10.1, 25, 400, 1500])
            if rng.random() < 0.3 * dfx:
                a1 = ln - rng.choice([0, 3, 9.9, 10, 10.1, 25, 400, 1500])
            off = rng.choice([0, 0, 0, 2, 9, half + 10 - 0.2, half + 10, half + 10 + 0.3, 60]) * rng.choice([-1, 1]) if rng.random() < 0.3 * dfx else 0.0
            tilt = rng.choice([0.3, 0.49, 0.5, 0.51, 0.8]) if rng.random() < 0.15 * dfx else 0.0
            x0, y0 = p[0] + ux * a0 - uy * off, p[1] + uy * a0 + ux * off
            x1, y1 = p[0] + ux * a1 - uy * off, p[1] + uy * a1 + ux * off
            if tilt:
                d = (a1 - a0) * tan(radians(tilt))
                x1, y1 = x1 - uy * d, y1 + ux * d
            if hypot(x1 - x0, y1 - y0) < 1.0:
                continue
            wid = nid("1")
            args = {"id": wid, "level": lv, "axis": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)], "thickness": th, "height": 3000}
            if rng.random() < 0.05 * dfx:
                args["base_offset"] = rng.choice([3300, 4000, -4000])
            if run("wall.create", args)["ok"]:
                walls.append((wid, lv, args["axis"]))
                if rng.random() < 0.15 * dfx:   # 같은 자리의 이름만 다른 벽(중복·겹침)
                    wd = nid("1")
                    if run("wall.create", {**args, "id": wd, "name": f"W{wd[-4:]}"})["ok"]:
                        walls.append((wd, lv, args["axis"]))
                if rng.random() < 0.15 * dfx:   # 평행하게 어긋난 겹침 벽
                    wo = nid("1")
                    dd = rng.choice([0.0, 4.0, 10.0, 12.0, 60.0])
                    sh = rng.choice([0.0, 30.0, 500.0])
                    ax = [args["axis"][0] - uy * dd + ux * sh, args["axis"][1] + ux * dd + uy * sh, args["axis"][2] - uy * dd, args["axis"][3] + ux * dd]
                    if run("wall.create", {**args, "id": wo, "axis": [round(v, 4) for v in ax]})["ok"]:
                        walls.append((wo, lv, ax))
                if rng.random() < 0.3 and hypot(x1 - x0, y1 - y0) > 1500:
                    did = nid("2")
                    if run("door.place", {"id": did, "host": wid, "offset": rng.choice([800, 1000, 1200]), "width": 900, "height": 2100})["ok"]:
                        doors.append(did)
                        if rng.random() < 0.2:
                            did2 = nid("2")
                            if run("door.place", {"id": did2, "host": wid, "offset": 1000, "width": 900, "height": 2100})["ok"]:
                                doors.append(did2)
        for _ in range(rng.choice([0, 1, 2])):   # 짧은 벽·곡선 벽
            wid = nid("1")
            x, y = rng.randrange(0, 3 * cw), rng.randrange(0, 3 * ch)
            ln = rng.choice([5.0, 9.9, 10.0, 10.1, 30.0, 1000.0])
            if run("wall.create", {"id": wid, "level": lv, "axis": [x, y, x + ln, y], "thickness": 200, "height": 3000})["ok"]:
                walls.append((wid, lv, [x, y, x + ln, y]))
        if rng.random() < 0.4:
            wid = nid("1")
            if run("wall.arc", {"id": wid, "level": lv, "points": [[0, 0], [cw / 2, rng.choice([200, 600])], [cw, 0]], "thickness": 200, "height": 3000})["ok"]:
                walls.append((wid, lv, [0, 0, cw, 0]))
        for _ in range(rng.choice([0, 1, 2])):   # 실 분리선
            sid = nid("7")
            x = rng.choice([0, cw])
            y = rng.choice([0, ch])
            if run("spacesep.create", {"id": sid, "level": lv, "pts": [[x, y], [x + rng.choice([cw / 2, cw]), y]]})["ok"]:
                seps.append(sid)
    if rng.random() < 0.6 * dfx:   # 위상(요소를 만든 뒤에 더한다: 새 요소가 마지막 위상 표시를 받지 않게)
        run("phase.rename", {"name": "신설", "new_name": P0})
        run("phase.add", {"name": P1})
        run("phase.add", {"name": P2})
        pool = [w[0] for w in walls] + spaces + seps
        for e in rng.sample(pool, min(len(pool), max(1, len(pool) // 4))):
            kind = rng.choice(["created", "demolished", "both"])
            if kind == "created":
                run("phase.set", {"ids": [e], "created": rng.choice([P1, P2])})
            elif kind == "demolished":
                run("phase.set", {"ids": [e], "demolished": rng.choice([P1, P2])})
            else:
                run("phase.set", {"ids": [e], "created": P1, "demolished": P2})
    if rng.random() < 0.5 * dfx:   # 디자인 옵션
        run("dopt.set.add", {"name": SET, "options": [OA, OB]})
        pool = [w[0] for w in walls] + spaces
        for e in rng.sample(pool, min(len(pool), max(1, len(pool) // 4))):
            run("dopt.assign", {"ids": [e], "set": SET, "option": rng.choice([OA, OB])})
    vid = kit.mkid("4", 5)
    if run("view.create", {"id": vid, "name": "1F 평면", "type": "plan", "level": LVA, "cut_height": 1200})["ok"]:
        if rng.random() < 0.5:
            run("view.phase.set", {"id": vid, "phase": rng.choice([P0, P1, P2])})
        if rng.random() < 0.5:
            run("view.dopt.set", {"id": vid, "set": SET, "option": rng.choice([OA, OB])})
    return s, vid


def arg_combos(vid):
    """점검 인자 조합: 항목·레벨·tol·옵션·위상·뷰·쪽 나누기. 위상·옵션이 없는 모델에서는 오류 응답도 같아야 한다."""
    every = ["short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open"]
    return [
        {}, {"checks": ["space_open"]}, {"checks": ["space_open"], "tol": 0.1}, {"checks": ["space_open"], "tol": 5}, {"checks": ["space_open"], "tol": 25},
        {"checks": ["space_open"], "tol": 1000}, {"checks": every}, {"level": LVA}, {"level": LVB, "checks": ["space_open", "overlap_wall", "duplicate"]},
        {"checks": ["space_open"], "options": "all"}, {"checks": ["space_open"], "options": {SET: OA}}, {"options": "all"},
        {"checks": ["space_open"], "phase": P0}, {"checks": ["space_open"], "phase": P1}, {"phase": P2}, {"checks": ["space_open"], "view": vid}, {"view": vid},
        {"checks": ["space_open"], "limit": 2}, {"checks": ["space_open"], "limit": 2, "cursor": limits.enc_cursor(2)}, {"limit": 3, "cursor": limits.enc_cursor(1)},
    ]


SEEDS = list(range(1, 13)) + list(range(100, 108))   # 100 이상은 결함이 적은 모델: 영역 찾기가 방을 찾아 space.from_walls 로 출처 표식이 있는 공간을 만들 수 있다


@pytest.mark.parametrize("seed", SEEDS)
def test_2_무작위_모델에서_새_구현의_응답이_옛_구현과_바이트까지_같다(tmp_path, monkeypatch, seed):
    s, vid = build_random(tmp_path / "r.dobim", seed)
    for phase_of_work in (0, 1):   # 0: 만든 그대로, 1: 모든 레벨에 space.from_walls 로 출처 표식이 있는 공간을 더한 뒤(space_unenclosed·space_stale·space_redundant 가 켜진다)
        if phase_of_work:
            for lv in sorted(s.eng.st.by_kind.get("level", ())):
                s.run("space.from_walls", {"level": lv, "all": True})
            s.eng.sync()
        for args in arg_combos(vid) + [{"checks": ["space_unenclosed", "space_redundant", "space_stale", "space_open"], "limit": 1000}]:
            new, old = both(s, monkeypatch, args)
            assert new == old, (seed, phase_of_work, args)
    s.close()


def test_2_깨끗한_모델은_영역을_찾아_출처_표식이_있는_공간을_만든다(tmp_path):
    """영역 찾기 경로가 시험에서 실제로 돈다: 결함이 적은 모델에서 space.from_walls 가 공간을 만들고, 그 공간이 space_* 점검에 든다."""
    made = checked = 0
    for seed in range(100, 108):
        s, _ = build_random(tmp_path / f"c{seed}.dobim", seed)
        for lv in sorted(s.eng.st.by_kind.get("level", ())):
            r = s.run("space.from_walls", {"level": lv, "all": True})
            made += len(r["result"]["created"]) if r["ok"] else 0
        s.eng.sync()
        r = ok(s.run("model.check", {"checks": ["space_unenclosed", "space_redundant", "space_stale"], "limit": 1}))
        checked += len(r["counts"])
        s.close()
    assert made >= 8 and checked == 24, (made, checked)


def test_2_무작위_모델이_열린_경계를_충분히_만든다(tmp_path):
    """시험이 의미 있으려면 모델이 열린 경계·겹침·중복을 실제로 만들어야 한다(모든 응답이 비면 같음이 아무것도 보이지 않는다)."""
    tot = {"space_open": 0, "overlap_wall": 0, "duplicate": 0, "short_wall": 0, "off_level": 0}
    for seed in range(1, 13):
        s, _ = build_random(tmp_path / f"r{seed}.dobim", seed)
        r = ok(s.run("model.check", {"checks": ["space_open", "overlap_wall", "duplicate", "short_wall", "off_level"], "limit": 1}))
        for k in tot:
            tot[k] += r["counts"][k]
        s.close()
    assert all(v > 0 for v in tot.values()), tot
    assert tot["space_open"] >= 10, tot


# ---------------------------------------------------------------- 3. 격자 색인
def _passes(seg, ax, ay, bx, by_, tol):
    """이전 판정 그대로: 평행·거리를 통과하고 변 위 투영 구간이 (-tol, n + tol) 와 겹쳐 틈 계산에 영향을 줄 수 있는 선분인가."""
    x0, y0, x1, y1, half, _wid, lw = seg
    n = hypot(bx - ax, by_ - ay)
    ux, uy = (bx - ax) / n, (by_ - ay) / n
    if abs(ux * (y1 - y0) - uy * (x1 - x0)) / lw > CC.SIN_ANG_TOL:
        return False
    if max(abs(-uy * (x0 - ax) + ux * (y0 - ay)), abs(-uy * (x1 - ax) + ux * (y1 - ay))) > half + tol:
        return False
    s0, s1 = sorted((ux * (x0 - ax) + uy * (y0 - ay), ux * (x1 - ax) + uy * (y1 - ay)))
    return s1 + tol > 0 and s0 - tol < n


def _rand_segs(rng, k, span):
    segs = []
    for i in range(k):
        x0, y0 = rng.uniform(0, span), rng.uniform(0, span)
        if rng.random() < 0.5:   # 축 평행(거의)
            ln = rng.choice([50.0, 500.0, 3000.0, 20000.0])
            x1, y1 = (x0 + ln, y0 + rng.choice([0.0, 0.5, 20.0])) if rng.random() < 0.5 else (x0 + rng.choice([0.0, 0.5, 20.0]), y0 + ln)
        else:
            x1, y1 = rng.uniform(0, span), rng.uniform(0, span)
        lw = hypot(x1 - x0, y1 - y0)
        if lw > 0:
            segs.append((x0, y0, x1, y1, rng.choice([0.0, 50.0, 100.0, 150.0]), i, lw))
    return segs


@pytest.mark.parametrize("seed", range(6))
def test_3_격자는_덮을_수_있는_선분을_빼지_않는다(seed):
    rng = random.Random(seed)
    tol = rng.choice([0.1, 10.0, 50.0, 1000.0])
    segs = _rand_segs(rng, 300, 30000.0)
    grid = CC._SegGrid(segs, tol)
    for _ in range(300):
        ax, ay = rng.uniform(-2000, 32000), rng.uniform(-2000, 32000)
        if rng.random() < 0.7:   # 변이 선분과 거의 평행하거나 선분 위에 놓인 경우를 자주 만든다
            sg = rng.choice(segs)
            ax, ay = sg[0] + rng.choice([-1, 0, 1]) * rng.choice([0, 5, sg[4] + tol, sg[4] + tol + 0.5]), sg[1] + rng.uniform(-300, 300) * rng.choice([0, 1])
            bx, by_ = ax + (sg[2] - sg[0]) * rng.choice([0.2, 1.0, -0.5]), ay + (sg[3] - sg[1]) * rng.choice([0.2, 1.0, -0.5])
        else:
            bx, by_ = ax + rng.uniform(-9000, 9000), ay + rng.uniform(-9000, 9000)
        if hypot(bx - ax, by_ - ay) <= tol:
            continue
        near = {sg[5] for sg in grid.near(ax, ay, bx, by_)}
        for sg in segs:
            if _passes(sg, ax, ay, bx, by_, tol):
                assert sg[5] in near, (seed, sg, (ax, ay, bx, by_))


def test_3_후보는_전체의_일부다():
    """32 x 32 방 격자의 한 레벨(벽 2112개): 변 하나의 후보는 수십 개다(이전: 2112개 전부)."""
    cw, ch, g = 6000.0, 5000.0, 32
    segs = []
    for r in range(g + 1):
        for c in range(g):
            segs.append((c * cw, r * ch, (c + 1) * cw, r * ch, 100.0, len(segs), cw))
    for c in range(g + 1):
        for r in range(g):
            segs.append((c * cw, r * ch, c * cw, (r + 1) * ch, 100.0, len(segs), ch))
    assert len(segs) == 2112
    grid = CC._SegGrid(segs, 10.0)
    sizes = [len(grid.near(c * cw, r * ch, (c + 1) * cw, r * ch)) for r in (0, 10, 32) for c in (0, 15, 31)]
    assert max(sizes) <= 80, sizes
    sizes = [len(grid.near(c * cw, r * ch, c * cw, (r + 1) * ch)) for r in (0, 15, 31) for c in (0, 10, 32)]
    assert max(sizes) <= 80, sizes


def test_3_긴_선분과_넓은_변은_대체_경로로_본다():
    """한 선분이 칸을 너무 많이 걸치면(GRID_WALL_CELLS) 격자에 넣지 않고 늘 후보로, 변이 칸을 너무 많이 훑으면(GRID_QUERY_CELLS) 전부를 후보로 본다. 둘 다 덮을 수 있는 선분을 빼지 않는다."""
    small = [(i * 100.0, 0.0, i * 100.0 + 50.0, 0.0, 10.0, i, 50.0) for i in range(200)]
    long_diag = (0.0, 0.0, 19000.0, 19000.0, 100.0, 900, hypot(19000.0, 19000.0))
    grid = CC._SegGrid(small + [long_diag], 10.0)
    assert 200 in grid.big or len(grid.big) >= 1                                                    # 긴 대각 선분은 격자 밖(늘 후보)
    near = {sg[5] for sg in grid.near(0.0, 0.0, 400.0, 0.0)}
    assert 900 in near and {0, 1, 2, 3} <= near
    wide = grid.near(-1e7, -1e7, 1e7, 1e7)                                                          # 칸 수 상한을 넘는 변: 전부
    assert len(wide) == len(small) + 1
    assert CC._SegGrid([], 10.0).near(0, 0, 100, 0) == []                                          # 선분이 없는 레벨


def test_3_격자는_벽이_없는_공간도_처리한다(tmp_path, monkeypatch):
    s = base_model(tmp_path / "a.dobim", walls=[])
    new, old = both(s, monkeypatch, {"checks": ["space_open"]})
    assert new == old and open_gap(s) == 6000
    s.close()


# ---------------------------------------------------------------- 4. 영역 찾기(regions.find_faces)의 선분 쌍 후보(같은 모듈을 쓰는 space.from_walls·space.rebound·model.check 의 space_*)
def _split_points_ref(segs):
    """이전 regions._split_points 그대로(모든 쌍)."""
    n = len(segs)
    cuts = [[0.0, 1.0] for _ in range(n)]
    for i in range(n):
        (ax, ay), (bx, by) = segs[i][0], segs[i][1]
        dx, dy = bx - ax, by - ay
        for j in range(i + 1, n):
            (cx, cy), (ex, ey) = segs[j][0], segs[j][1]
            fx, fy = ex - cx, ey - cy
            den = dx * fy - dy * fx
            li, lj = hypot(dx, dy), hypot(fx, fy)
            if abs(den) > 1e-9 * li * lj:
                t = ((cx - ax) * fy - (cy - ay) * fx) / den
                u = ((cx - ax) * dy - (cy - ay) * dx) / den
                ti, tj = RG.SNAP / li, RG.SNAP / lj
                if -ti <= t <= 1 + ti and -tj <= u <= 1 + tj:
                    cuts[i].append(min(1.0, max(0.0, t)))
                    cuts[j].append(min(1.0, max(0.0, u)))
            else:
                for (px, py), owner, ox, oy, qx, qy in (((cx, cy), i, ax, ay, bx, by), ((ex, ey), i, ax, ay, bx, by)):
                    t = ((px - ox) * dx + (py - oy) * dy) / (li * li)
                    if -RG.SNAP / li <= t <= 1 + RG.SNAP / li and abs((px - ox) * dy - (py - oy) * dx) / li <= RG.SNAP:
                        cuts[i].append(min(1.0, max(0.0, t)))
                for (px, py), owner, ox, oy in (((ax, ay), j, cx, cy), ((bx, by), j, cx, cy)):
                    t = ((px - ox) * fx + (py - oy) * fy) / (lj * lj)
                    if -RG.SNAP / lj <= t <= 1 + RG.SNAP / lj and abs((px - ox) * fy - (py - oy) * fx) / lj <= RG.SNAP:
                        cuts[j].append(min(1.0, max(0.0, t)))
    return cuts


def _rand_wall_segs(rng, n):
    """영역 찾기용 무작위 선분 [(시작, 끝, 키, 두께)]: 방 격자 + 어긋남·T 접합·공선 겹침·거의 평행·SNAP 근처 틈·긴 대각선·중복."""
    segs = []
    g = rng.choice([2, 3, 5, 8])
    cw, ch = rng.choice([3000.0, 6000.0]), rng.choice([2500.0, 5000.0])
    for r in range(g + 1):
        for c in range(g):
            if rng.random() < 0.9:
                segs.append([(c * cw, r * ch), ((c + 1) * cw, r * ch)])
    for c in range(g + 1):
        for r in range(g):
            if rng.random() < 0.9:
                segs.append([(c * cw, r * ch), (c * cw, (r + 1) * ch)])
    for _ in range(n):
        k = rng.random()
        x, y = rng.uniform(0, g * cw), rng.uniform(0, g * ch)
        if k < 0.25:   # 공선 겹침·이음(같은 줄 위의 선분 조각)
            base = rng.choice(segs)
            (ax, ay), (bx, by) = base
            t0, t1 = sorted((rng.uniform(-0.2, 1.2), rng.uniform(-0.2, 1.2)))
            segs.append([(ax + (bx - ax) * t0, ay + (by - ay) * t0), (ax + (bx - ax) * t1, ay + (by - ay) * t1)])
        elif k < 0.45:   # SNAP(1mm) 근처로 어긋난 접합
            base = rng.choice(segs)
            (ax, ay), (bx, by) = base
            e = rng.choice([0.4, 0.9, 1.0, 1.1, 2.5])
            segs.append([(ax, ay + e), (ax + rng.choice([-1, 1]) * rng.uniform(300, 2000), ay + e + rng.choice([0, 0, 1.5]))])
        elif k < 0.6:   # 거의 평행(1e-9 근처 포함)
            base = rng.choice(segs)
            (ax, ay), (bx, by) = base
            tilt = rng.choice([1e-10, 1e-9, 2e-9, 1e-7, 1e-4])
            segs.append([(ax, ay + rng.choice([0.0, 0.5, 3.0])), (bx, by + (bx - ax) * tilt)])
        elif k < 0.75:   # 긴 대각선
            segs.append([(x, y), (rng.uniform(0, g * cw), rng.uniform(0, g * ch))])
        elif k < 0.85:   # 아주 짧은 선분(SNAP 근처 길이)
            segs.append([(x, y), (x + rng.choice([0.8, 1.0, 1.2, 5.0]), y)])
        else:
            segs.append(rng.choice(segs))   # 중복
    return [(a, b, f"w{i:04d}", rng.choice([100.0, 200.0])) for i, (a, b) in enumerate(segs)]


@pytest.mark.parametrize("seed", range(10))
def test_4_선분_쌍_후보를_좁혀도_자르는_점이_같다(seed):
    rng = random.Random(seed)
    segs = _rand_wall_segs(rng, rng.choice([0, 20, 150]))
    segs = [s for s in segs if hypot(s[1][0] - s[0][0], s[1][1] - s[0][1]) > RG.SNAP]   # find_faces 가 거르는 짧은 선분은 뺀다
    old, new = _split_points_ref(segs), RG._split_points(segs)
    assert [sorted(set(c)) for c in new] == [sorted(set(c)) for c in old]


@pytest.mark.parametrize("seed", range(10))
def test_4_영역_결과가_이전과_같다(seed, monkeypatch):
    rng = random.Random(100 + seed)
    segs = _rand_wall_segs(rng, rng.choice([0, 30, 120]))
    walls = [(k, a, b, th) for a, b, k, th in segs]
    for islands in (False, True):
        new = RG.find_faces(walls, islands=islands)
        with monkeypatch.context() as m:
            m.setattr(RG, "_split_points", _split_points_ref)
            old = RG.find_faces(walls, islands=islands)
        assert json.dumps(new, sort_keys=True) == json.dumps(old, sort_keys=True)
    assert len(new) >= 0


def test_4_작은_입력은_모든_쌍을_보고_큰_입력은_후보만_본다():
    rng = random.Random(7)
    small = _rand_wall_segs(rng, 0)[:RG.PAIR_ALL - 1]
    assert len(small) < RG.PAIR_ALL
    cw, ch, g = 6000.0, 5000.0, 32   # 32 x 32 방 격자의 한 레벨(벽 2112개)
    segs = [((c * cw, r * ch), ((c + 1) * cw, r * ch), f"h{r}_{c}", 200.0) for r in range(g + 1) for c in range(g)]
    segs += [((c * cw, r * ch), (c * cw, (r + 1) * ch), f"v{r}_{c}", 200.0) for c in range(g + 1) for r in range(g)]
    cand = RG._pair_candidates(segs)
    assert len(cand) == len(segs)
    assert sum(len(c) for c in cand) < len(segs) * 60 // 2, sum(len(c) for c in cand)   # 이전: 2112 x 2111 / 2 = 223만 쌍
    assert all(all(j > i for j in c) for i, c in enumerate(cand))


def test_4_긴_선분은_늘_후보다():
    rng = random.Random(3)
    segs = _rand_wall_segs(rng, 0)
    segs.append(((-50000.0, -50000.0), (80000.0, 90000.0), "zlong", 200.0))
    n = len(segs)
    cand = RG._pair_candidates([(a, b, k, th) for a, b, k, th in segs])
    assert all((n - 1) in cand[i] for i in range(n - 1))                                      # 긴 대각선은 어느 선분의 후보에도 든다
    old, new = _split_points_ref(segs), RG._split_points(segs)
    assert [sorted(set(c)) for c in new] == [sorted(set(c)) for c in old]
