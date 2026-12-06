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

여러 개 보기·축별 배율(W2 쉰네 번째 PR, baseline.md 113절): IfcMapConversion 이 여럿이면 describe 가 모두 목록(map_conversions)으로 싣고 번호가 가장 작은 것(또는 고른 번호)을 정본으로
읽는다. IfcMapConversionScaled(IFC4.3)는 축별 배율이 모두 같고 단위 환산 뒤 1 일 때만 같은 방법으로 채택한다. IFC4 스키마는 그 개체를 몰라 ifcopenshell 이 파일에서 그 줄을 버리므로
가져온 원본 바이트를 문자열 수준으로 읽는다(scan_scaled).

프로젝트 위치(W2 쉰 번째 PR, baseline.md 109절): 공유 좌표 행의 latitude·longitude(십진 도)를 뼈대 IfcSite.RefLatitude·RefLongitude 에 싣는다
(IfcCompoundPlaneAngleMeasure = [도, 분, 초, 백만분초] 정수 4개, 0 이 아닌 성분은 모두 같은 부호: coords.deg_to_dms). 행에 위치가 없으면 쓰지 않고
처음 읽은 값(기준)으로 되돌린다(DoBIM 이 정의를 싣고 내보낸 파일의 기준 = 없음). 위치만 있는 행(동·북·고도·각·좌표계 이름이 모두 기본)은 IfcMapConversion·
IfcProjectedCRS 를 만들지 않는다(항등 변환에 UNSPECIFIED 좌표계를 싣는 것은 잡음이다). 외래 IfcMapConversion 이 있는 동안에는 대지도 건드리지 않는다(위 소유 규칙).
"""
from __future__ import annotations

import math
import re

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


# 채택할 수 없는 오류 항목(issues 의 level=error)마다 사람이 따라 할 수 있는 고치는 방법(W2 쉰네 번째 PR, baseline.md 113절). 오류 항목에만 fix 키를 더한다
FIX = {
    "length_unit": "프로젝트 길이 단위(IfcUnitAssignment 의 LENGTHUNIT)를 METRE 나 IfcConversionBasedUnit(FOOT·INCH 등)으로 정해 원본 도구에서 다시 내보낸다",
    "map_unit": "IfcProjectedCRS.MapUnit 을 길이 단위(METRE·FOOT·INCH 등)로 고쳐 다시 내보낸다. 모를 때는 MapUnit 을 비우면 프로젝트 길이 단위로 읽는다",
    "scale_effective": "원본 도구에서 지도 단위와 Scale 을 맞춘다(모델 mm·지도 m 이면 Scale 0.001, 단위가 같으면 Scale 1 이거나 비운다)",
    "scaled": "원본 도구에서 FactorX·FactorY·FactorZ 를 같은 값(단위 환산 뒤 1)으로 맞추거나, 축별 배율이 없는 IfcMapConversion 으로 다시 내보낸다",
    "scaled_scale": "Scale 을 비우거나 1 로 두고 FactorX·FactorY·FactorZ 만 쓴다",
    "scaled_unreadable": "IfcMapConversionScaled 는 IFC4.3 개체다: IFC4 로 다시 내보내거나 IfcMapConversion 으로 바꿔 쓴다(속성 11개: 문맥·좌표계·동·북·높이·X축 2개·Scale·배율 3개)",
    "axis_zero": "XAxisAbscissa·XAxisOrdinate 에 0 이 아닌 방향(예: 1, 0)을 쓰거나 회전이 없으면 두 값을 모두 비운다",
    "range": "Eastings·Northings·OrthogonalHeight 가 ±1e12 mm 안인지 확인한다(지도 단위를 잘못 적었을 수 있다)",
    "conversion_not_found": "coords.georef 의 map_conversions 에서 번호(id)를 골라 conversion 으로 준다",
    "true_north": "문맥 TrueNorth 를 길이가 0 이 아닌 2차원 방향(예: 0, 1)으로 고친다",
    "reflatitude": "IfcSite.RefLatitude 를 [도, 분, 초(, 백만분초)] 정수 3~4개로(분·초 60 미만, 부호 같게, 90 도 이하) 고친다",
    "reflongitude": "IfcSite.RefLongitude 를 [도, 분, 초(, 백만분초)] 정수 3~4개로(분·초 60 미만, 부호 같게, 180 도 이하) 고친다",
}


# ---------------------------------------------------------------- 지리 참조 후보 모으기 (W2 쉰네 번째 PR, baseline.md 113절)
# 후보 = 파일의 IfcMapConversion(하위 타입 포함) 하나하나. IFC4 스키마는 IfcMapConversionScaled 를 모르기 때문에 ifcopenshell 은 IFC4 파일 안의 그 줄을
# 조용히 버린다(엔티티 API 로는 보이지 않고 내보낼 때도 남지 않는다). 그래서 가져온 원본 바이트를 문자열 수준으로 훑어(scan_scaled) 그 줄만 따로 읽는다.
SCALED_NAME = b"IFCMAPCONVERSIONSCALED"
SCALED_SCAN_MAX = 64      # 원본 바이트에서 읽는 IfcMapConversionScaled 줄 수 상한
MAX_CONV_LIST = 10        # coords.georef 가 목록으로 싣는 IfcMapConversion 최대 개수(응답 크기 상한: 6,000B). 고른 것은 항상 싣는다
_SCALED_RE = re.compile(rb"(?:^|(?<=;))\s*#(\d+)\s*=\s*IFCMAPCONVERSIONSCALED\s*\(([^;]*)\)\s*;", re.I | re.M)


def scan_scaled(data: bytes | None) -> list[tuple[int, list[str]]]:
    """원본 IFC 바이트에서 `#번호=IFCMAPCONVERSIONSCALED(...)` 줄을 문자열 수준으로 찾는다: [(번호, 속성 글자 11개 목록)]. 없거나 데이터가 없으면 빈 목록.
    STEP 키워드는 대문자라 대소문자 구분 없는 검색은 줄 모양을 찾을 때만 쓰고, 파일 전체는 빠른 부분 문자열 검사로 거른다(몇백 MB 도 수십 ms)."""
    if not data or SCALED_NAME not in data:
        return []
    out: list[tuple[int, list[str]]] = []
    for m in _SCALED_RE.finditer(data):
        out.append((int(m.group(1)), [t.strip().decode("latin-1") for t in m.group(2).split(b",")]))
        if len(out) >= SCALED_SCAN_MAX:
            break
    return out


def _by_id(f, n):
    if n is None:
        return None
    try:
        return f.by_id(n)
    except Exception:   # 없는 번호(스키마가 모르는 줄이 버려졌거나 지워진 개체)
        return None


def _tok_ref(t: str):
    t = t.strip()
    if t == "$":
        return None
    if len(t) < 2 or t[0] != "#" or not t[1:].isdigit():
        raise ValueError(f"개체 참조가 아니다({t[:20]!r})")
    return int(t[1:])


def _tok_real(t: str, required: bool):
    t = t.strip()
    if t in ("$", "*"):
        if required:
            raise ValueError("필수 실수 속성이 비어 있다")
        return None
    try:
        v = float(t)
    except ValueError:
        raise ValueError(f"실수가 아니다({t[:20]!r})") from None
    if not math.isfinite(v):
        raise ValueError("실수가 유한하지 않다")
    return v


def _text_cand(f, eid: int, toks: list[str]) -> dict:
    """문자열 수준으로 읽은 IfcMapConversionScaled 줄 -> 후보. 속성 순서는 IFC4X3 선언: SourceCRS·TargetCRS·Eastings·Northings·OrthogonalHeight·XAxisAbscissa·
    XAxisOrdinate·Scale·FactorX·FactorY·FactorZ(11개). 읽을 수 없으면 bad 에 사유를 적는다."""
    c = {"id": eid, "cls": "IfcMapConversionScaled", "src": None, "tgt": None, "E": None, "N": None, "H": None, "ab": None, "orr": None, "scale": None,
         "factors": None, "bad": None, "text": True}
    try:
        if len(toks) != 11:
            raise ValueError(f"속성이 {len(toks)}개다(11개여야 한다)")
        c["src"] = _by_id(f, _tok_ref(toks[0]))
        c["tgt"] = _by_id(f, _tok_ref(toks[1]))
        if c["tgt"] is None or not c["tgt"].is_a("IfcCoordinateReferenceSystem"):
            raise ValueError("TargetCRS 를 찾을 수 없다")
        c["E"], c["N"], c["H"] = (_tok_real(toks[i], True) for i in (2, 3, 4))
        c["ab"], c["orr"], c["scale"] = (_tok_real(toks[i], False) for i in (5, 6, 7))
        c["factors"] = tuple(_tok_real(toks[i], True) for i in (8, 9, 10))
    except ValueError as ex:
        c["bad"] = str(ex)[:120]
    return c


def candidates(f, extra=None) -> list[dict]:
    """파일의 모든 IfcMapConversion(하위 타입 포함)을 번호 순으로. extra = scan_scaled 결과(엔티티 API 가 모르는 IfcMapConversionScaled 줄)."""
    out = []
    for m in sorted(f.by_type("IfcMapConversion"), key=lambda x: x.id()):
        sc = m.is_a("IfcMapConversionScaled")
        out.append({"id": m.id(), "cls": m.is_a(), "src": m.SourceCRS, "tgt": m.TargetCRS, "E": m.Eastings, "N": m.Northings, "H": m.OrthogonalHeight,
                    "ab": m.XAxisAbscissa, "orr": m.XAxisOrdinate, "scale": m.Scale,
                    "factors": (m.FactorX, m.FactorY, m.FactorZ) if sc else None, "bad": None, "text": False})
    for eid, toks in extra or ():
        old = next((c for c in out if c["id"] == eid), None)
        if old is not None and old["cls"] == "IfcMapConversionScaled":
            continue   # IFC4.3 스키마: 엔티티 API 가 이미 읽은 줄이다
        if old is not None:   # IFC4: 열 때 버려진 줄의 번호를 이 세션에서 DoBIM 이 쓴 IfcMapConversion 이 이어받았다(번호는 최대값+1 에서 나온다). 파일에 있던 외래 줄이 정본이다
            out.remove(old)
        out.append(_text_cand(f, eid, toks))
    out.sort(key=lambda c: c["id"])
    return out


def _crs_dict(tgt) -> dict | None:
    if tgt is None:
        return None
    return {"name": getattr(tgt, "Name", None), "description": tgt.Description, "geodetic_datum": getattr(tgt, "GeodeticDatum", None),
            "vertical_datum": getattr(tgt, "VerticalDatum", None), "map_projection": getattr(tgt, "MapProjection", None),
            "map_zone": getattr(tgt, "MapZone", None)}


def _source_dict(src) -> dict | None:
    """IfcMapConversion.SourceCRS(표현 문맥): 문맥 이름·종류를 알려 어느 문맥의 변환인지 보게 한다."""
    if src is None:
        return None
    if src.is_a("IfcGeometricRepresentationContext"):
        d = {"id": src.id(), "type": src.ContextType}
        if src.is_a("IfcGeometricRepresentationSubContext"):
            d["identifier"] = src.ContextIdentifier
            d["sub"] = True
        return d
    return {"id": src.id(), "class": src.is_a()}


def _read_conv(c: dict, pu) -> dict:
    """후보 하나를 mm·도로 환산한다(읽기만). 반환: issues([(level, code, message)])·block(채택할 수 없음)·mc·crs·angle·mine·eff·adopt.
    IfcMapConversion 의 규칙은 107.4 그대로이고, IfcMapConversionScaled(113.2)는 축별 배율 FactorX·Y·Z 가 모두 같을 때만 그 값을 Scale 로 읽는다."""
    from dobim_core import coords as PC
    issues: list[tuple[str, str, str]] = []

    def issue(level: str, code: str, msg: str) -> None:
        issues.append((level, code, msg))

    tgt = c["tgt"]
    mine = tgt is not None and tgt.is_a("IfcProjectedCRS") and tgt.Description == MARK
    r = {"issues": issues, "block": False, "mc": None, "crs": _crs_dict(tgt), "angle": None, "mine": mine, "eff": None, "adopt": None}
    if c["bad"] is not None:
        issue("error", "scaled_unreadable", f"{c['cls']} 을 읽을 수 없다: {c['bad']}")
        r["block"] = True
        r["mc"] = {"owner": "external", "class": c["cls"], "unreadable": True}
        return r
    block = False
    fac = c["factors"]
    scale = 1.0 if c["scale"] is None else float(c["scale"])
    scale_known = True
    fx = None
    if fac is not None:   # IfcMapConversionScaled: 축별 배율
        fx, fy, fz = (float(v) for v in fac)
        if not all(abs(v - fx) <= 1e-12 * max(1.0, abs(fx)) for v in (fy, fz)):
            issue("error", "scaled", f"IfcMapConversionScaled 의 축별 배율이 서로 다르다(X={fx:g}, Y={fy:g}, Z={fz:g}): 이동·회전만 다루는 공유 좌표로 채택할 수 없다")
            block, scale_known = True, False
        elif abs(scale - 1.0) > 1e-12:
            issue("error", "scaled_scale", f"IfcMapConversionScaled 에 Scale({scale:g})과 축별 배율({fx:g})이 함께 있어 어느 것을 곱하는지 모호하다: 채택할 수 없다")
            block, scale_known = True, False
        else:
            scale = fx   # 축별 배율이 모두 같으면 균등 배율이다: IfcMapConversion 의 Scale 과 같게 읽는다
    mu_unit = getattr(tgt, "MapUnit", None) if tgt is not None else None
    if mu_unit is not None:
        mu = unit_mm(mu_unit)
        if mu is None:
            issue("error", "map_unit", "IfcProjectedCRS.MapUnit 을 길이 단위로 해석할 수 없다")
            block = True
    else:
        mu = pu
        issue("note", "map_unit_missing", "MapUnit 이 없어 프로젝트 길이 단위를 지도 단위로 본다")
    ab = 1.0 if c["ab"] is None else float(c["ab"])
    orr = 0.0 if c["orr"] is None else float(c["orr"])
    eff = None if mu is None or pu is None or not scale_known else scale * mu / pu    # 모델 좌표 1 mm 가 지도 좌표에서 몇 mm 인가
    if mu is None or pu is None:   # 지도 단위나 프로젝트 길이 단위를 모르면 mm 로 환산할 수 없다(원인은 위에서 오류로 알렸다)
        block = True
    if fac is not None and scale_known:
        issue("note", "scaled_uniform", f"IfcMapConversionScaled: 축별 배율이 모두 {fx:g}" + ("" if eff is None else f"(단위 환산 뒤 유효 배율 {eff:.9g})") + "로 같아 IfcMapConversion 의 Scale 과 같게 읽는다")
    elif fac is None and abs(scale - 1.0) > 1e-12:
        issue("note", "scale", f"Scale={scale:g}" + ("" if eff is None else f": 단위 환산 뒤 유효 배율 {eff:.9g}"))
    if eff is not None and abs(eff - 1.0) > SCALE_TOL:
        issue("error", "scale_effective", f"단위 환산 뒤 유효 배율이 {eff:.9g}(1 이 아니다): 이동·회전만 다루는 공유 좌표로 채택할 수 없다")
        block = True
    map_angle = None
    if math.hypot(ab, orr) < 1e-12:
        issue("error", "axis_zero", "XAxisAbscissa·XAxisOrdinate 가 모두 0 이다")
        block = True
    else:
        map_angle = round(math.degrees(math.atan2(orr, ab)), 12) + 0.0
    raw = {"eastings": c["E"], "northings": c["N"], "orthogonal_height": c["H"],
           "x_axis_abscissa": c["ab"], "x_axis_ordinate": c["orr"], "scale": c["scale"]}
    mc: dict = {"owner": "dobim" if mine else "external", "raw": raw, "map_unit": _unit_name(mu_unit) if mu_unit is not None else None,
                "map_unit_mm": mu, "effective_scale": eff, "north_angle": map_angle}
    if fac is not None:
        mc["class"] = c["cls"]
        raw.update({"factor_x": fac[0], "factor_y": fac[1], "factor_z": fac[2]})
    if mu is not None:
        vals = (c["E"] * mu, c["N"] * mu, c["H"] * mu)
        mc.update({"east": _round6(vals[0]), "north": _round6(vals[1]), "elevation": _round6(vals[2])})
        if not all(math.isfinite(v) and abs(v) <= PC.LIMIT["east"] for v in vals):
            issue("error", "range", "환산한 동·북·고도가 허용 범위(±1e12 mm)를 벗어난다")
            block = True
    if mine:
        issue("note", "dobim_own", "DoBIM 이 쓴 IfcMapConversion 이다(공유 좌표 행이 정본: coords.get)")
    elif not block:
        crs_name = tgt.Name if tgt is not None and PC.crs_ok(getattr(tgt, "Name", None)) else None
        if tgt is not None and getattr(tgt, "Name", None) and crs_name is None:
            issue("warn", "crs_name", "좌표계 이름이 길이·공백·제어 문자 규칙에 맞지 않아 채택에서 뺀다")
        r["adopt"] = {"east": mc["east"], "north": mc["north"], "elevation": mc["elevation"], "north_angle": map_angle, "crs": crs_name}
    r.update({"block": block, "mc": mc, "angle": map_angle, "eff": eff})
    return r


def _signature(r: dict):
    """두 IfcMapConversion 의 값이 같은가 비교하는 열쇠(mm 환산 값·진북 각·유효 배율·좌표계 이름). 읽을 수 없으면 None(= 다른 것과 같지 않다)."""
    mc = r["mc"]
    if mc is None or mc.get("unreadable") or "east" not in mc:
        return None
    eff = r["eff"]
    return (mc["east"], mc["north"], mc["elevation"], None if r["angle"] is None else round(r["angle"], 9), None if eff is None else round(eff, 9),
            (r["crs"] or {}).get("name"))


def _entry(c: dict, r: dict, selected: bool) -> dict:
    """coords.georef 의 map_conversions 목록 한 항목(작게 유지한다: 응답 상한 6,000B)."""
    mc = r["mc"] or {}
    e: dict = {"id": c["id"], "class": c["cls"], "selected": selected, "owner": mc.get("owner"), "source": _source_dict(c["src"]),
               "crs": (r["crs"] or {}).get("name")}
    if "east" in mc:
        e.update({"east": mc["east"], "north": mc["north"], "elevation": mc["elevation"]})
    e["north_angle"] = r["angle"]
    e["effective_scale"] = r["eff"]
    if c["factors"] is not None and not c["bad"]:
        e["factors"] = [c["factors"][0], c["factors"][1], c["factors"][2]]
    e["adoptable"] = r["adopt"] is not None and not r["block"]
    probs = [cd for lv, cd, _ in r["issues"] if lv == "error"]
    if probs:
        e["problems"] = probs
    return e


def describe(model, extra=None, pick: int | None = None) -> dict:
    """가져온 파일의 지리 참조(IfcMapConversion·IfcProjectedCRS·문맥 TrueNorth·IfcSite 위경도·RefElevation)를 mm·도로 환산해 보고한다(읽기만).
    issues: 알림(note)·경고(warn)·오류(error: 읽을 수 없거나 채택할 수 없는 값). adopt = 채택하면 공유 좌표가 되는 값(채택할 수 있을 때만, 아니면 None).
    IfcMapConversion 이 여럿이면 모두 map_conversions 로 싣고, 채택할 것은 pick(번호)으로 고르거나 없으면 번호가 가장 작은 것이다(선택 규칙: selection_rule).
    extra = scan_scaled 결과(스키마가 모르는 IfcMapConversionScaled 줄: 엔진이 원본 바이트에서 찾아 준다)."""
    from dobim_core import coords as PC
    if model._geo is None:
        model._geo = read_base(model)
        model._geo_sig = _NOT_YET
    st, f = model._geo, model.f
    issues: list[dict] = []

    def issue(level: str, code: str, msg: str) -> None:
        e = {"level": level, "code": code, "message": msg}
        if level == "error" and code in FIX:
            e["fix"] = FIX[code]
        issues.append(e)

    pu = project_unit_mm(f)
    out: dict = {"schema": f.schema, "length_unit_mm": pu, "map_conversion": None, "crs": None, "true_north": None, "site": None}
    if pu is None:
        issue("error", "length_unit", "프로젝트 길이 단위를 해석할 수 없다(IfcUnitAssignment 의 LENGTHUNIT 이 없거나 길이가 아니다)")
    block = False           # 참이면 채택하지 못한다
    map_angle = None
    adopt = None
    ms = candidates(f, extra)
    listing: list[dict] = []
    sel_id = None
    rule = None
    if ms:
        sel = next((c for c in ms if c["id"] == pick), None) if pick is not None else None
        rule = "explicit" if sel is not None else "lowest_id"
        if sel is None:
            sel = ms[0]
        sel_id = sel["id"]
        res = {c["id"]: _read_conv(c, pu) for c in ms}
        r = res[sel_id]
        if len(ms) > 1:
            same = [c["id"] for c in ms if c["id"] != sel_id and _signature(res[c["id"]]) is not None and _signature(res[c["id"]]) == _signature(r)]
            diff = [c["id"] for c in ms if c["id"] != sel_id and c["id"] not in same]
            how = f"고른 {sel_id} 번" if rule == "explicit" else f"번호가 가장 작은 {sel_id} 번"
            if diff:
                issue("warn", "many_map_conversion", f"IfcMapConversion 이 {len(ms)}개 있고 값이 서로 다르다(다른 번호 {diff[:8]}{'…' if len(diff) > 8 else ''}): {how}을 읽는다. "
                                                     "다른 것을 쓰려면 번호를 준다(conversion). map_conversions 로 모두 본다")
            else:
                issue("note", "map_conversion_duplicates", f"IfcMapConversion 이 {len(ms)}개 있지만 값이 모두 같다(번호 {[c['id'] for c in ms][:8]}): {how}을 읽는다")
        if pick is not None and rule != "explicit":
            issue("error", "conversion_not_found", f"번호 {pick} 인 IfcMapConversion 이 없다(있는 번호 {[c['id'] for c in ms][:8]}): 채택하지 않는다")
            block = True
        for lv, cd, msg in r["issues"]:
            issue(lv, cd, msg)
        block = block or r["block"]
        map_angle = r["angle"]
        out["map_conversion"] = r["mc"]
        tgt = sel["tgt"]
        if tgt is not None:
            out["crs"] = r["crs"]
        adopt = r["adopt"]
        show = ms if len(ms) <= MAX_CONV_LIST else [c for c in ms[:MAX_CONV_LIST] if c["id"] != sel_id][:MAX_CONV_LIST - 1] + [sel]
        listing = [_entry(c, res[c["id"]], c["id"] == sel_id) for c in sorted(show, key=lambda x: x["id"])]
    elif pick is not None:
        issue("error", "conversion_not_found", f"번호 {pick} 인 IfcMapConversion 이 없다(이 파일에는 IfcMapConversion 이 없다): 채택하지 않는다")
        block = True
    # 문맥 TrueNorth: 외래 값만(DoBIM 이 쓴 값은 보고하지 않는다)
    tn = st.base_dir if st.base_dir is not None else (st.our_dir if st.foreign else None)
    if tn is not None:
        r_ = [float(v) for v in tn.DirectionRatios]
        if len(r_) >= 2 and math.hypot(r_[0], r_[1]) >= 1e-12:
            tn_angle = round(math.degrees(math.atan2(r_[0], r_[1])), 12) + 0.0
            out["true_north"] = {"direction": r_[:2], "north_angle": tn_angle}
            if map_angle is not None:
                d = (tn_angle - map_angle + 180.0) % 360.0 - 180.0
                if abs(d) > ANGLE_TOL:
                    issue("warn", "true_north_mismatch", f"문맥 TrueNorth 의 각({tn_angle:.6g}도)과 IfcMapConversion X 축에서 구한 각({map_angle:.6g}도)이 {abs(d):.4g}도 어긋난다(격자 북과 진북의 차이일 수 있다)")
        else:
            issue("error", "true_north", "문맥 TrueNorth 가 영벡터이거나 2차원 방향이 아니다")
    # IfcSite: 위경도(도·분·초·백만분초 목록)·RefElevation
    site_ll = None
    sites = sorted(f.by_type("IfcSite"), key=lambda x: x.id())
    psite = next((s for s in sites if s.RefLatitude or s.RefLongitude or s.RefElevation is not None), sites[0] if sites else None)
    if psite is not None:
        if len(sites) > 1:
            issue("note", "many_site", f"IfcSite 가 {len(sites)}개 있다: 위경도·고도가 있는 첫 대지만 읽는다")
        site: dict = {"name": psite.Name}
        # 뼈대 대지의 위경도는 DoBIM 이 덮어썼을 수 있어(coords.set) 처음 읽은 외래 값(기준)을 보고한다. DoBIM 이 쓴 파일(ours0)은 파일의 값 그대로다
        use_base = model.site_root is not None and psite == model.site_root and not st.foreign and not st.ours0
        ll: dict = {}
        for key, attr, lim, base in (("latitude", "RefLatitude", 90, st.base_lat), ("longitude", "RefLongitude", 180, st.base_lon)):
            parts = base if use_base else getattr(psite, attr)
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
        ref = st.base_ref if (psite is model.site_root and not st.foreign) else psite.RefElevation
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
    out["map_conversions"] = listing
    out["map_conversions_total"] = len(ms)
    out["selected_conversion"] = sel_id
    out["selection_rule"] = rule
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
