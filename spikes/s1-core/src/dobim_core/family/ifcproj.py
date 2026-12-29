# SPDX-License-Identifier: MPL-2.0
"""패밀리 → IFC 투영 (ADR-0008 결정 3). ifcopenshell 을 쓰므로 코어 계층에서는 ifc_model.py 와 validate.py 만 이 모듈을 부른다.

투영 규칙
- 타입 요소(`ftype`) 하나 = `IfcXxxType` 하나 + 본체 `IfcRepresentationMap` + (평면 기호가 있으면) 평면 `IfcRepresentationMap`.
  타입 형상은 인스턴스 매개변수를 기본값으로 둔 평가 결과다.
- 인스턴스(`finst`) 형상이 타입 형상과 같으면 `IfcMappedItem` 으로 타입의 표현 지도를 가리킨다.
  다르면(인스턴스 매개변수가 형상을 바꿨거나 호스트 두께가 다르면) 인스턴스가 자기 표현을 가진다(ADR-0008: "개별 표현").
- 호스트가 있는 인스턴스는 `IfcOpeningElement` 를 만들어 벽에 `IfcRelVoidsElement`, 인스턴스에 `IfcRelFillsElement` 로 잇는다.
- 평면 기호: 'Plan' 하위 문맥(FootPrint)의 `IfcGeometricCurveSet`. 선 스타일(cut/projection/hidden)과 다른 축척은 IFC 에 못 담아
  `DoBIM_Intent`(레시피 전문)에만 남는다 — 알려진 손실이다.
"""
from __future__ import annotations

import math
from typing import Any

import ifcopenshell
import ifcopenshell.guid
import ifcopenshell.api.context as api_context
import ifcopenshell.api.root as api_root
import ifcopenshell.util.element as ue

from dobim_core.family import spec as FS
from dobim_core.family.evaluate import digest as ev_digest

_ZERO = [0.0, 0.0, 0.0]


def _pt3(f, p):
    return f.createIfcCartesianPoint([float(c) for c in p])


def _dir(f, d):
    return f.createIfcDirection([float(c) for c in d])


def _ax3(f, loc, axis, ref):
    return f.createIfcAxis2Placement3D(_pt3(f, loc), _dir(f, axis), _dir(f, ref))


def _ax2(f, c):
    return f.createIfcAxis2Placement2D(f.createIfcCartesianPoint([float(c[0]), float(c[1])]), None)


def _profile(f, p: dict):
    s = p["shape"]
    if s == "rect":
        (u0, u1), (v0, v1) = p["u"], p["v"]
        return f.createIfcRectangleProfileDef("AREA", None, _ax2(f, ((u0 + u1) / 2, (v0 + v1) / 2)), float(u1 - u0), float(v1 - v0))
    if s == "circle":
        return f.createIfcCircleProfileDef("AREA", None, _ax2(f, p["center"]), float(p["r"]))
    pts = list(p["points"])
    pl = f.createIfcPolyline([f.createIfcCartesianPoint([float(x), float(y)]) for x, y in pts + [pts[0]]])
    return f.createIfcArbitraryClosedProfileDef("AREA", None, pl)


def _rotated(it: dict, loc, axis, ref):
    """형상 회전(W2 여섯 번째 PR, 항목의 rotate)을 배치 (원점, z 축, x 축)에 적용한다. rotate 가 없으면 그대로."""
    rt = it.get("rotate")
    if not rt:
        return loc, axis, ref
    k = rt["axis"]
    kl = math.sqrt(sum(c * c for c in k))
    k = [c / kl for c in k]
    a = math.radians(rt["angle"])
    c, s = math.cos(a), math.sin(a)

    def rv(v):
        kv = sum(k[i] * v[i] for i in range(3))
        kx = [k[1] * v[2] - k[2] * v[1], k[2] * v[0] - k[0] * v[2], k[0] * v[1] - k[1] * v[0]]
        return [round(v[i] * c + kx[i] * s + k[i] * kv * (1 - c), 12) + 0.0 for i in range(3)]
    o = rt["origin"]
    lo = rv([loc[i] - o[i] for i in range(3)])
    return [lo[i] + o[i] for i in range(3)], rv(list(axis)), rv(list(ref))


def _extrude_item(f, it: dict):
    a0, a1 = it["range"]
    plane = it["plane"]
    if plane == "xy":
        loc, axis, ref = (0, 0, a0), (0, 0, 1), (1, 0, 0)
    elif plane == "xz":
        loc, axis, ref = (0, a1, 0), (0, -1, 0), (1, 0, 0)   # 평면 법선이 -y 라 y=a1 에서 -y 로 돌출한다
    else:
        loc, axis, ref = (a0, 0, 0), (1, 0, 0), (0, 1, 0)
    pos = _ax3(f, *_rotated(it, loc, axis, ref))
    return f.createIfcExtrudedAreaSolid(_profile(f, it["profile"]), pos, _dir(f, (0, 0, 1)), float(a1 - a0))


# 회전체 배치: 단면 (r, h) 를 배치의 (x, y) 에 두고 배치 y 축(= 회전축) 둘레로 돌린다. (x 축 = r 방향, y 축 = 회전축)
_REV_FRAME = {"z": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)), "x": ((0.0, 1.0, 0.0), (1.0, 0.0, 0.0)), "y": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0))}


def _revolve_item(f, it: dict):
    """회전체(W2 여섯 번째 PR) -> IfcRevolvedAreaSolid. 각은 라디안(프로젝트에 평면각 단위가 없어 IFC 기본 라디안)."""
    X, Y = _REV_FRAME[it["axis"]]
    Z = (X[1] * Y[2] - X[2] * Y[1], X[2] * Y[0] - X[0] * Y[2], X[0] * Y[1] - X[1] * Y[0])
    pos = _ax3(f, *_rotated(it, it["origin"], Z, X))
    pts = [list(q) for q in it["profile"]]
    pl = f.createIfcPolyline([f.createIfcCartesianPoint([float(x), float(y)]) for x, y in pts + [pts[0]]])
    prof = f.createIfcArbitraryClosedProfileDef("AREA", None, pl)
    ax1 = f.createIfcAxis1Placement(_pt3(f, _ZERO), _dir(f, (0.0, 1.0, 0.0)))
    return f.createIfcRevolvedAreaSolid(prof, pos, ax1, math.radians(float(it["angle"])))


def _item(f, it: dict):
    k = it["k"]
    return _extrude_item(f, it) if k == "extrude" else _revolve_item(f, it) if k == "revolve" else _segment_item(f, it)


_AX = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}


def _segment_item(f, it: dict):
    a, b = it["start"], it["end"]
    d = [b[i] - a[i] for i in range(3)]
    ln = math.sqrt(sum(c * c for c in d))
    u = [c / ln for c in d]
    n = _AX[it["normal"]]
    w = [u[1] * n[2] - u[2] * n[1], u[2] * n[0] - u[0] * n[2], u[0] * n[1] - u[1] * n[0]]   # 단면의 w 방향 = 법선 × 진행 방향
    wl = math.sqrt(sum(c * c for c in w))
    w = [c / wl for c in w]
    pr = it["profile"]
    if pr["shape"] == "rect":
        prof = f.createIfcRectangleProfileDef("AREA", None, _ax2(f, (0, 0)), float(pr["w"]), float(pr["h"]))
    else:
        prof = f.createIfcCircleProfileDef("AREA", None, _ax2(f, (0, 0)), float(pr["r"]))
    return f.createIfcExtrudedAreaSolid(prof, _ax3(f, *_rotated(it, a, u, w)), _dir(f, (0, 0, 1)), float(ln))


def solid_entity(f, it: dict):
    """형상 하나. 공극(cuts)이 있으면 IfcBooleanResult(DIFFERENCE) 체인을 IfcCsgSolid 로 감싼다
    (IFC4 의 'Clipping' 표현은 반공간 절단만 허용해서, 일반 공극은 IfcSolidModel 인 IfcCsgSolid 로 담는다)."""
    base = _item(f, it)
    cuts = it.get("cuts", ())
    if not cuts:
        return base
    for cut in cuts:
        base = f.createIfcBooleanResult("DIFFERENCE", base, _item(f, cut))
    return f.createIfcCsgSolid(base)


def body_representation(model, items: list[dict]):
    """본체 표현(IfcShapeRepresentation) 하나. 항목이 없으면 None."""
    f = model.f
    if not items:
        return None
    sols = [solid_entity(f, it) for it in items]
    typ = "SolidModel" if any(it.get("cuts") for it in items) else "SweptSolid"   # IfcRevolvedAreaSolid 도 SweptSolid 다
    return f.createIfcShapeRepresentation(model.body, "Body", typ, sols)


def _curve(f, p: dict):
    t = p["t"]
    P = lambda xy: f.createIfcCartesianPoint([float(xy[0]), float(xy[1])])   # noqa: E731
    if t == "line":
        return f.createIfcPolyline([P(p["a"]), P(p["b"])])
    if t == "polyline":
        pts = list(p["pts"]) + ([p["pts"][0]] if p["closed"] else [])
        return f.createIfcPolyline([P(q) for q in pts])
    circ = f.createIfcCircle(_ax2(f, p["c"]), float(p["r"]))
    if t == "circle":
        return circ
    cx, cy = p["c"]
    r = p["r"]
    s = (round(cx + r * math.cos(math.radians(p["a0"])), 6), round(cy + r * math.sin(math.radians(p["a0"])), 6))
    e = (round(cx + r * math.cos(math.radians(p["a1"])), 6), round(cy + r * math.sin(math.radians(p["a1"])), 6))
    return f.createIfcTrimmedCurve(circ, [P(s)], [P(e)], True, "CARTESIAN")


def plan_context(model):
    """'Plan' 하위 문맥. 처음 필요할 때 만들고 쓰는 표현이 없어지면 지운다(없는 모델의 IFC 해시가 바뀌지 않게)."""
    if model.plan_ctx is None:
        parent = model.body.ParentContext
        model.plan_ctx = api_context.add_context(model.f, context_type="Plan", context_identifier="FootPrint",
                                                 target_view="PLAN_VIEW", parent=parent)
    return model.plan_ctx


def gc_plan_context(model) -> None:
    ctx = model.plan_ctx
    if ctx is not None and not model.f.get_total_inverses(ctx):   # get_inverse 는 N개 표현이 참조하면 O(N)이라 개수만 센다
        model.f.remove(ctx)
        model.plan_ctx = None


def plan_representation(model, prims: list[dict]):
    if not prims:
        return None
    f = model.f
    cs = f.createIfcGeometricCurveSet([_curve(f, p) for p in prims])
    return f.createIfcShapeRepresentation(plan_context(model), "FootPrint", "GeometricCurveSet", [cs])


# ---------------------------------------------------------------- 정리
def _drop_rep_deep(model, rep) -> None:
    """표현 하나를 지운다. 매핑 항목은 표현 지도(타입 소유)를 건드리지 않고 항목과 변환만 지운다.
    표현을 먼저 지운 뒤 항목을 치운다: remove_deep2 는 시작 요소에 역참조가 있으면(표현이 아직 항목을 가리키면) 아무것도 지우지 않으므로,
    항목을 먼저 치우려 하면 개별 형상(몸체 솔리드·평면 기호 곡선 묶음과 그 하위)이 고아로 남는다(새로 연 엔진에는 없다)."""
    f = model.f
    items = list(rep.Items or [])
    f.remove(rep)
    for item in items:
        if item.is_a("IfcMappedItem"):
            tgt = item.MappingTarget
            f.remove(item)
            if tgt is not None:
                ue.remove_deep2(f, tgt)
        else:
            ue.remove_deep2(f, item)


def _drop_product_rep(model, e) -> None:
    pds = e.Representation
    if pds is None:
        return
    e.Representation = None
    for rep in list(pds.Representations or []):
        _drop_rep_deep(model, rep)
    model.f.remove(pds)


def _set_attr(e, name: str, value: Any) -> None:
    setattr(e, name, value)


def _apply_attrs(e, attrs: dict) -> None:
    for k, v in attrs.items():
        _set_attr(e, k, v)


_ATTRS: dict[str, frozenset] = {}


def attr_names(ifc_class: str) -> frozenset:
    """IFC4 스키마에서 클래스의 모든 속성 이름(상속 포함)."""
    hit = _ATTRS.get(ifc_class)
    if hit is None:
        import ifcopenshell.ifcopenshell_wrapper as w
        d = w.schema_by_name("IFC4").declaration_by_name(ifc_class)
        hit = _ATTRS[ifc_class] = frozenset(x.name() for x in d.all_attributes())
    return hit


def has_attr(e, name: str) -> bool:
    return name in attr_names(e.is_a())


# ---------------------------------------------------------------- 타입
def project_type(model, eid: str, spec: dict) -> None:
    f = model.f
    t = model.ents[eid]
    t.Name = spec["name"]
    if has_attr(t, "PredefinedType"):
        t.PredefinedType = spec["predefined"]
    _apply_attrs(t, spec["attrs"])
    # 표현 지도: 몸체·평면 표현이 지난 투영과 같으면 그대로 둔다. 이름·속성만 바뀐 타입(family.type.rename)의 인스턴스 명세는 그대로라 다시 투영되지 않는데
    # (타입 행을 읽지만 값이 같으면 조기 차단), 지도를 다시 만들면 인스턴스의 매핑 항목이 지워진 지도를 가리키게 된다(파일을 새로 열면 안 생기는 불일치).
    # 표현이 달라지면 인스턴스 명세(body·same_body)도 같이 달라져 같은 flush 에서 다시 투영된다. 열기 직후·가져온 타입(키를 모름)은 지도를 다시 만들되,
    # 옛 지도를 가리키던 인스턴스의 매핑 항목은 같은 식별자(Body·FootPrint)의 새 지도로 옮겨 건다(인스턴스가 다시 투영되지 않아도 끊기지 않는다)
    key = ev_digest([spec["body"], spec["plan"]])
    if model.type_maps.get(eid) != key or not t.RepresentationMaps and (spec["body"] or spec["plan"]):
        users = []   # (옛 지도를 가리키는 매핑 항목, 표현 식별자)
        for m in t.RepresentationMaps or ():
            ident = m.MappedRepresentation.RepresentationIdentifier
            users += [(it, ident) for it in f.get_inverse(m) if it.is_a("IfcMappedItem") and it.MappingSource == m]
        _clear_type_maps(model, t)
        body = body_representation(model, spec["body"])
        plan = plan_representation(model, spec["plan"])
        maps = []
        for rep in (body, plan):
            if rep is not None:
                origin = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint(list(_ZERO)), None, None)
                maps.append(f.createIfcRepresentationMap(origin, rep))
        t.RepresentationMaps = maps or None
        model.type_maps[eid] = key
        by_ident = {m.MappedRepresentation.RepresentationIdentifier: m for m in maps}
        for it, ident in users:
            if ident in by_ident:
                it.MappingSource = by_ident[ident]
    _project_panels(model, eid, t, spec.get("panels") or ())
    gc_plan_context(model)


def _project_panels(model, eid: str, t, panels) -> None:
    """창 패널(24단계): 타입의 HasPropertySets 에 IfcWindowPanelProperties(열림 방식·위치)를 둔다. 투영이 소유하므로 매번 걷어내고 다시 만든다.
    GlobalId 는 타입 id 와 순번에서 결정적으로 파생한다. 패널이 없는 타입은 HasPropertySets 를 건드리지 않는다(이전과 같다)."""
    f = model.f
    old = [x for x in (t.HasPropertySets or ()) if x.is_a("IfcWindowPanelProperties")]
    if not old and not panels:
        return
    keep = [x for x in (t.HasPropertySets or ()) if not x.is_a("IfcWindowPanelProperties")]
    for x in old:
        f.remove(x)
    new = [f.createIfcWindowPanelProperties(model.derived_guid_for(f"winpanel:{eid}:{i}"), None, f"Panel{i + 1}", None, op, pos)
           for i, (op, pos) in enumerate(panels)]
    t.HasPropertySets = (keep + new) or None


def _clear_type_maps(model, t) -> None:
    f = model.f
    for m in list(t.RepresentationMaps or []):
        rep = m.MappedRepresentation
        origin = m.MappingOrigin   # 표현 지도가 소유한 원점 배치: 지도만 지우면 고아로 남는다
        t.RepresentationMaps = [x for x in t.RepresentationMaps if x != m] or None
        f.remove(m)
        _drop_rep_deep(model, rep)
        if origin is not None:
            ue.remove_deep2(f, origin)


def unproject_type(model, eid: str, keep_maps: bool = False) -> None:
    """keep_maps: 표현 지도를 여기서 지우지 않는다(부른 쪽이 타입을 지우는 라이브러리 길로 함께 치운다)."""
    t = model.ents.get(eid)
    if t is None:
        return
    model.type_maps.pop(eid, None)
    if not keep_maps:
        _clear_type_maps(model, t)
    _project_panels(model, eid, t, ())
    model.typerels.pop(eid, None)   # 관계의 GlobalId(_typerel_gid)는 남겨 둔다: 지운 타입을 되돌리면 같은 값으로 다시 만든다
    gc_plan_context(model)


# ---------------------------------------------------------------- 인스턴스
def _type_rel(model, type_eid: str, inst_eid: str):
    """타입 하나에 관계 하나(IfcRelDefinesByType)를 두고 인스턴스를 거기에 모은다."""
    f = model.f
    t = model.ents[type_eid]
    e = model.ents[inst_eid]
    prev = model.type_of.get(inst_eid)
    if prev is not None and prev != type_eid:
        # 타입을 바꾼 인스턴스(family.set_type·family.type.delete 의 바꿔 끼우기): 옛 타입의 관계에서 먼저 뺀다. 안 빼면 한 제품이 IfcRelDefinesByType 두 개에 들어
        # (제품의 타입은 하나다) 파일을 새로 열 때 만들어지는 IFC 와 갈라진다. 옛 타입의 관계가 비면 지운다(_untype)
        _untype(model, inst_eid)
    rel = model.typerels.get(type_eid)
    if rel is None:
        # GlobalId 는 이미 정해진 값(가져온 파일의 것)을 유지하고, 없으면 타입 id 에서 결정적으로 파생한다(무작위면 같은 프로젝트를 다른 세션에서
        # 내보낼 때마다 ifcdiff 가 이 관계를 바뀐 것으로 본다)
        gid = model._typerel_gid.get(type_eid) or model.derived_guid_for(f"typerel:{type_eid}")
        rel = f.createIfcRelDefinesByType(gid, None, None, None, [e], t)
        model._typerel_gid[type_eid] = gid
        model.typerels[type_eid] = rel
    elif model.type_of.get(inst_eid) != type_eid:
        # 불변식: type_of[인스턴스] == 타입 id 이면 그 인스턴스는 타입의 관계에 들어 있다(가져올 때 이어받거나 이 함수가 넣은 것이고,
        # 빼는 곳은 _untype 뿐이다). 관계의 대상 목록 전체를 훑는 `e not in rel.RelatedObjects` 는 같은 타입 인스턴스가 N개면
        # 인스턴스마다 O(N) 이라 가져오기가 이차 시간이 되므로 쓰지 않는다.
        if model.defer_rels or model._bulk is not None:   # 묶음 쓰기(W2 백 번째 PR): 같은 타입 인스턴스 N개를 하나씩 더하면 목록을 매번 다시 쓴다(O(N^2)). 덧붙이기라 모아 한 번에 써도 같다(IfcModel.end_bulk 가 쓴다)
            model._pend_type.setdefault(type_eid, []).append(e)
        else:
            rel.RelatedObjects = list(rel.RelatedObjects) + [e]
    model.type_of[inst_eid] = type_eid


def _untype(model, inst_eid: str) -> None:
    tid = model.type_of.pop(inst_eid, None)
    if tid is None:
        return
    model.flush_rels()
    rel = model.typerels.get(tid)
    e = model.ents[inst_eid]
    if rel is None:
        return
    try:
        rest = [x for x in rel.RelatedObjects if x != e]
        if rest:
            rel.RelatedObjects = rest
            return
        model.f.remove(rel)
    except RuntimeError:
        pass   # 관계가 이미 없어졌다: 가져온 뒤 지워진 타입은 파일을 열 때 관계와 함께 치워진다(prune). 장부의 낡은 관계만 버린다
    model.typerels.pop(tid, None)


def unproject_inst(model, eid: str) -> None:
    """인스턴스의 투영을 걷어낸다: 개구부, 타입 관계, 표현(타입 소유 지도는 건드리지 않는다)."""
    e = model.ents.get(eid)
    if e is None:
        return
    model.unproject_opening(eid)
    _untype(model, eid)
    _drop_product_rep(model, e)
    gc_plan_context(model)


def project_inst(model, eid: str, spec: dict) -> None:
    f = model.f
    e = model.ents[eid]
    e.Name = spec["name"]
    if has_attr(e, "PredefinedType"):
        e.PredefinedType = spec["predefined"]
    _apply_attrs(e, spec["attrs"])
    model._contain(eid, spec["level"])
    if spec["host"]:
        wall = model.ents[spec["host"]]
        xd = (-1.0, 0.0, 0.0) if FS.hosted_flipped(spec.get("rotation")) else (1.0, 0.0, 0.0)   # 뒤집은 호스팅 인스턴스는 지역 x 를 반대로(수직축 반 바퀴)
        at = spec.get("at")
        if at is not None:   # 곡선 벽 호스트(W2 ARC-04): 벽 배치 틀 안의 축 위 점·접선
            xd = (-at[2], -at[3], 0.0) if xd[0] < 0 else (at[2], at[3], 0.0)
            model._place(e, wall.ObjectPlacement, (at[0], at[1], spec["elevation"]), xd)
        else:
            model._place(e, wall.ObjectPlacement, (spec["offset"], 0.0, spec["elevation"]), xd)
    else:
        rot = math.radians(spec["rotation"])
        x, y = spec["position"]
        model._place(e, model.ents[spec["level"]].ObjectPlacement, (x, y, spec["elevation"]), (math.cos(rot), math.sin(rot), 0.0))
    # 표현: 기존 것을 걷어내고 새로 만든다(매핑이면 타입 지도 참조, 아니면 자기 항목)
    _drop_product_rep(model, e)
    reps = []
    tid = spec["type"]
    tmaps = list(model.ents[tid].RepresentationMaps or [])
    for kind, same, own in (("Body", spec["same_body"], lambda: body_representation(model, spec["body"])),
                            ("FootPrint", spec["same_plan"], lambda: plan_representation(model, spec["plan"]))):
        rep = None
        if same:
            m = next((m for m in tmaps if m.MappedRepresentation.RepresentationIdentifier == kind), None)
            if m is not None:
                tgt = f.createIfcCartesianTransformationOperator3D(None, None, f.createIfcCartesianPoint(list(_ZERO)), None, None)
                item = f.createIfcMappedItem(m, tgt)
                ctx = model.body if kind == "Body" else plan_context(model)
                rep = f.createIfcShapeRepresentation(ctx, kind, "MappedRepresentation", [item])
        else:
            rep = own()
        if rep is not None:
            reps.append(rep)
    e.Representation = f.createIfcProductDefinitionShape(None, None, reps) if reps else None
    _type_rel(model, tid, eid)
    # 개구부: 호스트가 있고 cut 이 있으면 인스턴스가 바뀔 때마다 다시 만든다
    model.unproject_opening(eid)
    if spec["host"] and spec["cut"]:
        wall = model.ents[spec["host"]]
        cx, cz = spec["cut"]["x"], spec["cut"]["z"]
        t2 = spec["wall_thickness"] / 2.0
        at = spec.get("at")
        if at is not None:   # 곡선 벽 호스트: 휜 벽 두께를 다 뚫도록 깊게
            t2 = at[4]
        item = {"k": "extrude", "plane": "xz", "profile": {"shape": "rect", "u": cx, "v": cz}, "range": [-t2, t2]}
        op = api_root.create_entity(f, ifc_class="IfcOpeningElement")
        # 개구부 GlobalId: 이미 정해진 값(가져온 파일의 것, 지우기를 되돌린 것)을 유지하고, 없으면 프로젝트에서 결정적으로 파생한다
        op.GlobalId = model._opening_gid.get(eid) or model.derived_guid_for(f"opening:{eid}")
        model._opening_gid[eid] = op.GlobalId
        op.Name = spec["name"] + "-opening"
        if at is not None:
            o_org, o_dir = (at[0], at[1], spec["elevation"]), (at[2], at[3], 0.0)
        else:
            o_org, o_dir = (spec["offset"], 0.0, spec["elevation"]), (1.0, 0.0, 0.0)
        model._place(op, wall.ObjectPlacement, o_org, o_dir)
        op.Representation = f.createIfcProductDefinitionShape(None, None, [
            f.createIfcShapeRepresentation(model.body, "Body", "SweptSolid", [_extrude_item(f, item)])])
        model.attach_opening(op, wall, e, o_org, o_dir)   # 관계를 잇고 배치 값을 입력 그대로 다시 쓴다(add_feature 의 행렬 왕복 잡음 제거)
        model.openings[eid] = op
    gc_plan_context(model)
