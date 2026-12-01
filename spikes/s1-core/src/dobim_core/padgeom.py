# SPDX-License-Identifier: MPL-2.0
"""건물 패드 순수 기하 (W2 서른다섯 번째 PR, ARC-42).

건물 패드는 슬래브(use=pad)다: 경계 다각형 + 레벨 + 윗면 높이 오프셋(top_offset) + 두께(윗면에서 수직 아래). 호스트 지형(대지의 지반 표고점)이 있으면
패드 경계 안에서 지형 면이 패드 윗면으로 바뀐다. 지형 원본(표고점)은 건드리지 않고 파생으로만 계산한다(패드를 지우면 지형이 원래대로).

규약(모든 길이 mm, 높이는 모델 절대 높이):
  - 원지형 z0(x, y) = 지반 표고점의 거리 제곱 역가중 평균(도면의 대지 단면 지반선과 같은 식, drawing.terrain_z). 표고점이 없으면 0.
  - 패드 윗면 zp(x, y) = a x + b y + c (경사 화살표가 없으면 (0, 0, 레벨 높이 + top_offset)).
  - 패드가 덮는 곳 = 경계 안(경계 위 포함)이면서 구멍(개구) 안쪽이 아닌 곳. 거기서 변경된 지형 높이 = zp, 그 밖은 z0.
  - 절토 = 패드가 덮는 곳에서 max(z0 - zp, 0)의 면적분, 성토 = max(zp - z0, 0)의 면적분. 순 = 절토 - 성토(양수 = 흙을 덜어낸 순 반출).
수치 적분: x 를 경계·구멍 꼭짓점 x 좌표로 쪼갠 띠로 나누고(띠마다 균등 분할), 각 띠 가운데에서 y 방향 안쪽 구간(짝홀 규칙)을 구해 구간마다 중점 구적한다.
경계 넓이는 이 방식으로 정확하다(변이 띠 안에서 선형이라 중점이 정확). 높이 차가 선형(평면 지형)이면 부호가 바뀌지 않는 띠에서는 정확하고, 바뀌는 띠의 오차는 띠 폭 제곱에 비례한다.
순수 함수만 두고 그래프·ifcopenshell 을 import 하지 않는다. 사칙연산과 정렬만 써서 같은 입력은 같은 값이다(결정적).
"""
from __future__ import annotations

from math import ceil

NX_DEFAULT = 32          # x 방향 균등 분할 총 개수(꼭짓점 사이 간격이 큰 곳 위주로 배분)
NY_DEFAULT = 32          # y 방향 한 구간 안 분할 수의 기준(구간 길이 / (전체 y 폭 / NY))
CELL_MAX = 160           # 한 구간의 y 분할 상한(구간이 길어도 한 띠에서 이만큼만)
HOLE_EPS = 1e-9


def terrain_idw(pts, x: float, y: float) -> float:
    """원지형 높이: 지반 표고점 [[x,y,z],...] 의 거리 제곱 역가중 평균(점 위면 그 점의 z). 표고점이 없으면 0. drawing.terrain_z 와 같은 식이다."""
    if not pts:
        return 0.0
    num = den = 0.0
    for px, py, pz in pts:
        d2 = (px - x) * (px - x) + (py - y) * (py - y)
        if d2 < 1e-6:
            return pz
        w = 1.0 / d2
        num += w * pz
        den += w
    return num / den


def _pip(pt, poly) -> int:
    """점이 다각형 안(1)·경계 위(0)·밖(-1). kinds.point_in_polygon 과 같은 규칙(여기서 다시 두어 순환 import 를 피한다)."""
    x, y = pt
    n = len(poly)
    inside = False
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        cr = (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])
        if cr == 0 and min(a[0], b[0]) <= x <= max(a[0], b[0]) and min(a[1], b[1]) <= y <= max(a[1], b[1]):
            return 0
        if (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]):
            inside = not inside
    return 1 if inside else -1


def covers(boundary, holes, x: float, y: float) -> bool:
    """패드가 (x, y) 를 덮는가: 경계 안(경계 위 포함)이고 어느 구멍의 엄밀한 안쪽도 아니다."""
    if _pip((x, y), boundary) < 0:
        return False
    return not any(_pip((x, y), h) > 0 for h in holes)


def plane_z(plane, x: float, y: float) -> float:
    a, b, c = plane
    return a * x + b * y + c


def ground_z(pts, pads, x: float, y: float) -> float:
    """패드를 반영한 지형 높이. pads = ((경계, 구멍들, 윗면 평면), ...)(서로 겹치지 않는다). 패드가 덮으면 패드 윗면, 아니면 원지형."""
    for boundary, holes, plane in pads:
        if covers(boundary, holes, x, y):
            return plane_z(plane, x, y)
    return terrain_idw(pts, x, y)


def ring_area2(pts) -> float:
    n = len(pts)
    return sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))


def net_area(boundary, holes) -> float:
    """패드가 덮는 평면 넓이 mm²(구멍을 뺀 값)."""
    return abs(ring_area2(boundary)) / 2.0 - sum(abs(ring_area2(h)) / 2.0 for h in holes)


def centroid(boundary):
    """경계 다각형의 면적 무게중심. 넓이 0 이면 꼭짓점 평균."""
    a2 = ring_area2(boundary)
    n = len(boundary)
    if abs(a2) < 1e-9:
        return (sum(p[0] for p in boundary) / n, sum(p[1] for p in boundary) / n)
    cx = cy = 0.0
    for i in range(n):
        p, q = boundary[i], boundary[(i + 1) % n]
        cr = p[0] * q[1] - q[0] * p[1]
        cx += (p[0] + q[0]) * cr
        cy += (p[1] + q[1]) * cr
    return (cx / (3.0 * a2), cy / (3.0 * a2))


def _columns(xs, span_x: float, nx: int):
    """꼭짓점 x 좌표로 나눈 간격마다 균등 분할한 띠: [(가운데 x, 폭), ...]. 간격이 넓을수록 더 잘게 나눈다(전체 nx 개 안팎)."""
    out = []
    step = span_x / nx if span_x > 0 else 1.0
    for x0, x1 in zip(xs, xs[1:]):
        w = x1 - x0
        if w <= HOLE_EPS:
            continue
        n = max(1, ceil(w / step - 1e-12))
        for k in range(n):
            out.append((x0 + w * (k + 0.5) / n, w / n))
    return out


def _intervals(rings, xc: float):
    """수직선 x = xc 가 고리들 안쪽에서 지나는 y 구간(짝홀 규칙): [(y0, y1), ...]. 고리 꼭짓점 x 가 아닌 xc 라 접선 퇴화가 없다."""
    ys = []
    for r in rings:
        n = len(r)
        for i in range(n):
            a, b = r[i], r[(i + 1) % n]
            if (a[0] < xc) != (b[0] < xc):
                ys.append(a[1] + (xc - a[0]) * (b[1] - a[1]) / (b[0] - a[0]))
    ys.sort()
    return [(ys[i], ys[i + 1]) for i in range(0, len(ys) - 1, 2)]


def cut_fill(boundary, holes, plane, ground, nx: int = NX_DEFAULT, ny: int = NY_DEFAULT):
    """패드 한 장의 (덮는 넓이 mm², 절토 mm³, 성토 mm³).
    ground(x, y) = 원지형 높이 함수. plane = (a, b, c) 패드 윗면 절대 평면. 구멍은 덮는 넓이·절토·성토에서 빠진다."""
    rings = [boundary, *holes]
    xs = sorted({q[0] for r in rings for q in r})
    ys_all = [q[1] for q in boundary]
    span_x = xs[-1] - xs[0]
    span_y = max(ys_all) - min(ys_all)
    ystep = span_y / ny if span_y > 0 else 1.0
    area = cut = fill = 0.0
    a, b, c = plane
    for xc, w in _columns(xs, span_x, nx):
        for y0, y1 in _intervals(rings, xc):
            h = y1 - y0
            if h <= HOLE_EPS:
                continue
            m = min(CELL_MAX, max(2, ceil(h / ystep - 1e-12)))
            dy = h / m
            area += h * w
            for j in range(m):
                y = y0 + dy * (j + 0.5)
                d = ground(xc, y) - (a * xc + b * y + c)
                if d > 0.0:
                    cut += d * dy * w
                else:
                    fill -= d * dy * w
    return (area, cut, fill)


def _seg_hits(a, b, c, d):
    """선분 ab 위에서 선분 cd 와 만나는 매개변수 t (0~1) 목록(평행·공선은 제외)."""
    rx, ry = b[0] - a[0], b[1] - a[1]
    sx, sy = d[0] - c[0], d[1] - c[1]
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return ()
    qx, qy = c[0] - a[0], c[1] - a[1]
    t = (qx * sy - qy * sx) / den
    u = (qx * ry - qy * rx) / den
    return (t,) if 0.0 < t < 1.0 and 0.0 <= u <= 1.0 else ()


def clip_outside(seg, holes):
    """선분 (x0, y0, x1, y1) 에서 구멍(엄밀한 안쪽) 안을 뺀 조각들: [(x0, y0, x1, y1), ...]. 해치가 구멍을 가로지르지 않게 한다."""
    a, b = (seg[0], seg[1]), (seg[2], seg[3])
    ts = {0.0, 1.0}
    for h in holes:
        n = len(h)
        for i in range(n):
            ts.update(_seg_hits(a, b, h[i], h[(i + 1) % n]))
    ts = sorted(ts)
    out = []
    for t0, t1 in zip(ts, ts[1:]):
        if t1 - t0 < 1e-12:
            continue
        tm = (t0 + t1) / 2.0
        m = (a[0] + (b[0] - a[0]) * tm, a[1] + (b[1] - a[1]) * tm)
        if any(_pip(m, h) > 0 for h in holes):
            continue
        out.append((a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0, a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1))
    return out


def _proper_cross(a, b, c, d) -> bool:
    """선분 ab 와 cd 가 서로의 안쪽에서 엇갈려 만나는가(끝점 접촉·공선 겹침은 제외)."""
    def o(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 0) - (v < 0)
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def polys_overlap(p, q) -> bool:
    """두 단순 다각형의 안쪽이 겹치는가(변이 맞닿기만 하면 겹치지 않는다). 변이 엇갈리거나, 한쪽 꼭짓점·변 중점이 다른 쪽의 엄밀한 안쪽이거나, 두 다각형이 같으면 참이다."""
    n, m = len(p), len(q)
    for i in range(n):
        for j in range(m):
            if _proper_cross(p[i], p[(i + 1) % n], q[j], q[(j + 1) % m]):
                return True

    def inner(a, b):
        for k in range(len(a)):
            u, v = a[k], a[(k + 1) % len(a)]
            if _pip(u, b) > 0 or _pip(((u[0] + v[0]) / 2.0, (u[1] + v[1]) / 2.0), b) > 0:
                return True
        return False
    if inner(p, q) or inner(q, p):
        return True
    sp, sq = {(x, y) for x, y in p}, {(x, y) for x, y in q}
    return sp == sq
