# SPDX-License-Identifier: MPL-2.0
"""실 분리선(방 분리선, Room Separation Line)의 저장 규약·값 검사·경계 입력 변환 (W2 여든한 번째 PR, baseline.md 140절).

Revit 의 방 분리선은 벽 없이 열린 공간(거실·주방, 로비·복도)을 방 둘로 나누는 선이다. 이 구현의 실(`space`)은 경계 다각형을 저장한 요소이고 경계는 벽에서만 계산했다(133).
분리선은 레벨 위의 폴리라인 요소(kind `spacesep`)이고, 실 경계를 모을 때(space.from_walls·space.rebound·model.check)
**두께 0 인 벽**처럼 들어간다: 선분마다 (키, 시작, 끝, 0.0). 그래서 벽과 같은 평면 그래프(regions.find_faces)가 같은 판정(viewphase.bound_pred)으로 다룬다.
  - 분리선이 벽(또는 다른 분리선)에 닿아 영역을 닫으면 실이 나뉘고, 끝이 어디에도 닿지 않으면 막다른 가지라 걷어내져 나뉘지 않는다(벽 끝과 같은 1mm 허용 오차).
  - 분리선 쪽 경계는 두께 0 이라 마감(inner)·중심(center) 방식과 관계없이 선 위치 그대로다.
저장 params: {"name": 이름, "pts": [[x, y], ...](점 2~PTS_MAX 개, mm, 레벨 평면)}. 첫 점과 마지막 점이 같으면 닫힌 꺾은선이다(점 4개 이상). 레벨은 관계 on_level 이다.
IFC: IfcVirtualElement(ObjectType SPACE_SEPARATION, 층에 담기고 몸체 표현이 GeometricCurveSet 의 폴리라인). 위상·디자인 옵션 속성(Phasing·DesignOption)을 가질 수 있다.
점 일부 편집(edit_points)과 원호 펴기(arc_points)도 여기 있다(W2 여든여덟 번째 PR, baseline.md 147절): 둘 다 점 목록만 받아 새 점 목록을 돌려주고, 값 검사는 부른 쪽이 params_problem 으로 한다.
이 모듈은 순수 값만 다룬다(그래프·엔진·ifcopenshell 을 import 하지 않는다).
"""
from __future__ import annotations

from math import hypot, isfinite, radians, sin

from dobim_core import arcgeom as AG        # 원호 펴기(순수 함수: 사칙연산과 sqrt 만)
from dobim_core.regions import point_in   # 순수 평면 기하(ifcopenshell·엔진을 가져오지 않는다)

KIND = "spacesep"
LABEL = "실 분리선"
PTS_MAX = 64
NAME_MAX = 64
COORD_MAX = 1e7
LEN_MIN = 1.0            # 이어진 두 점 사이 최소 거리(mm): regions.SNAP 과 같다(이보다 짧으면 같은 점으로 본다)
CAP = 5000               # 프로젝트의 분리선 수 상한
KEY_PREFIX = "~"         # 경계 입력의 키 접두: ASCII 에서 id 글자([0-9A-Za-z_$])보다 뒤라 같은 두 점을 잇는 벽이 있으면 벽이 이긴다(find_faces 는 키 순서로 앞선 것을 쓴다)
OBJECT_TYPE = "SPACE_SEPARATION"   # IFC ObjectType(IfcVirtualElement 에 분리선임을 알린다)
OPEN_WARN = "끝이 벽·다른 분리선에 닿지 않은 실 분리선 끝 {n}곳은 실을 나누지 못한다(벽 축선·분리선에 1mm 안으로 닿거나, 벽 몸체 안에서 벽과 20도 이상으로 만나야 한다)"   # space.from_walls·space.rebound 경고(W2 여든두 번째 PR 에서 몸체 안 끝 규칙을 덧붙였다)


def _num(v) -> bool:
    return (type(v) is int or type(v) is float) and isfinite(v) and abs(v) <= COORD_MAX


def is_closed(pts) -> bool:
    return len(pts) >= 4 and pts[0][0] == pts[-1][0] and pts[0][1] == pts[-1][1]


def params_problem(p) -> str | None:
    """실 분리선 행 params 의 문제(없으면 None). 키는 name·pts 둘뿐이다."""
    if not isinstance(p, dict) or set(p) != {"name", "pts"}:
        return "spacesep 의 파라미터 이름이 다르다"
    n = p["name"]
    if not (isinstance(n, str) and 1 <= len(n) <= NAME_MAX and "\x00" not in n):
        return "spacesep.name 값이 올바르지 않다"
    pts = p["pts"]
    if not isinstance(pts, list) or not 2 <= len(pts) <= PTS_MAX:
        return f"spacesep.pts 는 점 2~{PTS_MAX}개 목록이어야 한다"
    for q in pts:
        if not (isinstance(q, list) and len(q) == 2 and all(_num(x) for x in q)):
            return "spacesep.pts 는 [x, y] 목록이다(mm, 유한한 수)"
    for a, b in zip(pts, pts[1:]):
        if hypot(b[0] - a[0], b[1] - a[1]) < LEN_MIN:
            return f"spacesep 의 이어진 두 점 사이가 {LEN_MIN:g}mm 보다 짧다"
    if pts[0][0] == pts[-1][0] and pts[0][1] == pts[-1][1] and len(pts) < 4:
        return "spacesep 이 닫히려면 점이 4개 이상이어야 한다(첫 점으로 되돌아온다)"
    return None


class PointEditError(ValueError):
    """점 편집·호 펴기의 거절 이유. path 는 잘못된 인자의 경로(/at·/to·/arc_through)다."""

    def __init__(self, path: str, why: str):
        super().__init__(why)
        self.path = path


def edit_points(pts, op: str, at: int, to=None) -> list:
    """꺾은선의 점 하나만 고친 새 점 목록(W2 여든여덟 번째 PR, baseline.md 147절). 값 검사(params_problem)는 부른 쪽이 새 목록에 한 번 더 한다(만들기와 같은 검사).
    move: at 번 점을 to 로 옮긴다. 닫힌 꺾은선의 첫 점·마지막 점(같은 점)은 둘 다 옮겨 닫힘이 유지된다.
    add : at 번 점 앞에 to 를 끼운다(at 은 1~점수-1: 이웃한 두 점 사이). remove: at 번 점을 뺀다. 닫힌 꺾은선의 첫·마지막 점을 빼면 다음 점이 새 시작점이 된다.
    남는 점이 열린 선은 2개, 닫힌 선은 서로 다른 점 3개 미만이면 거절한다."""
    n = len(pts)
    new = [[q[0], q[1]] for q in pts]
    closed = is_closed(pts)
    if op == "add":
        if not 1 <= at <= n - 1:
            raise PointEditError("/at", f"add 의 번호는 1~{n - 1} 이다(그 번호의 점 앞에 끼운다, 점 {n}개)")
        new.insert(at, [float(to[0]), float(to[1])])
        return new
    if not 0 <= at < n:
        raise PointEditError("/at", f"점 번호는 0~{n - 1} 이다(점 {n}개)")
    end = closed and at in (0, n - 1)   # 닫힌 선의 첫·마지막 점은 같은 점이다
    if op == "move":
        q = [float(to[0]), float(to[1])]
        new[at] = q
        if end:
            new[0], new[-1] = list(q), list(q)
        return new
    if closed:
        if n - 1 <= 3:
            raise PointEditError("/at", "닫힌 분리선은 서로 다른 점이 3개 이상 남아야 한다")
        return new[1:-1] + [list(new[1])] if end else new[:at] + new[at + 1:]
    if n <= 2:
        raise PointEditError("/at", "남는 점이 2개 미만이라 뺄 수 없다(분리선은 점 2개 이상이다)")
    del new[at]
    return new


def arc_points(p0, p1, through) -> list:
    """시작점 p0·끝점 p1·호 위의 한 점 through 로 정한 원호를 꺾은선 점 목록으로 편다(W2 여든여덟 번째 PR, baseline.md 147절).
    곡선 벽을 도면에 그릴 때와 같은 조각 나눔(arcgeom.facet_n: 중심각 5도·현-호 거리 2mm 이하)과 결정적 삼각함수(arcgeom.sincos)를 쓴다. 호 정보는 저장하지 않는다(펴진 점만 남는다)."""
    axis = [float(p0[0]), float(p0[1]), float(p1[0]), float(p1[1])]
    why = AG.problem(axis, through, 0.0)
    if why:
        raise PointEditError("/arc_through", why)
    ai = AG.info(axis, through)
    n = AG.facet_n(ai)
    if n + 1 > PTS_MAX:
        raise PointEditError("/arc_through", f"호를 펴면 점이 {n + 1}개라 {PTS_MAX}개를 넘는다(호를 나누어 그리세요)")
    ln = AG.length(ai)
    mid = [[round(x, 6) + 0.0, round(y, 6) + 0.0] for x, y in (AG.point(ai, ln * k / n) for k in range(1, n))]
    return [[axis[0], axis[1]]] + mid + [[axis[2], axis[3]]]


def key_of(sid: str) -> str:
    return KEY_PREFIX + sid


def segments(sid: str, p: dict) -> list:
    """실 경계 입력으로 쓰는 선분들 [(키, (x1, y1), (x2, y2), 0.0)]: 두께 0 인 벽처럼 regions.find_faces 에 들어간다. 한 분리선의 선분은 키가 같다(공선 꼭짓점을 걷어낸다)."""
    k = key_of(sid)
    pts = p["pts"]
    return [(k, (float(a[0]), float(a[1])), (float(b[0]), float(b[1])), 0.0) for a, b in zip(pts, pts[1:])]


def _dist_seg(pt, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    if l2 <= 0.0:
        return hypot(pt[0] - a[0], pt[1] - a[1])
    t = max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / l2))
    return hypot(pt[0] - (a[0] + t * dx), pt[1] - (a[1] + t * dy))


def _free_ends(segs, tol: float = LEN_MIN) -> list:
    """끝이 아무 벽·분리선에도 닿지 않은 분리선 끝 [(키, 끝 번호(0 = 시작 끝점, 1 = 마지막 끝점), (x, y))](키 순, 시작 다음 마지막). open_ends·reach_axes 가 함께 쓰는 판정 한 곳이다."""
    walls = []
    groups: dict = {}
    for k, a, b, _t in segs:
        if k.startswith(KEY_PREFIX):
            groups.setdefault(k, []).append((a, b))
        else:
            walls.append((a, b))
    if not groups:
        return []
    every = [(k, i, a, b) for k, g in groups.items() for i, (a, b) in enumerate(g)]

    def near(x, y, a, b):
        return min(a[0], b[0]) - tol <= x <= max(a[0], b[0]) + tol and min(a[1], b[1]) - tol <= y <= max(a[1], b[1]) + tol and _dist_seg((x, y), a, b) <= tol

    out = []
    for k in sorted(groups):
        g = groups[k]
        if len(g) >= 3 and abs(g[0][0][0] - g[-1][1][0]) <= tol and abs(g[0][0][1] - g[-1][1][1]) <= tol:
            continue   # 닫힌 꺾은선
        for (x, y), own, which in ((g[0][0], 0, 0), (g[-1][1], len(g) - 1, 1)):
            if any(near(x, y, a, b) for a, b in walls) or any(near(x, y, a, b) for k2, i2, a, b in every if not (k2 == k and i2 == own)):
                continue
            out.append((k, which, (x, y)))
    return out


def open_ends(segs, tol: float = LEN_MIN) -> list:
    """끝이 아무 벽·분리선에도 닿지 않은 분리선 끝점 [(분리선 id, [x, y])](분리선 id 순, 시작 끝점 다음 마지막 끝점).
    segs = regions.find_faces 의 입력과 같은 선분 목록 [(키, 시작, 끝, 두께)]: 벽(위상·옵션이 뺀 것은 이미 없다)과 segments() 가 만든 분리선 선분(키가 KEY_PREFIX 로 시작, 선분 순서대로)이 섞여 있다.
    닫힌 꺾은선은 끝이 없다. 닿는다 = 벽 축선 또는 다른 분리선(자기 자신의 다른 부분 포함, 끝점을 만드는 선분 제외)과 tol(기본 1mm) 안이다.
    이런 끝은 막다른 가지라 실 경계에서 걷어내져 실을 나누지 못한다(space.from_walls·space.rebound 가 경고로 알린다).
    벽 몸체 안에 든 끝은 reach_axes 가 축선으로 옮긴 뒤의 입력(commands._level_walls 의 결과)에서는 이미 닿은 끝이다(W2 여든두 번째 PR, baseline.md 141절)."""
    return [(k[len(KEY_PREFIX):], [round(x, 3), round(y, 3)]) for k, _w, (x, y) in _free_ends(segs, tol)]


ANG_MIN = 20.0                        # 도. 분리선 끝 방향과 벽 축선이 이보다 작은 각이면 거의 평행이라 축선까지 잇지 않는다(141.2)
_SIN_MIN = sin(radians(ANG_MIN))


def reach_axes(segs, tol: float = LEN_MIN) -> list:
    """벽 몸체 안에서 끝난 분리선 끝을 그 선 위의 벽 축선 교점으로 옮긴 선분 목록(W2 여든두 번째 PR, baseline.md 141절). 실 경계를 구할 때만 쓰는 파생 입력이고 저장된 점은 바꾸지 않는다.
    Revit 사용자는 분리선을 벽 중심선이 아니라 벽 면까지 긋는다: 그 끝은 벽 축선에 닿지 않아(140.14) 막다른 가지로 걷어져 실이 나뉘지 않았다.
    segs = _level_walls 의 입력 [(키, 시작, 끝, 두께)](벽 + segments() 가 만든 분리선 선분). 규칙(141.2 표):
      - 대상: 어디에도 닿지 않은(_free_ends) 열린 끝만. 이미 닿은 끝·닫힌 꺾은선은 그대로다.
      - 몸체: 끝점이 벽 한 개의 몸체(축선 길이 안 +-tol, 축선에서 두께/2 + tol 이내) 안에 든다. 곡선 벽은 현 조각마다 본다. 두께 0 인 분리선은 몸체가 없다.
      - 방향: 끝 선분의 연장 방향 그대로 축선까지 잇는다. 이미 축선을 지나쳤으면(몸체 안에서 끝) 그 교점까지 줄인다. 선 방향과 축선의 각이 ANG_MIN 도 미만이면(거의 평행) 옮기지 않는다(진단은 그대로 열린 끝이다).
      - 교점이 그 벽의 축선 길이 안(+-tol)이 아니거나 줄여서 선분이 tol 이하로 남으면 그 벽은 후보가 아니다. 후보가 여럿(벽 모서리·겹친 벽)이면 옮기는 거리가 가장 짧은 것(같으면 벽 키 순)을 쓴다.
    몸체 안 끝이 없으면 입력 목록을 그대로(같은 객체) 돌려준다."""
    free = _free_ends(segs, tol)
    if not free:
        return segs
    bodies = []   # (벽 키, 축선 시작 x, y, 단위 방향 x, y, 길이, 두께/2)
    for k, a, b, t in segs:
        if k.startswith(KEY_PREFIX) or t <= 0.0:
            continue
        ln = hypot(b[0] - a[0], b[1] - a[1])
        if ln > tol:
            bodies.append((k, a[0], a[1], (b[0] - a[0]) / ln, (b[1] - a[1]) / ln, ln, t / 2.0))
    if not bodies:
        return segs
    pos: dict = {}   # 분리선 키 -> segs 안의 선분 번호들(폴리라인 순서)
    for i, (k, _a, _b, _t) in enumerate(segs):
        if k.startswith(KEY_PREFIX):
            pos.setdefault(k, []).append(i)
    out = list(segs)
    for k, which, (qx, qy) in free:
        idx = pos[k][0] if which == 0 else pos[k][-1]
        sk, a, b, t = out[idx]
        far = b if which == 0 else a   # 이 끝의 반대쪽 점(끝 선분의 다른 끝)
        seg_len = hypot(qx - far[0], qy - far[1])
        if seg_len <= tol:
            continue
        ux, uy = (qx - far[0]) / seg_len, (qy - far[1]) / seg_len   # 끝으로 나가는 방향
        best = None
        for wk, ax, ay, wx, wy, wl, half in bodies:
            dx, dy = qx - ax, qy - ay
            s = dx * wx + dy * wy
            if s < -tol or s > wl + tol:
                continue
            d = dy * wx - dx * wy   # 축선에서 끝까지 부호 있는 거리(왼쪽 +)
            if abs(d) > half + tol:
                continue
            un = uy * wx - ux * wy   # 방향의 축선 법선 성분
            if abs(un) < _SIN_MIN:
                continue
            lam = -d / un             # 끝에서 축선까지 방향으로 잰 부호 있는 거리(+ 이어 붙임, - 줄임)
            if abs(lam) <= 1e-9 or (lam < 0 and seg_len + lam <= tol):
                continue
            sp = s + lam * (ux * wx + uy * wy)
            if sp < -tol or sp > wl + tol:
                continue
            cand = (round(abs(lam), 6), wk, lam)
            if best is None or cand < best:
                best = cand
        if best is None:
            continue
        lam = best[2]
        nq = (qx + ux * lam, qy + uy * lam)
        out[idx] = (sk, nq, b, t) if which == 0 else (sk, a, nq, t)
    return out


def touches_region(poly, pts, tol: float = LEN_MIN) -> bool:
    """꺾은선(점 목록 pts)이 닫힌 다각형 poly(경계 포함, tol 안)와 만나는가. 한 점이 다각형 안이거나 어느 선분이 다각형 변과 tol 안이면 참이다.
    분리선을 편집한 뒤 경계가 낡았을 수 있는 실을 값싸게 거르는 데 쓴다(commands_spacebound.stale_spaces: 정확한 재계산이 아니다, 141.4)."""
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    px = [p[0] for p in pts]
    py = [p[1] for p in pts]
    if max(px) < min(xs) - tol or min(px) > max(xs) + tol or max(py) < min(ys) - tol or min(py) > max(ys) + tol:
        return False
    if any(point_in(poly, p) for p in pts):
        return True
    n = len(poly)
    for a, b in zip(pts, pts[1:]):
        for i in range(n):
            if _seg_seg_dist(a, b, poly[i], poly[(i + 1) % n]) <= tol:
                return True
    return False


def _seg_seg_dist(a, b, c, d) -> float:
    """두 선분 사이 최소 거리(교차하면 0)."""
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) > 1e-12:
        t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
        u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
        if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
            return 0.0
    return min(_dist_seg(a, c, d), _dist_seg(b, c, d), _dist_seg(c, a, b), _dist_seg(d, a, b))
