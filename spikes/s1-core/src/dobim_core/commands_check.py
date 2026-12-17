# SPDX-License-Identifier: MPL-2.0
"""모델 품질 점검(W1 1-E, ANA-06): model.check.

model.validate 는 IFC 투영의 유효성을, annot.check 는 주석을 본다. model.check 는 모델링 실수를 찾는다(읽기 전용, 아무것도 바꾸지 않는다).
  short_wall   축 길이가 tol 보다 짧은 벽
  overlap_wall 같은 레벨에서 같은 선 위에 놓여 tol 넘게 겹친 두 벽
  duplicate    같은 종류·같은 레벨(문은 같은 호스트)에 이름만 빼고 매개변수가 똑같은 요소 묶음
  orphan       호스트 벽이 없는 문, 레벨 관계가 없는 요소
  off_level    바닥이 위 레벨 높이 이상이거나 벽 전체가 자기 레벨 아래에 있는 벽(다른 층에 놓인 셈)
  space_open   공간 경계 변 가운데 같은 레벨 벽(축선에서 두께/2 + tol 안, 평행)이 덮지 않는 구간이 tol 보다 긴 것
위상(W2 여든다섯 번째 PR, baseline.md 144절): overlap_wall·duplicate·space_open 은 어느 위상이 끝났을 때도 함께 남지 않는 쌍(한쪽을 짓기 전에 다른 쪽이 철거: 철거 벽 자리의 새 벽)을 겹침·중복으로 보지 않고
철거된 벽이 신설 공간의 경계를 닫은 것으로 보지 않는다. 판정은 간섭 검토(schedopt.phase_clash)와 같다. 위상을 쓰지 않은 프로젝트는 응답이 이전과 같다.
phase 인자(W2 여든여섯 번째 PR, baseline.md 145절): 그 위상이 끝났을 때 남은 요소(기존·신설)만 점검한다(간섭 검토의 phase 와 같다). 항목별 규약은 145.2 의 표.
view 인자(W2 여든일곱 번째 PR, baseline.md 146절): 그 뷰의 위상(phase 와 같은 뜻)과 디자인 옵션 선택(options 와 같은 뜻)을 따른다. 위상 필터(철거 표시 등)는 보이기 설정이라 걸지 않는다(면적 평면·실 경계와 같다).
  space_unenclosed  벽에서 만든 공간(space.from_walls)의 기준점이 현재 닫힌 벽 영역에 들지 않는 것(W2 일흔네 번째 PR, baseline.md 133절: 닫히지 않음)
  space_redundant   같은 위상·옵션에서 같은 영역을 둘 이상의 공간이 차지한 묶음(중복). 실 일람표·면적 평면(rooms)은 이 묶음의 면적을 한 번만 센다(W2 일흔다섯 번째 PR, baseline.md 134절)
  space_stale       벽에서 만든 공간의 저장된 경계가 현재 벽·위상·옵션으로 다시 계산한 경계와 다른 것(W2 일흔다섯 번째 PR: 낡음, space.rebound 가 바꿀 공간). 편집마다 다시 계산하지 않고 점검할 때만 본다
                    (space_unenclosed·space_redundant·space_stale 은 벽에서 만든 공간이 있는 프로젝트에서만 기본으로 본다)
  wall_join_off     조인 금지 끝(params.no_join, W2 여든아홉 번째 PR)에 조인이 걸린 벽 쌍(W2 아흔 번째 PR, baseline.md 149절). 금지를 건 뒤 벽을 옮겨 조인 지점이 금지한 끝으로 간 경우를 잡는다.
                    no_join 을 쓴 벽이 있는 프로젝트에서만 기본으로 본다(없으면 응답이 이전과 같다). 점검 범위(레벨·옵션·위상·뷰)에는 금지를 건 벽만 들고 상대 벽은 범위 밖이어도 보고한다(조인은 뷰와 무관한 모델 기하)
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

import json
from math import atan2, cos, floor, hypot, pi, sin
from typing import Literal

from pydantic import Field, model_validator

from dobim_core import fixture as F
from dobim_core import limits
from dobim_core import walltop as WT
from dobim_core.commands import OPTIONS_DESC, A, Id, Name, OptionsArg, _join_end, command
from dobim_core.errors import DobimError

CHECKS = ("short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open")   # 기본 점검 여섯 가지(이전과 같다)
SPACE_CHECKS = ("space_unenclosed", "space_redundant", "space_stale")   # W2 일흔네 번째 PR(unenclosed·redundant)·일흔다섯 번째 PR(stale): 벽에서 만든 공간(src_walls)이 있는 프로젝트에서만 기본 점검에 든다(없으면 응답이 이전과 같다). checks 로 고르면 늘 본다
JOIN_CHECKS = ("wall_join_off",)   # W2 아흔 번째 PR: 조인 금지 끝(params.no_join)을 쓴 벽이 있는 프로젝트에서만 기본 점검에 든다(없으면 응답이 이전과 같다). checks 로 고르면 늘 본다
ALL_CHECKS = CHECKS + SPACE_CHECKS + JOIN_CHECKS
Check = Literal["short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open", "space_unenclosed", "space_redundant", "space_stale", "wall_join_off"]
DUP_KINDS = ("wall", "slab", "door", "space", "stair", "railing", "roof", "solid", "finst")   # 중복을 보는 형상 요소
LEVEL_KINDS = ("wall", "slab", "stair", "space", "railing", "roof", "solid")                # 레벨 관계가 꼭 있어야 하는 요소
ANG_TOL = 0.5 * pi / 180.0      # 평행 판정 각(0.5도)
ANG_STEP = 0.002                # 겹침 후보를 묶는 각 칸(라디안)
MSG_CHARS = 120


class ModelCheck(A):
    checks: list[Check] | None = Field(None, min_length=1, max_length=len(ALL_CHECKS), description="볼 항목(생략하면 기본 항목: 앞의 여섯 가지에 더해 벽에서 만든 공간이 있으면 space_*, 조인 금지(no_join)를 쓴 벽이 있으면 wall_join_off. 그 항목들은 고르면 늘 본다)")
    level: Id | None = Field(None, description="이 레벨의 요소만 본다")
    tol: float = Field(10.0, ge=0.1, le=1000.0, description="길이 허용치 mm(짧은 벽·겹침·열린 경계)")
    options: OptionsArg | None = Field(None, description="디자인 옵션 기준(W2 예순여섯 번째 PR). " + OPTIONS_DESC + ". 이 구성에 있는 요소만 본다. "
                                       "all 이어도 같은 세트의 서로 다른 옵션에 속한 두 요소는 함께 있을 수 없어 겹친 벽·중복으로 보지 않는다")
    phase: Name | None = Field(None, description="기준 위상 이름(W2 여든여섯 번째 PR). 그 위상이 끝났을 때 남은 요소(기존·신설)만 점검한다: 철거·임시·미래·이전 철거 요소는 뺀다. "
                               "생략하면 어느 위상 끝에도 함께 남지 않는 쌍만 겹침·중복에서 뺀다. 목록에 없는 이름은 PHASE_UNKNOWN")
    view: Id | None = Field(None, description="뷰 id(W2 여든일곱 번째 PR). 그 뷰의 위상(phase 와 같은 뜻)과 옵션 선택(options 와 같은 뜻)을 따른다. 위상 필터는 걸지 않는다. phase·options 와 함께 못 쓴다")
    limit: int = Field(100, ge=1, le=1000, description="최대 개수(응답 크기 상한에 걸리면 page.truncated)")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")

    @model_validator(mode="after")
    def _view_alone(self):   # 일람표·수량(OptionScope)의 view 와 같은 규약: 뷰는 자기 위상·옵션을 따르므로 같은 것을 또 주면 거절한다
        if self.view is not None and self.options is not None:
            raise ValueError("options 와 view 는 함께 줄 수 없다(view 는 그 뷰의 옵션 선택을 따른다)")
        if self.view is not None and self.phase is not None:
            raise ValueError("phase 와 view 는 함께 줄 수 없다(view 는 그 뷰의 위상을 따른다)")
        return self


def _lv(ctx, e):
    r = ctx.rels_out("on_level", e)
    return r[0] if r else None


def _seg(p):
    x0, y0, x1, y1 = p["axis"]
    return float(x0), float(y0), float(x1), float(y1)


def _short(ctx, walls, tol):
    out = []
    for w in walls:
        x0, y0, x1, y1 = _seg(ctx.st.el[w]["params"])
        n = hypot(x1 - x0, y1 - y0)
        if n < tol:
            out.append(([w], f"벽 길이 {n:.1f}mm < {tol:g}mm"))
    return out


def _line(seg):
    """선의 방향각 [0, pi), 단위 방향, 원점에서의 수직 거리, 선 위 구간."""
    x0, y0, x1, y1 = seg
    t = atan2(y1 - y0, x1 - x0) % pi
    ux, uy = cos(t), sin(t)
    c = -uy * x0 + ux * y0
    s0, s1 = ux * x0 + uy * y0, ux * x1 + uy * y1
    return t, ux, uy, c, min(s0, s1), max(s0, s1)


def _overlap(ctx, walls, tol, conflict=None, apart=None, n_apart=None):
    """같은 레벨에서 평행하고 수직 거리가 tol 안이며 tol 넘게 겹친 벽 쌍. 각·거리 칸으로 묶어 이웃 칸만 비교한다.
    apart(위상 판정, W2 여든다섯 번째 PR)가 있으면 어느 위상이 끝났을 때도 함께 남지 않는 쌍(철거 벽 자리의 새 벽)은 겹침으로 보지 않고 n_apart[0] 에 센다."""
    st = ctx.st
    nang = int(pi / ANG_STEP) + 1
    by: dict = {}
    info = {}
    for w in walls:
        lv = _lv(ctx, w)
        t, ux, uy, c, a0, a1 = info[w] = _line(_seg(st.el[w]["params"]))
        by.setdefault((lv, int(t / ANG_STEP) % nang, floor(c / tol)), []).append(w)
    out, seen = [], set()
    for w in walls:
        lv = _lv(ctx, w)
        t, ux, uy, c, a0, a1 = info[w]
        ka, kc = int(t / ANG_STEP) % nang, floor(c / tol)
        for da in (-1, 0, 1):
            for dc in (-1, 0, 1):
                for v in by.get((lv, (ka + da) % nang, kc + dc), ()):
                    if v <= w or (w, v) in seen:
                        continue
                    if conflict is not None and conflict(w, v):   # 서로 다른 옵션의 벽은 함께 있을 수 없어 겹치지 않는다(W2 예순여섯 번째 PR)
                        continue
                    sw = st.el[w]["params"].get("stack")
                    if sw is not None and sw == st.el[v]["params"].get("stack"):   # 같은 스택 벽의 부분 벽(W2 일곱 번째 PR)은 높이로 나뉘어 겹치지 않는다
                        continue
                    t2 = info[v][0]
                    if min(abs(t - t2), pi - abs(t - t2)) > ANG_TOL:
                        continue
                    x0, y0, x1, y1 = _seg(st.el[v]["params"])   # v 의 두 끝을 w 의 선에 투영
                    d0, d1 = -uy * x0 + ux * y0 - c, -uy * x1 + ux * y1 - c
                    if max(abs(d0), abs(d1)) > tol:
                        continue
                    b0, b1 = sorted((ux * x0 + uy * y0, ux * x1 + uy * y1))
                    ov = min(a1, b1) - max(a0, b0)
                    if ov > tol:
                        seen.add((w, v))
                        if apart is not None and apart(w, v):   # 겹칠 쌍이지만 한 위상 끝에도 함께 서 있지 않다: 보고하지 않고 센다
                            n_apart[0] += 1
                            continue
                        out.append(([w, v], f"같은 선 위에서 {ov:.0f}mm 겹친다"))
    return out


CLIQUE_MAX = 64   # 중복 묶음을 함께 있을 수 있는 부분 묶음으로 나눌 때 세트 사이 조합의 상한(넘으면 세트마다 따로 나눈다)


def _cliques(members, member_of):
    """같은 묶음의 요소 id 목록을 한 구성에 함께 있을 수 있는 부분 묶음들로 나눈다(W2 예순여섯 번째 PR). 주 모델 요소는 모든 부분 묶음에 들고, 세트마다 옵션 하나씩 고른 조합이 한 부분 묶음이다.
    소속이 없으면(옵션 세트가 없는 프로젝트 포함) 묶음 그대로다."""
    main, by = [], {}
    for e in members:
        m = member_of(e)
        if m is None:
            main.append(e)
        else:
            by.setdefault(m[0], {}).setdefault(m[1], []).append(e)
    if not by:
        return [list(members)]
    combos = [[]]
    for s in sorted(by):
        combos = [c + by[s][o] for c in combos for o in sorted(by[s])]
        if len(combos) > CLIQUE_MAX:   # 조합이 너무 많다: 세트마다 따로(주 모델 + 그 세트의 옵션 하나)
            combos = [by[s][o] for s in sorted(by) for o in sorted(by[s])]
            break
    return [sorted(main + c) for c in combos]


PHASE_CLIQUE_MAX = 200   # 쌍마다 판정해 중복 묶음을 위상으로 나눌 때 묶음 크기의 상한(넘는 묶음은 위상 구간으로 나눈다: _interval_cliques. 옵션으로 갈린 큰 묶음은 나누지 않고 이전처럼 한 묶음으로 보고한다: 진짜 중복을 숨기지 않는 쪽)


def _phase_cliques(part, apart):
    """같은 묶음(id 정렬)을 어느 위상 끝에 함께 남는 요소끼리의 부분 묶음으로 나눈다(W2 여든다섯 번째 PR) -> (두 개 이상인 부분 묶음들, 함께 남지 않는 쌍 집합).
    함께 남는지는 schedopt.phase_clash 의 쌍 판정 apart 를 그대로 쓴다. 함께 남는 관계의 극대 완전 부분 묶음(Bron-Kerbosch)이고, 위상은 구간이라 부분 묶음은 많아야 요소 수만큼이다.
    함께 남지 않는 쌍이 없으면 묶음 그대로다."""
    n = len(part)
    if n > PHASE_CLIQUE_MAX:
        return [part], set()
    adj, sk = [0] * n, set()
    for i in range(n):
        for j in range(i + 1, n):
            if apart(part[i], part[j]):
                sk.add(frozenset((part[i], part[j])))
            else:
                adj[i] |= 1 << j
                adj[j] |= 1 << i
    if not sk:
        return [part], sk
    out = []

    def bk(r, p, x):
        if not p and not x:
            out.append(r)
            return
        best, bc, m = -1, -1, p | x   # 피벗: p 와 이웃이 가장 많은 꼭짓점
        while m:
            b = m & -m
            u = b.bit_length() - 1
            m ^= b
            c = bin(p & adj[u]).count("1")
            if c > bc:
                best, bc = u, c
        cand = p & ~adj[best]
        while cand:
            b = cand & -cand
            v = b.bit_length() - 1
            cand ^= b
            bk(r | b, p & adj[v], x & adj[v])
            p &= ~b
            x |= b
    bk(0, (1 << n) - 1, 0)
    cl = sorted([part[i] for i in range(n) if r >> i & 1] for r in out)
    return [c for c in cl if len(c) > 1], sk


def _interval_cliques(part, apart):
    """200 개를 넘는 같은 묶음(id 정렬)을 위상 구간으로 값싸게 나눈다(W2 여든여섯 번째 PR) -> (두 개 이상인 부분 묶음들, 함께 남지 않는 쌍 수).
    요소가 남는 위상 집합(apart.alive 의 비트)은 연속한 구간이라 함께 남는 관계는 구간 그래프다: 극대 완전 부분 묶음은 위상마다 그 위상 끝에 남는 요소의 집합 중 극대인 것이고
    (Helly) 쌍 수는 같은 집합끼리 묶어 센다(쌍마다 판정하지 않는다: O(요소 + 집합 종류^2)). _phase_cliques(Bron-Kerbosch)와 같은 결과다(시험이 무작위 구간으로 견준다).
    집합이 구간이 아니거나(위상 판정이 비트를 주지 않는 경우 포함) 함께 남지 않는 쌍이 없으면 이전처럼 한 묶음이다."""
    alive = getattr(apart, "alive", None)
    if alive is None:
        return [part], 0
    by_mask: dict = {}
    for e in part:
        m = alive(e)
        if m & (m + (m & -m)):   # 연속한 위상 구간이 아니다
            return [part], 0
        by_mask.setdefault(m, []).append(e)
    masks = list(by_mask)
    n = len(part)
    together = 0
    for i, mi in enumerate(masks):
        ci = len(by_mask[mi])
        if mi:
            together += ci * (ci - 1) // 2
        for mj in masks[i + 1:]:
            if mi & mj:
                together += ci * len(by_mask[mj])
    skipped = n * (n - 1) // 2 - together
    if not skipped:
        return [part], 0
    bits = 0
    for m in masks:
        bits |= m
    sets = []
    for v in range(bits.bit_length()):
        if bits >> v & 1:
            sets.append(frozenset(e for m in masks if m >> v & 1 for e in by_mask[m]))
    uniq = set(sets)
    best = [s for s in uniq if not any(s < t for t in uniq)]   # 다른 집합의 진부분집합이 아닌 것만(극대)
    return [c for c in sorted(sorted(s) for s in best) if len(c) > 1], skipped


def _dup(ctx, kinds_ids, member_of=None, apart=None, n_apart=None):
    """이름 말고 같은 요소 묶음. 옵션이 갈린 묶음은 함께 있을 수 있는 것끼리(W2 예순여섯 번째 PR), apart(위상 판정)가 있으면 어느 위상 끝에도 함께 남지 않는 쌍을 뺀 부분 묶음으로 나눈다
    (W2 여든다섯 번째 PR). 위상이 뺀 쌍은 옵션 부분 묶음에 걸쳐 한 번씩만 n_apart[0] 에 센다."""
    st = ctx.st
    groups: dict = {}
    for k, ids in kinds_ids.items():
        for e in ids:
            p = {x: y for x, y in st.el[e]["params"].items() if x != "name"}
            host = ctx.rels_in("hosts", e) if k in ("door", "finst") else []
            key = (k, _lv(ctx, e), tuple(host), json.dumps(p, sort_keys=True, ensure_ascii=False))
            groups.setdefault(key, []).append(e)
    out = []
    for key, g in groups.items():
        if len(g) > 1:
            skipped, n_big = set(), 0
            parts = _cliques(sorted(g), member_of) if member_of is not None else [sorted(g)]   # 옵션이 갈린 묶음은 함께 있을 수 있는 것끼리만 중복이다
            for part in parts:
                if len(part) < 2:
                    continue
                if apart is not None:   # 위상을 쓰는 프로젝트: 한 위상 끝에도 함께 남지 않는 쌍은 중복이 아니다
                    if len(part) > PHASE_CLIQUE_MAX and len(parts) == 1:   # 큰 묶음: 위상 구간으로 나눈다(옵션으로 갈린 큰 묶음은 부분 묶음이 겹쳐 쌍을 한 번만 세려면 쌍마다 봐야 해 나누지 않는다)
                        subs, nb = _interval_cliques(part, apart)
                        n_big += nb
                    else:
                        subs, sk = _phase_cliques(part, apart)
                        skipped |= sk
                else:
                    subs = [part]
                for sub in subs:
                    out.append((sub, f"{key[0]} {len(sub)}개가 이름 말고 같다"))
            if n_apart is not None:
                n_apart[0] += len(skipped) + n_big
    return out


def _orphan(ctx, kinds_ids):
    out = []
    for d in kinds_ids.get("door", ()):
        if not ctx.rels_in("hosts", d):
            out.append(([d], "호스트 벽이 없는 문"))
    for k in LEVEL_KINDS:
        for e in kinds_ids.get(k, ()):
            if _lv(ctx, e) is None:
                out.append(([e], f"레벨 관계가 없는 {k}"))
    return out


def _off_level(ctx, walls):
    st = ctx.st
    elev = sorted((st.el[lv]["params"]["elevation"], lv) for lv in st.by_kind.get("level", ()))
    out = []
    for w in walls:
        lv = _lv(ctx, w)
        if lv is None:
            continue
        p = st.el[w]["params"]
        z0 = st.el[lv]["params"]["elevation"]
        b = WT.base(p)
        above = [z for z, x in elev if z > z0]
        if above and z0 + b >= above[0]:
            out.append(([w], f"벽 바닥 {z0 + b:.0f} 이 위 레벨({above[0]:.0f}) 이상"))
        elif b + p["height"] <= 0:
            out.append(([w], "벽 전체가 자기 레벨 아래에 있다"))
    return out


SIN_ANG_TOL = sin(ANG_TOL)
GRID_WALL_CELLS = 64     # 벽(선분) 하나가 걸치는 격자 칸 수의 상한(넘으면 격자에 넣지 않고 늘 후보로 본다)
GRID_QUERY_CELLS = 4096  # 경계 변 하나가 훑는 격자 칸 수의 상한(넘으면 선분 전부를 후보로 본다)


class _SegGrid:
    """같은 레벨의 선분(벽 축선·분리선) 격자 색인(model.check 의 열린 공간 경계 속도). 변 하나가 덮을 수 있는 선분만 돌려준다 -> 선분 목록(원래 순서).
    선분 (x0, y0, x1, y1, 두께/2, id, 길이) 이 변(A, B) 의 덮개가 되려면 두 끝이 변의 직선에서 두께/2 + tol 안에 있고, 변 위 투영 구간이
    (-tol, n + tol) 와 겹쳐야 의미가 있다(그 밖의 구간은 틈 계산에 아무 영향이 없다). 그러면 선분은 변의 상자를 (두께/2 + 2 tol) 만큼 넓힌 상자와 만난다.
    그래서 선분의 상자를 그만큼 넓혀 칸에 넣고 변의 상자가 닿는 칸만 본다(부동소수 오차 여유 1mm 를 더 넓힌다). 후보에는 덮지 못하는 선분도 있을 수 있어
    호출한 쪽이 이전과 같은 판정(평행·거리·위상)을 그대로 한다 -> 결과가 이전과 같다."""

    def __init__(self, segs, tol):
        self.segs = segs
        boxes = []
        for sg in segs:
            m = sg[4] + 2.0 * tol + 1.0
            boxes.append((min(sg[0], sg[2]) - m, min(sg[1], sg[3]) - m, max(sg[0], sg[2]) + m, max(sg[1], sg[3]) + m))
        sizes = sorted(max(b[2] - b[0], b[3] - b[1]) for b in boxes)
        self.cell = max(sizes[len(sizes) // 2] / 2.0, 1.0) if sizes else 1.0
        self.cells: dict = {}
        self.big: list = []   # 칸이 너무 많이 걸리는 긴 선분: 늘 후보
        c = self.cell
        for i, (a0, b0, a1, b1) in enumerate(boxes):
            ix0, ix1, iy0, iy1 = floor(a0 / c), floor(a1 / c), floor(b0 / c), floor(b1 / c)
            if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > GRID_WALL_CELLS:
                self.big.append(i)
                continue
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    self.cells.setdefault((ix, iy), []).append(i)

    def near(self, ax, ay, bx, by_):
        c = self.cell
        ix0, ix1, iy0, iy1 = floor(min(ax, bx) / c), floor(max(ax, bx) / c), floor(min(ay, by_) / c), floor(max(ay, by_) / c)
        if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > GRID_QUERY_CELLS:
            return self.segs
        got = set(self.big)
        for ix in range(ix0, ix1 + 1):
            for iy in range(iy0, iy1 + 1):
                got.update(self.cells.get((ix, iy), ()))
        return [self.segs[i] for i in sorted(got)]


def _space_open(ctx, spaces, walls, tol, conflict=None, apart=None):
    """공간 경계 변마다 같은 레벨 벽이 덮는 구간을 모아 덮이지 않은 가장 긴 틈을 본다.
    같은 레벨의 실 분리선(W2 여든한 번째 PR)도 두께 0 인 벽으로 덮는다(실 경계가 분리선 위에 놓이므로). 분리선이 없으면 이전과 같다.
    apart(위상 판정, W2 여든다섯 번째 PR)가 있으면 어느 위상 끝에도 이 공간과 함께 남지 않는 벽·분리선(신설 공간의 철거 벽)은 경계를 닫지 못한다.
    경계 변에 닿는 벽만 판정하도록 거리 검사 뒤에 건다(공간 x 벽 전부를 판정하지 않는다).
    속도(W2 아흔한 번째 PR, baseline.md 150절): 레벨마다 선분을 한 번만 모아 격자 색인(_SegGrid)에 넣고 변마다 가까운 선분만 이전과 같은 판정에 건다.
    예전에는 공간마다·변마다 같은 레벨 선분 전부를 훑었다(공간 수 x 벽 수). 결과는 같다."""
    st = ctx.st
    by_lv: dict = {}
    for w in walls:
        by_lv.setdefault(_lv(ctx, w), []).append(w)
    seps_lv: dict = {}   # 레벨 -> [(분리선 id, 선분 [x0, y0, x1, y1])]
    for e in sorted(st.by_kind.get("spacesep", ())):
        pts = st.el[e]["params"]["pts"]
        seps_lv.setdefault(_lv(ctx, e), []).extend((e, [a[0], a[1], b[0], b[1]]) for a, b in zip(pts, pts[1:]))
    grids: dict = {}   # 레벨 -> _SegGrid (그 레벨에 공간이 있을 때 한 번만 만든다)

    def grid_of(lv):
        g = grids.get(lv)
        if g is None:
            segs = []
            for w in by_lv.get(lv, ()):
                x0, y0, x1, y1 = _seg(st.el[w]["params"])
                lw = hypot(x1 - x0, y1 - y0)
                if lw > 0:   # 길이 0 인 선분은 이전에도 늘 건너뛰었다
                    segs.append((x0, y0, x1, y1, st.el[w]["params"]["thickness"] / 2.0, w, lw))   # 마지막은 선분 길이
            if seps_lv:   # 분리선 선분(두께 0). 분리선이 없으면 이 줄은 건너뛴다
                for e, ln in seps_lv.get(lv, ()):
                    x0, y0, x1, y1 = ln
                    lw = hypot(x1 - x0, y1 - y0)
                    if lw > 0:
                        segs.append((x0, y0, x1, y1, 0.0, e, lw))
            g = grids[lv] = _SegGrid(segs, tol)
        return g

    out = []
    for s in spaces:
        grid = grid_of(_lv(ctx, s))
        pts = st.el[s]["params"]["boundary"]
        worst = 0.0
        for i in range(len(pts)):
            (ax, ay), (bx, by_) = pts[i][:2], pts[(i + 1) % len(pts)][:2]
            n = hypot(bx - ax, by_ - ay)
            if n <= tol:
                continue
            ux, uy = (bx - ax) / n, (by_ - ay) / n
            cover = []
            for x0, y0, x1, y1, half, wid, lw in grid.near(ax, ay, bx, by_):
                if conflict is not None and conflict(s, wid):   # 다른 옵션의 벽은 이 공간과 함께 있을 수 없어 경계를 닫지 못한다
                    continue
                if abs(ux * (y1 - y0) - uy * (x1 - x0)) / lw > SIN_ANG_TOL:
                    continue
                reach = half + tol
                if max(abs(-uy * (x0 - ax) + ux * (y0 - ay)), abs(-uy * (x1 - ax) + ux * (y1 - ay))) > reach:
                    continue
                if apart is not None and apart(s, wid):   # 이 공간과 함께 남는 위상이 없는 벽은 경계를 닫지 못한다
                    continue
                s0, s1 = sorted((ux * (x0 - ax) + uy * (y0 - ay), ux * (x1 - ax) + uy * (y1 - ay)))
                cover.append((s0 - tol, s1 + tol))
            cover.sort()
            pos, gap = 0.0, 0.0
            for s0, s1 in cover:
                if s0 > pos:
                    gap = max(gap, min(s0, n) - pos)
                pos = max(pos, s1)
                if pos >= n:
                    break
            gap = max(gap, n - pos)
            worst = max(worst, gap)
        if worst > tol:
            out.append(([s], f"경계가 벽으로 닫히지 않았다(가장 긴 틈 {worst:.0f}mm)"))
    return out


def _src_analysis(ctx, spaces, memo, full):
    """벽에서 만든 공간(출처 표식 + 기준점이 자기 경계 안)의 현재 벽 분석 {id: 결과}(commands_spacebound.analyze). full 이면 새 경계까지 구하고(space_stale), 아니면 기준점이 닫힌 영역에 드는지만 본다.
    한 점검에서 두 항목이 함께 쓰므로 한 번만 돌린다(memo)."""
    from dobim_core import commands_spacebound as CSB
    if "res" not in memo:
        st = ctx.st
        sids = [s for s in spaces if st.el[s]["origin"] == "authored" and CSB.src_of(st.el[s]) is not None]
        memo["res"] = CSB.analyze(ctx, ctx.g, sids, shapes=full) if sids else {}
    return memo["res"]


def _space_unenclosed(ctx, spaces, memo, full):
    """벽에서 만든 공간(출처 표식 + 기준점이 자기 경계 안)의 기준점이 현재 벽(그 공간의 위상·옵션 기준)이 닫는 영역에 드는가. 닫는 영역이 없으면 닫히지 않음."""
    res = _src_analysis(ctx, spaces, memo, full)
    return [([s], "벽에서 만든 공간의 기준점이 닫힌 벽 영역에 없다(벽이 열렸거나 지워졌다)") for s, r in res.items() if r["status"] == "not_enclosed"]


def _space_stale(ctx, spaces, memo, full):
    """낡음(W2 일흔다섯 번째 PR, baseline.md 134절): 벽에서 만든 공간의 저장된 경계가 현재 벽·섬 기둥과 그 공간의 위상·옵션으로 다시 계산한 경계와 다르다(space.rebound 가 바꿀 공간).
    닫히지 않은 공간(space_unenclosed)과 새 경계가 올바르지 않은 공간은 낡음으로 세지 않는다. 편집마다 다시 계산하지 않고 점검할 때만 계산한다."""
    res = _src_analysis(ctx, spaces, memo, full)
    return [([s], f"저장된 경계가 현재 벽 기준 경계와 다르다(면적 {r['before']:.2f} -> {r['after']:.2f} ㎡): space.rebound 로 갱신") for s, r in res.items() if r["status"] == "changed"]


def _join_off(ctx, walls):
    """조인 금지 끝(params.no_join)에 조인이 걸린 벽 쌍(W2 아흔 번째 PR). 금지는 join.*·wall.corner 가 새 조인을 잇지 않게 하고 wall.set 이 그때의 조인을 풀 뿐이라,
    금지를 건 뒤 wall.move·wall.set axis 로 조인 지점이 금지한 끝으로 옮겨 가거나 금지한 벽에 조인이 다시 생기면 조인이 남는다(baseline.md 148.8).
    걸린 끝은 join.set·wall.set 이 쓰는 규칙(commands._join_end)과 같다(상대 벽의 T 줄기 끝이 닿는 몸통이면 끝이 걸리지 않는다).
    점검 범위(레벨·옵션·위상·뷰)에는 금지를 건 벽만 든다. 조인은 뷰와 무관한 모델 기하라서(124.5) 상대 벽이 범위 밖(철거·다른 옵션 등)이어도 보고한다.
    쌍 하나에 한 줄이다(양쪽 모두 금지했으면 두 끝을 한 줄에)."""
    st = ctx.st
    hit: dict = {}
    for w in walls:
        p = st.el[w]["params"]
        nj = p.get("no_join")
        if not nj:
            continue
        for o in sorted(set(ctx.rels_out("joins", w)) | set(ctx.rels_in("joins", w))):
            r = st.el.get(o)
            if r is None or r["kind"] != "wall":
                continue
            e = _join_end(w, p, o, r["params"])
            if e in nj:
                hit.setdefault((min(w, o), max(w, o)), []).append((w, e))
    return [([lo, hi], "조인 금지(no_join) 끝에 조인이 걸려 있다: " + ", ".join(f"{w} 의 {e} 끝" for w, e in ends)) for (lo, hi), ends in hit.items()]


def _space_redundant(ctx, spaces):
    """같은 위상·옵션에서 같은 영역(한쪽의 기준점이 다른 쪽 영역 안)을 차지한 공간 묶음."""
    from dobim_core import commands_spacebound as CSB
    keep = set(spaces)
    levels = {_lv(ctx, s) for s in spaces}
    out = []
    for _lv_, ids in CSB.redundant_groups(ctx, ctx.g, levels):
        got = [i for i in ids if i in keep]
        if len(got) > 1:
            out.append((got, f"같은 위상·옵션에서 같은 영역을 공간 {len(got)}개가 차지한다(중복)"))
    return out


@command("model.check", kind="query", risk="read", group="model", summary="모델 품질 점검: 짧은 벽·겹친 벽·중복·고아·레벨 밖·열린 공간 경계·닫히지 않은 실·중복 실",
         args=ModelCheck, since="0.12", idempotent=True, examples=[{}, {"checks": ["overlap_wall", "duplicate"], "level": F.LV1}, {"checks": ["overlap_wall", "duplicate"], "options": "all"}, {"phase": "신설"}, {"view": F.V1}])
def model_check(ctx, a: ModelCheck):
    st = ctx.st
    if a.level is not None:
        ctx.row(a.level, "level")
    if a.checks:
        want = set(a.checks)
    else:   # 벽에서 만든 공간이 없는 프로젝트는 이전 여섯 항목만, 조인 금지를 쓴 벽이 없으면 wall_join_off 도 빼서 응답 키가 이전과 같다
        want = set(CHECKS)
        if any(st.el[s]["origin"] == "authored" and "src_walls" in st.el[s]["params"] for s in st.by_kind.get("space", ())):
            want |= set(SPACE_CHECKS)
        if any("no_join" in st.el[w]["params"] for w in st.by_kind.get("wall", ())):
            want |= set(JOIN_CHECKS)
    from dobim_core import schedopt as SOP
    phase = a.phase
    if a.view is not None:   # 뷰 기준(W2 여든일곱 번째 PR): 뷰의 위상은 phase 인자로, 뷰의 옵션 선택은 options 인자로 넘기는 것과 같다(판정 함수도 같다). 위상 필터는 걸지 않는다
        from dobim_core import viewopt as OPV
        from dobim_core import viewphase as PHV
        vr = st.el.get(a.view)
        if vr is None or vr["kind"] != "view":
            raise DobimError("NOT_FOUND", f"view 를 찾을 수 없다: {a.view}", path="/view")
        if vr["params"]["type"] in ("legend", "drafting"):   # 모델을 그리지 않는 뷰는 위상·옵션을 쓰지 않는다(view.phase.set·view.dopt.set·phase.work.set 이 같은 뷰를 거절한다)
            raise DobimError("CONSTRAINT", "범례 뷰·제도 뷰는 모델을 그리지 않아 위상·옵션 기준이 될 수 없다", path="/view")
        vp = ctx.g.q(PHV.view_phase, a.view)   # 위상 설정이 없는 뷰는 phase 를 주지 않은 것과 같다(뷰가 위상으로 거르지 않는다)
        phase = ctx.g.q(PHV.phase_names)[vp[0]] if vp is not None else None
        vchoice = ctx.g.q(OPV.view_choice, a.view)   # 세트마다 뷰가 보일 옵션(정하지 않았으면 주 옵션). 옵션 세트가 없으면 빈 사전
        hid, oinfo = SOP.option_filter(ctx.g, dict(vchoice) or None)
        oinfo = {"mode": "view", "view": a.view, "choice": dict(vchoice)}
    else:
        hid, oinfo = SOP.option_filter(ctx.g, a.options)   # 옵션 세트가 없는 프로젝트는 (None, None): 이전 경로 그대로
    conflict = SOP.coexist_conflict(ctx.g)
    member_of = SOP.member_of(ctx.g)
    if phase is not None:   # 기준 위상(W2 여든여섯 번째 PR): 그 위상이 끝났을 때 남지 않는 요소를 점검에서 먼저 빼므로 남은 쌍은 모두 함께 있다(쌍 판정 apart 는 걸지 않는다). 분리선처럼 묶음에 없는 요소는 열린 경계가 쌍 판정으로 거른다
        phid, sp_apart, pname = SOP.phase_clash(ctx.g, phase)   # 목록에 없는 이름은 PHASE_UNKNOWN. 위상을 쓰지 않은 프로젝트는 (None, None, 이름): 아무것도 빼지 않는다(간섭 검토와 같다)
        apart = None
    else:
        phid = sp_apart = pname = None
        apart = SOP.phase_clash(ctx.g, None)[1] if want & {"overlap_wall", "duplicate", "space_open"} else None   # 위상을 쓰지 않은 프로젝트는 None: 이전 경로 그대로(W2 여든다섯 번째 PR)
        sp_apart = apart
    n_apart = {"overlap_wall": [0], "duplicate": [0]}   # 위상이 뺀 쌍 수
    n_out = n_ph = 0   # 옵션이 뺀 요소 수, 기준 위상이 뺀 요소 수
    kinds_ids = {}
    for k in DUP_KINDS:
        ids = sorted(st.by_kind.get(k, ()))
        if hid is not None:   # 이 구성에 없는 옵션의 요소는 검사하지 않는다
            kept = [e for e in ids if not hid(e)]
            n_out += len(ids) - len(kept)
            ids = kept
        if a.level is not None:
            ids = [e for e in ids if _lv(ctx, e) == a.level or (k == "door" and any(_lv(ctx, h) == a.level for h in ctx.rels_in("hosts", e)))]
        if phid is not None:   # 그 위상이 끝났을 때 남지 않은 요소(철거·임시·미래·이전 철거)는 어느 항목에서도 점검하지 않는다
            kept = [e for e in ids if not phid(e)]
            n_ph += len(ids) - len(kept)
            ids = kept
        kinds_ids[k] = ids
    walls = kinds_ids["wall"]
    memo: dict = {}   # 닫히지 않음·낡음이 함께 쓰는 벽 분석(한 번만)
    full = "space_stale" in want
    found = {
        "short_wall": lambda: _short(ctx, walls, a.tol),
        "overlap_wall": lambda: _overlap(ctx, walls, a.tol, conflict, apart, n_apart["overlap_wall"]),
        "duplicate": lambda: _dup(ctx, kinds_ids, member_of, apart, n_apart["duplicate"]),
        "orphan": lambda: _orphan(ctx, kinds_ids),
        "off_level": lambda: _off_level(ctx, walls),
        "space_open": lambda: _space_open(ctx, kinds_ids["space"], walls, a.tol, conflict, sp_apart),
        "space_unenclosed": lambda: _space_unenclosed(ctx, kinds_ids["space"], memo, full),
        "space_redundant": lambda: _space_redundant(ctx, kinds_ids["space"]),
        "space_stale": lambda: _space_stale(ctx, kinds_ids["space"], memo, full),
        "wall_join_off": lambda: _join_off(ctx, walls),
    }
    rows, counts = [], {}
    for c in ALL_CHECKS:
        if c not in want:
            continue
        got = sorted(found[c](), key=lambda x: x[0])
        counts[c] = len(got)
        rows += [{"check": c, "ids": ids[:20], **({"n": len(ids)} if len(ids) > 20 else {}), "msg": limits.clip_chars(m, MSG_CHARS)} for ids, m in got]
    start = limits.dec_cursor(a.cursor, "int") or 0
    if start > len(rows):
        raise DobimError("SCHEMA_INVALID", "커서가 목록 범위를 벗어났다", path="/cursor")
    base = {"counts": counts, "problems": len(rows)}
    if oinfo is not None:   # 옵션 세트가 있는 프로젝트(또는 view 를 준 호출)에만: 어느 구성(뷰)의 점검인지와 뺀 요소 수(옵션을 쓰지 않은 프로젝트의 응답은 이전과 같다)
        base["design_options"] = {**oinfo, "excluded": n_out}
    if (apart is not None and want & {"overlap_wall", "duplicate"}) or phase is not None:   # 위상을 쓰는 프로젝트(또는 위상을 직접 고른 호출)에만: 한 위상 끝에도 함께 남지 않아 겹침·중복에서 뺀 쌍 수(점검한 항목별)와, phase 를 줬으면 그 위상 이름과 뺀 요소 수. 위상을 쓰지 않은 프로젝트의 응답은 이전과 같다
        base["skipped_by_phase"] = {**{c: n_apart[c][0] for c in ("overlap_wall", "duplicate") if c in want}, **({"phase": pname, "elements": n_ph} if phase is not None else {})}
    chunk = rows[start:start + a.limit]
    items, cut = limits.fit(chunk, base, cursor_of=lambda i: limits.enc_cursor(start + i + 1))
    nxt = start + len(items)
    return {**base, "items": items, "page": limits.page(limits.enc_cursor(nxt) if nxt < len(rows) else None, len(rows), cut)}
