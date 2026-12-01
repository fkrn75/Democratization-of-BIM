# SPDX-License-Identifier: MPL-2.0
"""참조 평면의 도면(W2 서른두 번째 PR, ARC-39): 평면·단면·입면의 파선과 이름 문자.

통심선과 같은 규약이다(뷰 좌표: 평면 x,y / 입면·단면 s,z).
  평면  : 평면 선분을 파선(symbol 등급)으로 그리고 끝에 이름. 평면에 수직 범위(zr)가 있으면 그 평면 뷰의 절단 높이가 범위 안일 때만 그린다(뷰가 평면을 자를 때만).
  단면·입면: 보는 방향과 1도 안으로 나란한(평면이 가장자리로 보이는) 평면만 세로 파선으로 그리고 위 끝에 이름. 단면은 보이는 깊이 안만. 세로 길이는 수직 범위가 있으면 그 범위,
          없으면 맨 아래·맨 위 레벨 밖으로 통심선과 같은 여유만큼.
  범례·제도 뷰(모델이 없는 뷰)와 배치도에는 그리지 않는다.
등급은 symbol(기호선)이라 SVG·PDF·DXF·시트가 같은 선으로 그린다. 색은 뷰 가시성의 refplane 범주 재정의(색·굵기·숨김)로 바꾼다.
참조 평면이 없으면 질의는 빈 값이라 도면은 이전과 같다. drawing 이 마지막에 불러들이는 부속 모듈이다(drawing_sweep 과 같다).
"""
from __future__ import annotations

from math import sqrt

from dobim_core import drawing as D
from dobim_core import queries as Q
from dobim_core import refplanes as RFP

DASH, GAP = 6.0, 2.0     # 파선 마디·간격(용지 mm)
TEXT_H = 2.5             # 이름 문자 높이(용지 mm)
LABEL_OFF = 2.0          # 이름을 선 끝 바깥으로 띄우는 거리(용지 mm)


def all_refplanes(g):
    """모든 참조 평면 id(정렬). 없으면 빈 값(개수만 읽는다)."""
    if not Q.count(g, "refplane"):
        return ()
    out = []
    for b in range(Q.NB):
        out.extend(Q.bucket_ids(g, "refplane", b))
    return tuple(sorted(out))


def _dashes(a, b, sc):
    """a -> b 파선(마디·간격은 용지 위 일정)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    ln = sqrt(dx * dx + dy * dy)
    if ln < D.SEG_MIN:
        return []
    ux, uy = dx / ln, dy / ln
    out, t, draw = [], 0.0, True
    while t < ln - D.SEG_MIN:
        step = (DASH if draw else GAP) * sc
        t1 = min(t + step, ln)
        if draw:
            out.append(("symbol", round(a[0] + ux * t, 3), round(a[1] + uy * t, 3), round(a[0] + ux * t1, 3), round(a[1] + uy * t1, 3)))
        t, draw = t1, not draw
    return out


def refplane_marks(g, v, rid):
    """참조 평면 하나의 (선분들, 문자들) — 뷰 좌표. 이 뷰에 보이지 않으면 ((), ())."""
    cfg = g.q(D.view_cfg, v)
    if cfg is None or cfg[0] == "site":
        return ((), ())
    p = Q.el(g, rid)["params"]
    x1, y1, x2, y2 = p["line"]
    zr = p.get("zr")
    if cfg[0] == "plan":
        if not RFP.cut_by(zr, cfg[2]):
            return ((), ())
        sc = cfg[4]
        a, b = (x1, y1), (x2, y2)
    else:
        sc = cfg[10]
        if not RFP.seen_edge_on(p["line"], (cfg[3], cfg[4])):   # 보는 방향과 나란하지 않으면 가장자리로 보이지 않는다
            return ((), ())
        s0, w0 = D._sw(cfg, (x1, y1))
        _s1, w1 = D._sw(cfg, (x2, y2))
        if max(w0, w1) < cfg[7] or min(w0, w1) > cfg[8]:   # 단면: 보이는 깊이 범위 밖
            return ((), ())
        if zr is not None:
            z0, z1 = zr
        else:
            lo, hi = g.q(D._level_z_range)
            z0, z1 = lo - D.GRID_EXT, hi + D.GRID_EXT
        a, b = (s0, z0), (s0, z1)
    dx, dy = b[0] - a[0], b[1] - a[1]
    ln = sqrt(dx * dx + dy * dy)
    ux, uy = dx / ln, dy / ln
    segs = _dashes(a, b, sc)
    c = (b[0] + ux * LABEL_OFF * sc, b[1] + uy * LABEL_OFF * sc)   # 이름은 선 끝 바깥에 놓는다
    return (tuple(segs), ((round(c[0], 3), round(c[1] - 0.35 * TEXT_H * sc, 3), p["name"], TEXT_H, "middle"),))


def view_refplane_lines(g, v):
    out = []
    for rp in g.q(all_refplanes):
        out.extend(g.q(refplane_marks, v, rp)[0])
    return tuple(out)


def view_refplane_labels(g, v):
    out = []
    for rp in g.q(all_refplanes):
        out.extend(g.q(refplane_marks, v, rp)[1])
    return tuple(out)


VIEW_SCOPED = frozenset({refplane_marks, view_refplane_lines, view_refplane_labels})   # 뷰를 지우면 이 질의 노드를 치운다
