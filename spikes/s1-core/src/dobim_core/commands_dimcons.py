# SPDX-License-Identifier: MPL-2.0
"""치수 잠금·균등(EQ) 구속 커맨드 (W2 서른일곱 번째 PR, ANN-05).

- annot.dim.lock / annot.dim.unlock  치수(또는 연속 치수 묶음의 n 번째 칸)의 자물쇠. 잠그면 두 참조 사이 거리가 고정된다.
- annot.dim.eq.set                   연속(chain) 치수 묶음의 균등(EQ). 켜면 가운데 참조를 양 끝 사이 같은 간격으로 놓고 끝을 옮기면 다시 같은 간격이 된다.
- constraint.list                    구속 목록(잠금·균등)과 지금 상태(ok·violated·orphan 등).
구속의 풀이 규칙·저장 형식·지원 참조는 dimcons.py. 구속은 치수 행의 선택 키(lock·eq)라서 쓰지 않은 프로젝트의 저장·도면·IFC 는 그대로다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from dobim_core import annot as AN
from dobim_core import dimcons as DC
from dobim_core import fixture as F
from dobim_core.commands import A, Id, _dec_cursor, _enc_cursor, _fit, _page, command
from dobim_core.errors import DobimError


# ================================================================ 칸 고르기
def _dim(ctx, did):
    r = ctx.row(did, "dim")
    return r, r["params"]


def group_cells(ctx, p) -> list:
    """치수 p 와 같은 묶음의 칸 id 들(이어진 순서, 연속 치수가 아니면 바깥쪽 순서)."""
    gid = p.get("group")
    if gid is None:
        return []
    st = ctx.st
    cells = sorted(d for d in ctx.rels_in("annot_of", p["view"]) if st.el[d]["kind"] == "dim" and st.el[d]["params"].get("group") == gid)
    if p["gk"] == "chain":
        ordered = DC.chain_order(st, cells)
        if ordered is not None:
            return ordered
    return sorted(cells, key=lambda d: (abs(st.el[d]["params"]["off"]), d)) if p["gk"] == "baseline" else cells


def pick_cell(ctx, did, segment):
    """구속을 걸 치수 id. segment 가 있으면 did 는 연속·기준선 치수 묶음의 칸이고 그 묶음의 segment 번째(1부터) 칸이다."""
    _, p = _dim(ctx, did)
    if segment is None:
        return did
    if p.get("group") is None:
        raise DobimError("CONSTRAINT", "구간 번호(segment)는 연속·기준선 치수 묶음에만 쓴다", path="/segment", hint="묶음이 아닌 치수는 segment 를 생략하세요")
    cells = group_cells(ctx, p)
    if not 1 <= segment <= len(cells):
        raise DobimError("CONSTRAINT", f"구간 번호가 범위를 벗어났다: {segment}(묶음의 칸 {len(cells)}개)", path="/segment", details={"cells": len(cells)})
    return cells[segment - 1]


# ================================================================ 잠금
class DimLock(A):
    id: Id = Field(description="잠글 치수. 연속·기준선 치수 묶음이면 묶음의 어느 칸이든(segment 를 주면 그 묶음의 n 번째 칸)")
    segment: Annotated[int, Field(ge=1, le=64)] | None = Field(None, description="연속·기준선 치수 묶음의 칸 번호(1부터, 연속 치수는 이어진 순서). 생략하면 id 의 치수 하나")


def _lock_args_check(ctx, did):
    r, p = _dim(ctx, did)
    if "measure" in p:
        raise DobimError("CONSTRAINT", "각도·반지름·지름·호 길이 치수는 잠글 수 없다(거리 치수만 잠근다)", path="/id")
    if p["a"] == p["b"]:
        raise DobimError("CONSTRAINT", "같은 참조를 잰 치수는 잠글 수 없다", path="/id")
    for k in ("a", "b"):
        why = DC.ref_problem(ctx.st, p[k])
        if why:
            raise DobimError("CONSTRAINT", why, path="/id", hint="잠글 수 있는 참조: 벽 중심선·면, 통심선, 참조 평면, 레벨 높이", details={"ref": p[k][:48]})
    return r, p


@command("annot.dim.lock", kind="mutation", risk="write", group="annot.dim",
         summary="치수를 잠근다(구속). 잠근 두 참조 사이 거리는 고정되고, 한쪽 요소를 옮기면 다른 쪽이 같은 양만큼 따라 움직인다(구속을 어기는 편집은 거절). 벽 중심선·면, 통심선, 참조 평면, 레벨 높이 참조만",
         args=DimLock, since="0.37", examples=[{"id": F.DL1}])
def annot_dim_lock(ctx, a: DimLock):
    did = pick_cell(ctx, a.id, a.segment)
    r, p = _lock_args_check(ctx, did)
    if "lock" in p:
        return {"id": did, "changed": False, "lock": dict(p["lock"])}
    g = ctx.fresh()
    lk, why = DC.lock_for(g.q(AN.ref_resolve, p["a"]), g.q(AN.ref_resolve, p["b"]))
    if lk is None:
        raise DobimError("CONSTRAINT", f"잠글 수 없는 치수다: {why}", path="/id", hint="두 참조는 평행한 선이거나 둘 다 레벨 높이여야 한다")
    ctx.put_el(did, dict(r, params=dict(p, lock=lk)))
    DC.verify(ctx, [DC.owner_of(p["a"]), DC.owner_of(p["b"])])   # 이미 어긋난 구속과 겹치면 거절(과구속)
    return {"id": did, "changed": True, "lock": lk}


@command("annot.dim.unlock", kind="mutation", risk="write", group="annot.dim", summary="치수의 잠금을 푼다(구속 해제). 치수는 그대로 남고 거리는 다시 자유롭게 바뀐다",
         args=DimLock, since="0.37", examples=[{"id": F.DL1}])
def annot_dim_unlock(ctx, a: DimLock):
    did = pick_cell(ctx, a.id, a.segment)
    r, p = _dim(ctx, did)
    if "lock" not in p:
        return {"id": did, "changed": False}
    ctx.put_el(did, dict(r, params={k: v for k, v in p.items() if k != "lock"}))
    return {"id": did, "changed": True}


# ================================================================ 균등(EQ)
class DimEq(A):
    id: Id = Field(description="균등을 켜거나 끌 연속(chain) 치수 묶음의 어느 칸이든(묶음 전체에 적용한다)")
    on: bool = Field(True, description="true = 균등 켜기(가운데 참조를 양 끝 사이 같은 간격으로 놓는다), false = 끄기")
    show: Literal["eq", "value"] = Field("eq", description="도면 글: eq = 칸 값 대신 'EQ'(Revit 기본), value = 칸 값 그대로")


@command("annot.dim.eq.set", kind="mutation", risk="write", group="annot.dim",
         summary="연속(chain) 치수 묶음의 균등(EQ). 켜면 가운데 참조를 양 끝 사이 같은 간격으로 옮기고, 끝 참조를 옮기면 다시 같은 간격이 된다. 도면에는 칸 값 대신 EQ",
         args=DimEq, since="0.37", examples=[{"id": F.DC1}, {"id": F.DC1, "show": "value"}])
def annot_dim_eq_set(ctx, a: DimEq):
    st = ctx.st
    r, p = _dim(ctx, a.id)
    if p.get("gk") != "chain":
        raise DobimError("CONSTRAINT", "균등은 연속(chain) 치수 묶음에만 쓴다(annot.dim.chain mode=chain 으로 만든 칸)", path="/id")
    cells = sorted(d for d in ctx.rels_in("annot_of", p["view"]) if st.el[d]["kind"] == "dim" and st.el[d]["params"].get("group") == p["group"])
    if len(cells) < 2:
        raise DobimError("CONSTRAINT", "균등은 칸이 둘 이상인 연속 치수 묶음에만 쓴다(참조 셋 이상)", path="/id")
    chain = DC.chain_order(st, cells)
    if chain is None:
        raise DobimError("CONSTRAINT", "묶음의 칸이 하나로 이어지지 않는다(칸을 지웠거나 다시 묶었다)", path="/id", hint="연속 치수를 다시 만드세요")
    changed = []
    if not a.on:
        for d in chain:
            if "eq" in st.el[d]["params"]:
                ctx.put_el(d, dict(st.el[d], params={k: v for k, v in st.el[d]["params"].items() if k != "eq"}))
                changed.append(d)
        return {"group": p["group"], "on": False, "cells": chain, "changed": len(changed)}
    refs = DC.chain_refs(st, chain)
    for i, ref in enumerate(refs):
        why = DC.ref_problem(st, ref)
        if why:
            raise DobimError("CONSTRAINT", f"{i + 1}번째 참조를 균등으로 묶을 수 없다: {why}", path="/id", details={"ref": ref[:48]},
                             hint="균등 묶음의 참조는 모두 벽 중심선·면, 통심선, 참조 평면, 레벨 높이여야 한다(점 참조는 지원하지 않는다)")
    owners = [DC.owner_of(x) for x in refs]
    if len(set(owners)) != len(owners):
        raise DobimError("CONSTRAINT", "같은 요소가 균등 묶음에 두 번 들어 있다", path="/id")
    for d in chain:
        if st.el[d]["params"].get("eq") != a.show:
            ctx.put_el(d, dict(st.el[d], params=dict(st.el[d]["params"], eq=a.show)))
            changed.append(d)
    sv = DC.Solver(ctx, {owners[0], owners[-1]})   # 양 끝은 그대로 두고 가운데 참조의 요소를 같은 간격으로 옮긴다(다른 구속으로도 전파)
    moved = sv.run()
    if moved:
        ctx.warn(f"균등 간격을 맞추려고 {len(moved)}개 요소를 옮겼다: " + ", ".join(DC.ref_owner_label(o) for o in moved[:DC.MAX_LISTED]))
    return {"group": p["group"], "on": True, "show": a.show, "cells": chain, "changed": len(changed), "moved": [o[1] for o in moved]}


# ================================================================ 목록
class ConstraintList(A):
    view: Id | None = Field(None, description="이 뷰의 치수 구속만")
    kind: Literal["lock", "eq"] | None = Field(None, description="lock = 잠근 치수, eq = 균등 묶음")
    status: Literal["ok", "violated", "orphan", "bad"] | None = Field(None, description="ok = 지금 만족, violated = 어긋남(되살리기·병합·가져오기 뒤에 생길 수 있다), orphan = 참조 대상이 없다, bad = 평행하지 않거나 참조 종류가 달라졌다·끊긴 묶음")
    limit: int = Field(100, ge=1, le=1000, description="최대 개수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


def _items(ctx, a: ConstraintList) -> list:
    st = ctx.st
    g = ctx.fresh()
    out = []
    for d in sorted(x for x in st.cons if "lock" in st.el[x]["params"]):
        p = st.el[d]["params"]
        if a.view is not None and p["view"] != a.view:
            continue
        status, e, _ = DC.lock_state(g, p)
        status = "violated" if status == "ok" and abs(e) > DC.TOL else status
        it = {"key": "0" + d, "id": d, "kind": "lock", "view": p["view"], "name": p["name"], "a": p["a"], "b": p["b"], "locked": p["lock"]["d"], "status": status}
        if status in ("ok", "violated"):
            it["error_mm"] = round(e, 6) + 0.0
        if p.get("group") is not None:
            cells = group_cells(ctx, p)
            it.update(group=p["group"], segment=cells.index(d) + 1 if d in cells else None)
        out.append(it)
    for gid in sorted({st.el[x]["params"]["group"] for x in st.cons if "eq" in st.el[x]["params"]}):
        cells = sorted(x for x in st.cons if st.el[x]["params"].get("group") == gid and "eq" in st.el[x]["params"])
        p0 = st.el[cells[0]]["params"]
        if a.view is not None and p0["view"] != a.view:
            continue
        chain = DC.chain_order(st, cells)
        it = {"key": "1" + gid, "id": gid, "kind": "eq", "view": p0["view"], "show": p0["eq"], "cells": chain or cells}
        if chain is None:
            it["status"] = "bad"   # 끊긴 묶음(풀지 않는다)
        else:
            status, errs = DC.eq_state(g, st, chain)
            it["status"] = "violated" if status == "ok" and any(abs(x) > DC.TOL for x in errs) else status
        out.append(it)
    return [i for i in out if (a.kind is None or i["kind"] == a.kind) and (a.status is None or i["status"] == a.status)]


@command("constraint.list", kind="query", risk="read", group="annot.dim",
         summary="치수 구속 목록: 잠근 치수(잠근 거리·지금 어긋남)와 균등(EQ) 묶음, 각각의 상태(ok·violated·orphan·bad)",
         args=ConstraintList, idempotent=True, since="0.37", examples=[{}, {"kind": "lock", "limit": 5}])
def constraint_list(ctx, a: ConstraintList):
    items = _items(ctx, a)
    after = _dec_cursor(a.cursor, "name")
    start = 0 if after is None else next((k for k, i in enumerate(items) if i["key"] > after), len(items))
    window = items[start:start + a.limit]
    out, cut = _fit(window, cursor_of=lambda k: _enc_cursor(window[k]["key"]))
    more = start + len(out) < len(items)
    return {"items": [{k: v for k, v in i.items() if k != "key"} for i in out],
            "page": _page(_enc_cursor(window[len(out) - 1]["key"]) if more and out else None, len(items), cut)}
