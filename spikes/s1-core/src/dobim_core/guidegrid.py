# SPDX-License-Identifier: MPL-2.0
"""시트 안내 격자(가이드 그리드)의 저장 규약과 순수 계산 (W2 마흔세 번째 PR, DOC-03).

Revit 의 안내 격자는 이름 있는 격자(간격·범위)를 프로젝트에 정의하고 시트마다 지정해, 여러 시트의 뷰포트를 같은 자리에 맞추는 도구다.
뷰포트를 옮길 때 격자선에 붙이고(스냅), 격자 자체는 인쇄·내보내기에 나오지 않는다. 같은 격자를 쓰는 시트끼리는 평면이 같은 자리에 놓여 넘겨 볼 때 어긋나지 않는다.
이 모듈은 저장 규약·값 검사·격자선 계산·뷰 원점 위치(순수 계산)를 맡는다. 명령은 commands_guidegrid.py. ifcopenshell·파일·시각·난수를 쓰지 않는다.

저장(비 IFC 의도 요소 `guidegrid`, family_id guide.grid, 정의는 DoBIM_Defs 로 IFC 를 왕복한다. 안내 격자에 해당하는 IFC 표준 표현은 없다: baseline.md 102절):
    params = {"name": 이름(프로젝트에서 유일), "spacing": 가로 간격(용지 mm), ["spacing_y": 세로 간격(용지 mm, 가로와 다를 때만 키가 있다)],
              ["extent": [x0, y0, x1, y1](용지 mm, 격자 범위. 없으면 시트의 도면 영역 전체)]}
시트가 이 격자를 쓰면 시트 정의(sheet)의 선택 키 guide_grid 에 격자 id 가 있다(쓰지 않으면 키가 없다: 이전 시트 정의의 저장 형식·해시 그대로).
격자선의 기준점(원점)은 extent 가 있으면 그 왼쪽 위, 없으면 도면 영역의 왼쪽 위(ORIGIN, 용지 크기와 무관하게 같다)다. 기준점에서 오른쪽·아래로 간격마다 한 줄이다.
"""
from __future__ import annotations

from math import floor

SPACING_MIN = 1.0      # 간격 하한(용지 mm)
SPACING_MAX = 600.0    # 간격 상한(용지 mm)
GRIDS_MAX = 200        # 프로젝트의 안내 격자 수 상한
SHEETS_MAX = 100       # 한 번에 지정·해제하는 시트 수 상한
ORIGIN = 18.0          # 범위가 없을 때 격자선의 기준점(용지 mm): 윤곽선(10) + 도면 영역 여백(8). sheet.OUTER + sheet.PAD 와 같다(시험이 확인한다)
EXTENT_MAX = 1200.0    # 범위 좌표 상한(용지 mm, commands.PaperMm 과 같다)
KEYS = ("name", "spacing", "spacing_y", "extent")


def _num(v) -> bool:
    return type(v) in (int, float) and v == v and abs(v) != float("inf")


def _spacing_ok(v) -> bool:
    return _num(v) and SPACING_MIN <= v <= SPACING_MAX


def extent_ok(v) -> bool:
    """범위 [x0, y0, x1, y1]: 용지 안 좌표이고 x0<x1, y0<y1."""
    return (isinstance(v, list) and len(v) == 4 and all(_num(x) and 0.0 <= x <= EXTENT_MAX for x in v) and v[0] < v[2] and v[1] < v[3])


def shape_error(p) -> str | None:
    """guidegrid 행 params 중 이름을 뺀 모양의 문제(없으면 None). 이름 검사는 kinds 가 한다."""
    if not isinstance(p, dict) or not {"name", "spacing"} <= set(p) or not set(p) <= set(KEYS):
        return "guidegrid 의 파라미터 이름이 다르다"
    if not _spacing_ok(p["spacing"]):
        return "guidegrid.spacing 값이 올바르지 않다"
    if "spacing_y" in p and (not _spacing_ok(p["spacing_y"]) or p["spacing_y"] == p["spacing"]):
        return "guidegrid.spacing_y 값이 올바르지 않다(가로와 같으면 키를 두지 않는다)"
    if "extent" in p and not extent_ok(p["extent"]):
        return "guidegrid.extent 값이 올바르지 않다"
    return None


def stored(name: str, spacing: float, spacing_y: float | None = None, extent=None) -> dict:
    """저장 params(정규형): 숫자는 float, 가로와 같은 세로 간격·없는 범위는 키를 두지 않는다."""
    out: dict = {"name": name, "spacing": float(spacing)}
    if spacing_y is not None and float(spacing_y) != float(spacing):
        out["spacing_y"] = float(spacing_y)
    if extent is not None:
        out["extent"] = [float(x) for x in extent]
    return out


def steps(p: dict) -> tuple[float, float]:
    """(가로 간격, 세로 간격)."""
    return p["spacing"], p.get("spacing_y", p["spacing"])


def origin(p: dict) -> tuple[float, float]:
    """격자선의 기준점(왼쪽 위)."""
    e = p.get("extent")
    return (e[0], e[1]) if e else (ORIGIN, ORIGIN)


def _count(lo: float, hi: float, step: float) -> int:
    """lo 에서 step 마다 hi 를 넘지 않는 마지막 줄의 번호(0 이 기준 줄)."""
    return int(floor((hi - lo) / step + 1e-9))


def snap_value(v: float, lo: float, step: float, kmax: int | None) -> float:
    """v 에 가장 가까운 격자선 좌표(lo + k*step, 0 <= k <= kmax). 한가운데는 위(큰 쪽) 줄. 범위 밖이면 범위 안의 가장 가까운 줄."""
    k = int(floor((v - lo) / step + 0.5))
    k = max(0, k if kmax is None else min(k, kmax))
    return round(lo + k * step, 6)


def snap_point(p: dict, pt) -> list[float]:
    """용지 점 pt=[x, y] 를 격자선 교점으로 붙인다(범위가 있으면 그 안의 줄로)."""
    (ox, oy), (sx, sy) = origin(p), steps(p)
    e = p.get("extent")
    kx = _count(e[0], e[2], sx) if e else None
    ky = _count(e[1], e[3], sy) if e else None
    return [snap_value(pt[0], ox, sx, kx), snap_value(pt[1], oy, sy, ky)]


def lines(p: dict, area: tuple[float, float, float, float]) -> tuple[list[float], list[float], tuple[float, float, float, float]]:
    """그릴 격자선: (세로선 x 좌표들, 가로선 y 좌표들, 격자가 덮는 사각형). area = 시트 도면 영역(x0, y0, x1, y1)(범위가 없을 때 쓴다)."""
    (ox, oy), (sx, sy) = origin(p), steps(p)
    x0, y0, x1, y1 = p["extent"] if p.get("extent") else (ox, oy, area[2], area[3])
    xs = [round(ox + k * sx, 6) for k in range(_count(ox, x1, sx) + 1)]
    ys = [round(oy + k * sy, 6) for k in range(_count(oy, y1, sy) + 1)]
    return xs, ys, (x0, y0, x1, y1)


def origin_offset(data) -> tuple[float, float]:
    """뷰 그림 데이터(commands._render_view 결과)에서, 뷰 틀의 왼쪽 위(뷰포트 at)로부터 뷰 좌표 원점(0, 0)까지의 용지 거리 (dx, dy) mm.
    뷰 좌표는 평면이면 모델 x·y, 단면·입면이면 가로 s·높이 z 다. 틀은 그림의 범위(뷰마다 다르다)에 맞춰 잡히므로 뷰가 달라지면 이 값도 달라진다."""
    from dobim_core import drawing_export as DX
    _w, _h, tx, ty, _datums, _ext = DX._frame(data)
    return tx(0.0) - DX.MARGIN, ty(0.0) - DX.MARGIN
