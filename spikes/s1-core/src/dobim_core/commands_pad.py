# SPDX-License-Identifier: MPL-2.0
"""건물 패드 커맨드 (W2 서른다섯 번째 PR, ARC-42).

건물 패드(Building Pad) = 대지 지반 위에 놓는 경계 다각형 + 레벨 기준 윗면 높이(top_offset) + 두께. 호스트 지형(대지의 지반 표고점)이 있으면
패드 경계 안에서 지형 면이 패드 윗면 높이로 바뀌고(지형 원본 표고점은 그대로, 파생으로만 계산 — 패드를 지우면 지형이 원래대로), 원래 지형 면과
패드 윗면 사이의 절토·성토 체적을 낸다. 주차장 바닥·지하층 굴착 자리에 쓴다.

저장은 슬래브(use=pad)다. 근거: 경계·구멍·두께·층 구성·경사 화살표·도면 단면 채움·IFC 투영이 슬래브와 같아 기존 코드를 그대로 쓰고,
호스트 지형 처리·일람표 범주(pads)·평면 표기·간섭 제외만 pad 로 가른다(기초 슬래브 use=foundation 과 같은 설계). 패드 경사는 slab.slope.set 이 그대로 된다.
  pad.create  패드 만들기(레벨 + 경계 + 윗면 오프셋 + 두께 [+ 구멍])
  pad.set     이름·경계·윗면 오프셋·두께·구멍 고치기
  pad.move    평행 이동(dx, dy)과 윗면 높이 이동(dz)
  pad.delete  지우기(호스트 지형은 원래대로)
  pad.list    패드 목록: 호스트 대지·윗면 높이·넓이·절토·성토·순 체적(계산 방식은 padgeom.py)
같은 대지의 패드끼리는 안쪽이 겹칠 수 없다(맞닿기만 가능). 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import padgeom as PG
from dobim_core import padq as PQ
from dobim_core import queries as Q
from dobim_core.commands import A, IdArg, Id, Name, Num, Pos, SlabBoundary, SlabOpenings, command
from dobim_core.errors import DobimError

PAD_THICK_DEFAULT = 300.0


def _pad_row(ctx, pid: str, what: str) -> dict:
    r = ctx.authored(pid, "slab", what=what)
    if r["params"].get("use") != "pad":
        raise DobimError("CONSTRAINT", "건물 패드가 아니다(use=pad 인 슬래브만)", path="/id", hint="일반 슬래브는 slab.* 명령을 쓰세요")
    return r


def _overlap_check(ctx, boundary, skip: str | None) -> None:
    """다른 패드와 안쪽이 겹치면 거절한다(맞닿기만 하면 된다). 겹침 영역에서 윗면이 둘이라 절·성토가 겹치기 때문이다."""
    for e in sorted(ctx.st.by_kind.get("slab", ())):
        r = ctx.st.el[e]
        if e == skip or r["origin"] != "authored" or r["params"].get("use") != "pad":
            continue
        if PG.polys_overlap([tuple(q) for q in boundary], [tuple(q) for q in r["params"]["boundary"]]):
            raise DobimError("CONSTRAINT", f"다른 패드({e})와 겹친다", path="/boundary", hint="패드끼리는 맞닿기만 할 수 있다(겹치는 부분을 나누세요)")


def check_overlaps(ctx) -> None:
    """모든 패드 쌍의 안쪽이 겹치지 않는지 본다(복사·회전·대칭 같은 일괄 편집 뒤에 부른다). 겹치면 CONSTRAINT 로 거절해 그 명령 전체를 되돌린다."""
    ids = sorted(e for e in ctx.st.by_kind.get("slab", ()) if ctx.st.el[e]["origin"] == "authored" and ctx.st.el[e]["params"].get("use") == "pad")
    polys = [[tuple(q) for q in ctx.st.el[e]["params"]["boundary"]] for e in ids]
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            if PG.polys_overlap(polys[i], polys[j]):
                raise DobimError("CONSTRAINT", f"패드 {ids[i]} 와 {ids[j]} 가 겹친다", path="/ids", hint="패드끼리는 맞닿기만 할 수 있다")


def _report(g, s: str) -> dict:
    """패드 하나의 사람용 값(호스트 대지·윗면 높이·넓이·절토·성토·순). 호스트 대지가 없으면 절·성토는 None."""
    pg = g.q(PQ.pad_geom, s)
    p = Q.el(g, s)["params"]
    site = g.q(PQ.pad_site, s)
    a, b, c = pg[2]
    zs = [a * q[0] + b * q[1] + c for q in pg[0]]
    out = {"id": s, "name": p["name"], "level": g.q(Q.slab_level, s), "top_offset": p["top_offset"], "thickness": p["thickness"],
           "top_z": round(max(zs), 6), "bottom_z": round(min(zs) - p["thickness"], 6), "site": site,
           "area_m2": round(PG.net_area(pg[0], pg[1]) / 1e6, 6), "openings": len(pg[1])}
    if max(zs) - min(zs) > 1e-9:   # 경사 패드: 윗면이 평면이 아니라 범위다
        out["top_z_min"] = round(min(zs), 6)
    cf = g.q(PQ.pad_cutfill, s)
    if cf is None:
        out.update(cut_m3=None, fill_m3=None, net_m3=None)
    else:
        out.update(cut_m3=round(cf[1] / 1e9, 6), fill_m3=round(cf[2] / 1e9, 6), net_m3=round((cf[1] - cf[2]) / 1e9, 6))
    return out


def _warn_host(ctx, g, s: str) -> None:
    if g.q(PQ.pad_site, s) is None:
        ctx.warn("패드가 놓인 대지가 없다(경계 무게중심이 안에 드는 저작 대지 없음): 지형이 없어 절토·성토 체적을 계산하지 않는다")


# ---------------------------------------------------------------- 생성
class PadCreate(A):
    id: Id | None = None
    level: Id
    boundary: SlabBoundary
    top_offset: Num = Field(0.0, description="레벨 높이에서 패드 윗면까지 mm(윗면 = 레벨 + top_offset, 두께는 아래로). 지형이 이보다 높으면 깎고(절토) 낮으면 채운다(성토)")
    thickness: Pos = Field(PAD_THICK_DEFAULT, description="패드 두께 mm(윗면에서 수직 아래). 층 구성은 slab.layers 로 줄 수 있다")
    name: Name | None = None
    openings: SlabOpenings | None = Field(None, description="구멍 다각형 목록(패드를 두지 않는 자리: 지형 원본이 그대로 남고 절·성토에서 빠진다)")


@command("pad.create", kind="mutation", risk="write", group="model.pad",
         summary="건물 패드 생성(레벨 + 경계 다각형 + 윗면 높이 오프셋 + 두께). 호스트 대지의 지형 면이 경계 안에서 패드 윗면으로 바뀌고 절토·성토 체적을 낸다. 저장은 슬래브(use=pad)",
         args=PadCreate, since="0.35",
         examples=[{"level": F.LV1, "boundary": [[1000, 500], [5000, 500], [5000, 3500], [1000, 3500]], "top_offset": -300, "thickness": 300, "name": "주차장 패드"}])
def pad_create(ctx, a: PadCreate):
    C._fresh_id(ctx, a, "slab")
    ctx.authored(a.level, "level", what="레벨에 패드를 추가하는 것")
    boundary = C._slab_boundary(a.boundary)
    _overlap_check(ctx, boundary, None)
    a.name = a.name or f"PAD-{a.id[-6:]}"
    sp = {"name": a.name, "boundary": boundary, "thickness": a.thickness, "top_offset": a.top_offset}
    if a.openings is not None:
        sp["openings"] = C._slab_openings(a.openings)
    sp["use"] = "pad"
    C._slab_checked(sp)
    ctx.put_el(a.id, C.row("slab", "IfcSlab", "slab.basic", sp))
    ctx.rel("on_level", a.id, a.level, True)
    g = ctx.fresh()
    _warn_host(ctx, g, a.id)
    return {"id": a.id, "pad": _report(g, a.id)}


# ---------------------------------------------------------------- 고치기
class PadSet(A):
    forbid_null = True
    id: Id
    name: Name | None = None
    boundary: SlabBoundary | None = None
    thickness: Pos | None = None
    top_offset: Num | None = None
    openings: SlabOpenings | None = Field(None, description="구멍 목록을 이 값으로 바꾼다(전체 교체)")
    clear_openings: bool = Field(False, description="참이면 구멍을 모두 지운다")

    @model_validator(mode="after")
    def _any(self):
        if all(v is None for v in (self.name, self.boundary, self.thickness, self.top_offset, self.openings)) and not self.clear_openings:
            raise ValueError("바꿀 필드가 하나도 없다")
        if self.openings is not None and self.clear_openings:
            raise ValueError("openings 와 clear_openings 를 함께 줄 수 없다")
        return self


@command("pad.set", kind="mutation", risk="write", group="model.pad", summary="건물 패드 속성 변경(이름·경계·윗면 오프셋·두께·구멍)",
         args=PadSet, since="0.35", examples=[{"id": F.PD1, "top_offset": -500}])
def pad_set(ctx, a: PadSet):
    r = _pad_row(ctx, a.id, "패드 고치기")
    p = dict(r["params"])
    if a.thickness is not None and "layers" in p and abs(a.thickness - p["thickness"]) > 1e-9:
        raise DobimError("CONSTRAINT", "층 구성이 있는 패드의 두께는 slab.layers 로 층을 바꿔 정한다", path="/thickness", hint="slab.layers 로 층 구성을 바꾸세요(층 두께 합 = 패드 두께)")
    for k in ("name", "thickness", "top_offset"):
        if getattr(a, k) is not None:
            p[k] = getattr(a, k)
    if a.boundary is not None:
        p["boundary"] = C._slab_boundary(a.boundary)
        _overlap_check(ctx, p["boundary"], a.id)
    if a.openings is not None:
        p["openings"] = C._slab_openings(a.openings)
    if a.clear_openings:
        p.pop("openings", None)
    C._slab_checked(p)
    ctx.put_el(a.id, dict(r, params=p))
    g = ctx.fresh()
    _warn_host(ctx, g, a.id)
    return {"id": a.id, "pad": _report(g, a.id)}


# ---------------------------------------------------------------- 이동
class PadMove(A):
    id: Id
    dx: Num = 0.0
    dy: Num = 0.0
    dz: Num = Field(0.0, description="윗면 높이(top_offset)에 더한다 mm")


@command("pad.move", kind="mutation", risk="write", group="model.pad", summary="건물 패드를 평행 이동한다(dx, dy)·윗면 높이를 올린다(dz). 구멍·경사 화살표도 함께 움직인다",
         args=PadMove, since="0.35", examples=[{"id": F.PD1, "dx": 500, "dy": 0, "dz": 100}])
def pad_move(ctx, a: PadMove):
    r = _pad_row(ctx, a.id, "패드 옮기기")
    p = dict(r["params"])
    if a.dx or a.dy:
        p["boundary"] = [[x + a.dx, y + a.dy] for x, y in p["boundary"]]
        if "openings" in p:
            p["openings"] = [[[x + a.dx, y + a.dy] for x, y in o] for o in p["openings"]]
        if "slope" in p:
            sl = p["slope"]
            p["slope"] = dict(sl, tail=[sl["tail"][0] + a.dx, sl["tail"][1] + a.dy], head=[sl["head"][0] + a.dx, sl["head"][1] + a.dy])
        _overlap_check(ctx, p["boundary"], a.id)
    if a.dz:
        p["top_offset"] = p["top_offset"] + a.dz
    C._slab_checked(p)
    ctx.put_el(a.id, dict(r, params=p))
    g = ctx.fresh()
    _warn_host(ctx, g, a.id)
    return {"id": a.id, "pad": _report(g, a.id)}


# ---------------------------------------------------------------- 삭제
@command("pad.delete", kind="mutation", risk="write", group="model.pad", summary="건물 패드 삭제(호스트 지형은 원래대로 돌아온다: 지형 원본은 바뀐 적이 없다)",
         args=IdArg, since="0.35", examples=[{"id": F.PD1}])
def pad_delete(ctx, a: IdArg):
    _pad_row(ctx, a.id, "삭제")
    C._delete_one(ctx, a.id)
    return {"deleted": [a.id]}


# ---------------------------------------------------------------- 목록
class PadList(A):
    level: Id | None = Field(None, description="이 레벨의 패드만")
    site: Id | None = Field(None, description="이 대지에 놓인 패드만")
    limit: int = Field(200, ge=1, le=5000, description="최대 개수")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


@command("pad.list", kind="query", risk="read", group="model.pad",
         summary="건물 패드 목록(호스트 대지·윗면/밑면 높이·넓이·절토·성토·순 체적). 절토 = 원지형이 패드 윗면보다 높은 부피, 성토 = 낮은 부피, 순 = 절토 - 성토(양수면 흙을 덜어냄)",
         args=PadList, idempotent=True, since="0.35", examples=[{}, {"limit": 5}])
def pad_list(ctx, a: PadList):
    g = ctx.g
    ids = [e for e in g.q(PQ.pad_ids) if (a.level is None or g.q(Q.slab_level, e) == a.level) and (a.site is None or g.q(PQ.pad_site, e) == a.site)]
    after = C._dec_cursor(a.cursor, "name")
    start = 0 if after is None else next((k for k, b in enumerate(ids) if b > after), len(ids))
    rows = [_report(g, e) for e in ids[start:start + a.limit]]
    items, cut = C._fit(rows, cursor_of=lambda k: C._enc_cursor(ids[start + k]))
    more = start + len(items) < len(ids)
    return {"items": items, "page": C._page(C._enc_cursor(ids[start + len(items) - 1]) if more and items else None, len(ids), cut)}
