# SPDX-License-Identifier: MPL-2.0
"""벽 스윕·리빌의 도면(W2 서른한 번째 PR, ARC-10): 평면·단면·입면의 선과 절단 채움.

형상은 wallsweep_q.item_geom(IFC 투영과 같은 값: 호스트 벽·개구부·모서리를 따라간다)의 다면체 조각들이고, 선은 구조 보·솔리드와 같은 _mesh_lines 다.
  평면  : 스윕 = 절단 높이를 지나면 절단선과 절단 채움, 그 아래(보이는 깊이 안)면 위를 향한 면의 모서리(투영선). 절단 높이 위의 스윕(코니스)은 그리지 않는다.
          리빌(홈) = 절단 높이가 홈 안을 지날 때만 절단선(벽 절단 채움은 홈을 비우지 않는다: 윤곽선만)
  단면  : 절단선 + 절단 채움(스윕만; 프로파일 단면이 잘려 보인다) + 보이는 면의 모서리(가림 반영)
  입면  : 보이는 면의 모서리(스윕은 벽 앞으로 나온 선, 리빌은 면 위의 홈 윤곽). 반사 천장 평면·배치도는 그리지 않는다.
스윕·리빌이 없으면 모든 질의가 빈 값이라 도면은 이전과 같다. 이 모듈은 drawing 이 마지막에 불러들이는 부속 모듈이다(순환 import 는 호출 시점에 풀린다).
"""
from __future__ import annotations

from math import sqrt

from dobim_core import drawing as D
from dobim_core import queries as Q
from dobim_core import solids as SO
from dobim_core import wallsweep_q as WQ

EPS = D.EPS


def sweep_info(g, w, key):
    """(꼭짓점(절대 z), 면, 모서리, 면 법선, 경계 상자, 모드) 또는 None. 조각 다면체를 하나로 합친 값."""
    segs = g.q(WQ.item_geom, w, key)
    if not segs:
        return None
    verts, faces = [], []
    for s in segs:
        base = len(verts)
        verts.extend(s["verts"])
        faces.extend(tuple(tuple(i + base for i in lp) for lp in f) for f in s["faces"])
    edges, nrm = SO.feature_edges(verts, faces)
    return (tuple(verts), tuple(faces), edges, nrm, SO.mesh_bbox(verts), key.split(":", 1)[0])


def all_sweep_items(g):
    """형상이 있는 모든 스윕·리빌 항목 ((벽 id, 이름표), ...) 정렬. 없으면 빈 값."""
    out = []
    for w in g.q(WQ.sweep_walls):
        for it in g.q(WQ.wall_items, w):
            if g.q(sweep_info, w, it["key"]) is not None:
                out.append((w, it["key"]))
    return tuple(sorted(out))


def scope_sweeps(g, v):
    """뷰가 그리는 스윕·리빌 항목 ((벽 id, 이름표), ...). 평면은 그 레벨 벽의 것 중 높이 범위가 (절단 높이 - 보이는 깊이, 절단 높이)에 걸치는 것
    (리빌은 절단 높이가 홈 안을 지날 때만), 단면·입면은 모델 전체. 반사 천장 평면·배치도는 그리지 않는다."""
    cfg = g.q(D.view_cfg, v)
    if cfg is None or cfg[0] == "site":
        return ()
    items = g.q(all_sweep_items)
    if not items:
        return ()
    if cfg[0] == "plan":
        if cfg[1] is None or Q.el(g, cfg[1])["kind"] != "level" or D.is_rcp(cfg):
            return ()
        c, lo = cfg[2], cfg[2] - cfg[3]
        out = []
        for w, k in items:
            if g.q(Q.wall_level, w) != cfg[1]:
                continue
            info = g.q(sweep_info, w, k)
            bb = info[4]
            if info[5] == "reveal":
                if bb[2] < c - EPS and c + EPS < bb[5]:
                    out.append((w, k))
            elif bb[2] <= c + EPS and bb[5] >= lo - EPS:
                out.append((w, k))
        return tuple(out)
    return items


def sweep_lines(g, v, w, key):
    """스윕·리빌 항목 하나가 뷰에 기여하는 선분."""
    cfg = g.q(D.view_cfg, v)
    info = g.q(sweep_info, w, key)
    if cfg is None or info is None:
        return ()
    verts, faces, edges, nrm, _bb, mode = info
    if cfg[0] == "plan":
        if mode == "reveal":   # 홈: 절단 높이를 지나는 절단선만(투영선은 벽 속이라 그리지 않는다)
            return tuple(("cut", a[0], a[1], b[0], b[1]) for a, b in SO.plane_section(verts, faces, nrm, (0.0, 0.0, 1.0), cfg[2])
                         if sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) > D.SEG_MIN)
        return tuple(D._mesh_lines(g, v, cfg, verts, faces, edges, nrm, cfg[2] - cfg[3]))
    return tuple(D._mesh_lines(g, v, cfg, verts, faces, edges, nrm, None))


def _loops(segs) -> list:
    """끝점이 이어지는 선분 [((x, y), (x, y)), ...] 을 닫힌 고리들로 잇는다(끝점 키는 0.001mm 반올림). 닫히지 않는 사슬은 버린다."""
    def key(p):
        return (round(p[0], 3), round(p[1], 3))
    adj: dict = {}
    for i, (a, b) in enumerate(segs):
        adj.setdefault(key(a), []).append((i, b))
        adj.setdefault(key(b), []).append((i, a))
    used, out = set(), []
    for i0, (a0, b0) in enumerate(segs):
        if i0 in used:
            continue
        used.add(i0)
        chain = [a0, b0]
        while True:
            nxt = next(((i, q) for i, q in adj.get(key(chain[-1]), ()) if i not in used), None)
            if nxt is None:
                break
            used.add(nxt[0])
            chain.append(nxt[1])
            if key(chain[-1]) == key(chain[0]):
                break
        if len(chain) >= 4 and key(chain[-1]) == key(chain[0]):
            out.append(tuple(chain[:-1]))
    return out


def sweep_fills(g, v, w, key):
    """스윕의 절단 채움 다각형: 평면은 절단 높이를 지날 때 수평 절단, 단면은 절단면 절단(프로파일 단면). 리빌은 채움이 없고(윤곽선만), 입면은 없음."""
    cfg = g.q(D.view_cfg, v)
    info = g.q(sweep_info, w, key)
    if cfg is None or info is None or info[5] != "sweep":
        return ()
    verts, faces, _edges, nrm, bb, _m = info
    if cfg[0] == "plan":
        c = cfg[2]
        if not bb[2] < c - EPS < c + EPS < bb[5]:
            return ()
        return tuple(_loops([((a[0], a[1]), (b[0], b[1])) for a, b in SO.plane_section(verts, faces, nrm, (0.0, 0.0, 1.0), c)]))
    if not cfg[9]:
        return ()
    d = (cfg[3], cfg[4], 0.0)
    c = cfg[1] * d[0] + cfg[2] * d[1] + cfg[7]
    segs = []
    for a, b in SO.plane_section(verts, faces, nrm, d, c):
        segs.append(((D._sw(cfg, a)[0], a[2]), (D._sw(cfg, b)[0], b[2])))
    return tuple(_loops(segs))


# ---------------------------------------------------------------- 태그(annot)가 쓰는 행 단위 어댑터
def _row_item(g, rid):
    row = Q.el(g, rid)
    if row is None or row["kind"] != "wallsweep":
        return None
    return (row["params"]["host"], f"{row['params']['mode']}:{rid}")


def scope_rows(g, v):
    """뷰가 그리는 스윕·리빌 중 인스턴스 행의 id(태그 대상 판정용)."""
    out = []
    for w, k in g.q(scope_sweeps, v):
        rid = k.split(":", 1)[1]
        if _row_item(g, rid) == (w, k):
            out.append(rid)
    return tuple(sorted(out))


def row_lines(g, v, rid):
    it = _row_item(g, rid)
    return g.q(sweep_lines, v, *it) if it is not None else ()


def row_fills(g, v, rid):
    it = _row_item(g, rid)
    return g.q(sweep_fills, v, *it) if it is not None else ()


VIEW_SCOPED = frozenset({scope_sweeps, sweep_lines, sweep_fills, scope_rows, row_lines, row_fills})   # 뷰 하나에 딸린 질의(뷰를 지우면 치운다)
