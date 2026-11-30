# SPDX-License-Identifier: MPL-2.0
"""벽 스윕·리빌(W2 서른한 번째 PR, ARC-10)의 그래프 질의.

항목 = 벽 인스턴스 행(kind wallsweep, params.host)과 벽 유형(walltype.params.sweeps)의 항목. 형상은 행에 적지 않고 호스트 벽에서 매번 읽는다:
벽 길이·위치·곡선·높이·유형·조인·문창 개구부를 고치면 스윕·리빌이 따라간다. 스윕·리빌을 쓰지 않은 프로젝트는 any_sweeps 가 거짓이라 아무것도 읽지 않는다.

우선 관계: 벽 유형 항목은 그 유형의 모든 벽에 자동으로 붙고(유형을 고치면 다시 계산), 같은 벽의 인스턴스 행이 replaces = 유형 항목 이름이면 그 항목 대신 행이 선다
(off = true 인 행은 대신 설 것 없이 그 항목만 뗀다). 인스턴스 행은 따로 보탠다.
형상 규약은 wallsweeps 모듈 머리글. 모서리: 곧은 벽끼리 L 조인으로 끝이 만나면 그 끝의 면선은 상대 벽의 짝 면선과 만나는 점에서 끝나고(안쪽 모서리는 겹치지 않고
바깥 모서리는 모서리를 닫는다), 상대 벽에도 같은 프로파일·짝 면의 항목이 있으면 끝을 연귀(맞각) 로 자른다. 곡선 벽·T 조인·개구부에서 잘린 끝은 직각으로 끊는다.
"""
from __future__ import annotations

from dobim_core import arcgeom as AG
from dobim_core import drawing as D
from dobim_core import queries as Q
from dobim_core import wallsweeps as WS
from dobim_core import walltop as WT

EPS = 0.01


# ---------------------------------------------------------------- 항목 목록
def type_sweeps(g):
    """{벽 유형 id: (항목 params, ...)}. 스윕·리빌을 가진 유형만. 없으면 빈 dict."""
    out = {}
    for b in range(Q.NB):
        for t in Q.bucket_ids(g, "walltype", b):
            r = Q.el(g, t)
            if r is not None and r["params"].get("sweeps"):
                out[t] = tuple(r["params"]["sweeps"])
    return out


def sweep_rows(g):
    """{호스트 벽 id: (행 id, ...)}(id 순). 스윕·리빌 인스턴스 행이 없으면 빈 dict."""
    out: dict = {}
    if not Q.count(g, "wallsweep"):
        return out
    ids = []
    for b in range(Q.NB):
        ids.extend(Q.bucket_ids(g, "wallsweep", b))
    for r in sorted(ids):
        row = Q.el(g, r)
        if row is not None and row["origin"] == "authored":
            out.setdefault(row["params"]["host"], []).append(r)
    return {k: tuple(v) for k, v in out.items()}


def any_sweeps(g) -> bool:
    """스윕·리빌이 하나라도 있는가(없으면 도면·IFC·일람표는 이전과 같다)."""
    return bool(Q.count(g, "wallsweep")) or bool(g.q(type_sweeps))


def sweep_walls(g):
    """스윕·리빌 항목이 있을 수 있는 벽 id(id 순): 인스턴스 행의 호스트와 스윕을 가진 벽 유형의 벽. 그리는 저작 벽만."""
    if not g.q(any_sweeps):
        return ()
    ws = set(g.q(sweep_rows))
    for t in g.q(type_sweeps):
        ws.update(Q.rel_in(g, "of_type", t))
    out = []
    for w in sorted(ws):
        r = Q.el(g, w)
        if r is not None and r["kind"] == "wall" and r["origin"] == "authored":
            out.append(w)
    return tuple(out)


def wall_items(g, w):
    """벽 w 의 유효한 스윕·리빌 항목 ({"key", "src", "name", "p"}, ...): 유형 항목(replaces·off 로 바뀐 것은 뺀다) 다음 인스턴스 행(id 순).
    key = IFC 부속 이름표(mode:행 id 또는 mode:t<이름 열쇠>), src = ("row", 행 id) 또는 ("type", 유형 id, 이름)."""
    if not g.q(any_sweeps):
        return ()
    wr = Q.el(g, w)
    if wr is None or wr["kind"] != "wall":
        return ()
    rows = g.q(sweep_rows).get(w, ())
    replaced = {Q.el(g, r)["params"]["replaces"] for r in rows if "replaces" in Q.el(g, r)["params"]}
    out = []
    tid = wr["params"].get("wtype")
    if tid is not None:
        for p in g.q(type_sweeps).get(tid, ()):
            if p["name"] in replaced:
                continue
            out.append({"key": f"{p['mode']}:t{WS.part_key(p['name'])}", "src": ("type", tid, p["name"]), "name": p["name"], "p": p})
    for r in rows:
        p = Q.el(g, r)["params"]
        if p.get("off"):
            continue
        out.append({"key": f"{p['mode']}:{r}", "src": ("row", r), "name": p.get("name") or r, "p": p})
    return tuple(out)


def _item(g, w, key):
    for it in g.q(wall_items, w):
        if it["key"] == key:
            return it
    return None


# ---------------------------------------------------------------- 면선과 모서리
def _l_corners(g, w):
    """곧은 벽 w 의 L 조인 끝: {"start"|"end": (상대 벽 o, 상대 벽의 끝 "start"|"end")}. 곡선 벽이 끼거나 T 조인이면 비운다."""
    joins = g.q(Q.wall_joins, w)
    if not joins or not Q.CORNER_EXTEND:
        return {}
    arcs = Q.arc_walls(g)
    if arcs and (w in arcs or any(o in arcs for o in joins)):
        return {}
    if g.q(Q.wall_trim, w)[2] != "ok":
        return {}
    x, y, c, s, length = g.q(Q.wall_frame, w)
    tee = Q._tee_of(g, w)
    out = {}
    for o in joins:
        pt = g.q(Q.join_point, min(w, o), max(w, o))
        if pt is None or Q._is_stem_at(g, o, pt):
            continue
        if tee and Q.tee_end_at((x, y, c, s, length), tee, pt):
            continue
        ox, oy, oc, os_, olen = g.q(Q.wall_frame, o)
        t = (pt[0] - x) * c + (pt[1] - y) * s
        to = (pt[0] - ox) * oc + (pt[1] - oy) * os_
        if min(abs(to), abs(to - olen)) > Q.JOIN_MAX_EXT or min(abs(t), abs(t - length)) > Q.JOIN_MAX_EXT:
            continue
        if abs(c * os_ - s * oc) < Q.MIN_SIN:
            continue
        end = "start" if abs(t) <= abs(t - length) else "end"
        oend = "start" if abs(to) <= abs(to - olen) else "end"
        out.setdefault(end, (o, oend))
    return out


def _corner(g, w, end, sd):
    """L 조인 끝 (w 의 end)에서 w 의 면(sd = +1 안 / -1 바깥)과 짝이 되는 상대 벽의 (벽 o, 면 부호 sB). 없으면 None.
    짝 규칙: 안쪽 면(상대 벽 쪽을 보는 면)은 상대의 안쪽 면과, 바깥쪽 면은 바깥쪽 면과 만난다."""
    cn = g.q(_l_corners, w).get(end)
    if cn is None:
        return None
    o, oend = cn
    x, y, c, s, _ = g.q(Q.wall_frame, w)
    ox, oy, oc, os_, _ = g.q(Q.wall_frame, o)
    n = (-s * sd, c * sd)                       # w 의 면 바깥 법선
    ob = (oc, os_) if oend == "start" else (-oc, -os_)   # 상대 벽이 모서리에서 멀어지는 방향
    wa = (c, s) if end == "start" else (-c, -s)           # w 가 모서리에서 멀어지는 방향
    inner = n[0] * ob[0] + n[1] * ob[1] > 0
    lo = (-os_, oc)                              # 상대 벽의 왼쪽 법선
    dot = lo[0] * wa[0] + lo[1] * wa[1]
    sb = (1 if dot > 0 else -1) * (1 if inner else -1)
    return (o, sb)


def _corner_u(g, w, o, sd, sb, dd):
    """w 의 면선(원점에서 면 방향으로 sd*(h_w + dd))과 상대 o 의 면선(sb*(h_o + dd))이 만나는 점의 w 축 위 u."""
    x, y, c, s, _ = g.q(Q.wall_frame, w)
    ox, oy, oc, os_, _ = g.q(Q.wall_frame, o)
    hw = Q.el(g, w)["params"]["thickness"] / 2.0
    ho = Q.el(g, o)["params"]["thickness"] / 2.0
    va = sd * (hw + dd)
    vb = sb * (ho + dd)
    lb = (-os_, oc)
    den = lb[0] * c + lb[1] * s
    return (vb - (lb[0] * (x - ox) + lb[1] * (y - oy)) - va * (lb[0] * -s + lb[1] * c)) / den


def _face_range(g, w, sd):
    """면 sd 의 d = 0 면선 범위 (시작 u, 끝 u): 몸체 범위(wall_extent) 위에 L 조인 끝은 짝 면선과의 교점으로 바꾼다."""
    a, b = g.q(Q.wall_extent, w)
    for end in ("start", "end"):
        cr = g.q(_corner, w, end, sd)
        if cr is None:
            continue
        u = g.q(_corner_u, w, cr[0], sd, cr[1], 0.0)
        if end == "start":
            a = u
        else:
            b = u
    return (a, b)


def _mitre(g, w, ikey, end, sd):
    """끝 end 를 연귀로 자를 상대가 있으면 (상대 벽 o, 상대 면 부호 sB), 없으면 None: 상대 벽에 프로파일·모드·원점이 같고 짝 면에 붙은 항목이 있어야 한다."""
    cr = g.q(_corner, w, end, sd)
    if cr is None:
        return None
    o, sb = cr
    key = WS.profile_key(_item(g, w, ikey)["p"])
    for ot in g.q(wall_items, o):
        if (-1 if ot["p"]["face"] == "exterior" else 1) == sb and WS.profile_key(ot["p"]) == key:
            return cr
    return None


# ---------------------------------------------------------------- 형상
def _zorigin(g, w, p):
    wp = Q.el(g, w)["params"]
    elev = g.q(Q.level_info, g.q(Q.wall_level, w))[1]
    base = elev + (WT.base(wp) if p.get("anchor", "base") == "base" else WT.top_rel(wp))
    return base + float(p.get("z", 0.0))


def _build(g, w, key, poke):
    """항목 하나의 형상: ({"u0", "u1", "verts", "faces"(세계 좌표·절대 z), "len"}, ...) 또는 ()(호스트를 읽을 수 없거나 맞지 않을 때).
    poke 면 IFC 개구(홈) 솔리드(벽면 밖으로 내민 프로파일)다."""
    it = _item(g, w, key)
    if it is None:
        return ()
    p = it["p"]
    wp = Q.el(g, w)["params"]
    h = wp["thickness"] / 2.0
    if WS.reveal_fit(p, wp["thickness"]) is not None:
        return ()
    sd = -1.0 if p["face"] == "exterior" else 1.0
    sg = 1.0 if p["mode"] == "sweep" else -1.0   # 프로파일 d 를 벽면에서 바깥(+) 으로 놓는 부호: 리빌은 벽 속(안쪽)
    loop = WS.ifc_profile(p) if (poke and p["mode"] == "reveal") else WS.profile_loop(p)
    z0 = _zorigin(g, w, p)
    zlo, zhi = z0 + min(q[1] for q in loop), z0 + max(q[1] for q in loop)
    ai = g.q(Q.wall_arc, w)
    x, y, c, s, _ = g.q(Q.wall_frame, w)
    a, b = g.q(_face_range, w, int(sd)) if ai is None else g.q(Q.wall_extent, w)
    ex = p.get("ext", [0.0, 0.0])
    a, b = a - ex[0], b + ex[1]
    if b - a < WS.SEG_MIN:
        return ()
    cuts = [(o[0], o[1]) for o in g.q(D.wall_openings, w) if o[2] < zhi - EPS and o[3] > zlo + EPS]
    segs = WS.cut_intervals(a, b, cuts)
    mit = {}
    if ai is None:
        for end in ("start", "end"):
            m = g.q(_mitre, w, key, end, int(sd))
            if m is not None:
                mit[end] = m
    out = []
    for u0, u1, cut0, cut1 in segs:
        if ai is None:
            rings = []
            for u, end, cutd in ((u0, "start", cut0), (u1, "end", cut1)):
                m = mit.get(end) if not cutd else None
                ring = []
                for d, z in loop:
                    dd = sg * d
                    uu = u
                    if m is not None:
                        uu = g.q(_corner_u, w, m[0], int(sd), m[1], dd) + (-ex[0] if end == "start" else ex[1])
                    v = sd * (h + dd)
                    ring.append((round(x + uu * c - v * s, 6), round(y + uu * s + v * c, 6), round(z0 + z, 6)))
                rings.append(ring)
            length = u1 - u0
        else:
            us = AG.breaks(ai, u0, u1)
            rings = []
            ok = True
            for u in us:
                ring = []
                for d, z in loop:
                    v = sd * (h + sg * d)
                    if ai[2] - ai[4] * v < 1.0:   # 안쪽 반지름이 사라진다: 이 항목은 형상이 없다
                        ok = False
                        break
                    px, py = AG.point(ai, u, v)
                    ring.append((round(px, 6), round(py, 6), round(z0 + z, 6)))
                if not ok:
                    break
                rings.append(ring)
            if not ok:
                return ()
            length = (u1 - u0) * (ai[2] - ai[4] * sd * h) / ai[2]
        verts, faces = WS.mesh_from_rings(rings)
        out.append({"u0": u0, "u1": u1, "verts": verts, "faces": faces, "len": length})
    return tuple(out)


def item_geom(g, w, key):
    """항목 하나의 도면·수량용 형상(세계 좌표, 절대 z). 형상이 없으면 ()."""
    return g.q(_build, w, key, False)


def item_ifc(g, w, key):
    """IFC 부속용 형상(리빌은 벽면 밖으로 내민 홈 솔리드)."""
    return g.q(_build, w, key, True)


def item_measure(g, w, key):
    """(길이 mm, 프로파일 넓이 mm², 부피 mm³) 또는 None. 부피 = 조각 다면체 부피의 합(리빌은 판 홈의 부피)."""
    segs = g.q(item_geom, w, key)
    if not segs:
        return None
    it = _item(g, w, key)
    return (sum(s["len"] for s in segs), WS.loop_area(WS.profile_loop(it["p"])), sum(WS.mesh_volume(s["verts"], s["faces"]) for s in segs))


def wall_totals(g, w):
    """벽 w 의 (스윕 부피, 스윕 길이, 리빌 부피, 리빌 길이) mm³·mm. 항목이 없으면 (0, 0, 0, 0)."""
    sv = sl = rv = rl = 0.0
    for it in g.q(wall_items, w):
        m = g.q(item_measure, w, it["key"])
        if m is None:
            continue
        if it["p"]["mode"] == "sweep":
            sv += m[2]
            sl += m[0]
        else:
            rv += m[2]
            rl += m[0]
    return (sv, sl, rv, rl)


def wall_sweep_pieces(g, w) -> tuple:
    """벽 w 의 스윕(돌출) 재료 물량 조각 ((재료 이름 또는 None, 부피 mm³), ...)(항목 순). 리빌은 벽 부피를 줄이는 것이라 여기 없다. 형상이 없으면 빠진다."""
    out = []
    for it in g.q(wall_items, w):
        if it["p"]["mode"] != "sweep":
            continue
        m = g.q(item_measure, w, it["key"])
        if m is not None:
            out.append((it["p"].get("material"), m[2]))
    return tuple(out)


def sweep_use(p) -> str:
    return {"molding": "MOLDING", "skirting": "SKIRTINGBOARD"}[p.get("use", "molding")]


def wall_ifc_parts(g, w):
    """벽 w 의 IFC 부속 명세 ((이름표, 클래스, 이름, PredefinedType, 재료 또는 None, ((지역 꼭짓점, 면), ...)), ...). 항목이 없으면 ().
    지역 좌표 = 벽 배치 틀(시작점·방향) 안, z 는 레벨 기준."""
    if not g.q(any_sweeps):
        return ()
    items = g.q(wall_items, w)
    if not items:
        return ()
    x, y, c, s, _ = g.q(Q.wall_frame, w)
    elev = g.q(Q.level_info, g.q(Q.wall_level, w))[1]
    out = []
    for it in sorted(items, key=lambda i: i["key"]):
        segs = g.q(item_ifc, w, it["key"])
        if not segs:
            continue
        p = it["p"]
        cls, pre = ("IfcCovering", sweep_use(p)) if p["mode"] == "sweep" else ("IfcOpeningElement", "RECESS")
        out.append((it["key"], cls, str(it["name"]), pre, p.get("material"),
                    tuple((WS.to_local(sg["verts"], x, y, c, s, elev), sg["faces"]) for sg in segs)))
    return tuple(out)


def wall_sweep_summary(g, w) -> tuple:
    """벽 일람표·목록용 항목 요약 ((key, 모드, 이름, 출처, 길이, 부피), ...)."""
    out = []
    for it in g.q(wall_items, w):
        m = g.q(item_measure, w, it["key"])
        out.append((it["key"], it["p"]["mode"], str(it["name"]), it["src"][0], None if m is None else round(m[0], 3), None if m is None else round(m[2], 3)))
    return tuple(out)


def sweep_tagpos(g, rid):
    """행 rid 의 태그 기준점(첫 조각 면선의 가운데, 세계 x·y) 또는 None."""
    row = Q.el(g, rid)
    if row is None:
        return None
    w = row["params"]["host"]
    wr = Q.el(g, w)
    if wr is None or wr["kind"] != "wall":
        return None
    key = f"{row['params']['mode']}:{rid}"
    segs = g.q(item_geom, w, key)
    if not segs:
        return None
    vs = segs[0]["verts"]
    return (sum(v[0] for v in vs) / len(vs), sum(v[1] for v in vs) / len(vs))
