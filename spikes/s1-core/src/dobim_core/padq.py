# SPDX-License-Identifier: MPL-2.0
"""건물 패드 그래프 질의 (W2 서른다섯 번째 PR, ARC-42). 순수 기하는 padgeom.py.

패드 = 슬래브(use=pad). 호스트 지형 = 패드 경계의 무게중심이 안에 드는 저작 대지(id 순 첫 번째)의 지반 표고점이다.
대지가 없거나 어느 대지에도 들지 않으면 호스트가 없다(절·성토는 값이 없다. 지형이 없어서 비교할 원지형 자체가 없다).
도면(대지 단면의 지반선·배치도·평면)·일람표·커맨드가 모두 이 질의를 같이 쓴다: 지형 원본(site.terrain)은 그대로이고 패드를 지우면 파생이 사라진다.
"""
from __future__ import annotations

from dobim_core import padgeom as PG
from dobim_core import queries as Q


def is_pad_row(row) -> bool:
    return row is not None and row["kind"] == "slab" and row["origin"] == "authored" and row["params"].get("use") == "pad"


def pad_ids(g) -> tuple:
    """저작 패드(use=pad 인 슬래브) id(정렬). 패드가 없으면 빈 튜플."""
    out = []
    for b in range(Q.NB):
        for e in Q.bucket_ids(g, "slab", b):
            if is_pad_row(Q.el(g, e)):
                out.append(e)
    return tuple(sorted(out))


def pad_geom(g, s):
    """패드 하나의 (경계 반시계 튜플, 구멍 튜플들, 윗면 절대 평면 (a, b, c)) 또는 None(패드가 아니다)."""
    row = Q.el(g, s)
    if not is_pad_row(row):
        return None
    p = row["params"]
    poly = [tuple(float(v) for v in q) for q in p["boundary"]]
    if PG.ring_area2(poly) < 0:
        poly.reverse()
    holes = [tuple(tuple(float(v) for v in q) for q in o) for o in p.get("openings", ())]
    if g.q(Q.opening_objs):   # 독립 수직·샤프트 개구도 구멍이다(슬래브와 같다)
        holes += [tuple(tuple(float(v) for v in q) for q in lp) for _o, _n, lp in g.q(Q.slab_voids, s)]
    plane = g.q(Q.slab_plane, s)
    if plane is None:
        plane = (0.0, 0.0, g.q(Q.slab_zrange, s)[1])
    return (tuple(poly), tuple(holes), tuple(float(v) for v in plane))


def all_sites(g) -> tuple:
    out = []
    for b in range(Q.NB):
        for e in Q.bucket_ids(g, "site", b):
            r = Q.el(g, e)
            if r is not None and r["origin"] == "authored":
                out.append(e)
    return tuple(sorted(out))


def site_terrain(g, site) -> tuple:
    """대지의 지반 표고점 ((x, y, z), ...). 없으면 빈 튜플(지형은 0 높이 평면)."""
    r = Q.el(g, site)
    return tuple(tuple(float(v) for v in q) for q in r["params"].get("terrain", ())) if r is not None else ()


def pad_site(g, s):
    """패드의 호스트 대지 id(경계 무게중심이 안에 드는 첫 대지) 또는 None."""
    pg = g.q(pad_geom, s)
    if pg is None:
        return None
    c = PG.centroid(pg[0])
    for sid in g.q(all_sites):
        poly = Q.el(g, sid)["params"]["boundary"]
        if PG._pip(c, poly) >= 0:
            return sid
    return None


def site_pads(g, site) -> tuple:
    """대지에 놓인 패드 ((경계, 구멍들, 윗면 평면), ...)(id 순). 없으면 빈 튜플(지형은 원본 그대로)."""
    if not g.q(pad_ids):
        return ()
    return tuple(g.q(pad_geom, e) for e in g.q(pad_ids) if g.q(pad_site, e) == site)


def site_pad_ids(g, site) -> tuple:
    return tuple(e for e in g.q(pad_ids) if g.q(pad_site, e) == site)


def pad_cutfill(g, s):
    """패드 하나의 (덮는 넓이 mm², 절토 mm³, 성토 mm³) 또는 None(호스트 대지가 없다)."""
    pg = g.q(pad_geom, s)
    site = g.q(pad_site, s)
    if pg is None or site is None:
        return None
    pts = g.q(site_terrain, site)
    return PG.cut_fill(pg[0], pg[1], pg[2], lambda x, y: PG.terrain_idw(pts, x, y))


def ground_at(g, site, x: float, y: float) -> float:
    """패드를 반영한 지형 높이(대지 단면의 지반선·GL 이 쓴다)."""
    return PG.ground_z(g.q(site_terrain, site), g.q(site_pads, site), x, y)
