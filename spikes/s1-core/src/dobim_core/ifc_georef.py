# SPDX-License-Identifier: MPL-2.0
"""공유 좌표의 IFC 투영 (W2 마흔다섯 번째 PR, COL-06). 설계는 baseline.md 104절.

공유 좌표 행(coords.py, pcoords)을 IFC4 작업 사본에 싣는다(IFC2x3 내보내기는 ifc2x3.py 가 IfcMapConversion 을 빼고 나머지를 그대로 둔다):
  * IfcMapConversion(SourceCRS = Model 표현 문맥, TargetCRS = IfcProjectedCRS, Eastings·Northings·OrthogonalHeight = 내부 원점의 공유 좌표,
    XAxisAbscissa·XAxisOrdinate = 내부 X 축의 공유 좌표계 방향 (cos θ, sin θ), Scale 없음 = 1)
  * IfcProjectedCRS(Name = 좌표계 이름, 없으면 UNSPECIFIED. Description = MARK: DoBIM 이 쓴 항목의 표식. MapUnit 없음 = 프로젝트 길이 단위 mm)
  * IfcGeometricRepresentationContext.TrueNorth = 진북 방향 (sin θ, cos θ)(θ 가 0 이 아닐 때만)
  * 뼈대 IfcSite.RefElevation = 고도(0 이 아닐 때만. IFC2x3 에는 IfcMapConversion 이 없어 고도를 담는 표준 속성이 이것뿐이다)
행이 없으면(기본) 아무것도 쓰지 않는다: 공유 좌표를 쓰지 않은 프로젝트의 IFC 는 그대로다.

소유 규칙(결과가 (기준 파일, 행)의 함수가 되도록): 표식(MARK)이 있는 IfcMapConversion 은 DoBIM 이 쓴 것이라 행이 맞춘다(행이 없어지면 지운다).
표식이 없는 IfcMapConversion(외래 파일의 공유 좌표)은 건드리지 않는다: 행이 있어도 쓰지 않고 그대로 보존한다(coords.set 은 이때 거절한다).
TrueNorth·RefElevation 은 처음 읽은 값(기준)을 기억해 행이 없어지거나 0 이 되면 기준으로 되돌린다(표식이 있거나 공유 좌표 정의가 실린 파일에서는 기준 = 없음:
그 값은 DoBIM 이 쓴 것이다. IFC2x3 로 내보낸 파일은 IfcMapConversion 이 없어 정의로 알아본다).

외래 지리 참조 읽기·채택(W2 마흔여덟 번째 PR, baseline.md 107절): describe 가 외래 IfcMapConversion·IfcProjectedCRS·TrueNorth·IfcSite 위경도를 mm·도로 읽는다(읽기만).
채택(coords.adopt)은 공유 좌표 행(pcoords)만 만든다. 외래 IfcMapConversion 이 있는 동안 sync 는 아무것도 쓰지 않으므로(위 소유 규칙) 채택한 행은 IFC 에
정의(DoBIM_Defs)로만 실리고 IfcMapConversion·TrueNorth·RefElevation 은 외래 값 그대로 남는다(중복이 없다).

프로젝트 위치(W2 쉰 번째 PR, baseline.md 109절): 공유 좌표 행의 latitude·longitude(십진 도)를 뼈대 IfcSite.RefLatitude·RefLongitude 에 싣는다
(IfcCompoundPlaneAngleMeasure = [도, 분, 초, 백만분초] 정수 4개, 0 이 아닌 성분은 모두 같은 부호: coords.deg_to_dms). 행에 위치가 없으면 쓰지 않고
처음 읽은 값(기준)으로 되돌린다(DoBIM 이 정의를 싣고 내보낸 파일의 기준 = 없음). 위치만 있는 행(동·북·고도·각·좌표계 이름이 모두 기본)은 IfcMapConversion·
IfcProjectedCRS 를 만들지 않는다(항등 변환에 UNSPECIFIED 좌표계를 싣는 것은 잡음이다). 외래 IfcMapConversion 이 있는 동안에는 대지도 건드리지 않는다(위 소유 규칙).
"""
from __future__ import annotations

import math

import ifcopenshell.api.context as api_context

MARK = "DoBIM shared coordinates"   # IfcProjectedCRS.Description: DoBIM 이 쓴 IfcMapConversion 의 표식
UNSPEC = "UNSPECIFIED"              # 좌표계 이름이 없을 때의 IfcProjectedCRS.Name(Name 은 필수다)
_NOT_YET = object()


class _Base:
    """처음 읽은 파일 상태(기준)와 우리가 쓴 엔티티."""
    __slots__ = ("foreign", "m", "ctx", "base_dir", "our_dir", "base_ref", "base_lat", "base_lon", "ours0")


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b))


def _same(a, b) -> bool:
    return (a is None and b is None) or (a is not None and b is not None and a == b)


def _clean(v: float) -> float:
    return round(v, 12) + 0.0   # 부동소수 잡음과 -0.0 을 없앤다


def _model_ctx(f):
    """MapConversion 의 SourceCRS 로 쓰는 문맥: 하위 문맥이 아닌 Model 표현 문맥 중 번호가 가장 작은 것(없으면 None)."""
    cs = sorted((c for c in f.by_type("IfcGeometricRepresentationContext")
                 if not c.is_a("IfcGeometricRepresentationSubContext") and c.ContextType == "Model"), key=lambda c: c.id())
    return cs[0] if cs else None


def mirror_true_north(src, dst) -> None:
    """src 파일의 Model 문맥 TrueNorth 를 dst 파일의 Model 문맥에 복사한다. 가져오기가 의도를 새 모델에 다시 투영해 형상 클로저를 비교할 때(foreign.plan_import)
    진북이 표현 문맥에 실려 있다는 이유만으로(요소의 형상이 아닌데) 요소가 분리되지 않게 한다."""
    s, d = _model_ctx(src), _model_ctx(dst)
    if s is None or d is None or s.TrueNorth is None:
        return
    d.TrueNorth = dst.create_entity("IfcDirection", DirectionRatios=tuple(s.TrueNorth.DirectionRatios))


def marked_differs(f, params) -> bool:
    """DoBIM 이 쓴(표식이 있는) IfcMapConversion 의 값이 공유 좌표 행 params 와 다른가(외부 도구가 파일에서 고쳤다). 가져오기는 행(정의)을 따르고 내보낼 때 정의 값으로 다시 쓰므로 알린다."""
    ms = sorted(f.by_type("IfcMapConversion"), key=lambda x: x.id())
    if not ms or ms[0].TargetCRS is None or not ms[0].TargetCRS.is_a("IfcProjectedCRS") or ms[0].TargetCRS.Description != MARK:
        return False
    from dobim_core import coords as PC
    m, e = ms[0], PC.effective(params)
    t = math.radians(e["north_angle"])
    pairs = ((m.Eastings, e["east"]), (m.Northings, e["north"]), (m.OrthogonalHeight, e["elevation"]),
             (m.XAxisAbscissa if m.XAxisAbscissa is not None else 1.0, _clean(math.cos(t))), (m.XAxisOrdinate if m.XAxisOrdinate is not None else 0.0, _clean(math.sin(t))))
    return (not all(_close(a, b) for a, b in pairs) or m.Scale not in (None, 1.0) or m.TargetCRS.Name != (e["crs"] or UNSPEC))


def _has_def(f) -> bool:
    """파일에 공유 좌표 정의(DoBIM_Defs 의 pcoords 고정 id 속성)가 있는가: DoBIM 이 공유 좌표를 싣고 내보낸 파일이다(IFC2X3 로 내보낸 파일은 IfcMapConversion 이 없어
    이것으로 알아본다). 이런 파일의 TrueNorth·RefElevation 은 DoBIM 이 쓴 것이다."""
    from dobim_core import coords as PC
    from dobim_core.viewdefs import DEFS_PSET
    projs = f.by_type("IfcProject")
    if len(projs) != 1:
        return False
    for r in projs[0].IsDefinedBy or ():
        d = r.RelatingPropertyDefinition if r.is_a("IfcRelDefinesByProperties") else None
        if d is not None and d.is_a("IfcPropertySet") and d.Name == DEFS_PSET:
            return any(getattr(p, "Name", None) == PC.ID for p in d.HasProperties or ())
    return False


def _angle(v):
    """IfcSite 위경도 속성값 -> 정수 목록 또는 None."""
    return [int(x) for x in v] if v else None


def snapshot_latlong(f, site):
    """파일을 처음 열 때(투영·정의 동기화 전) 뼈대 대지의 위경도 기준 (위도 목록 또는 None, 경도 목록 또는 None, ours).
    ours = DoBIM 이 공유 좌표를 싣고 내보낸 파일(표식이 있는 IfcMapConversion 또는 공유 좌표 정의): 그 위경도는 DoBIM 이 쓴 것이라 기준이 없다.
    정의는 첫 동기화 때 현재 행으로 다시 쓰이므로 세션 순서에 따라 같은 파일이 다르게 읽히지 않도록 연 직후에 한 번 잰다(ifc_model._open_base)."""
    ms = sorted(f.by_type("IfcMapConversion"), key=lambda x: x.id())
    tgt = ms[0].TargetCRS if ms else None
    ours = (tgt is not None and tgt.is_a("IfcProjectedCRS") and tgt.Description == MARK) or _has_def(f)
    if site is None:
        return None, None, ours
    return _angle(site.RefLatitude), _angle(site.RefLongitude), ours


def read_base(model) -> _Base:
    """모델이 처음 읽은 시점의 공유 좌표 관련 상태."""
    f = model.f
    ms = sorted(f.by_type("IfcMapConversion"), key=lambda x: x.id())
    m = ms[0] if ms else None
    tgt = m.TargetCRS if m is not None else None
    marked = m is not None and tgt is not None and tgt.is_a("IfcProjectedCRS") and tgt.Description == MARK
    st = _Base()
    st.foreign = m is not None and not marked
    st.m = m if marked else None
    src = m.SourceCRS if marked else None
    st.ctx = src if src is not None and src.is_a("IfcGeometricRepresentationContext") else _model_ctx(f)
    ours = marked or _has_def(f)   # 표식이 있거나 공유 좌표 정의가 실린 파일: TrueNorth·RefElevation 도 DoBIM 이 쓴 것(기준 = 없음)
    cur = st.ctx.TrueNorth if st.ctx is not None else None
    st.base_dir = None if ours else cur
    st.our_dir = cur if ours else None
    site = model.site_root
    st.base_ref = None if ours or site is None else site.RefElevation
    ll0 = getattr(model, "_ll0", None)   # 연 직후 잰 위경도 기준(없으면 지금 파일에서 잰다)
    lat0, lon0, st.ours0 = ll0 if ll0 is not None else snapshot_latlong(f, site)
    st.base_lat, st.base_lon = (None, None) if st.ours0 else (lat0, lon0)
    return st


def foreign(model) -> bool:
    """외래 파일의 IfcMapConversion(표식 없음)이 있는가: 있으면 DoBIM 은 그 공유 좌표를 건드리지 않는다."""
    if model._geo is None:
        model._geo = read_base(model)
        model._geo_sig = _NOT_YET
    return model._geo.foreign


# ================================================================ 외래 지리 참조 읽기 (W2 마흔여덟 번째 PR, 104.9 후속)
# 읽기만 한다: 파일·프로젝트 행을 바꾸지 않는다. 설계는 baseline.md 107절.
ANGLE_TOL = 0.01     # 진북 방향과 IfcMapConversion X 축 방향이 이만큼(도) 넘게 다르면 경고한다
SCALE_TOL = 1e-9     # 단위 환산 뒤 유효 배율이 1 과 이만큼(상대) 넘게 다르면 채택하지 못한다


def unit_mm(unit) -> float | None:
    """IfcNamedUnit(길이) 1 단위가 몇 mm 인가: SI 접두어가 있는 METRE·IfcConversionBasedUnit(INCH·FOOT 등). 길이 단위가 아니거나 환산할 수 없으면 None."""
    if unit is None or not (unit.is_a("IfcSIUnit") or unit.is_a("IfcConversionBasedUnit")) or unit.UnitType != "LENGTHUNIT":   # 환산 계수를 아는 단위만(IfcContextDependentUnit 등은 모른다)
        return None
    if unit.is_a("IfcSIUnit") and unit.Name != "METRE":
        return None
    try:
        import ifcopenshell.util.unit as uunit
        s = float(uunit.get_named_unit_scale(unit)) * 1000.0
    except Exception:
        return None
    return s if math.isfinite(s) and s > 0 else None


def project_unit_mm(f) -> float | None:
    """프로젝트 길이 단위(IfcUnitAssignment 의 LENGTHUNIT) 1 단위가 몇 mm 인가. 없거나 해석할 수 없으면 None."""
    for ua in f.by_type("IfcUnitAssignment"):
        for u in ua.Units or ():
            if u.is_a("IfcNamedUnit") and u.UnitType == "LENGTHUNIT":
                return unit_mm(u)
    return None


def _unit_name(unit) -> str | None:
    if unit is None:
        return None
    if unit.is_a("IfcSIUnit"):
        return f"{unit.Prefix or ''}{unit.Name}"
    return getattr(unit, "Name", None)


def _round6(v: float) -> float:
    return round(v, 6) + 0.0


def describe(model) -> dict:
    """가져온 파일의 지리 참조(IfcMapConversion·IfcProjectedCRS·문맥 TrueNorth·IfcSite 위경도·RefElevation)를 mm·도로 환산해 보고한다(읽기만).
    issues: 알림(note)·경고(warn)·오류(error: 읽을 수 없거나 채택할 수 없는 값). adopt = 채택하면 공유 좌표가 되는 값(채택할 수 있을 때만, 아니면 None)."""
    from dobim_core import coords as PC
    if model._geo is None:
        model._geo = read_base(model)
        model._geo_sig = _NOT_YET
    st, f = model._geo, model.f
    issues: list[dict] = []

    def issue(level: str, code: str, msg: str) -> None:
        issues.append({"level": level, "code": code, "message": msg})

    pu = project_unit_mm(f)
    out: dict = {"schema": f.schema, "length_unit_mm": pu, "map_conversion": None, "crs": None, "true_north": None, "site": None}
    if pu is None:
        issue("error", "length_unit", "프로젝트 길이 단위를 해석할 수 없다(IfcUnitAssignment 의 LENGTHUNIT 이 없거나 길이가 아니다)")
    block = False           # 참이면 채택하지 못한다
    map_angle = None
    adopt = None
    ms = sorted(f.by_type("IfcMapConversion"), key=lambda x: x.id())
    if ms:
        m = ms[0]
        tgt = m.TargetCRS
        mine = tgt is not None and tgt.is_a("IfcProjectedCRS") and tgt.Description == MARK
        if len(ms) > 1:
            issue("warn", "many_map_conversion", f"IfcMapConversion 이 {len(ms)}개 있다: 번호가 가장 작은 것만 읽는다")
        if m.is_a("IfcMapConversionScaled"):
            issue("error", "scaled", "IfcMapConversionScaled(축별 배율)는 채택할 수 없다")
            block = True
        mu_unit = getattr(tgt, "MapUnit", None) if tgt is not None else None
        if mu_unit is not None:
            mu = unit_mm(mu_unit)
            if mu is None:
                issue("error", "map_unit", "IfcProjectedCRS.MapUnit 을 길이 단위로 해석할 수 없다")
                block = True
        else:
            mu = pu
            issue("note", "map_unit_missing", "MapUnit 이 없어 프로젝트 길이 단위를 지도 단위로 본다")
        scale = 1.0 if m.Scale is None else float(m.Scale)
        ab = 1.0 if m.XAxisAbscissa is None else float(m.XAxisAbscissa)
        orr = 0.0 if m.XAxisOrdinate is None else float(m.XAxisOrdinate)
        eff = None if mu is None or pu is None else scale * mu / pu    # 모델 좌표 1 mm 가 지도 좌표에서 몇 mm 인가
        if mu is None or eff is None:   # 지도 단위나 프로젝트 길이 단위를 모르면 mm 로 환산할 수 없다(원인은 위에서 오류로 알렸다)
            block = True
        if abs(scale - 1.0) > 1e-12:
            issue("note", "scale", f"Scale={scale:g}" + ("" if eff is None else f": 단위 환산 뒤 유효 배율 {eff:.9g}"))
        if eff is not None and abs(eff - 1.0) > SCALE_TOL:
            issue("error", "scale_effective", f"단위 환산 뒤 유효 배율이 {eff:.9g}(1 이 아니다): 이동·회전만 다루는 공유 좌표로 채택할 수 없다")
            block = True
        if math.hypot(ab, orr) < 1e-12:
            issue("error", "axis_zero", "XAxisAbscissa·XAxisOrdinate 가 모두 0 이다")
            block = True
        else:
            map_angle = round(math.degrees(math.atan2(orr, ab)), 12) + 0.0
        raw = {"eastings": m.Eastings, "northings": m.Northings, "orthogonal_height": m.OrthogonalHeight,
               "x_axis_abscissa": m.XAxisAbscissa, "x_axis_ordinate": m.XAxisOrdinate, "scale": m.Scale}
        mc: dict = {"owner": "dobim" if mine else "external", "raw": raw, "map_unit": _unit_name(mu_unit) if mu_unit is not None else None,
                    "map_unit_mm": mu, "effective_scale": eff, "north_angle": map_angle}
        if mu is not None:
            vals = (m.Eastings * mu, m.Northings * mu, m.OrthogonalHeight * mu)
            mc.update({"east": _round6(vals[0]), "north": _round6(vals[1]), "elevation": _round6(vals[2])})
            if not all(math.isfinite(v) and abs(v) <= PC.LIMIT["east"] for v in vals):
                issue("error", "range", "환산한 동·북·고도가 허용 범위(±1e12 mm)를 벗어난다")
                block = True
        out["map_conversion"] = mc
        if tgt is not None:
            out["crs"] = {"name": tgt.Name, "description": tgt.Description, "geodetic_datum": getattr(tgt, "GeodeticDatum", None),
                          "vertical_datum": getattr(tgt, "VerticalDatum", None), "map_projection": getattr(tgt, "MapProjection", None),
                          "map_zone": getattr(tgt, "MapZone", None)}
        if mine:
            issue("note", "dobim_own", "DoBIM 이 쓴 IfcMapConversion 이다(공유 좌표 행이 정본: coords.get)")
        elif not block:
            crs_name = tgt.Name if tgt is not None and PC.crs_ok(tgt.Name) else None
            if tgt is not None and tgt.Name and crs_name is None:
                issue("warn", "crs_name", "좌표계 이름이 길이·공백·제어 문자 규칙에 맞지 않아 채택에서 뺀다")
            adopt = {"east": mc["east"], "north": mc["north"], "elevation": mc["elevation"], "north_angle": map_angle, "crs": crs_name}
    # 문맥 TrueNorth: 외래 값만(DoBIM 이 쓴 값은 보고하지 않는다)
    tn = st.base_dir if st.base_dir is not None else (st.our_dir if st.foreign else None)
    if tn is not None:
        r = [float(v) for v in tn.DirectionRatios]
        if len(r) >= 2 and math.hypot(r[0], r[1]) >= 1e-12:
            tn_angle = round(math.degrees(math.atan2(r[0], r[1])), 12) + 0.0
            out["true_north"] = {"direction": r[:2], "north_angle": tn_angle}
            if map_angle is not None:
                d = (tn_angle - map_angle + 180.0) % 360.0 - 180.0
                if abs(d) > ANGLE_TOL:
                    issue("warn", "true_north_mismatch", f"문맥 TrueNorth 의 각({tn_angle:.6g}도)과 IfcMapConversion X 축에서 구한 각({map_angle:.6g}도)이 {abs(d):.4g}도 어긋난다(격자 북과 진북의 차이일 수 있다)")
        else:
            issue("error", "true_north", "문맥 TrueNorth 가 영벡터이거나 2차원 방향이 아니다")
    # IfcSite: 위경도(도·분·초·백만분초 목록)·RefElevation
    site_ll = None
    sites = sorted(f.by_type("IfcSite"), key=lambda x: x.id())
    pick = next((s for s in sites if s.RefLatitude or s.RefLongitude or s.RefElevation is not None), sites[0] if sites else None)
    if pick is not None:
        if len(sites) > 1:
            issue("note", "many_site", f"IfcSite 가 {len(sites)}개 있다: 위경도·고도가 있는 첫 대지만 읽는다")
        site: dict = {"name": pick.Name}
        # 뼈대 대지의 위경도는 DoBIM 이 덮어썼을 수 있어(coords.set) 처음 읽은 외래 값(기준)을 보고한다. DoBIM 이 쓴 파일(ours0)은 파일의 값 그대로다
        use_base = model.site_root is not None and pick == model.site_root and not st.foreign and not st.ours0
        ll: dict = {}
        for key, attr, lim, base in (("latitude", "RefLatitude", 90, st.base_lat), ("longitude", "RefLongitude", 180, st.base_lon)):
            parts = base if use_base else getattr(pick, attr)
            if parts:
                entry: dict = {"raw": [int(v) for v in parts]}
                try:
                    entry["deg"] = PC.dms_to_deg(parts, lim)
                    ll[key] = entry["deg"]
                except ValueError as ex:
                    issue("error", attr.lower(), f"IfcSite.{attr}: {ex}")
                site[key] = entry
        if ("latitude" in site) != ("longitude" in site) and ll:   # 한쪽만 있고 올바른 값이다(둘 중 하나가 틀렸으면 오류가 이미 알렸다)
            issue("warn", "latlong_incomplete", "IfcSite 에 위도와 경도 중 하나만 있어 위치로 채택하지 않는다")
        site_ll = ll if len(ll) == 2 else None
        ref = st.base_ref if (pick is model.site_root and not st.foreign) else pick.RefElevation
        if ref is not None:
            site["ref_elevation"] = None if pu is None else _round6(ref * pu)
        if len(site) > 1:
            out["site"] = site
    # 프로젝트 위치(W2 쉰 번째 PR): 올바른 위경도 한 쌍이 있으면 채택 값에 더한다. IfcMapConversion 이 없는 파일(IFC2x3 등)은 위경도만 채택한다
    # (DoBIM 이 정의를 싣고 내보낸 파일의 위경도는 DoBIM 이 쓴 것이라 행이 정본이다: 위경도만 있는 경우는 채택하지 않는다)
    if site_ll is not None and not block:
        if adopt is not None:
            adopt = {**adopt, "latitude": site_ll["latitude"], "longitude": site_ll["longitude"]}
        elif not ms and not st.ours0:
            adopt = {"latitude": site_ll["latitude"], "longitude": site_ll["longitude"]}
    out["issues"] = issues
    out["adoptable"] = adopt is not None and not block
    out["adopt"] = adopt if out["adoptable"] else None
    return out


def _site_angle(site, attr: str, deg, base, limit: int) -> bool:
    """뼈대 대지의 RefLatitude·RefLongitude 를 deg(십진 도, None 이면 기준 base 로 되돌린다)에 맞춘다. 바꿨으면 True.
    이미 같은 각을 담고 있으면(도·분·초 3개든 백만분초까지 4개든) 다시 쓰지 않는다: 외래 값을 채택해 그대로 내보낼 때 바이트가 그대로다."""
    from dobim_core import coords as PC
    cur = getattr(site, attr)
    if deg is not None:
        if PC.dms_matches(cur, deg, limit):
            return False
        setattr(site, attr, PC.deg_to_dms(deg))
        return True
    if _angle(cur) == base:
        return False
    setattr(site, attr, base)
    return True


def sync(model, want) -> bool:
    """IFC 의 공유 좌표·프로젝트 위치를 want 와 같게 한다.
    want = None(행 없음) | (east, north, elevation, north_angle, crs 또는 None, latitude 또는 None, longitude 또는 None). 바꾼 게 없으면 False.
    동·북·고도·각·좌표계 이름이 모두 기본인(위치만 있는) 행은 IfcMapConversion·진북·RefElevation 에 대해서는 행이 없는 것과 같다."""
    if model._geo is None:
        model._geo = read_base(model)
        model._geo_sig = _NOT_YET
    st = model._geo
    if st.foreign or model._geo_sig == want:   # 외래 공유 좌표는 그대로 둔다 / 지난번과 같은 설정이면 읽지도 않는다
        return False
    f = model.f
    changed = False
    sig = want
    ll = (want[5], want[6]) if want is not None and len(want) > 5 and want[5] is not None else None
    if want is not None and not (any(want[:4]) or want[4]):   # 위치만 있는 행: 공유 좌표 쪽은 행이 없는 것과 같다
        want = None
    # 1) IfcMapConversion + IfcProjectedCRS
    if want is None:
        if st.m is not None:
            crs = st.m.TargetCRS
            f.remove(st.m)
            if crs is not None and not f.get_total_inverses(crs):
                f.remove(crs)
            st.m = None
            changed = True
    else:
        east, north, elev, ang, name = want[:5]
        t = math.radians(ang)
        vals = {"Eastings": east, "Northings": north, "OrthogonalHeight": elev, "XAxisAbscissa": _clean(math.cos(t)), "XAxisOrdinate": _clean(math.sin(t))}
        nm = name or UNSPEC
        if st.m is None:
            if st.ctx is None:   # Model 표현 문맥이 없는 파일: 하나 만든다
                st.ctx = api_context.add_context(f, context_type="Model")
            crs = f.create_entity("IfcProjectedCRS", Name=nm, Description=MARK)
            st.m = f.create_entity("IfcMapConversion", SourceCRS=st.ctx, TargetCRS=crs, **vals)
            changed = True
        else:
            for k, v in vals.items():
                if not _close(getattr(st.m, k), v):
                    setattr(st.m, k, v)
                    changed = True
            if st.m.TargetCRS.Name != nm:
                st.m.TargetCRS.Name = nm
                changed = True
    # 2) 진북(TrueNorth): 각이 0 이 아닐 때만 쓰고, 아니면 기준으로 되돌린다
    ctx = st.ctx
    if ctx is not None:
        if want is not None and want[3] != 0.0:
            t = math.radians(want[3])
            ratios = (_clean(math.sin(t)), _clean(math.cos(t)))
            if st.our_dir is None:
                st.our_dir = f.create_entity("IfcDirection", DirectionRatios=ratios)
                ctx.TrueNorth = st.our_dir
                changed = True
            else:
                if not all(_close(a, b) for a, b in zip(st.our_dir.DirectionRatios, ratios)):
                    st.our_dir.DirectionRatios = ratios
                    changed = True
                if not _same(ctx.TrueNorth, st.our_dir):
                    ctx.TrueNorth = st.our_dir
                    changed = True
        elif st.our_dir is not None or not _same(ctx.TrueNorth, st.base_dir):
            ctx.TrueNorth = st.base_dir
            if st.our_dir is not None:
                f.remove(st.our_dir)
                st.our_dir = None
            changed = True
    # 3) 뼈대 대지의 RefElevation: 고도가 0 이 아닐 때만 쓰고, 아니면 기준으로 되돌린다
    site = model.site_root
    if site is not None:
        ref = want[2] if want is not None and want[2] != 0.0 else st.base_ref
        if not _close(site.RefElevation, ref):
            site.RefElevation = ref
            changed = True
        # 4) 뼈대 대지의 위경도: 행에 위치가 있으면 그 값, 없으면 기준으로 되돌린다(IfcCompoundPlaneAngleMeasure 정수 4개)
        if _site_angle(site, "RefLatitude", None if ll is None else ll[0], st.base_lat, 90):
            changed = True
        if _site_angle(site, "RefLongitude", None if ll is None else ll[1], st.base_lon, 180):
            changed = True
    model._geo_sig = sig
    return changed
