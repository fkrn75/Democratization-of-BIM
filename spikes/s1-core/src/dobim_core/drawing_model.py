# SPDX-License-Identifier: MPL-2.0
"""모델 선·모델 문자의 도면 (W2 서른세 번째 PR, ARC-45): 평면·단면·입면 투영.

모델 선·모델 문자는 3D 요소라 모든 뷰에 보인다(상세 선 draft 는 한 뷰에만 속한다). 뷰 좌표는 평면 x,y / 단면·입면 s,z 다(통심선·참조 평면과 같은 규약).
  평면  : 뷰 범위 (절단 높이 - 보이는 깊이, 절단 높이] 안에 든 부분만 투영한다(Revit 의 뷰 범위). 다른 요소가 가리지 않는다.
          반사 천장 평면·면적 평면·배치도·범례·제도 뷰에는 그리지 않는다.
  단면·입면: 보는 방향 투영. 단면은 보이는 깊이 안만. 솔리드·벽·슬래브 등이 앞에서 가리는 부분은 숨는다(솔리드 모서리와 같은 가림 판정).
선 등급은 선 스타일의 굵기(thin·fine·medium)가 기존 등급 hatch·proj·symbol 을 그대로 쓴다(새 등급 없음: STYLE·DXF 층·시트 범례를 건드리지 않아 SVG·PDF·DXF·시트가 같은 표현이다).
선종류(파선 등)는 경로를 따라 미리 마디로 나눈 실선 조각이다(draft 와 같은 drafting.dash_path). 색·더 굵은 선은 가시성 재정의(view.vg.set category=modelline·modeltext)가 낸다.
모델 문자: 3D 몸체는 외곽 상자(글 너비 x 글자 높이 x 깊이)이고 도면은 상자의 12개 모서리 투영이다. 글이 정면에서 바르게 읽히면(단면·입면: 수직 글자의 읽는 방향이
뷰의 오른쪽과 1도 안, 평면: 누운 글자가 +x 방향) 그 글을 도면 문자로 더한다(글 높이는 용지 mm = 글자 높이 / 축척). 회전한 글자는 외곽선만 그린다(도면 문자에 회전이 없다).
모델 선·문자가 없으면 질의는 개수 입력만 읽고 빈 값이라 도면은 이전과 같다. drawing 이 마지막에 불러들이는 부속 모듈이다(drawing_refplane 과 같다).
"""
from __future__ import annotations

from math import hypot

from dobim_core import drafting as DRF
from dobim_core import drawing as D
from dobim_core import modelgeom as MG
from dobim_core import queries as Q


def _ids(g, kind):
    if not Q.count(g, kind):
        return ()
    out = []
    for b in range(Q.NB):
        out.extend(Q.bucket_ids(g, kind, b))
    return tuple(sorted(out))


def all_modellines(g):
    """모든 모델 선 id(정렬). 없으면 빈 값(개수만 읽는다)."""
    return _ids(g, "modelline")


def all_modeltexts(g):
    return _ids(g, "modeltext")


def _elev(g, lv) -> float:
    r = Q.el(g, lv)
    return float(g.q(Q.level_info, lv)[1]) if r is not None and r["kind"] == "level" else 0.0


def modelline_path(g, e):
    """모델 선의 3D 경로 점(절대 높이): 호는 5도마다 나누고 닫힌 꺾은선은 처음 점으로 닫는다."""
    p = Q.el(g, e)["params"]
    el = _elev(g, p["level"])
    return tuple((x, y, round(z + el, 6)) for x, y, z in MG.path_points(p))


def modeltext_box(g, e):
    """모델 문자의 외곽 상자 꼭짓점 8개(절대 높이)."""
    p = Q.el(g, e)["params"]
    el = _elev(g, p["level"])
    return tuple((x, y, round(z + el, 6)) for x, y, z in MG.text_box(p))


def _cfg(g, v):
    """모델 선·문자를 그리는 뷰의 설정(평면은 모드 없는 5칸, 단면·입면) 또는 None."""
    cfg = g.q(D.view_cfg, v)
    if cfg is None or cfg[0] == "site":
        return None
    if cfg[0] == "plan" and (cfg[1] is None or len(cfg) != 5):
        return None
    return cfg


def _scale(cfg) -> float:
    return cfg[4] if cfg[0] == "plan" else cfg[10]


def _plan_lo(g, cfg) -> float:
    """평면이 모델 선·문자를 보는 아래 끝: 절단 높이 - 보이는 깊이, 그러나 뷰 레벨 바닥까지는 늘 본다(경사로의 _plan_lo 와 같은 규약: Revit 뷰 범위의 기본 아래 끝이 뷰 레벨이다.
    그렇지 않으면 레벨 평면에 그린 선·글이 기본 보이는 깊이(300mm)에서는 자기 레벨 평면도에 안 보인다)."""
    lo = cfg[2] - cfg[3]
    r = Q.el(g, cfg[1])
    return min(lo, float(g.q(Q.level_info, cfg[1])[1])) if r is not None and r["kind"] == "level" else lo


def _seg_view(cfg, idx, fo, a, b, lo=None) -> list:
    """3D 선분 a->b(절대 높이)가 뷰에 보이는 2D 조각들 [(x0, y0, x1, y1)]. 평면은 lo(아래 끝)~절단 높이 로 자른다."""
    if cfg[0] == "plan":   # 뷰 범위 [lo, 절단 높이]: z 로 자른 부분의 평면 투영
        c = cfg[2]
        t0, t1 = 0.0, 1.0
        dz = b[2] - a[2]
        for bound, keep_le in ((c, True), (lo, False)):
            da = a[2] - bound
            if abs(dz) < 1e-12:
                if (da > D.EPS) if keep_le else (da < -D.EPS):
                    return []
                continue
            t = -da / dz
            if (dz > 0) == keep_le:
                t1 = min(t1, t)
            else:
                t0 = max(t0, t)
        if t1 - t0 <= 1e-9:
            return []
        ax, ay = a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0
        bx, by = a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1
        return [(ax, ay, bx, by)] if hypot(bx - ax, by - ay) > D.SEG_MIN else []
    pa, pb = D._sw(cfg, a), D._sw(cfg, b)
    e0, e1 = (pa[0], pa[1], a[2]), (pb[0], pb[1], b[2])
    if abs(e1[0] - e0[0]) < D.EPS and abs(e1[2] - e0[2]) < D.EPS:   # 보는 방향과 나란한 선은 한 점이다
        return []
    cl = D._clip_edge(e0, e1, cfg[7], cfg[8])
    if cl is None:
        return []
    e0, e1 = cl
    occ = D._occ_near(idx, min(e0[0], e1[0]), max(e0[0], e1[0]), min(e0[2], e1[2]), max(e0[2], e1[2]), max(e0[1], e1[1]))
    out = []
    for t0, t1 in D._fvis(fo, e0, e1, D._vis(e0, e1, occ)):
        s0, z0 = e0[0] + t0 * (e1[0] - e0[0]), e0[2] + t0 * (e1[2] - e0[2])
        s1, z1 = e0[0] + t1 * (e1[0] - e0[0]), e0[2] + t1 * (e1[2] - e0[2])
        if hypot(s1 - s0, z1 - z0) > D.SEG_MIN:
            out.append((s0, z0, s1, z1))
    return out


def _occluders(g, v, cfg):
    """단면·입면의 가림 색인과 외래 가림 자료(평면은 가리지 않는다)."""
    if cfg[0] == "plan":
        return None, None
    return g.q(D._occ_index, v), g.q(D._fview, v)


def _styled(pieces, grade: str, pat, sc: float) -> list:
    """2D 조각을 등급 선분 (등급, x0, y0, x1, y1) 으로. 선종류 pat 이 있으면 이어진 조각을 한 경로로 보고 마디로 나눈다."""
    out = []
    if pat is None:
        for x0, y0, x1, y1 in pieces:
            out.append((grade, round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)))
        return out
    chains = []
    for pc in pieces:
        if chains and abs(chains[-1][-1][0] - pc[0]) < 1e-6 and abs(chains[-1][-1][1] - pc[1]) < 1e-6:
            chains[-1].append((pc[2], pc[3]))
        else:
            chains.append([(pc[0], pc[1]), (pc[2], pc[3])])
    for ch in chains:
        for x0, y0, x1, y1 in DRF.dash_path(ch, pat, sc):
            if hypot(x1 - x0, y1 - y0) > D.SEG_MIN:
                out.append((grade, round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)))
    return out


def modelline_marks(g, v, e):
    """모델 선 하나의 (선분들, 문자들) — 뷰 좌표. 이 뷰에 보이지 않으면 ((), ())."""
    cfg = _cfg(g, v)
    if cfg is None:
        return ((), ())
    p = Q.el(g, e)["params"]
    path = g.q(modelline_path, e)
    idx, fo = _occluders(g, v, cfg)
    lo = _plan_lo(g, cfg) if cfg[0] == "plan" else None
    pieces = []
    for a, b in zip(path, path[1:]):
        pieces.extend(_seg_view(cfg, idx, fo, a, b, lo))
    return (tuple(_styled(pieces, MG.GRADE_OF[p["weight"]], DRF.LINETYPE_MM[p["linetype"]], _scale(cfg))), ())


def modeltext_marks(g, v, e):
    """모델 문자 하나의 (선분들, 문자들) — 외곽 상자 모서리 투영(proj 등급)과, 정면에서 읽히면 글."""
    cfg = _cfg(g, v)
    if cfg is None:
        return ((), ())
    p = Q.el(g, e)["params"]
    box = g.q(modeltext_box, e)
    idx, fo = _occluders(g, v, cfg)
    lo = _plan_lo(g, cfg) if cfg[0] == "plan" else None
    pieces = []
    for i, j in MG.BOX_EDGES:
        pieces.extend(_seg_view(cfg, idx, fo, box[i], box[j], lo))
    sc = _scale(cfg)
    lines = tuple(_styled(pieces, "proj", None, sc))
    texts = ()
    anchor = MG.ANCHOR_OF[p["align"]]
    h_paper = round(p["height"] / sc, 3)
    el = _elev(g, p["level"])
    if cfg[0] == "plan":
        if pieces and MG.flat_axis_aligned(p):   # 누운 글자가 왼쪽에서 오른쪽으로 읽히면 글을 더한다(밑선이 기준점의 y)
            texts = ((round(p["pos"][0], 3), round(p["pos"][1], 3), p["text"], h_paper, anchor),)
    elif MG.facing(p, (cfg[5], cfg[6])):
        a0, a1 = MG.baseline(p)
        a0, a1 = (a0[0], a0[1], a0[2] + el), (a1[0], a1[1], a1[2] + el)
        if _seg_view(cfg, idx, fo, a0, a1):   # 밑선이 조금이라도 보이면(깊이 안·가려지지 않음) 글을 더한다
            s = D._sw(cfg, (p["pos"][0], p["pos"][1]))[0]
            texts = ((round(s, 3), round(p["pos"][2] + el, 3), p["text"], h_paper, anchor),)
    return (lines, texts)


def view_model_lines(g, v):
    out = []
    for e in g.q(all_modellines):
        out.extend(g.q(modelline_marks, v, e)[0])
    for e in g.q(all_modeltexts):
        out.extend(g.q(modeltext_marks, v, e)[0])
    return tuple(out)


def view_model_labels(g, v):
    out = []
    for e in g.q(all_modeltexts):
        out.extend(g.q(modeltext_marks, v, e)[1])
    return tuple(out)


# ---------------------------------------------------------------- 실 분리선 (W2 여든한 번째 PR, baseline.md 140절)
def all_spaceseps(g):
    """모든 실 분리선 id(정렬). 없으면 빈 값(개수만 읽는다)."""
    return _ids(g, "spacesep")


def spacesep_marks(g, v, e):
    """실 분리선 하나의 (선분들, 문자들) — 평면 뷰 좌표. 평면에만 가는 선(hatch 등급 0.09mm)으로 그린다: 모델 선과 같이 반사 천장 평면·면적 평면·배치도·범례·제도 뷰에는 그리지 않고
    단면·입면·3D 장면에도 그리지 않는다. 뷰의 레벨(평면 뷰 level)이 분리선의 레벨일 때만 보인다(분리선은 자기 레벨의 실 경계에만 들어간다). 문자는 없다."""
    cfg = _cfg(g, v)
    if cfg is None or cfg[0] != "plan" or Q.rel_out(g, "on_level", e) != (cfg[1],):
        return ((), ())
    pts = Q.el(g, e)["params"]["pts"]
    return (tuple((MG.GRADE_OF["thin"], round(a[0], 3), round(a[1], 3), round(b[0], 3), round(b[1], 3)) for a, b in zip(pts, pts[1:])), ())


def view_spacesep_lines(g, v):
    """뷰의 실 분리선 선분들(평면만). 분리선이 없으면 빈 값이라 도면은 이전과 같다."""
    cfg = _cfg(g, v)
    if cfg is None or cfg[0] != "plan":
        return ()
    out = []
    for e in g.q(all_spaceseps):
        out.extend(g.q(spacesep_marks, v, e)[0])
    return tuple(out)


VIEW_SCOPED = frozenset({modelline_marks, modeltext_marks, view_model_lines, view_model_labels, spacesep_marks, view_spacesep_lines})   # 뷰를 지우면 이 질의 노드를 치운다
