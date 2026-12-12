# SPDX-License-Identifier: MPL-2.0
"""벽에서 만든 공간(실) 경계 다시 계산: space.rebound (W2 일흔네 번째 PR, baseline.md 133절).

space.from_walls 가 만든 공간은 경계 다각형을 저장한 요소라 벽을 옮기거나 지우거나 위상·옵션을 바꿔도 경계·면적이 그대로 남는다(132.10). Revit 의 방은 둘러싼 요소가 바뀌면
경계가 따라 바뀌고, 열리면 "닫히지 않음", 같은 영역에 둘 이상이면 "중복" 이 된다. 이 모듈은 명시적 명령 하나(space.rebound)로 그 관례를 따른다(자동 재계산은 하지 않는다: 133.2).
  - 대상: 출처 표식(src_walls)이 있는 공간(space.from_walls 가 남긴다). 손으로 그린 공간(space.create)·경계를 손으로 고친 공간은 건드리지 않는다.
  - 규칙: 출처 표식의 기준점을 그 공간 자신의 위상·옵션 기준(그 공간이 생성된 위상이 끝났을 때 남은 벽·기둥 + 그 공간의 옵션)의 현재 벽에서 둘러싼 닫힌 영역 중 가장 작은 것을 다시 찾는다.
    기준점이 닫힌 영역에 없으면 경계를 바꾸지 않고 not_enclosed 로 알린다. 같은 위상·옵션의 공간이 같은 영역을 차지하면 redundant 로 알린다. 아무것도 지우지 않는다.
  - 판정은 space.from_walls 와 같은 함수(viewphase.bound_pred·regions.find_faces)다. 한 명령이라 실행 취소 한 번에 모두 돌아온다.
model.check 의 space_unenclosed·space_redundant 도 같은 분석(analyze·redundant_groups)을 읽기 전용으로 쓴다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

import types

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import phases as PH
from dobim_core import regions as RG
from dobim_core import schedopt as SOP
from dobim_core import spacebound as SB
from dobim_core import viewphase as PHV
from dobim_core.commands import A, Id, command

IDS_MAX = 2000
LIST_MAX = 200   # 응답에 싣는 개수 상한(넘으면 앞에서부터 싣고 *_count 로 전체 수를 알린다)
NOT_SRC = "벽에서 만든 공간이 아니다(손으로 그린 공간)"
MOVED = "기준점이 경계 밖에 있다(경계를 손으로 고쳤거나 기준점이 벗어났다)"


def src_of(row):
    """공간 행의 출처 표식 또는 None. 표식이 있고 기준점이 자기 경계 안(섬 구멍 밖)에 있어야 쓴다."""
    p = row["params"]
    s = p.get(K.SPACE_SRC_KEY)
    if s is None:
        return None
    return s if SB.inside(p["boundary"], p.get("holes", ()), s["seed"]) else None


def why_not(row):
    """다시 계산하지 않는 이유 글(대상이면 None)."""
    if K.SPACE_SRC_KEY not in row["params"]:
        return NOT_SRC
    return None if src_of(row) is not None else MOVED


def _lv(ctx, e):
    r = ctx.rels_out("on_level", e)
    return r[0] if r else None


class Basis:
    """공간마다 경계를 모으는 기준(그 공간의 생성 위상 번호, 옵션 소속)과 그 기준에서 경계에 들지 않는 요소 판정. 같은 기준은 한 번만 계산한다."""

    def __init__(self, g, st):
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
        if basis not in self.hids:
            vi, mem = basis
            oh, _info = SOP.option_filter(self.g, {mem[0]: mem[1]} if mem is not None else None)
            self.hids[basis] = PHV.bound_pred(self.g, vi, oh)
        return self.hids[basis]


def analyze(ctx, g, sids, shapes=True):
    """출처 표식이 있는 공간 sids 의 경계를 현재 벽에서 다시 구한다(읽기 전용). {id: 결과} 사전(입력 순서).
    결과 = {"status": "changed"|"unchanged"|"not_enclosed"|"invalid", "level", "basis", "params": 새 params(changed 일 때), "before": ㎡, "after": ㎡, "seed", "why": 이유(invalid)}.
    shapes=False 면 경계 모양을 만들지 않고 기준점이 닫힌 영역에 드는지만 본다(model.check): status 는 not_enclosed 또는 unchanged 둘 뿐이다."""
    st = ctx.st
    bs = Basis(g, st)
    groups: dict = {}
    for sid in sids:
        r = st.el[sid]
        src = src_of(r)
        basis = bs.of(sid)
        groups.setdefault((_lv(ctx, sid), basis, src["islands"]), []).append((sid, r, src))
    out: dict = {}
    for (lv, basis, islands), members in groups.items():
        hid = bs.hid(basis)
        faces = RG.find_faces(C._level_walls(ctx, lv, hid), islands=islands) if lv is not None else []
        grid = SB.Grid((i, f["center"]) for i, f in enumerate(faces))
        columns = C._free_columns(ctx, lv, hid, g) if islands and shapes and faces else []
        for sid, r, src in members:
            p = r["params"]
            res = out[sid] = {"status": "unchanged", "level": lv, "basis": basis, "seed": src["seed"],
                              "before": SB.area_m2(p["boundary"], p.get("holes", ()))}
            hit = grid.smallest_containing(src["seed"])
            if hit is None:
                res["status"] = "not_enclosed"
                continue
            if not shapes:
                continue
            f = faces[hit]
            poly = C._room_shape(ctx, RG, src["edge"], f)
            holes = C._room_holes(ctx, types.SimpleNamespace(edge=src["edge"]), RG, f, poly, columns) if islands else []
            why = K.polygon_problem([list(q) for q in poly])
            if why:
                res.update(status="invalid", why=f"경계가 올바르지 않다: {why}")
                continue
            seed = src["seed"]
            if not SB.inside(poly, holes, seed):   # 새 섬 구멍(기둥 등)이 기준점을 덮었다: 기준점을 영역 안으로 옮긴다
                seed = SB.interior_point(poly, holes)
            nb = [[x, y] for x, y in poly]
            nh = [[[x, y] for x, y in h] for h in holes]
            same = (sorted(map(tuple, p["boundary"])) == sorted(map(tuple, nb)) and len(p["boundary"]) == len(nb)
                    and sorted(sorted(map(tuple, o)) for o in p.get("holes", ())) == sorted(sorted(map(tuple, o)) for o in nh)
                    and list(src["seed"]) == list(seed))
            res["after"] = SB.area_m2(poly, holes)
            if same:
                continue
            q = dict(p, boundary=nb)
            if nh:
                q["holes"] = nh
            else:
                q.pop("holes", None)
            q[K.SPACE_SRC_KEY] = dict(p[K.SPACE_SRC_KEY], seed=[float(seed[0]), float(seed[1])])
            why = K.row_params_error("space", q)
            if why:
                res.update(status="invalid", why=f"공간이 올바르지 않다: {why}")
                continue
            res.update(status="changed", params=q, seed=seed)
    return out


def redundant_groups(ctx, g, levels, final=None):
    """레벨들의 저작 공간 중 같은 위상·옵션에서 같은 영역을 차지한 묶음 [(레벨, [공간 id, ...]), ...](읽기 전용, 데이터를 바꾸지 않는다).
    final = {공간 id: 새 params}(다시 계산한 뒤의 값으로 보고 싶을 때, 없으면 저장된 값). 겹친다 = 한쪽의 기준점(출처 표식의 기준점, 없으면 영역 안쪽의 점)이 다른 쪽 영역 안에 든다."""
    st = ctx.st
    bs = Basis(g, st)
    by: dict = {}
    for sid in sorted(st.by_kind.get("space", ())):
        r = st.el[sid]
        lv = _lv(ctx, sid)
        if r["origin"] != "authored" or lv not in levels:
            continue
        p = (final or {}).get(sid, r["params"])
        holes = p.get("holes", ())
        s = p.get(K.SPACE_SRC_KEY)
        seed = s["seed"] if s is not None and SB.inside(p["boundary"], holes, s["seed"]) else SB.interior_point(p["boundary"], holes)
        by.setdefault((lv, bs.of(sid)), []).append((sid, p["boundary"], holes, seed))
    out = []
    for (lv, _basis), items in by.items():
        out += [(lv, grp) for grp in SB.overlap_groups(items)]
    return sorted(out, key=lambda t: t[1])


class SpaceRebound(A):
    ids: list[Id] | None = Field(None, min_length=1, max_length=IDS_MAX,
                                 description="다시 계산할 공간. 생략하면 벽에서 만든 공간(space.from_walls 가 만든 것) 전부. 손으로 그린 공간을 주면 건드리지 않고 skipped 로 알린다")
    level: Id | None = Field(None, description="이 레벨의 공간만(ids 와 함께 줄 수 없다)")

    @model_validator(mode="after")
    def _one(self):
        if self.ids is not None and self.level is not None:
            raise ValueError("ids 와 level 은 함께 줄 수 없다")
        return self


@command("space.rebound", kind="mutation", risk="write", group="model.space",
         summary="벽에서 만든 공간(실)의 경계·면적을 현재 벽·섬 기둥과 그 공간의 위상·옵션 기준으로 다시 계산한다(ids 생략 = 벽에서 만든 공간 전부). "
                 "기준점이 닫힌 영역에 없으면 not_enclosed(경계 그대로), 같은 위상·옵션의 공간이 같은 영역을 차지하면 redundant 로 알린다. 손으로 그린 공간은 건드리지 않고 아무것도 지우지 않는다. "
                 "한 트랜잭션이라 실행 취소 한 번에 돌아오고 dry_run 으로 미리 볼 수 있다",
         args=SpaceRebound, since="0.74",
         examples=[{}, {"level": F.LV1}])   # 준비: 기준 프로젝트의 열린 변을 닫아 방 하나를 space.from_walls 로 만든다(_W4·_SW1)
def space_rebound(ctx, a: SpaceRebound):
    st = ctx.st
    skipped: list = []
    if a.ids is not None:
        sids = []
        for i in dict.fromkeys(a.ids):
            r = ctx.authored(i, "space", what="다시 계산하는 것")
            why = why_not(r)
            if why is not None:
                skipped.append({"id": i, "reason": why})
            else:
                sids.append(i)
    else:
        if a.level is not None:
            ctx.authored(a.level, "level", what="레벨의 공간을 다시 계산하는 것")
        sids = [s for s in sorted(st.by_kind.get("space", ()))
                if st.el[s]["origin"] == "authored" and src_of(st.el[s]) is not None and (a.level is None or _lv(ctx, s) == a.level)]
    g = ctx.fresh()
    res = analyze(ctx, g, sids)
    changed, notenc = [], []
    for sid, r in res.items():
        if r["status"] == "changed":
            ctx.put_el(sid, dict(st.el[sid], params=r["params"]))
            changed.append({"id": sid, "before_m2": round(r["before"], 4), "area_m2": round(r["after"], 4)})
        elif r["status"] == "not_enclosed":
            notenc.append({"id": sid, "point": [r["seed"][0], r["seed"][1]]})
        elif r["status"] == "invalid":
            skipped.append({"id": sid, "reason": r["why"]})
    levels = {r["level"] for r in res.values() if r["level"] is not None}
    final = {sid: r["params"] for sid, r in res.items() if r["status"] == "changed"}
    red = [{"level": lv, "ids": ids} for lv, ids in redundant_groups(ctx, g, levels, final) if any(i in res for i in ids)]
    out = {"targets": len(sids), "changed": changed[:LIST_MAX], "changed_count": len(changed), "unchanged": sum(1 for r in res.values() if r["status"] == "unchanged"),
           "not_enclosed": notenc[:LIST_MAX], "redundant": red[:LIST_MAX]}
    if skipped:
        out["skipped"] = skipped[:LIST_MAX]
    if len(notenc) > LIST_MAX:
        out["not_enclosed_count"] = len(notenc)
    if not sids and a.ids is None:
        ctx.warn("벽에서 만든 공간이 없다")
    if notenc:
        ctx.warn(f"기준점이 닫힌 벽 영역에 없는 공간 {len(notenc)}개는 경계를 바꾸지 않았다(벽이 열렸거나 지워졌다)")
    if red:
        ctx.warn(f"같은 영역을 차지한 공간 묶음 {len(red)}개가 있다(중복): 하나를 지우거나 옮기세요")
    return out
