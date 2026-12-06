# SPDX-License-Identifier: MPL-2.0
"""종속 뷰가 보여 줄 부모 주석과 맞춤선 그림의 그래프 질의 (W2 서른 번째 PR, VIEW-19).

모든 함수는 그래프 질의(g.q)라 바뀐 요소·뷰만 다시 계산된다. 종속 뷰도 보통 뷰라서 annot.view_annots·drafting.view_drafts·drawing.view_lines 가
종속 뷰·맞춤선이 있을 때만 이 모듈을 부른다(없으면 이전과 같은 선분·항목이고 바이트까지 같다). 규칙 본체는 viewdep.py(순수).
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from math import hypot

from dobim_core import annot as AN
from dobim_core import drafting as DRF
from dobim_core import drawing as D
from dobim_core import queries as Q
from dobim_core import scene as SC
from dobim_core import viewdep as VDP

DASH_MAX = 5000      # 1점쇄선 마디가 이보다 많이 나올 만큼 긴(또는 축척이 아주 작은) 맞춤선은 실선 하나로 그린다
LABEL_GAP = 4.0      # 맞춤선 이름이 선 끝에서 안쪽으로 떨어지는 거리(용지 mm)
LABEL_SIDE = 1.5     # 선에서 옆으로 띄우는 거리(용지 mm)


def _parent_of(g, v):
    """종속 뷰 v 의 (부모 id, 자르기) 또는 None(종속 뷰가 아니거나 부모가 없다)."""
    row = Q.el(g, v)
    if row is None or row["kind"] != "view" or "dependent_of" not in row["params"] or "crop" not in row["params"]:
        return None
    pid = row["params"]["dependent_of"]
    prow = Q.el(g, pid)
    if prow is None or prow["kind"] != "view":
        return None
    return pid, row["params"]["crop"]


def parent_annot_ids(g, v):
    """종속 뷰 v 에 보이는 부모의 치수·태그 id(정렬): 그림 항목의 경계 상자가 종속 뷰의 자르기와 겹치는 것(Revit 처럼 부모 주석이 종속 뷰 자르기 안에서 보인다)."""
    pc = _parent_of(g, v)
    if pc is None:
        return ()
    pid, crop = pc
    out = []
    for a in sorted(Q.rel_in(g, "annot_of", pid)):
        r = Q.el(g, a)
        if r is None or r["kind"] not in ("dim", "tag"):
            continue
        it = g.q(AN.annot_draw, a)
        if it is not None and VDP.rect_hits(SC._annot_points(it), crop):
            out.append(a)
    return tuple(out)


def parent_draft_ids(g, v):
    """종속 뷰 v 에 보이는 부모의 2D 작도 요소 id(정렬): 그림 항목이 종속 뷰의 자르기와 겹치는 것."""
    pc = _parent_of(g, v)
    if pc is None:
        return ()
    pid, crop = pc
    out = []
    for a in sorted(Q.rel_in(g, "annot_of", pid)):
        r = Q.el(g, a)
        if r is None or r["kind"] != "draft":
            continue
        pts = [p for it in g.q(DRF.draft_items, a) for p in DRF.item_points(it)]
        if VDP.rect_hits(pts, crop):
            out.append(a)
    return tuple(out)


def parent_cad_ids(g, v):
    """종속 뷰 v 가 이어받는 부모 뷰의 CAD 링크 id(정렬)(W2 쉰여섯 번째 PR, baseline.md 115절). 부모에 링크가 없거나 v 가 종속 뷰가 아니면 빈 값.
    링크 선은 저장하지 않고 그릴 때 부모 링크에서 읽으므로 부모 링크를 고치거나(cad.set) 지우거나 다시 읽으면(cad.reload) 종속 뷰도 따라간다."""
    pc = _parent_of(g, v)
    if pc is None:
        return ()
    out = []
    for a in sorted(Q.rel_in(g, "annot_of", pc[0])):
        r = Q.el(g, a)
        if r is not None and r["kind"] == "cadlink":
            out.append(a)
    return tuple(out)


# ---------------------------------------------------------------- 맞춤선
def _segment(p, m):
    """뷰의 자르기 안에 보이는 맞춤선 선분 ((x0,y0),(x1,y1)) 또는 None."""
    return VDP.clip_segment(m["p1"], m["p2"], p.get("crop"))


def _dashdot(a, b, sc):
    """모델 mm 의 1점쇄선(용지 6·1.2·0.6·1.2 mm 마디를 축척배, sheet_tables.dashdot 과 같은 마디). 마디가 너무 많으면 실선 하나."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    ln = hypot(dx, dy)
    if ln < D.SEG_MIN:
        return []
    if ln / (9.0 * sc) > DASH_MAX:
        return [("symbol", round(a[0], 3), round(a[1], 3), round(b[0], 3), round(b[1], 3))]
    ux, uy = dx / ln, dy / ln
    pat = (6.0 * sc, 1.2 * sc, 0.6 * sc, 1.2 * sc)
    out, t, k = [], 0.0, 0
    while t < ln - 1e-9:
        seg = min(pat[k % 4], ln - t)
        if k % 2 == 0:
            out.append(("symbol", round(a[0] + ux * t, 3), round(a[1] + uy * t, 3), round(a[0] + ux * (t + seg), 3), round(a[1] + uy * (t + seg), 3)))
        t += seg
        k += 1
    return out


def matchline_lines(g, v):
    """평면 뷰의 맞춤선 선분(symbol 등급 1점쇄선). 맞춤선이 없으면 빈 값. 자르기 밖은 그리지 않는다."""
    row = Q.el(g, v)
    if row is None or row["kind"] != "view":
        return ()
    p = row["params"]
    out = []
    for m in p.get("matchlines", ()):
        seg = _segment(p, m)
        if seg is not None:
            out.extend(_dashdot(seg[0], seg[1], p["scale"]))
    return tuple(out)


def matchline_labels(g, v):
    """맞춤선 이름 문자: 보이는 선분의 p2 쪽 끝에서 안쪽으로 조금, 선 왼쪽에 둔다."""
    row = Q.el(g, v)
    if row is None or row["kind"] != "view":
        return ()
    p = row["params"]
    sc = p["scale"]
    out = []
    for m in p.get("matchlines", ()):
        seg = _segment(p, m)
        if seg is None:
            continue
        (ax, ay), (bx, by) = seg
        ln = hypot(bx - ax, by - ay)
        if ln < D.SEG_MIN:
            continue
        ux, uy = (bx - ax) / ln, (by - ay) / ln
        nx, ny = -uy, ux   # 선 왼쪽. 자르기가 있으면 자르기 중심이 있는 쪽(그 쪽 종속 뷰 안에 글이 들어가도록)
        crop = p.get("crop")
        if crop is not None and nx * ((crop[0] + crop[2]) / 2.0 - ax) + ny * ((crop[1] + crop[3]) / 2.0 - ay) < 0:
            nx, ny = -nx, -ny
        back = min(LABEL_GAP * sc, ln / 2.0)
        out.append((round(bx - ux * back + nx * LABEL_SIDE * sc, 3), round(by - uy * back + ny * LABEL_SIDE * sc, 3), f"맞춤선 {m['label']}", D.LABEL_SUB_H, "middle"))
    return tuple(out)


D.VIEW_SCOPED = D.VIEW_SCOPED | frozenset({parent_annot_ids, parent_draft_ids, parent_cad_ids, matchline_lines, matchline_labels})
