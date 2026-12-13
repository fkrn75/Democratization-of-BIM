# SPDX-License-Identifier: MPL-2.0
"""중복 실(같은 영역을 차지한 공간)의 면적을 한 번만 세는 그래프 질의 (W2 일흔다섯 번째 PR, baseline.md 134절).

133 은 같은 레벨·위상·옵션에서 같은 닫힌 영역에 공간이 둘 이상이면 `redundant`(중복)로 알리기만 했고, 실 일람표·면적 평면(rooms)의 합계는 그 면적을 이중으로 더했다.
Revit 에서 중복(Redundant) 방은 면적이 0 으로 잡혀 합계에 두 번 들지 않는다. 이 모듈은 133 의 중복 판정(`groups_of`: 한쪽의 기준점이 다른 쪽 영역(섬 구멍 제외) 안에 든다)을
**그대로 재사용**해 "한 번만 세는" 데 쓰는 묶음을 낸다(새 판정 경로를 만들지 않는다).
  - 범위: 묶음에 벽에서 만든 공간(출처 표식 src_walls)이 하나라도 든 것만 센다(133.4 의 "대상 실이 하나라도 든 묶음"과 같다). 손으로 그린 공간끼리 겹친 것은 영역이 같다는 근거(닫힌 벽 영역)가
    없어 이전처럼 그대로 센다. 표식이 없는 프로젝트(지금의 모든 기준 데이터)는 이 질의가 곧바로 빈 값이라 면적·그림·해시가 같다.
  - 대표: 셈에 드는 공간 중 id 순으로 가장 앞선 공간 하나. 나머지는 값이 0 이다(데이터는 그대로: 경계·이름·행은 건드리지 않고 읽는 값만 0). 일람표·면적 평면이 각자 셈에 드는 공간만 보고 대표를 정한다.
순수 질의(ifcopenshell·엔진·ctx 를 가져오지 않는다)라 그림 경로(viewplans)와 일람표(commands_schedule)가 같은 함수를 부른다.
"""
from __future__ import annotations

from dobim_core import queries as Q
from dobim_core import spacebound as SB

SEED_KEY = SB.SEED_KEY   # 출처 표식 키(kinds.SPACE_SRC_KEY 와 같다)


class Basis:
    """공간마다 경계를 모으는 기준(그 공간의 생성 위상 번호, 옵션 소속)과 그 기준에서 경계에 들지 않는 요소 판정. 같은 기준은 한 번만 계산한다.
    133 의 space.rebound·model.check 와 이 모듈의 중복 묶음이 함께 쓴다(commands_spacebound 에서 옮겨 왔다: 동작은 같다)."""

    def __init__(self, g, st=None):
        from dobim_core import schedopt as SOP
        from dobim_core import viewphase as PHV
        self.g = g
        self.names = g.q(PHV.phase_names)
        self.pm = g.q(PHV.phase_eff)
        self.member = SOP.member_of(g)
        self.hids: dict = {}

    def of(self, sid):
        """(위상 번호, 옵션 소속 (세트, 옵션) 또는 None). 위상 속성이 없거나 목록에 없으면 첫 위상(phases.status 와 같은 규칙)."""
        c = self.pm.get(sid, (None, None))[0]
        vi = self.names.index(c) if isinstance(c, str) and c in self.names else 0
        return vi, (self.member(sid) if self.member is not None else None)

    def hid(self, basis):
        """기준에서 경계에 들지 않는 요소 판정 함수 또는 None(뺄 것이 없다)."""
        from dobim_core import schedopt as SOP
        from dobim_core import viewphase as PHV
        if basis not in self.hids:
            vi, mem = basis
            oh, _info = SOP.option_filter(self.g, {mem[0]: mem[1]} if mem is not None else None)
            self.hids[basis] = PHV.bound_pred(self.g, vi, oh)
        return self.hids[basis]


def item_of(sid, p):
    """겹침 판정 입력 (키, 경계, 구멍, 기준점). 기준점은 출처 표식의 것(자기 경계 안일 때), 없으면 영역 안쪽의 점."""
    holes = p.get("holes", ())
    s = p.get(SEED_KEY)
    seed = s["seed"] if s is not None and SB.inside(p["boundary"], holes, s["seed"]) else SB.interior_point(p["boundary"], holes)
    return (sid, p["boundary"], holes, seed)


def groups_of(bs, rows):
    """133 의 중복 판정: rows = [(공간 id, 레벨, params)] -> [(레벨, [공간 id, ...])]. 같은 레벨·같은 위상 기준·같은 옵션 소속의 공간 중
    한쪽의 기준점이 다른 쪽 영역(섬 구멍 제외) 안에 드는 것을 묶는다(묶음은 공간이 둘 이상, 결과는 묶음 id 순). commands_spacebound.redundant_groups 가 부르는 같은 함수다."""
    by: dict = {}
    for sid, lv, p in rows:
        by.setdefault((lv, bs.of(sid)), []).append(item_of(sid, p))
    out = []
    for (lv, _basis), items in by.items():
        out += [(lv, grp) for grp in SB.overlap_groups(items)]
    return sorted(out, key=lambda t: t[1])


def counted_groups(g) -> tuple:
    """한 번만 세는 중복 묶음 ((공간 id, ...), ...)(그래프 질의, 묶음·묶음 안 모두 id 순). 위상·옵션 기준은 그 공간 자신의 것이다(133.4).
    묶음에 벽에서 만든 공간이 하나도 없거나 겹치는 공간이 없으면 빈 값이다. 먼저 레벨만으로 겹침 후보를 좁힌 뒤(위상·옵션 표를 읽지 않는다) 후보 안에서만 133 판정을 돌린다:
    겹치는 공간이 없는 프로젝트는 위상·옵션 속성 표를 훑지 않는다."""
    rows = []
    marked = False
    for b in range(Q.NB):
        for s in Q.bucket_ids(g, "space", b):
            r = Q.el(g, s)
            if r is None or r["origin"] != "authored":
                continue
            lv = Q.rel_out(g, "on_level", s)
            p = r["params"]
            marked = marked or SEED_KEY in p
            rows.append((s, lv[0] if lv else None, p))
    if not marked or len(rows) < 2:
        return ()
    rows.sort(key=lambda t: t[0])
    prm = {s: p for s, _lv, p in rows}
    by_lv: dict = {}
    for s, lv, p in rows:
        by_lv.setdefault(lv, []).append(item_of(s, p))
    cand = []
    for items in by_lv.values():
        if len(items) > 1:
            cand += SB.overlap_groups(items)
    cand = [grp for grp in cand if any(SEED_KEY in prm[s] for s in grp)]
    if not cand:
        return ()
    bs = Basis(g)
    lvs = {s: lv for s, lv, _p in rows}
    out = []
    for grp in cand:
        for _lv, ids in groups_of(bs, [(s, lvs[s], prm[s]) for s in grp]):
            if any(SEED_KEY in prm[s] for s in ids):
                out.append(tuple(sorted(ids)))
    return tuple(sorted(out))


def skipped_of(g, visible) -> dict:
    """셈에 드는 공간 id 의 모음 visible 에서 한 번만 세려고 값을 0 으로 보는 공간 {공간 id: 대표 공간 id}. 묶음마다 셈에 드는 공간 중 id 순으로 가장 앞선 것이 대표다.
    중복 묶음이 없으면 빈 사전이다(그래프 질의 하나를 읽을 뿐이다)."""
    out: dict = {}
    for grp in g.q(counted_groups):
        vis = [s for s in grp if s in visible]
        for s in vis[1:]:
            out[s] = vis[0]
    return out


def redundant_of(g, sid):
    """공간 sid 가 중복 묶음에서 대표가 아니면 그 대표 id, 아니면 None(묶음 전체 기준: 셈에서 빠진 공간이 있으면 일람표·면적 평면은 보이는 것 중에서 다시 정한다)."""
    for grp in g.q(counted_groups):
        if sid in grp and sid != grp[0]:
            return grp[0]
    return None
