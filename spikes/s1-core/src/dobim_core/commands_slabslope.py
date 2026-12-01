# SPDX-License-Identifier: MPL-2.0
"""경사 바닥 커맨드 (W2 서른네 번째 PR, ARC-16).

slab.slope.set    슬래브에 경사 화살표(꼬리·머리 두 점 + 높이)를 준다. 윗면·아랫면이 화살표 방향으로 기운 평면이 된다(두께는 수직으로 같다).
                  높이는 셋 중 하나로 준다: head_offset(머리 점의 윗면 높이 오프셋 mm) / slope_pct(기울기 %) / angle(경사각 도). 꼬리 점의 높이는 tail_offset
                  (기본 0 = 꼬리 점에서 윗면이 top_offset 높이). 화살표가 가리키는 쪽이 올라가면 양수, 내려가면 음수다.
slab.slope.edge   경계 한 변을 기준선으로 기울인다(상용 도구의 "변이 기울기를 정의"): 그 변의 윗면 높이를 edge_offset 으로 두고 변에 수직으로 안쪽을 향해 기운다.
                  저장은 slab.slope.set 과 같은 경사 화살표(변 중점에서 안쪽 수직으로 반대편 경계까지)라 도면·IFC·일람표가 같은 형상을 쓴다.
slab.slope.clear  경사를 없앤다(수평 슬래브로 되돌린다. 윗면 높이는 다시 top_offset).
형상 규약은 kinds.slab_top_plane 하나다: 도면(평면 경사 화살표·문자, 단면 절단 띠, 입면 윤곽)·간섭 검토·IFC(IfcSlab 의 비스듬한 압출)·일람표가 같은 평면을 쓴다.
저장은 항상 꼬리·머리 점과 두 점의 오프셋이다(% 나 각도로 준 입력도 오프셋으로 바꿔 저장해 왕복에서 값이 흔들리지 않는다).
지붕 슬래브(use=roof)·층 구성이 있는 슬래브에는 둘 수 없다. 기초 슬래브(use=foundation)·개구·구멍은 그대로 동작한다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from math import atan, degrees, radians, sqrt, tan
from typing import Annotated

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core.commands import A, IdArg, Id, Num, SlabPt, command
from dobim_core.errors import DobimError


def _view(p: dict) -> dict:
    """저장한 경사 화살표의 사람용 값(기울기 %·경사각 도·화살표 길이)."""
    sl = p["slope"]
    ln = sqrt((sl["head"][0] - sl["tail"][0]) ** 2 + (sl["head"][1] - sl["tail"][1]) ** 2)
    k = K.slab_slope_tan(sl)
    lo, hi = K.slab_top_range(p)
    return {"tail": list(sl["tail"]), "head": list(sl["head"]), "tail_offset": sl["tail_offset"], "head_offset": sl["head_offset"],
            "length": round(ln, 6), "slope_pct": round(k * 100.0, 6), "angle_deg": round(degrees(atan(k)), 6),
            "top_min_offset": round(lo, 6), "top_max_offset": round(hi, 6)}


def _tan_of(slope_pct, angle) -> float:
    return slope_pct / 100.0 if slope_pct is not None else tan(radians(angle))


def _apply(ctx, sid: str, r: dict, tail, head, tail_offset: float, head_offset: float) -> dict:
    """경사 화살표를 슬래브에 저장한다(검사·난간 연동 거절·경고 포함)."""
    p = dict(r["params"])
    ln = sqrt((head[0] - tail[0]) ** 2 + (head[1] - tail[1]) ** 2)
    if ln < K.SLAB_SLOPE_LEN_MIN:
        raise DobimError("CONSTRAINT", f"경사 화살표는 {K.SLAB_SLOPE_LEN_MIN:g}mm 이상이어야 한다(현재 {ln:.1f}mm)", path="/head")
    p["slope"] = {"tail": [float(tail[0]), float(tail[1])], "head": [float(head[0]), float(head[1])], "tail_offset": float(tail_offset),
                  "head_offset": round(float(head_offset), 9) + 0.0}   # 부동소수 잡음을 떼어 같은 입력이 같은 저장값이 되게 한다
    C._slab_checked(p)
    if any(ctx.st.el[x]["params"].get("src") == sid for x in ctx.st.by_kind.get("railing", ())):   # 이 슬래브가 낸 난간(railing.from_slab)은 수평 윗면 높이 하나뿐이라 기운 윗면을 따르지 못한다
        raise DobimError("CONSTRAINT", "이 슬래브가 낸 난간이 있어 경사를 줄 수 없다", path="/id", hint="그 난간(railing.delete)을 먼저 지우세요")
    ctx.put_el(sid, dict(r, params=p))
    k = K.slab_slope_tan(p["slope"])
    if abs(k) > K.SLAB_SLOPE_WARN + 1e-12:
        ctx.warn(f"기울기 {abs(k) * 100:.1f}%(1/{1 / abs(k):.1f})가 1/12 보다 급하다(장애인 편의시설 기준)")
    return {"id": sid, "slope": _view(p)}


class SlabSlopeSet(A):
    id: Id
    tail: SlabPt = Field(description="경사 화살표 꼬리 [x,y] mm(슬래브 경계 위 또는 안)")
    head: SlabPt = Field(description="경사 화살표 머리 [x,y] mm(슬래브 경계 위 또는 안). 꼬리에서 100mm 이상")
    tail_offset: Num = Field(0.0, description="꼬리 점에서 윗면 높이가 top_offset 보다 높은 만큼 mm(기본 0)")
    head_offset: Num | None = Field(None, description="머리 점에서 윗면 높이가 top_offset 보다 높은 만큼 mm. slope_pct·angle 과 함께 줄 수 없다")
    slope_pct: Annotated[float, Field(allow_inf_nan=False, ge=-100.0, le=100.0)] | None = Field(None, description="기울기 %(머리가 올라가면 양수, 내려가면 음수). 33.3% 를 넘으면 거절한다")
    angle: Annotated[float, Field(allow_inf_nan=False, gt=-90.0, lt=90.0)] | None = Field(None, description="경사각 도(머리가 올라가면 양수)")

    @model_validator(mode="after")
    def _one(self):
        if sum(v is not None for v in (self.head_offset, self.slope_pct, self.angle)) != 1:
            raise ValueError("head_offset·slope_pct·angle 중 정확히 하나를 줘야 한다")
        return self


@command("slab.slope.set", kind="mutation", risk="write", group="model.slab",
         summary="슬래브 경사 화살표 지정(경사 바닥): 꼬리·머리 점 + 머리 높이 오프셋 또는 기울기(%)·경사각. 윗면·아랫면이 평면으로 기울고 두께는 수직으로 같다. IFC 는 IfcSlab 의 비스듬한 압출",
         args=SlabSlopeSet, since="0.34", examples=[{"id": F.S1, "tail": [500, 2000], "head": [5500, 2000], "slope_pct": 5}])
def slab_slope_set(ctx, a: SlabSlopeSet):
    r = ctx.authored(a.id, "slab", what="경사 화살표 지정")
    tail, head = [float(a.tail[0]), float(a.tail[1])], [float(a.head[0]), float(a.head[1])]
    ln = sqrt((head[0] - tail[0]) ** 2 + (head[1] - tail[1]) ** 2)
    ho = float(a.head_offset) if a.head_offset is not None else float(a.tail_offset) + _tan_of(a.slope_pct, a.angle) * ln
    return _apply(ctx, a.id, r, tail, head, float(a.tail_offset), ho)


def _inward_ray(boundary, i: int):
    """경계(반시계) i 번째 변의 중점 m, 안쪽 수직 단위 방향 n, m 에서 n 방향으로 처음 만나는 다른 변까지의 거리(없으면 None)."""
    n = len(boundary)
    a, b = boundary[i], boundary[(i + 1) % n]
    dx, dy = b[0] - a[0], b[1] - a[1]
    el = sqrt(dx * dx + dy * dy)
    m = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    nx, ny = -dy / el, dx / el   # 반시계 경계의 왼쪽 = 안쪽
    best = None
    for j in range(n):
        if j == i:
            continue
        c, d = boundary[j], boundary[(j + 1) % n]
        ex, ey = d[0] - c[0], d[1] - c[1]
        den = nx * ey - ny * ex
        if abs(den) < 1e-12:
            continue
        t = ((c[0] - m[0]) * ey - (c[1] - m[1]) * ex) / den    # 광선 m + t n
        u = ((c[0] - m[0]) * ny - (c[1] - m[1]) * nx) / den    # 선분 c + u (d - c)
        if t > 1e-6 and -1e-9 <= u <= 1.0 + 1e-9 and (best is None or t < best):
            best = t
    return m, (nx, ny), best


class SlabSlopeEdge(A):
    id: Id
    edge: Annotated[int, Field(ge=0, le=255)] = Field(description="기준 변 번호(0 부터, 경계 꼭짓점 i 에서 i+1 로 가는 변. 경계는 반시계로 저장된다)")
    edge_offset: Num = Field(0.0, description="기준 변에서 윗면 높이가 top_offset 보다 높은 만큼 mm(기본 0)")
    slope_pct: Annotated[float, Field(allow_inf_nan=False, ge=-100.0, le=100.0)] | None = Field(None, description="기울기 %(변에서 안쪽으로 올라가면 양수, 내려가면 음수)")
    angle: Annotated[float, Field(allow_inf_nan=False, gt=-90.0, lt=90.0)] | None = Field(None, description="경사각 도(변에서 안쪽으로 올라가면 양수)")

    @model_validator(mode="after")
    def _one(self):
        if (self.slope_pct is None) == (self.angle is None):
            raise ValueError("slope_pct·angle 중 정확히 하나를 줘야 한다")
        return self


@command("slab.slope.edge", kind="mutation", risk="write", group="model.slab",
         summary="슬래브 경계 한 변을 기준으로 기울인다(변이 기울기를 정의): 그 변의 윗면 높이를 edge_offset 으로 두고 변에 수직으로 안쪽을 향해 기울기(%)·경사각만큼 기운다. 저장은 경사 화살표(slab.slope.set 과 같다)",
         args=SlabSlopeEdge, since="0.34", examples=[{"id": F.S1, "edge": 0, "slope_pct": 2}])
def slab_slope_edge(ctx, a: SlabSlopeEdge):
    r = ctx.authored(a.id, "slab", what="변 기울기 지정")
    b = r["params"]["boundary"]
    if a.edge >= len(b):
        raise DobimError("CONSTRAINT", f"변 번호가 경계 변 수({len(b)})를 넘는다", path="/edge")
    m, nrm, ln = _inward_ray(b, a.edge)
    if ln is None or ln < K.SLAB_SLOPE_LEN_MIN:
        raise DobimError("CONSTRAINT", "그 변에서 안쪽 수직으로 반대편 경계까지의 거리가 100mm 이상이어야 한다", path="/edge")
    head = (m[0] + nrm[0] * ln, m[1] + nrm[1] * ln)
    return _apply(ctx, a.id, r, m, head, float(a.edge_offset), float(a.edge_offset) + _tan_of(a.slope_pct, a.angle) * ln)


@command("slab.slope.clear", kind="mutation", risk="write", group="model.slab", summary="슬래브 경사 화살표를 지워 수평 슬래브로 되돌린다",
         args=IdArg, since="0.34", examples=[{"id": F.S1}])
def slab_slope_clear(ctx, a: IdArg):
    r = ctx.authored(a.id, "slab", what="경사 화살표 삭제")
    if "slope" not in r["params"]:
        return {"id": a.id, "changed": False}
    p = dict(r["params"])
    del p["slope"]
    ctx.put_el(a.id, dict(r, params=p))
    return {"id": a.id, "changed": True}
