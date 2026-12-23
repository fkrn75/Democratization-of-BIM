# SPDX-License-Identifier: MPL-2.0
"""호스트 벽의 위·아래로 나간 문·창 알림(W2 백다섯 번째 PR, baseline.md 164절).

queries.door_status 는 가로(벽 끝)만 본다. 그 값은 일람표·파생 해시에 실려 이미 있는 모델의 해시를 바꾸므로 넓히지 않고, 세로 판정은 여기에 따로 둔다.
model.validate 는 `door_vertical` 로 저작 문을 보고, 엔진 훅 `warn_vertical` 은 커맨드 하나가 만든(또는 값을 바꾼) 어긋남만 경고한다.
거절 규칙은 바꾸지 않는다: 여기는 경고만 한다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from dobim_core import kinds as K
from dobim_core import solids as SO
from dobim_core import walltop as WT
from dobim_core.errors import DobimError
from dobim_core.family import spec as FS
from dobim_core.family.recipe import FamilyError

EPS = 1e-6          # mm: 문 위 끝이 벽 위 끝과 같은 것은 정상이다(부동소수 잡음 포함)
SHOWN = 3           # 한 커맨드에서 이보다 많이 생기면 한 줄로 묶어 개수와 앞의 몇 개만 적는다
VKEYS = ("height", "base_offset", "top_profile", "thickness", "axis", "arc")   # 문·창의 세로 판정이 달라질 수 있는 벽 값(두께·축선은 패밀리 평가·also_cuts 가 읽는다)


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
