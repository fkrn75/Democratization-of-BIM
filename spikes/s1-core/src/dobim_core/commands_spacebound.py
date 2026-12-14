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
from dobim_core import regions as RG
from dobim_core import spacebound as SB
from dobim_core import spacesep as SS
from dobim_core import spaceredund as SR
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


Basis = SR.Basis   # 공간마다 경계를 모으는 기준(위상 번호·옵션 소속): W2 일흔다섯 번째 PR 부터 spaceredund 에 있다(일람표·면적 평면의 중복 실 셈이 같은 기준을 쓴다)


def analyze(ctx, g, sids, shapes=True, sep_open=None, keep=None):
    """출처 표식이 있는 공간 sids 의 경계를 현재 벽에서 다시 구한다(읽기 전용). {id: 결과} 사전(입력 순서).
    결과 = {"status": "changed"|"unchanged"|"not_enclosed"|"invalid", "level", "basis", "params": 새 params(changed 일 때), "before": ㎡, "after": ㎡, "seed", "why": 이유(invalid)}.
    shapes=False 면 경계 모양을 만들지 않고 기준점이 닫힌 영역에 드는지만 본다(model.check): status 는 not_enclosed 또는 unchanged 둘 뿐이다.
    sep_open 이 사전이면 끝이 벽·분리선에 닿지 않은 실 분리선 끝을 {(분리선 id, x, y): None} 으로 모은다(W2 여든한 번째 PR: 레벨·위상·옵션 기준마다 입력이 달라 묶음마다 센다).
    keep 이 사전이면 묶음마다 구한 영역을 {(레벨, 기준, 섬 여부): {"faces", "columns", "hid", "hits": {공간 id: 영역 번호 또는 None}}} 로 남긴다(space.rebound 의 fill 이 새 영역을 찾는 데 쓴다: W2 여든두 번째 PR)."""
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
        segs = C._level_walls(ctx, lv, hid) if lv is not None else []
        if sep_open is not None and st.by_kind.get(SS.KIND):
            for i, pt in SS.open_ends(segs):
                sep_open[(i, pt[0], pt[1])] = None
        faces = RG.find_faces(segs, islands=islands) if lv is not None else []
        grid = SB.Grid((i, f["center"]) for i, f in enumerate(faces))
        columns = C._free_columns(ctx, lv, hid, g) if islands and shapes and faces else []
        hits: dict = {}
        if keep is not None:
            keep[(lv, basis, islands)] = {"faces": faces, "columns": columns, "hid": hid, "hits": hits}
        for sid, r, src in members:
            p = r["params"]
            res = out[sid] = {"status": "unchanged", "level": lv, "basis": basis, "seed": src["seed"],
                              "before": SB.area_m2(p["boundary"], p.get("holes", ()))}
            hit = grid.smallest_containing(src["seed"])
            hits[sid] = hit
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
    rows = []
    for sid in sorted(st.by_kind.get("space", ())):
        r = st.el[sid]
        lv = _lv(ctx, sid)
        if r["origin"] != "authored" or lv not in levels:
            continue
        rows.append((sid, lv, (final or {}).get(sid, r["params"])))
    return SR.groups_of(bs, rows)   # 판정은 spaceredund.groups_of 한 곳이다(일람표·면적 평면의 "한 번만 세기"가 같은 함수를 쓴다)


def stale_spaces(ctx, level, pts_lists) -> list:
    """분리선(꺾은선 점 목록 pts_lists)을 더하거나 고치거나 지운 뒤 경계가 낡았을 수 있는 같은 레벨의 실 id 목록(W2 여든두 번째 PR, baseline.md 141절).
    값싼 판정이다(정확한 재계산이 아니다): 벽에서 만든 실(출처 표식이 있고 기준점이 경계 안) 중 저장된 경계가 분리선(옛 모양·새 모양)과 만나는 것. 레벨의 find_faces 를 돌리지 않아
    5만 요소 모델에서도 편집 명령을 느리게 하지 않는다(141.4). 실이 없는 프로젝트는 곧바로 빈 목록이다."""
    st = ctx.st
    spaces = st.by_kind.get("space")
    if not spaces or not pts_lists:
        return []
    out = []
    for sid in sorted(spaces):
        r = st.el[sid]
        if r["origin"] != "authored" or _lv(ctx, sid) != level or K.SPACE_SRC_KEY not in r["params"]:
            continue
        poly = r["params"]["boundary"]
        if any(SS.touches_region(poly, pts) for pts in pts_lists) and src_of(r) is not None:
            out.append(sid)
    return out


def warn_stale(ctx, level, pts_lists) -> None:
    """분리선 편집 응답 경고 한 줄: 다시 계산이 필요할 수 있는 실의 수와 부를 명령(자동 재계산은 하지 않는다: 133.2). 해당 실이 없으면 아무것도 더하지 않는다(응답은 이전과 같다)."""
    n = len(stale_spaces(ctx, level, pts_lists))
    if n:
        msg = f"같은 레벨의 벽에서 만든 실 {n}개가 이 분리선과 겹쳐 경계가 낡았을 수 있다(자동으로 다시 계산하지 않는다): space.rebound {{level: {level}, fill: true}} 로 고치고 갈라진 영역에 실을 만든다"
        if msg not in ctx.warnings:   # 배열 복사처럼 한 명령이 여러 번 부르면 같은 줄을 한 번만 낸다
            ctx.warn(msg)


FILL_MIN_M2 = 0.5   # space.from_walls 의 min_area_m2 기본값과 같다(이보다 작은 영역은 기둥 틈 같은 것이라 실을 만들지 않는다)


def fill_new(ctx, res, keep, old) -> tuple:
    """다시 계산한 뒤 실이 없는 새 영역 중 **원래 실에서 갈라져 나온 영역에만** 실을 만든다(space.rebound 의 fill, W2 여든두 번째 PR, baseline.md 141절). (만든 목록, 건너뜀 목록).
    res = analyze 결과, keep = analyze 의 keep, old = {공간 id: 다시 계산하기 전 params}(원래 영역). 규칙(141.3 표):
      - 새 영역 = 그 묶음(레벨·위상·옵션·섬 여부)의 영역 중 어떤 대상 실의 기준점도 들지 않은 것(면적 FILL_MIN_M2 이상).
      - 갈라져 나온 = 새 영역의 안쪽 점이 대상 실의 **원래 경계**(섬 구멍 제외) 안에 든다. 원래 비어 있던 영역(어느 대상 실의 원래 경계에도 들지 않는다)에는 만들지 않는다.
      - 실이 없다 = 그 기준에서 경계에 드는 같은 레벨 저작 실(손으로 그린 것 포함, 다시 계산한 모양)의 어느 영역에도 안쪽 점이 들지 않는다.
      - 새 실: space.from_walls 와 같은 이름 규칙(SP-<id 끝 6자>)·같은 함수(경계·섬 구멍)·출처 표식(방식·섬 여부·기준점)이고, 분류·높이는 원래 실을 이어받는다. 위상·옵션 소속(Phasing·DesignOption)도
        원래 실의 값을 그대로 준다(영역이 그 기준으로 계산됐고, 다음 다시 계산도 같은 기준이어야 하기 때문이다).
    원래 실이 여럿이면 id 순 첫 실에서 갈라진 것으로 센다. 아무것도 지우지 않는다."""
    import types

    from dobim_core import dopts as DO
    from dobim_core import phases as PH
    st = ctx.st
    made: list = []
    skipped: list = []
    for (lv, _basis, islands), info in keep.items():
        faces, columns, hid, hits = info["faces"], info["columns"], info["hid"], info["hits"]
        members = sorted(s for s, h in hits.items() if h is not None and res[s]["status"] in ("changed", "unchanged"))
        if not members:
            continue
        taken = {h for h in hits.values() if h is not None}
        cand = []
        for i, f in enumerate(faces):
            if i in taken or RG._area2(f["center"]) / 2.0 / 1e6 < FILL_MIN_M2:
                continue
            cand.append((i, SB.interior_point(f["center"], [h["center"] for h in f.get("holes", ())])))
        if not cand:
            continue
        grid_old = SB.Grid((s, old[s]["boundary"]) for s in members)
        cover = []   # 이 기준에서 경계에 드는 같은 레벨 저작 실(다시 계산한 모양)
        for e in sorted(st.by_kind.get("space", ())):
            r = st.el[e]
            if r["origin"] != "authored" or _lv(ctx, e) != lv or (hid is not None and hid(e)):
                continue
            p = res[e]["params"] if e in res and res[e]["status"] == "changed" else r["params"]
            cover.append((e, p["boundary"], p.get("holes", ())))
        grid_cov = SB.Grid((e, b) for e, b, _h in cover)
        for i, pt in cand:
            origin = next((members[j] for j in grid_old.at(pt) if SB.inside(old[members[j]]["boundary"], old[members[j]].get("holes", ()), pt)), None)
            if origin is None:
                continue   # 원래 비어 있던 영역
            if any(SB.inside(cover[j][1], cover[j][2], pt) for j in grid_cov.at(pt)):
                continue   # 이미 실이 있다
            src = old[origin][K.SPACE_SRC_KEY]
            f = faces[i]
            poly = C._room_shape(ctx, RG, src["edge"], f)
            holes = C._room_holes(ctx, types.SimpleNamespace(edge=src["edge"]), RG, f, poly, columns) if islands else []
            why = K.polygon_problem([list(q) for q in poly])
            if why:
                skipped.append({"id": origin, "reason": f"갈라져 나온 영역의 경계가 올바르지 않다: {why}"})
                continue
            sid = ctx.new_id("space")
            sp = {"name": f"SP-{sid[-6:]}", "category": old[origin]["category"], "boundary": [[x, y] for x, y in poly], "height": old[origin]["height"]}
            if holes:
                sp["holes"] = [[[x, y] for x, y in h] for h in holes]
            sp[K.SPACE_SRC_KEY] = {"edge": src["edge"], "islands": islands, "seed": SB.interior_point(poly, holes)}
            why = K.row_params_error("space", sp)
            if why:
                skipped.append({"id": origin, "reason": f"갈라져 나온 영역의 실이 올바르지 않다: {why}"})
                continue
            ctx.put_el(sid, C.row("space", "IfcSpace", "space.basic", sp))
            ctx.rel("on_level", sid, lv, True)
            for pset in (PH.PSET, DO.PSET):   # 원래 실의 위상·옵션 소속을 이어받는다(작업 위상으로 표시하지 않는다)
                for prop, val in sorted(ctx.psets(origin).get(pset, {}).items()):
                    ctx.set_prop(sid, pset, prop, val)
            cover.append((sid, sp["boundary"], sp.get("holes", ())))
            grid_cov = SB.Grid((e, b) for e, b, _h in cover)   # 겹치는 새 영역이 둘 이상 생기지 않게 다시 색인한다(드물다)
            made.append({"id": sid, "from": origin, "area_m2": round(SB.area_m2(poly, holes), 4)})
    return made, skipped


class SpaceRebound(A):
    ids: list[Id] | None = Field(None, min_length=1, max_length=IDS_MAX,
                                 description="다시 계산할 공간. 생략하면 벽에서 만든 공간(space.from_walls 가 만든 것) 전부. 손으로 그린 공간을 주면 건드리지 않고 skipped 로 알린다")
    level: Id | None = Field(None, description="이 레벨의 공간만(ids 와 함께 줄 수 없다)")
    fill: bool = Field(False, description="참이면 다시 계산한 뒤 실이 없는 새 영역 중 원래 실에서 갈라져 나온 영역에만 실을 만든다(분리선·칸막이로 둘이 된 큰 실의 남은 쪽). "
                                          "원래 비어 있던 영역에는 만들지 않는다. 이름·출처 표식은 space.from_walls 와 같고 분류·높이·위상·옵션은 원래 실을 따른다. 기본 거짓은 이전 동작 그대로다")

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
    sep_open: dict = {}
    keep: dict | None = {} if a.fill else None
    res = analyze(ctx, g, sids, sep_open=sep_open, keep=keep)
    old = {sid: st.el[sid]["params"] for sid in res} if a.fill else {}   # 다시 계산하기 전의 영역(fill 이 "갈라져 나온" 영역을 가린다)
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
    made: list = []
    if a.fill:   # 다시 계산한 뒤 갈라져 나온 빈 영역에 실을 만든다(중복 묶음을 센 뒤라 새 실은 묶음에 들지 않는다). 기본(거짓)은 이전 동작 그대로다
        made, fskipped = fill_new(ctx, res, keep, old)
        skipped += fskipped
    out = {"targets": len(sids), "changed": changed[:LIST_MAX], "changed_count": len(changed), "unchanged": sum(1 for r in res.values() if r["status"] == "unchanged"),
           "not_enclosed": notenc[:LIST_MAX], "redundant": red[:LIST_MAX]}
    if a.fill:
        out["created"] = made[:LIST_MAX]
        if len(made) > LIST_MAX:
            out["created_count"] = len(made)
    if skipped:
        out["skipped"] = skipped[:LIST_MAX]
    if len(notenc) > LIST_MAX:
        out["not_enclosed_count"] = len(notenc)
    if sep_open:   # 실 분리선(W2 여든한 번째 PR): 끝이 벽·다른 분리선에 닿지 않은 것이 있을 때만 키가 더해진다(응답은 이전과 같다)
        ends = sorted(sep_open)
        out["separation_open"] = [{"id": i, "point": [x, y]} for i, x, y in ends[:LIST_MAX]]
        if len(ends) > LIST_MAX:
            out["separation_open_count"] = len(ends)
        ctx.warn(SS.OPEN_WARN.format(n=len(ends)))
    if not sids and a.ids is None:
        ctx.warn("벽에서 만든 공간이 없다")
    if notenc:
        ctx.warn(f"기준점이 닫힌 벽 영역에 없는 공간 {len(notenc)}개는 경계를 바꾸지 않았다(벽이 열렸거나 지워졌다)")
    if red:
        ctx.warn(f"같은 영역을 차지한 공간 묶음 {len(red)}개가 있다(중복): 하나를 지우거나 옮기세요(실 일람표·면적 평면은 묶음마다 id 순 첫 실만 센다)")
    return out
