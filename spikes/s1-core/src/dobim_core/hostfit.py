# SPDX-License-Identifier: MPL-2.0
"""호스트 벽의 위·아래로 나간 문·창 알림(W2 백다섯 번째 PR, baseline.md 164절)과, 이미 어긋난 요소의 편집 판정(W2 백여섯 번째 PR, 165절).

queries.door_status 는 가로(벽 끝)만 본다. 그 값은 일람표·파생 해시에 실려 이미 있는 모델의 해시를 바꾸므로 넓히지 않고, 세로 판정은 여기에 따로 둔다.
model.validate 는 `door_vertical` 로 저작 문을 보고, 엔진 훅 `warn_vertical` 은 커맨드 하나가 만든(또는 값을 바꾼) 어긋남만 경고한다.
경고 훅은 거절 규칙을 바꾸지 않는다. 배치 검사가 거절하려 할 때만 `before_row` 로 커맨드 전 상태와 견줘, 이미 있던 어긋남이 새로 생기거나 커지지 않으면 받는다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from math import hypot, inf, sqrt

from dobim_core import arcgeom as AG
from dobim_core import hostvoid as HV
from dobim_core import kinds as K
from dobim_core import solids as SO
from dobim_core import walltop as WT
from dobim_core import wallsweeps as WS
from dobim_core.errors import DobimError
from dobim_core.family import spec as FS
from dobim_core.family.recipe import FamilyError

EPS = 1e-6          # mm: 문 위 끝이 벽 위 끝과 같은 것은 정상이다(부동소수 잡음 포함)
SHOWN = 3           # 한 커맨드에서 이보다 많이 생기면 한 줄로 묶어 개수와 앞의 몇 개만 적는다
VKEYS = ("height", "base_offset", "top_profile", "thickness", "axis", "arc")   # 문·창의 세로 판정이 달라질 수 있는 벽 값(두께·축선은 패밀리 평가·also_cuts 가 읽는다)


def before_row(ctx, eid: str):
    """이 커맨드가 시작하기 전의 행(이 커맨드가 만든 것이면 None). 커맨드 중간에 미리 써 둔 값(트림이 당긴 개구부·문 offset 등)과 견주지 않으려고 효과의 첫 옛 값을 본다.
    배치 검사가 거절하려 할 때만 부르므로 정상 경로에는 비용이 없다."""
    for e in ctx.effects:
        if e[0] == "el" and e[1] == eid:
            return e[2]
    return ctx.st.el.get(eid)


def outer_over(wp: dict) -> list:
    """상단 윤곽이 없는 벽의 모양 개구부 중 벽 입면(축 길이 x 바닥~바닥+height) 밖인 것 [(개구부, (시작, 끝, 아래, 위) 넘친 길이)]."""
    ln = _wall_length(wp)
    b0 = WT.base(wp)
    top = b0 + wp["height"]
    outer = [(0.0, b0), (ln, b0), (ln, top), (0.0, top)]
    out = []
    for o in wp.get("openings", ()):
        loop = SO.opening_loop(o)
        if not any(SO.point_in(q, outer) < 0 for q in loop):
            continue
        us, zs = [q[0] for q in loop], [q[1] for q in loop]
        out.append((o, (max(0.0, -min(us)), max(0.0, max(us) - ln), max(0.0, b0 - min(zs)), max(0.0, max(zs) - top))))
    return out


def _wall_length(wp: dict) -> float:
    ax = wp["axis"]
    if "arc" in wp:
        return AG.length(AG.info(ax, wp["arc"]))
    return sqrt((ax[2] - ax[0]) ** 2 + (ax[3] - ax[1]) ** 2)


def _not_larger(new: tuple, old: tuple) -> bool:
    return all(a <= b + EPS for a, b in zip(new, old))


def _openings_not_worse(old: dict, new: dict) -> bool:
    """새 벽의 윤곽 밖 개구부마다 옛 벽의 윤곽 밖 개구부 하나가 대응하고 네 방향 모두 넘친 길이가 크지 않은가.
    대응: 값이 같은 것, 다음 모양·위치·폭이 같은 것(세로만 고침), 마지막으로 목록 길이가 같으면 같은 번호(가로·치수 고침)."""
    pool = outer_over(old)
    if not pool:
        return False
    old_list, new_list = old.get("openings", []), new.get("openings", [])
    todo = outer_over(new)
    pairs = (lambda a, b: a == b,
             lambda a, b: all(a[k] == b[k] for k in ("shape", "offset", "width")),
             lambda a, b: len(old_list) == len(new_list) and old_list.index(b) == new_list.index(a))
    for same in pairs:
        rest = []
        for o, over in todo:
            hit = next((i for i, (p, was) in enumerate(pool) if same(o, p) and _not_larger(over, was)), None)
            if hit is None:
                rest.append((o, over))
            else:
                pool.pop(hit)
        todo = rest
    return not todo


def huge_outline() -> list:
    """윤곽 검사만 빼고 나머지(개구부 값·겹침)를 그대로 검사할 때 쓰는 아주 큰 윤곽."""
    m = 1e15
    return [(-m, -m), (m, -m), (m, m), (-m, m)]


def wall_params_error(ctx, wid: str, p: dict) -> str | None:
    """K.row_params_error("wall", p) 와 같되, 모양 개구부가 벽 윤곽 밖이라는 거절만은 이 커맨드 전부터 있던 어긋남이 새로 생기거나 커지지 않으면 넘긴다.
    상단 윤곽이 있는 벽은 넘기지 않는다(level.set 이 낮추지 않으므로 어긋날 길이 없다). 겹침·값 검사는 그대로다."""
    why = K.row_params_error("wall", p)
    if why is None or ctx is None or not why.startswith("wall.openings: ") or "윤곽 밖" not in why or "top_profile" in p:
        return why
    r0 = before_row(ctx, wid)
    if r0 is None or r0["kind"] != "wall" or "top_profile" in r0["params"] or not outer_over(r0["params"]):
        return why
    other = SO.openings_problem(huge_outline(), p["openings"], absolute_sill="base_offset" in p)
    if other:
        return f"wall.openings: {other}"
    return None if _openings_not_worse(r0["params"], p) else why


def void_still_ok(wp: dict, others: list, d: dict, old: dict | None) -> bool:
    """벽 개구 맞춤 검사가 "윤곽 밖"으로 거절할 때 받아도 되는가. 다른 개구부의 윤곽 밖은 이 커맨드가 만든 것이 아니므로 넘긴다.
    d 는 벽 안이거나, 같은 호스트의 옛 값 old 가 이미 밖이었고 네 방향 모두 커지지 않아야 한다. 겹침·값 검사는 그대로다(상단 윤곽 벽은 넘기지 않는다)."""
    if "top_profile" in wp or SO.openings_problem(huge_outline(), others + [d], absolute_sill=True):
        return False
    now = outer_over(dict(wp, openings=[d]))
    if not now:
        return True
    if old is None:
        return False
    was = outer_over(dict(wp, openings=[old]))
    return bool(was) and _not_larger(now[0][1], was[0][1])


AREA_TOL = 1.0      # mm²: 호스트 밖 넓이가 이만큼 늘어난 것은 계산 잡음으로 본다
DIST_TOL = 0.01     # mm: 호스트 밖으로 가장 멀리 나간 거리의 허용 잡음


def _distance(q, host) -> float:
    """점 q 가 다각형 host 밖이면 경계까지의 거리, 안이나 경계 위면 0."""
    if K.point_in_polygon(q, host) >= 0:
        return 0.0
    best = inf
    x, y = q
    for i in range(len(host)):
        ax, ay = host[i]
        bx, by = host[(i + 1) % len(host)]
        dx, dy = bx - ax, by - ay
        ll = dx * dx + dy * dy
        t = 0.0 if ll == 0 else min(1.0, max(0.0, ((x - ax) * dx + (y - ay) * dy) / ll))
        best = min(best, hypot(x - ax - t * dx, y - ay - t * dy))
    return best


def plate_over(loop, host) -> tuple[float, float]:
    """판·지붕·천장 개구 고리가 호스트 다각형 밖으로 넘친 정도 (밖 넓이 mm², 가장 먼 거리 mm). 거리는 개구 경계선 위의 점에서 잰다.
    거리 함수는 1-립시츠라 (양 끝 값의 합 + 길이)/2 가 지금 최댓값보다 크지 않은 구간은 더 나누지 않는다(DIST_TOL 안에서 정확하다)."""
    lp = [(float(q[0]), float(q[1])) for q in loop]
    area = max(0.0, abs(HV.area2(lp)) / 2.0 - HV.overlap_area(lp, host))
    ds = [_distance(q, host) for q in lp]
    best = max(ds)
    todo = [(lp[i], lp[(i + 1) % len(lp)], ds[i], ds[(i + 1) % len(lp)]) for i in range(len(lp))]
    while todo:
        a, b, da, db = todo.pop()
        ln = hypot(b[0] - a[0], b[1] - a[1])
        if (da + db + ln) / 2.0 <= best + DIST_TOL:
            continue
        m = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        dm = _distance(m, host)
        best = max(best, dm)
        todo += [(a, m, da, dm), (m, b, dm, db)]
    return (area, best)


def plate_not_worse(new_loop, old_loop, host) -> bool:
    """새 고리의 넘친 정도가 옛 고리보다 넓이·거리 둘 다 크지 않은가."""
    area, dist = plate_over(new_loop, host)
    was_area, was_dist = plate_over(old_loop, host)
    return area <= was_area + AREA_TOL and dist <= was_dist + DIST_TOL


def wall_top(wp: dict, x0: float, x1: float) -> float:
    """벽 윗면의 레벨 기준 높이(가로 구간 [x0, x1] 위에서 가장 낮은 값). 상단 윤곽이 없으면 바닥 오프셋 + height."""
    prof = wp.get("top_profile")
    if prof is None:
        return WT.base(wp) + wp["height"]
    return WT.zmin(prof, x0, x1)


def door_vertical(wp: dict, dp: dict) -> tuple[float, float]:
    """저작 문이 벽의 위·아래로 나간 길이 (위, 아래) mm. 나가지 않으면 0.0."""
    half = dp["width"] / 2.0
    up = dp["sill"] + dp["height"] - wall_top(wp, dp["offset"] - half, dp["offset"] + half)
    down = WT.base(wp) - dp["sill"]
    return (up if up > EPS else 0.0, down if down > EPS else 0.0)


def opening_vertical(wp: dict, o: dict) -> tuple[float, float]:
    """벽 모양 개구부·벽 개구 객체 하나(o: walls openings 한 항목 꼴)가 벽의 위·아래로 나간 길이 (위, 아래) mm."""
    u0, u1, z0, _, zt = SO.opening_box(o)
    up = zt - wall_top(wp, u0, u1)
    down = WT.base(wp) - z0
    return (up if up > EPS else 0.0, down if down > EPS else 0.0)


def shape_openings_over(wp: dict) -> tuple[int, float, float]:
    """벽 params 의 모양 개구부 중 벽 높이 밖인 것의 (개수, 가장 큰 위 넘침, 가장 큰 아래 넘침). level.set 이 height 를 다시 맞춘 벽에서 생긴다(wall.set 은 거절한다)."""
    ups = [opening_vertical(wp, o) for o in wp.get("openings", ())]
    bad = [v for v in ups if v[0] or v[1]]
    return (len(bad), max((v[0] for v in bad), default=0.0), max((v[1] for v in bad), default=0.0))


def wall_range(wp: dict) -> str:
    """벽 전체의 "레벨 기준 b~t mm"(상단 윤곽이 있으면 t 는 가장 낮은 점)."""
    prof = wp.get("top_profile")
    top = WT.base(wp) + wp["height"] if prof is None else WT.zmin(prof)
    return f"레벨 기준 {WT.base(wp):g}~{top:g}mm"


def shape_line(wid: str, wp: dict) -> str:
    n, up, down = shape_openings_over(wp)
    return f"벽 {wid} 의 모양 개구부 {n}개가 벽({wall_range(wp)})의 {side_text(up, down)} 나간다: 벽을 높이거나 개구부를 고치세요"


def void_line(oid: str, wid: str, wp: dict, up: float, down: float) -> str:
    return f"벽 개구 {oid} 가 호스트 벽 {wid}({wall_range(wp)})의 {side_text(up, down)} 나간다: 벽을 높이거나 개구를 고치세요"


def wall_voids_on(st) -> list:
    """저작 벽 개구 객체 [(개구 id, 벽 id)] (id 순)."""
    out = []
    for oid in sorted(st.by_kind.get("opening", ())):
        r = st.el[oid]
        p = r["params"]
        if r["origin"] != "authored" or p.get("mode") != "wall":
            continue
        w = st.el.get(p["host"])
        if w is not None and w["kind"] == "wall" and w["origin"] == "authored":
            out.append((oid, p["host"]))
    return out


# ---------------------------------------------------------------- 벽 스윕·리빌(W2 백일곱 번째 PR, baseline.md 166절)
def _sweep_items(wp: dict, tp: dict | None, rows: list) -> list:
    """벽 params wp 에 붙는 스윕·리빌 [(열쇠, 표시 이름, params)]: 유형 항목(tp = 유형 params, replaces 로 대신한 것 제외) 다음 인스턴스 행(rows = [(id, params)], off 제외).
    규칙은 wallsweep_q.wall_items 와 같다."""
    replaced = {p["replaces"] for _, p in rows if "replaces" in p}
    out = [(("t", p["name"]), p["name"], p) for p in (tp or {}).get("sweeps", ()) if p["name"] not in replaced]
    return out + [(("r", r), p.get("name") or r, p) for r, p in rows if not p.get("off")]


def sweep_over(wp: dict, tp: dict | None, rows: list) -> dict:
    """벽 높이를 바꾸면 벽 밖에 남는 항목 {열쇠: (위, 아래, 모드, 이름, 항목 아래 끝, 위 끝)} mm(레벨 기준).
    밑면 기준(anchor=base) 항목은 벽 위로, 윗면 기준(top) 항목은 벽 아래로 나간 길이를 본다(기준 쪽으로 벽 밖에 다는 것은 걸레받이·두겁처럼 의도한 모양이다).
    윗면이 기운 벽은 가장 낮은 점을 윗면으로 본다. 홈이 벽 두께를 넘어 형상이 없는 항목은 뺀다."""
    prof = wp.get("top_profile")
    b0 = WT.base(wp)
    top = b0 + wp["height"] if prof is None else WT.zmin(prof)
    out = {}
    for key, label, p in _sweep_items(wp, tp, rows):
        if WS.reveal_fit(p, wp["thickness"]) is not None:
            continue
        zs = [q[1] for q in WS.profile_loop(p)]
        anchor = p.get("anchor", "base")
        z0 = (b0 if anchor == "base" else WT.top_rel(wp)) + float(p.get("z", 0.0))
        lo, hi = z0 + min(zs), z0 + max(zs)
        up = hi - top if anchor == "base" else 0.0
        down = b0 - lo if anchor == "top" else 0.0
        if up > EPS or down > EPS:
            out[key] = (max(up, 0.0), max(down, 0.0), p["mode"], label, lo, hi)
    return out


def sweep_line(wid: str, wp: dict, got: tuple) -> str:
    up, down, mode, label, lo, hi = got
    word = "스윕" if mode == "sweep" else "리빌"
    return (f"벽 {wid} 의 {word} {label}(레벨 기준 {lo:g}~{hi:g}mm)가 벽({wall_range(wp)})의 {side_text(up, down)} 나간다: "
            f"벽을 높이거나 {word}의 z·높이를 고치세요")


def _sweep_rows(st) -> dict:
    """{벽 id: [(행 id, params), ...]}(id 순, 저작 행만)."""
    out: dict = {}
    for r in sorted(st.by_kind.get("wallsweep", ())):
        row = st.el[r]
        if row["origin"] == "authored":
            out.setdefault(row["params"]["host"], []).append((r, row["params"]))
    return out


def _has_sweeps(st) -> bool:
    return bool(st.by_kind.get("wallsweep")) or any(st.el[t]["params"].get("sweeps") for t in st.by_kind.get("walltype", ()))


def _type_of(st, wp: dict) -> dict | None:
    r = st.el.get(wp.get("wtype"))
    return None if r is None else r["params"]


def sweep_advice(st) -> list:
    """model.validate 안내: 저작 벽마다, 벽 높이 밖에 남은 스윕·리빌 항목 하나에 한 문장."""
    if not _has_sweeps(st):
        return []
    rows = _sweep_rows(st)
    out = []
    for wid in sorted(st.by_kind.get("wall", ())):
        r = st.el[wid]
        if r["origin"] != "authored":
            continue
        wp = r["params"]
        got = sweep_over(wp, _type_of(st, wp), rows.get(wid, []))
        out.extend(sweep_line(wid, wp, got[k]) for k in sorted(got))
    return out


def _warn_sweeps(ctx, first: dict) -> None:
    """커맨드 하나가 만든(또는 넘친 길이를 바꾼) 벽 밖 스윕·리빌을 경고한다. first = 이 커맨드 전의 행."""
    st = ctx.st
    if not _has_sweeps(st):
        return
    rows = _sweep_rows(st)
    walls: set = set()
    for eid, old in first.items():
        row = st.el.get(eid)
        if row is None:
            continue
        if row["kind"] == "wall":
            if old is None or any(old["params"].get(k) != row["params"].get(k) for k in VKEYS + ("wtype",)):
                walls.add(eid)
        elif row["kind"] == "wallsweep":
            walls.add(row["params"]["host"])
        elif row["kind"] == "walltype":
            walls.update(st.inn.get(("of_type", eid), ()))
    found = []   # (짧은 표기, 문장)
    for wid in sorted(walls):
        r = st.el.get(wid)
        if r is None or r["kind"] != "wall" or r["origin"] != "authored":
            continue
        wp = r["params"]
        now = sweep_over(wp, _type_of(st, wp), rows.get(wid, []))
        if not now:
            continue
        was: dict = {}
        before = first[wid] if wid in first else r
        if before is not None:
            bp = before["params"]
            tid = bp.get("wtype")
            tr = first[tid] if tid in first else st.el.get(tid)
            had = [(i, p) for i, p in rows.get(wid, []) if i not in first]
            had += [(i, o["params"]) for i, o in first.items() if o is not None and o["kind"] == "wallsweep" and o["params"]["host"] == wid]
            was = sweep_over(bp, None if tr is None else tr["params"], sorted(had))
        for k in sorted(now):
            if k == ("r", getattr(ctx, "empty_item", None)):   # 이 커맨드가 이미 "형상이 없다"고 말한 항목(W2 백여덟 번째 PR): 기존 문장이 우선이다
                continue
            old = was.get(k)
            if old is not None and abs(now[k][0] - old[0]) <= EPS and abs(now[k][1] - old[1]) <= EPS:
                continue
            found.append((f"{wid} 의 {now[k][3]}({side_text(now[k][0], now[k][1])})", sweep_line(wid, wp, now[k])))
    if len(found) <= SHOWN:
        for _, line in found:
            ctx.warn(line)
    else:
        head = ", ".join(short for short, _ in found[:SHOWN])
        ctx.warn(f"벽 높이 밖에 남은 스윕·리빌 {len(found)}개: {head} 외 {len(found) - SHOWN}개. model.validate 로 모두 보인다")


def range_text(wp: dict, dp: dict) -> str:
    """"레벨 기준 b~t mm": 문이 놓인 구간의 벽 아래·위 높이."""
    half = dp["width"] / 2.0
    return f"레벨 기준 {WT.base(wp):g}~{wall_top(wp, dp['offset'] - half, dp['offset'] + half):g}mm"


def side_text(up: float, down: float) -> str:
    return " ".join(([f"위로 {up:.1f}mm"] if up else []) + ([f"아래로 {down:.1f}mm"] if down else []))


def _family_vertical(ctx, wp: dict, p: dict, cache: dict) -> tuple[float, float, str]:
    """호스팅 패밀리 인스턴스(params p)의 개구부가 벽(params wp) 높이 밖으로 나간 길이 (위, 아래, 평가 실패 문장)."""
    tp = ctx.st.el[p["type"]]["params"]
    key = (p["type"], repr(p["values"]), wp["thickness"], wp["height"])
    got = cache.get(key)
    if got is None:
        try:
            ev = FS.finst_eval(tp, {"values": p["values"]}, {"host_thickness": wp["thickness"], "host_height": wp["height"]})
            got = (ev.get("cut"), "")
        except FamilyError as ex:
            got = (None, ex.issues[0].message)
        cache[key] = got
    cut, err = got
    if not cut:
        return (0.0, 0.0, err)
    z0, z1 = cut["z"]
    base = WT.base(wp)
    up = p["elevation"] + z1 - (base + wp["height"])
    down = base - (p["elevation"] + z0)
    return (up if up > 1e-9 else 0.0, down if down > 1e-9 else 0.0, "")   # 여유는 commands_family.check_fit 의 세로 판정과 같다


def _served(ctx, w: str, wp: dict, p: dict, cache: dict) -> bool:
    """넘친 부분을 함께 자르는 벽(also_cuts)이 받아 주는가: 배치 규칙(check_fit)을 그대로 부른다."""
    if not p.get("also_cuts"):
        return False
    from dobim_core.commands_family import check_fit
    cut = cache[(p["type"], repr(p["values"]), wp["thickness"], wp["height"])][0]
    try:
        check_fit(ctx, w, wp, p["offset"], p["elevation"], cut, p["values"], p.get("rotation", 0.0), p["also_cuts"])
    except DobimError as ex:
        return not ex.path.endswith("/elevation")   # 가로 넘침은 세로 알림의 몫이 아니다(model.validate 가 본다)
    return True


def warn_vertical(ctx, name: str) -> None:
    """커맨드 하나가 끝난 직후의 엔진 훅: 그 커맨드 때문에 벽 위·아래로 나가게 된(또는 나간 길이가 달라진) 저작 문·호스팅 패밀리·벽 개구를 경고한다.
    되돌리기·병합은 보지 않는다(commands_spacebound.warn_wall_edits 와 같다). 해당이 없으면 응답은 이전과 같다."""
    st = ctx.st
    if not ctx.effects or name.startswith(("history.", "merge.")):
        return
    first: dict = {}        # id -> 이 커맨드 전의 행(만들었으면 None)
    old_host: dict = {}     # 문·인스턴스 id -> 이 커맨드 전의 호스트
    new_link: set = set()
    for e in ctx.effects:
        if e[0] == "el":
            first.setdefault(e[1], e[2])
        elif e[0] == "rel" and e[1] == "hosts":
            if e[5] == 0 and e[3] not in new_link:
                old_host.setdefault(e[3], e[2])
            elif e[5] == 1:
                new_link.add(e[3])
    cand: set = set()
    walls: list = []   # 세로 값이 달라진(또는 새로 생긴) 벽
    for eid, old in first.items():
        row = st.el.get(eid)
        if row is None:
            continue
        if row["kind"] in ("door", "finst"):
            cand.add(eid)
        elif row["kind"] == "wall" and (old is None or any(old["params"].get(k) != row["params"].get(k) for k in VKEYS)):
            cand.update(st.out.get(("hosts", eid), ()))
            walls.append(eid)
        elif row["kind"] == "opening":
            cand.add(eid)
    cand |= new_link
    if walls:
        changed = set(walls)
        cand.update(o for o, w in wall_voids_on(st) if w in changed)
    cache: dict = {}
    found = []   # (id, 짧은 표기, 문장)
    for eid in sorted(cand):
        row = st.el.get(eid)
        if row is None or row["kind"] not in ("door", "finst") or row["origin"] != "authored":
            continue
        hosts = st.inn.get(("hosts", eid), ())
        if len(hosts) != 1:
            continue
        w = next(iter(hosts))
        wr = st.el.get(w)
        if wr is None or wr["kind"] != "wall" or wr["origin"] != "authored":
            continue
        wp, p = wr["params"], row["params"]
        before_row = first[eid] if eid in first else row
        was_w = old_host.get(eid, w)
        was_wr = first[was_w] if was_w in first else st.el.get(was_w)
        had = before_row is not None and was_wr is not None and (eid not in new_link or eid in old_host)
        if row["kind"] == "door":
            up, down = door_vertical(wp, p)
            if not up and not down:
                continue
            if had and all(abs(a - b) <= EPS for a, b in zip((up, down), door_vertical(was_wr["params"], before_row["params"]))):
                continue
            line = f"문 {eid} 가 호스트 벽 {w}({range_text(wp, p)})의 {side_text(up, down)} 나간다: 문 높이를 줄이거나 벽을 높이세요"
        else:
            up, down, err = _family_vertical(ctx, wp, p, cache)
            if err:
                if had and _family_vertical(ctx, was_wr["params"], before_row["params"], cache)[2] == err:
                    continue
                found.append((eid, f"{eid}(평가 실패)", f"패밀리 인스턴스 {eid} 를 새 벽 치수로 평가할 수 없다: {err}"))
                continue
            if not up and not down:
                continue
            if had and all(abs(a - b) <= EPS for a, b in zip((up, down), _family_vertical(ctx, was_wr["params"], before_row["params"], cache)[:2])):
                continue
            if _served(ctx, w, wp, p, cache):
                continue
            line = (f"패밀리 인스턴스 {eid} 의 개구부가 호스트 벽 {w}(레벨 기준 {WT.base(wp):g}~{WT.base(wp) + wp['height']:g}mm)의 "
                    f"{side_text(up, down)} 나간다")
        found.append((eid, f"{eid}({side_text(up, down)})", line))
    for wid in sorted(walls):   # 모양 개구부: level.set 이 낮춘 벽에서 조용히 생긴다
        wr = st.el[wid]
        if wr["origin"] != "authored" or "openings" not in wr["params"]:
            continue
        now = shape_openings_over(wr["params"])
        if not now[0] or (first[wid] is not None and shape_openings_over(first[wid]["params"]) == now):
            continue
        found.append((wid, f"{wid}(개구부 {side_text(now[1], now[2])})", shape_line(wid, wr["params"])))
    for oid in sorted(cand):   # 벽 개구 객체(opening.wall): wall.set 도 검사하지 않는다
        row = st.el.get(oid)
        if row is None or row["kind"] != "opening" or row["origin"] != "authored" or row["params"].get("mode") != "wall":
            continue
        w = row["params"]["host"]
        wr = st.el.get(w)
        if wr is None or wr["kind"] != "wall" or wr["origin"] != "authored":
            continue
        up, down = opening_vertical(wr["params"], K.opening_shape(row["params"]))
        if not up and not down:
            continue
        before = first[oid] if oid in first else row
        was = before["params"]["host"] if before is not None else None
        was_wr = first[was] if was in first else st.el.get(was)
        if before is not None and was_wr is not None:
            old_up, old_down = opening_vertical(was_wr["params"], K.opening_shape(before["params"]))
            if abs(up - old_up) <= EPS and abs(down - old_down) <= EPS:
                continue
        found.append((oid, f"{oid}({side_text(up, down)})", void_line(oid, w, wr["params"], up, down)))
    if len(found) <= SHOWN:
        for _, _, line in found:
            ctx.warn(line)
    elif found:
        head = ", ".join(short for _, short, _ in found[:SHOWN])
        ctx.warn(f"호스트 벽의 높이 밖으로 나간 문·창·개구 {len(found)}개: {head} 외 {len(found) - SHOWN}개. model.validate 로 모두 보인다")
    _warn_sweeps(ctx, first)
