# SPDX-License-Identifier: MPL-2.0
"""벽에서 만든 공간(실)의 경계를 다시 계산하는 데 쓰는 순수 평면 기하 (W2 일흔네 번째 PR, baseline.md 133절).

space.from_walls 가 만든 공간은 경계 다각형을 저장한 요소라 벽을 옮기거나 지워도 그대로 남는다(132.10). 이 모듈은 다시 계산(space.rebound)과 점검(model.check 의
space_unenclosed·space_redundant)이 함께 쓰는 순수 함수만 둔다: 기준점 고르기, 점이 든 영역 찾기(격자 색인), 겹침 판정, 면적.
ifcopenshell·엔진·ctx 를 가져오지 않는다(입력은 좌표 목록, 출력은 값).
"""
from __future__ import annotations

from math import floor

from dobim_core.kinds import polygon_area2
from dobim_core.regions import point_in

SEED_KEY = "src_walls"   # kinds.SPACE_SRC_KEY 와 같다(행 params 의 출처 표식)
SEED_ROWS = (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8, 0.1, 0.9)   # 무게중심이 방 밖·구멍 안일 때 수평 현을 긋는 높이(경계 상자 높이의 비율, 가운데부터)


def _centroid(poly):
    a2 = polygon_area2(poly)
    n = len(poly)
    if abs(a2) < 1e-9:
        return sum(p[0] for p in poly) / n, sum(p[1] for p in poly) / n
    cx = cy = 0.0
    for i in range(n):
        x0, y0 = poly[i][0], poly[i][1]
        x1, y1 = poly[(i + 1) % n][0], poly[(i + 1) % n][1]
        w = x0 * y1 - x1 * y0
        cx += (x0 + x1) * w
        cy += (y0 + y1) * w
    return cx / (3.0 * a2), cy / (3.0 * a2)


def inside(poly, holes, pt) -> bool:
    """점이 다각형 안이고 섬 구멍 밖인가."""
    return point_in(poly, pt) and not any(point_in(h, pt) for h in holes)


def interior_point(poly, holes=()):
    """다각형(섬 구멍 제외) 안쪽의 결정적인 점 [x, y](소수 3자리). 무게중심이 영역 안이면 그 점(직사각형이면 한가운데), 아니면(오목한 방·구멍 안) 경계 상자의
    가운데 높이부터 수평 현을 그어 영역 안에서 가장 긴 구간의 가운데를 쓴다. 입력 순서·시작점과 무관하다. 영역이 퇴화해 못 찾으면 무게중심을 돌려준다."""
    cx, cy = _centroid(poly)
    if inside(poly, holes, (cx, cy)):
        return [round(cx, 3), round(cy, 3)]
    ys = [p[1] for p in poly]
    lo, hi = min(ys), max(ys)
    rings = [poly, *holes]
    for t in SEED_ROWS:
        y = lo + (hi - lo) * t
        xs = []
        for r in rings:
            n = len(r)
            for i in range(n):
                a, b = r[i], r[(i + 1) % n]
                if (a[1] > y) != (b[1] > y):
                    xs.append(a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]))
        xs.sort()
        best = None
        for x0, x1 in zip(xs[0::2], xs[1::2]):   # 짝수 번째 교점부터 홀수 번째 교점까지가 영역 안(경계와 구멍을 함께 센다)
            if best is None or x1 - x0 > best[1] - best[0]:
                best = (x0, x1)
        if best is not None and best[1] - best[0] > 1e-6:
            p = ((best[0] + best[1]) / 2.0, y)
            if inside(poly, holes, p):
                return [round(p[0], 3), round(p[1], 3)]
    return [round(cx, 3), round(cy, 3)]


def area_m2(poly, holes=()) -> float:
    """다각형 면적 - 섬 구멍 면적(㎡)."""
    a = abs(polygon_area2(poly)) - sum(abs(polygon_area2(h)) for h in holes)
    return a / 2.0 / 1e6


def bbox(poly):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


class Grid:
    """다각형 목록의 격자 색인: 점이 든 후보만 돌려준다. 칸 크기는 경계 상자 크기의 중앙값이고 아주 큰 다각형은 모든 질의의 후보다.
    항목은 (키, 다각형) 쌍이고 같은 입력이면 후보 순서도 같다(입력 순서)."""
    BIG = 64   # 한 다각형이 걸치는 칸이 이보다 많으면 칸마다 넣지 않고 늘 후보로 둔다

    def __init__(self, items):
        self.items = list(items)
        self.boxes = [bbox(p) for _k, p in self.items]
        sizes = sorted(max(b[2] - b[0], b[3] - b[1]) for b in self.boxes)
        self.cell = max(500.0, sizes[len(sizes) // 2] if sizes else 500.0)
        self.cells: dict = {}
        self.big: list = []
        for i, b in enumerate(self.boxes):
            x0, x1 = floor(b[0] / self.cell), floor(b[2] / self.cell)
            y0, y1 = floor(b[1] / self.cell), floor(b[3] / self.cell)
            if (x1 - x0 + 1) * (y1 - y0 + 1) > self.BIG:
                self.big.append(i)
                continue
            for cx in range(x0, x1 + 1):
                for cy in range(y0, y1 + 1):
                    self.cells.setdefault((cx, cy), []).append(i)

    def at(self, pt):
        """점을 경계 상자에 가진 항목 번호들(오름차순)."""
        c = (floor(pt[0] / self.cell), floor(pt[1] / self.cell))
        out = [i for i in sorted(set(self.cells.get(c, ())) | set(self.big))
               if self.boxes[i][0] <= pt[0] <= self.boxes[i][2] and self.boxes[i][1] <= pt[1] <= self.boxes[i][3]]
        return out

    def smallest_containing(self, pt, holes_of=None):
        """점을 둘러싸는 가장 작은 영역(면적이 같으면 입력이 앞선 것)의 항목 번호 또는 None. holes_of(번호) 가 있으면 구멍 안의 점은 그 영역에 들지 않는다."""
        best, best_a = None, None
        for i in self.at(pt):
            poly = self.items[i][1]
            if not point_in(poly, pt):
                continue
            if holes_of is not None and any(point_in(h, pt) for h in holes_of(i)):
                continue
            a = abs(polygon_area2(poly))
            if best is None or a < best_a:
                best, best_a = i, a
        return best


def overlap_groups(items):
    """items = [(키, 다각형, 구멍 목록, 기준점)] -> 겹치는 묶음 [[키, ...], ...](키가 둘 이상인 묶음만, 묶음 안·밖 모두 입력 순서).
    두 공간이 겹친다 = 한쪽의 기준점이 다른 쪽 영역(구멍 제외) 안에 든다. 같은 영역을 둘 이상의 공간이 차지한 경우(중복)를 찾는 판정이고 한 변만 걸친 이웃 방은 겹치지 않는다."""
    if len(items) < 2:
        return []
    grid = Grid((k, p) for k, p, _h, _s in items)
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for j, (_k, _p, _h, seed) in enumerate(items):
        for i in grid.at(seed):
            if i != j and inside(items[i][1], items[i][2], seed):
                parent[find(i)] = find(j)
    by: dict = {}
    for i in range(len(items)):
        by.setdefault(find(i), []).append(items[i][0])
    return [g for _r, g in sorted(by.items()) if len(g) > 1]
