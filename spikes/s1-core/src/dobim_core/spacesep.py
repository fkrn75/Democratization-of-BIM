# SPDX-License-Identifier: MPL-2.0
"""실 분리선(방 분리선, Room Separation Line)의 저장 규약·값 검사·경계 입력 변환 (W2 여든한 번째 PR, baseline.md 140절).

Revit 의 방 분리선은 벽 없이 열린 공간(거실·주방, 로비·복도)을 방 둘로 나누는 선이다. 이 구현의 실(`space`)은 경계 다각형을 저장한 요소이고 경계는 벽에서만 계산했다(133).
분리선은 레벨 위의 폴리라인 요소(kind `spacesep`)이고, 실 경계를 모을 때(space.from_walls·space.rebound·model.check)
**두께 0 인 벽**처럼 들어간다: 선분마다 (키, 시작, 끝, 0.0). 그래서 벽과 같은 평면 그래프(regions.find_faces)가 같은 판정(viewphase.bound_pred)으로 다룬다.
  - 분리선이 벽(또는 다른 분리선)에 닿아 영역을 닫으면 실이 나뉘고, 끝이 어디에도 닿지 않으면 막다른 가지라 걷어내져 나뉘지 않는다(벽 끝과 같은 1mm 허용 오차).
  - 분리선 쪽 경계는 두께 0 이라 마감(inner)·중심(center) 방식과 관계없이 선 위치 그대로다.
저장 params: {"name": 이름, "pts": [[x, y], ...](점 2~PTS_MAX 개, mm, 레벨 평면)}. 첫 점과 마지막 점이 같으면 닫힌 꺾은선이다(점 4개 이상). 레벨은 관계 on_level 이다.
IFC: IfcVirtualElement(ObjectType SPACE_SEPARATION, 층에 담기고 몸체 표현이 GeometricCurveSet 의 폴리라인). 위상·디자인 옵션 속성(Phasing·DesignOption)을 가질 수 있다.
이 모듈은 순수 값만 다룬다(그래프·엔진·ifcopenshell 을 import 하지 않는다).
"""
from __future__ import annotations

from math import hypot, isfinite

KIND = "spacesep"
LABEL = "실 분리선"
PTS_MAX = 64
NAME_MAX = 64
COORD_MAX = 1e7
LEN_MIN = 1.0            # 이어진 두 점 사이 최소 거리(mm): regions.SNAP 과 같다(이보다 짧으면 같은 점으로 본다)
CAP = 5000               # 프로젝트의 분리선 수 상한
KEY_PREFIX = "~"         # 경계 입력의 키 접두: ASCII 에서 id 글자([0-9A-Za-z_$])보다 뒤라 같은 두 점을 잇는 벽이 있으면 벽이 이긴다(find_faces 는 키 순서로 앞선 것을 쓴다)
OBJECT_TYPE = "SPACE_SEPARATION"   # IFC ObjectType(IfcVirtualElement 에 분리선임을 알린다)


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


def open_ends(segs, tol: float = LEN_MIN) -> list:
    """끝이 아무 벽·분리선에도 닿지 않은 분리선 끝점 [(분리선 id, [x, y])](분리선 id 순, 시작 끝점 다음 마지막 끝점).
    segs = regions.find_faces 의 입력과 같은 선분 목록 [(키, 시작, 끝, 두께)]: 벽(위상·옵션이 뺀 것은 이미 없다)과 segments() 가 만든 분리선 선분(키가 KEY_PREFIX 로 시작, 선분 순서대로)이 섞여 있다.
    닫힌 꺾은선은 끝이 없다. 닿는다 = 벽 축선 또는 다른 분리선(자기 자신의 다른 부분 포함, 끝점을 만드는 선분 제외)과 tol(기본 1mm) 안이다.
    이런 끝은 막다른 가지라 실 경계에서 걷어내져 실을 나누지 못한다(space.from_walls·space.rebound 가 경고로 알린다)."""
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
        for (x, y), own in ((g[0][0], 0), (g[-1][1], len(g) - 1)):
            if any(near(x, y, a, b) for a, b in walls) or any(near(x, y, a, b) for k2, i2, a, b in every if not (k2 == k and i2 == own)):
                continue
            out.append((k[len(KEY_PREFIX):], [round(x, 3), round(y, 3)]))
    return out
