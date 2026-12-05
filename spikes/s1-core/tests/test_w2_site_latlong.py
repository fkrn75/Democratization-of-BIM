# SPDX-License-Identifier: MPL-2.0
"""W2 쉰 번째 PR(107.9 후속: IfcSite 위경도 내보내기·가져오기 자동 채택, baseline.md 109절).

1. 재현(이전 동작): 내보낸 IFC 의 IfcSite 에 위경도가 없어 한국 납품 규칙 KR-IDS-11 이 실패한다. 위치를 쓰지 않은 프로젝트의 출력은 그대로다
2. 순수 규칙: 십진 도 <-> IfcCompoundPlaneAngleMeasure(반올림·부호·올림), 저장 규칙(pcoords 의 latitude·longitude)
3. coords.set / coords.get: 프로젝트 위치(위도·경도)를 정하고 지우고 되돌린다(한 번의 실행 취소, 둘이 함께, 범위)
4. IFC 매핑: IfcSite.RefLatitude·RefLongitude(IFC4·IFC2X3, 검증 오류 0), 위치만 있으면 IfcMapConversion 을 만들지 않는다, 값이 없으면 바이트가 그대로다
5. 왕복: 내보낸 IFC 를 다시 가져오거나 coords.georef 로 읽으면 같은 값(허용 오차 coords.LATLON_TOL)이고 KR-IDS-11 이 통과한다
6. 외래 위경도 채택(coords.adopt): IfcMapConversion 이 없어도 위경도만 채택, 채택한 값은 다시 내보낼 때 그대로 남고, 덮어쓰고 되돌리면 처음 값으로 돌아온다
7. ifc.import adopt_georef: 기본 false 는 이전과 같고, true 는 coords.adopt 와 같은 규칙이며 채택하지 못해도 가져오기는 끝난다
합성 데이터만 쓴다(외래 IFC 는 시험 안에서 만든다)."""
import json
import math
import sys
import types

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import coords as PC
from dobim_core import fixture as F
from dobim_core import ifc_georef as GEO

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import scenarios as S  # noqa: E402
from test_w2_foreign_georef import (ANG, GEOV, _defs, _export2x3, _ifc_errors, _mc_state, destructive, err, ok, patch_foreign, tn_of)  # noqa: E402

FP = "f.dobim"
GUID = "5d0b1a50-0000-4a00-8000-0d0b1a5000f9"   # 같은 파일을 가져온 두 프로젝트의 IFC 바이트를 비교하려고 프로젝트 UUID 를 맞춘다
SEOUL =(37.5665, 126.978)            # 서울 시청 근처(일반화한 좌표): [37,33,59,400000] [126,58,40,800000]
SEOUL_DMS = ([37, 33, 59, 400000], [126, 58, 40, 800000])
SOUTH_WEST = (-33.8688, -70.6693)      # 음수 위경도: 남위·서경


def hs(b, project=FP):
    return {k: v for k, v in b.hashes(project).items() if k != "rev"}


def hs_main(b):
    return {k: v for k, v in b.hashes("p.dobim").items() if k != "rev"}


def kr11(path):
    """한국 납품 규칙 KR-IDS-11(대지에 위도·경도)의 판정 상태."""
    from dobim_core.krules import runner as KR
    res = KR.run_file(path)
    return {c["id"]: c for c in res["checks"]}["KR-IDS-11"]["status"]


def set_ll(b, lat, lon, project="p.dobim", **kw):
    return ok(b.run("coords.set", {"latitude": lat, "longitude": lon, **kw}, project=project))


def site_of(path):
    import ifcopenshell
    f = ifcopenshell.open(str(path))
    s = f.by_type("IfcSite")[0]
    return f, s


def _fake(f):
    return types.SimpleNamespace(f=f, _geo=None, _geo_sig=None, site_root=None)


def mk_authored(tmp_path):
    b = S.Bench(tmp_path)
    S.build_authored(b)
    return b


def mk_site_foreign(tmp_path, *, mc=None, lat=None, lon=None, **kw):
    """DoBIM IFC 에 외부 도구가 쓴 위경도(와 IfcMapConversion)를 더해 가져온 프로젝트 f.dobim 을 만든다."""
    b = mk_authored(tmp_path)
    b.export("t0.ifc")
    patch_foreign(tmp_path / "t0.ifc", tmp_path / "foreign.ifc", mc=mc, lat=lat, lon=lon, **kw)
    r = b.import_ifc("foreign.ifc", FP)
    assert r["ok"] and not r["result"]["warnings"], r
    return b


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_위치를_정하지_않으면_내보낸_IFC_의_대지에_위경도가_없고_KR_IDS_11_이_실패한다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        out = b.export("a0.ifc")
        f, s = site_of(out)
        assert s.RefLatitude is None and s.RefLongitude is None and s.RefElevation is None
        assert kr11(out) == "fail"
    finally:
        b.close()


def test_1_재현_위치가_없는_프로젝트의_IFC_바이트는_위치를_썼다_지워도_그대로다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        b0 = b.export("a0.ifc").read_bytes()
        x0 = destructive(b, "ifc.export", {"path": "x0.ifc", "schema": "IFC2X3"}, project="p.dobim")
        assert x0["ok"]
        h0 = hs_main(b)
        set_ll(b, *SEOUL)
        assert b.export("a1.ifc").read_bytes() != b0
        ok(b.run("coords.set", {"clear_location": True}))
        assert b.export("a2.ifc").read_bytes() == b0                                                                 # 지우면 처음 바이트
        set_ll(b, *SEOUL)
        ok(b.run("coords.set", {"reset": True}))
        assert b.export("a3.ifc").read_bytes() == b0
        set_ll(b, *SEOUL)
        ok(b.run("history.undo", {}))
        assert b.export("a4.ifc").read_bytes() == b0 and hs_main(b) == h0                                            # 실행 취소도 같다
        assert destructive(b, "ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"}, project="p.dobim")["ok"]
        assert (tmp_path / "x0.ifc").read_bytes() == (tmp_path / "x1.ifc").read_bytes()
    finally:
        b.close()


def test_1_재현_위치가_없는_공유_좌표만_쓴_프로젝트의_IFC_는_위치_기능으로_바뀌지_않는다(tmp_path):
    import ifcopenshell
    b = mk_authored(tmp_path)
    try:
        ok(b.run("coords.set", {"east": 210000000.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": 12.5, "crs": "EPSG:5186"}))
        out = b.export("a0.ifc")
        f = ifcopenshell.open(str(out))
        s = f.by_type("IfcSite")[0]
        assert s.RefLatitude is None and s.RefLongitude is None and s.RefElevation == 35000.0 and len(f.by_type("IfcMapConversion")) == 1
        set_ll(b, *SEOUL)
        ok(b.run("coords.set", {"clear_location": True}))
        assert b.export("a1.ifc").read_bytes() == out.read_bytes()
    finally:
        b.close()


# ---------------------------------------------------------------- 2. 순수 규칙
@pytest.mark.parametrize("deg,want", [
    (37.5665, [37, 33, 59, 400000]),
    (126.978, [126, 58, 40, 800000]),
    (-33.8688, [-33, -52, -7, -680000]),
    (-122.4194, [-122, -25, -9, -840000]),
    (-0.5, [0, -30, 0, 0]),                  # 도가 0 이어도 0 이 아닌 성분에 부호를 준다
    (0.0, [0, 0, 0, 0]),
    (90.0, [90, 0, 0, 0]),
    (-180.0, [-180, 0, 0, 0]),
    (0.9999999999999, [1, 0, 0, 0]),         # 백만분초 반올림이 분·초·도로 올라간다
    (-0.0000000001, [0, 0, 0, 0]),           # 반 칸(1.4e-10 도) 미만은 0 이다(음수 0 이 아니다)
])
def test_2_십진_도는_도분초_백만분초_정수_4개로_반올림하고_같은_부호를_준다(deg, want):
    got = PC.deg_to_dms(deg)
    assert got == want and all(type(v) is int for v in got)
    assert all(v <= 0 for v in got) or all(v >= 0 for v in got)
    assert abs(PC.dms_to_deg(got, 180) - deg) <= PC.LATLON_TOL


@pytest.mark.parametrize("deg", [37.5665, -33.8688, 126.978, -122.4194, 0.0, 1e-9, -1e-9, 89.99999999999, 179.123456789012])
def test_2_도분초_왕복은_허용_오차_안이고_목록_왕복은_그대로다(deg):
    p = PC.deg_to_dms(deg)
    assert abs(PC.dms_to_deg(p, 180) - deg) <= PC.LATLON_TOL
    assert PC.deg_to_dms(PC.dms_to_deg(p, 180)) == p


def test_2_dms_matches_는_3개_목록과_4개_목록을_같은_각으로_본다():
    assert PC.dms_matches([37, 33, 59], 37 + 33 / 60 + 59 / 3600, 90) and PC.dms_matches([37, 33, 59, 0], 37 + 33 / 60 + 59 / 3600, 90)
    assert not PC.dms_matches([37, 33, 59, 1], 37 + 33 / 60 + 59 / 3600, 90)             # 1 백만분초(2.8e-10 도) 차이는 다르다
    assert not PC.dms_matches(None, 1.0, 90) and not PC.dms_matches([], 1.0, 90) and not PC.dms_matches([95, 0, 0], 95.0, 90)   # 없음·틀린 목록


def test_2_저장_규칙은_위경도를_함께_두고_0_도도_저장한다():
    assert PC.params_of({"latitude": 0.0, "longitude": 0.0}) == {"name": "coords", "latitude": 0.0, "longitude": 0.0}     # 적도·본초 자오선은 올바른 위치다
    assert PC.params_of({"latitude": -0.0, "longitude": 1.0})["latitude"] == 0.0 and str(PC.params_of({"latitude": -0.0, "longitude": 1.0})["latitude"]) == "0.0"
    assert PC.params_of({"east": 0.0}) is None and PC.params_of({"latitude": None, "longitude": None}) is None
    ok_p = {"name": "coords", "latitude": 37.5, "longitude": 127.0}
    assert PC.params_error(ok_p) is None and PC.latlon(ok_p) == (37.5, 127.0) and PC.latlon({"name": "coords", "east": 1.0}) is None and PC.latlon(None) is None
    for bad in ({"name": "coords", "latitude": 37.5}, {"name": "coords", "longitude": 127.0},               # 하나만
                {"name": "coords", "latitude": 91.0, "longitude": 0.0}, {"name": "coords", "latitude": 0.0, "longitude": 180.5},
                {"name": "coords", "latitude": 37, "longitude": 127.0},                                       # 정수형
                {"name": "coords", "latitude": float("nan"), "longitude": 0.0}, {"name": "coords", "latitude": -0.0, "longitude": 0.0}):
        assert PC.params_error(bad), bad
    assert PC.params_error({"name": "coords", "latitude": 90.0, "longitude": -180.0}) is None


# ---------------------------------------------------------------- 3. coords.set / coords.get
def test_3_위치를_정하면_coords_get_이_보이고_한_번에_되돌려진다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        g0 = ok(b.run("coords.get", {}))
        assert g0["latitude"] is None and g0["longitude"] is None and g0["default"] is True
        h0, rev0 = hs_main(b), ok(b.run("project.info", {}))["rev"]
        r = set_ll(b, *SEOUL)
        assert r["changed"] is True and (r["latitude"], r["longitude"]) == SEOUL and r["default"] is False and r["east"] == 0.0
        g = ok(b.run("coords.get", {}))
        assert (g["latitude"], g["longitude"]) == SEOUL and g["external"] is False
        assert ok(b.run("project.info", {}))["rev"] == rev0 + 1
        ok(b.run("history.undo", {}))
        assert hs_main(b) == h0 and ok(b.run("coords.get", {}))["latitude"] is None
        ok(b.run("history.redo", {}))
        assert ok(b.run("coords.get", {}))["latitude"] == SEOUL[0]
    finally:
        b.close()


def test_3_같은_값은_바뀐_것이_없고_dry_run_은_쓰지_않는다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        h0 = hs_main(b)
        r = b.run("coords.set", {"latitude": 1.5, "longitude": 2.5}, dry_run=True)
        assert r["ok"] and r["result"]["changed"] is True and hs_main(b) == h0 and ok(b.run("coords.get", {}))["default"] is True
        set_ll(b, 1.5, 2.5)
        h1 = hs_main(b)
        assert set_ll(b, 1.5, 2.5)["changed"] is False and hs_main(b) == h1
        assert ok(b.run("coords.set", {"clear_location": True}))["changed"] is True
        assert ok(b.run("coords.set", {"clear_location": True}))["changed"] is False                                 # 이미 없다
    finally:
        b.close()


def test_3_적도와_본초_자오선도_올바른_위치다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        r = set_ll(b, 0.0, 0.0)
        assert r["changed"] and r["latitude"] == 0.0 and r["longitude"] == 0.0 and r["default"] is False                # 0 도 위치이므로 행이 생긴다
        f, s = site_of(b.export("a0.ifc"))
        assert list(s.RefLatitude) == [0, 0, 0, 0] and list(s.RefLongitude) == [0, 0, 0, 0] and _ifc_errors(f) == []
        assert ok(b.run("coords.set", {"clear_location": True}))["default"] is True
    finally:
        b.close()


def test_3_위도와_경도는_함께_정하고_이미_있으면_하나만_바꿀_수_있다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        h0 = hs_main(b)
        e = err(b.run("coords.set", {"latitude": 37.0}))
        assert e["path"] == "/longitude" and "함께" in e["message"] and hs_main(b) == h0
        e = err(b.run("coords.set", {"longitude": 127.0}))
        assert e["path"] == "/latitude"
        set_ll(b, *SEOUL)
        r = ok(b.run("coords.set", {"latitude": 35.0}))                                                              # 하나만 바꾼다
        assert (r["latitude"], r["longitude"]) == (35.0, SEOUL[1])
        r = ok(b.run("coords.set", {"east": 5.0}))                                                                   # 다른 필드는 위치를 건드리지 않는다
        assert (r["latitude"], r["longitude"], r["east"]) == (35.0, SEOUL[1], 5.0)
        r = ok(b.run("coords.set", {"clear_location": True}))                                                        # 위치만 지운다
        assert r["latitude"] is None and r["longitude"] is None and r["east"] == 5.0 and r["default"] is False
    finally:
        b.close()


@pytest.mark.parametrize("args", [
    {"latitude": 91.0, "longitude": 0.0}, {"latitude": -90.5, "longitude": 0.0}, {"latitude": 0.0, "longitude": 180.01}, {"latitude": 0.0, "longitude": -181.0},
    {"latitude": None, "longitude": 1.0}, {"latitude": "x", "longitude": 1.0}, {"latitude": float("inf"), "longitude": 1.0},
    {"clear_location": True, "latitude": 1.0, "longitude": 2.0}, {"reset": True, "latitude": 1.0, "longitude": 2.0}, {"reset": True, "clear_location": True}, {},
])
def test_3_범위_밖과_잘못된_조합은_스키마_오류다(tmp_path, args):
    b = mk_authored(tmp_path)
    try:
        h0 = hs_main(b)
        r = b.run("coords.set", args)
        assert not r["ok"] and r["error"]["code"] == "SCHEMA_INVALID", r
        assert hs_main(b) == h0
    finally:
        b.close()


def test_3_경계값_위도_90_경도_180_은_받는다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, 90.0, -180.0)
        f, s = site_of(b.export("a0.ifc"))
        assert list(s.RefLatitude) == [90, 0, 0, 0] and list(s.RefLongitude) == [-180, 0, 0, 0] and _ifc_errors(f) == []
    finally:
        b.close()


def test_3_reset_은_위치도_지운다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        ok(b.run("coords.set", {"east": 9.0}))
        set_ll(b, *SEOUL)
        r = ok(b.run("coords.set", {"reset": True}))
        assert r["default"] is True and r["latitude"] is None and r["east"] == 0.0
    finally:
        b.close()


def test_3_저장하고_다시_열어도_위치가_이어진다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SEOUL)
        h = hs_main(b)
        out = b.export("a0.ifc").read_bytes()
    finally:
        b.close()
    b2 = S.Bench(tmp_path)
    try:
        assert hs_main(b2) == h
        g = ok(b2.run("coords.get", {}))
        assert (g["latitude"], g["longitude"]) == SEOUL
        f, s = site_of(b2.export("a1.ifc"))                                                                          # 다시 연 세션의 IFC(바이트는 단위 순서 때문에 세션마다 다르다: 이전부터)
        assert (list(s.RefLatitude), list(s.RefLongitude)) == SEOUL_DMS and out and _ifc_errors(f) == []
    finally:
        b2.close()


# ---------------------------------------------------------------- 4. IFC 매핑
def test_4_IFC4_대지에_위경도가_정수_4개로_실린다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SEOUL)
        out = b.export("a0.ifc")
        f, s = site_of(out)
        assert (list(s.RefLatitude), list(s.RefLongitude)) == SEOUL_DMS
        assert s.RefElevation is None and f.by_type("IfcMapConversion") == () and f.by_type("IfcProjectedCRS") == ()   # 위치만 있으면 변환·좌표계를 만들지 않는다
        assert _ifc_errors(f) == [] and sum(1 for x in f.by_type("IfcSite") if x.RefLatitude) == 1
        assert kr11(out) == "pass"
        assert b.export("a1.ifc").read_bytes() == out.read_bytes()                                                  # 다시 내보내도 같다
    finally:
        b.close()


def test_4_음수_위경도는_성분마다_같은_부호다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SOUTH_WEST)
        f, s = site_of(b.export("a0.ifc"))
        assert list(s.RefLatitude) == [-33, -52, -7, -680000] and list(s.RefLongitude) == [-70, -40, -9, -480000]
        assert _ifc_errors(f) == []
        assert PC.dms_to_deg(list(s.RefLatitude), 90) == pytest.approx(SOUTH_WEST[0], abs=PC.LATLON_TOL)
    finally:
        b.close()


def test_4_IFC2X3_로_내보내도_위경도가_실리고_검증_오류가_없다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SEOUL)
        r = _export2x3(b, "x3.ifc", "p.dobim")
        assert r["ok"] and not any("RefLatitude" in x.get("note", "") for x in r["result"]["losses"]), r
        f, s = site_of(tmp_path / "x3.ifc")
        assert f.schema == "IFC2X3" and (list(s.RefLatitude), list(s.RefLongitude)) == SEOUL_DMS and _ifc_errors(f) == []
        assert kr11(tmp_path / "x3.ifc") == "pass"
        assert _defs(f, "pcoords")                                                                                   # 정의로도 왕복한다
    finally:
        b.close()


def test_4_공유_좌표와_함께_쓰면_IfcMapConversion_과_RefElevation_도_실린다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        ok(b.run("coords.set", {"east": 210000000.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": 12.5, "crs": "EPSG:5186"}))
        set_ll(b, *SEOUL)
        f, s = site_of(b.export("a0.ifc"))
        assert (list(s.RefLatitude), list(s.RefLongitude), s.RefElevation) == (SEOUL_DMS[0], SEOUL_DMS[1], 35000.0)
        ms = f.by_type("IfcMapConversion")
        assert len(ms) == 1 and ms[0].Eastings == 210000000.0 and ms[0].TargetCRS.Description == GEO.MARK and _ifc_errors(f) == []
        d = _defs(f, "pcoords")
        assert d[PC.ID]["params"]["latitude"] == SEOUL[0] and d[PC.ID]["params"]["longitude"] == SEOUL[1]
        ok(b.run("coords.set", {"clear_location": True}))                                                            # 위치만 지우면 나머지는 그대로
        f2, s2 = site_of(b.export("a1.ifc"))
        assert s2.RefLatitude is None and s2.RefLongitude is None and s2.RefElevation == 35000.0 and len(f2.by_type("IfcMapConversion")) == 1
    finally:
        b.close()


def test_4_위치만_있는_행에_공유_좌표를_더하고_빼도_IFC_가_행의_함수다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SEOUL)
        only_ll = b.export("a0.ifc").read_bytes()
        ok(b.run("coords.set", {"east": 1000.0}))
        f1, _ = site_of(b.export("a1.ifc"))
        assert len(f1.by_type("IfcMapConversion")) == 1
        ok(b.run("coords.set", {"east": 0.0}))                                                                       # 다시 위치만 있는 행
        assert b.export("a2.ifc").read_bytes() == only_ll
    finally:
        b.close()


def test_4_위치를_바꾸면_IFC_가_따라간다_다른_세션에서도(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SEOUL)
        b.export("a0.ifc")
        set_ll(b, *SOUTH_WEST)
        f, s = site_of(b.export("a1.ifc"))
        assert list(s.RefLatitude) == [-33, -52, -7, -680000]
        assert sum(1 for x in f.by_type("IfcSite") if x.RefLatitude) == 1
    finally:
        b.close()


def test_4_sync_는_이전_모양_5개_값_설정도_받는다(tmp_path):
    """georef_want 가 위경도를 더해 7개가 됐지만 5개 값(위치 없음)도 같은 결과여야 한다."""
    b = mk_authored(tmp_path)
    try:
        ok(b.run("coords.set", {"east": 1000.0, "north_angle": 10.0}))
        b.export("a0.ifc")                                                                                           # IFC 를 지금 설정에 맞춘다
        eng = b.env.engine("p.dobim")
        want = eng.georef_want()
        assert len(want) == 7 and want[5] is None and want[6] is None
        m = eng.ifc
        h = m.f.to_string()
        m._geo_sig = None
        assert m.sync_georef(want[:5]) is False and m.f.to_string() == h
    finally:
        b.close()


# ---------------------------------------------------------------- 5. 왕복
def test_5_내보낸_IFC_를_가져오면_같은_위치이고_다시_내보낸_바이트가_같다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SOUTH_WEST)
        out = b.export("a0.ifc")
        r = b.import_ifc("a0.ifc", FP)
        assert r["ok"] and not r["result"]["warnings"], r
        g = ok(b.run("coords.get", {}, project=FP))
        assert (g["latitude"], g["longitude"]) == SOUTH_WEST and g["external"] is False                              # 정의로 되살아난다(정확히 같다)
        assert hs(b) == hs_main(b)
        assert b.export("a1.ifc", FP).read_bytes() == out.read_bytes()
        gg = ok(b.run("coords.georef", {}, project=FP))                                                              # 파일에서 읽은 값은 허용 오차 안에서 같다
        assert gg["site"]["latitude"]["raw"] == [-33, -52, -7, -680000]
        assert gg["site"]["latitude"]["deg"] == pytest.approx(SOUTH_WEST[0], abs=PC.LATLON_TOL)
        assert gg["site"]["longitude"]["deg"] == pytest.approx(SOUTH_WEST[1], abs=PC.LATLON_TOL)
        assert gg["adoptable"] is False and gg["adopted"] is False                                                   # DoBIM 이 쓴 값이라 채택 대상이 아니다
        e = err(b.run("coords.adopt", {}, project=FP), "NOT_FOUND")
        assert "위경도" in e["message"]
    finally:
        b.close()


def test_5_IFC2X3_로_내보낸_파일을_가져와도_위치가_이어진다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        ok(b.run("coords.set", {"east": 5000.0, "north": 6000.0}))
        set_ll(b, *SEOUL)
        _export2x3(b, "x3.ifc", "p.dobim")
        r = b.import_ifc("x3.ifc", FP)
        assert r["ok"], r
        g = ok(b.run("coords.get", {}, project=FP))
        assert (g["latitude"], g["longitude"], g["east"]) == (*SEOUL, 5000.0)
        gg = ok(b.run("coords.georef", {}, project=FP))
        assert gg["site"]["latitude"]["deg"] == pytest.approx(SEOUL[0], abs=PC.LATLON_TOL)
    finally:
        b.close()


def test_5_KR_IDS_11_은_위치가_있으면_통과하고_없으면_이전처럼_실패한다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        assert kr11(b.export("a0.ifc")) == "fail"
        set_ll(b, *SEOUL)
        assert kr11(b.export("a1.ifc")) == "pass"
        _export2x3(b, "x3.ifc", "p.dobim")
        assert kr11(tmp_path / "x3.ifc") == "pass"
        ok(b.run("coords.set", {"clear_location": True}))
        assert kr11(b.export("a2.ifc")) == "fail"
    finally:
        b.close()


def test_5_파일의_위경도를_describe_가_허용_오차_안에서_읽는다(tmp_path):
    import ifcopenshell
    b = mk_authored(tmp_path)
    try:
        for lat, lon in (SEOUL, SOUTH_WEST, (0.0, 0.0), (89.9999999, -179.9999999), (12.345678901234, 98.765432109876)):
            ok(b.run("coords.set", {"reset": True}))
            set_ll(b, lat, lon)
            f = ifcopenshell.open(str(_fresh_export(b)))
            d = GEO.describe(_fake(f))
            assert d["site"]["latitude"]["deg"] == pytest.approx(lat, abs=PC.LATLON_TOL) and d["site"]["longitude"]["deg"] == pytest.approx(lon, abs=PC.LATLON_TOL)
            assert not [i for i in d["issues"] if i["level"] == "error"]
    finally:
        b.close()


_N = [0]


def _fresh_export(b):
    _N[0] += 1
    return b.export(f"e{_N[0]}.ifc")


# ---------------------------------------------------------------- 6. 외래 위경도 채택·소유 규칙
FOREIGN_LL = ([37, 33, 59], [126, 58, 40])     # 3개짜리 목록(백만분초 없음)


def test_6_IfcMapConversion_이_없어도_위경도만_채택할_수_있다(tmp_path):
    b = mk_site_foreign(tmp_path, lat=FOREIGN_LL[0], lon=FOREIGN_LL[1])
    try:
        g = ok(b.run("coords.georef", {}, project=FP))
        want = {"latitude": PC.dms_to_deg(FOREIGN_LL[0], 90), "longitude": PC.dms_to_deg(FOREIGN_LL[1], 180)}
        assert g["map_conversion"] is None and g["adoptable"] is True and g["adopt"] == want and g["adopted"] is False
        assert ok(b.run("coords.get", {}, project=FP))["latitude"] is None                                          # 채택 전에는 공유 좌표에 위치가 없다(이전과 같다)
        h0 = hs(b)
        r = ok(b.run("coords.adopt", {}, project=FP))
        assert r["changed"] and r["adopted"] and (r["latitude"], r["longitude"]) == (want["latitude"], want["longitude"]) and r["east"] == 0.0 and r["crs"] is None
        assert ok(b.run("coords.georef", {}, project=FP))["adopted"] is True
        assert ok(b.run("coords.get", {}, project=FP))["external"] is False                                          # 외래 IfcMapConversion 이 없으니 계속 DoBIM 이 정한다
        ok(b.run("history.undo", {}, project=FP))
        assert hs(b) == h0
    finally:
        b.close()


def test_6_채택한_위경도는_다시_내보내도_파일의_값_그대로다(tmp_path):
    b = mk_site_foreign(tmp_path, lat=FOREIGN_LL[0], lon=FOREIGN_LL[1])
    try:
        base = b.export("o0.ifc", FP)
        ok(b.run("coords.adopt", {}, project=FP))
        out = b.export("o1.ifc", FP)
        f0, s0 = site_of(base)
        f, s = site_of(out)
        assert (list(s.RefLatitude), list(s.RefLongitude)) == FOREIGN_LL                                            # 3개짜리 목록을 4개로 다시 쓰지 않는다(같은 각)
        assert _ifc_errors(f) == [] and f.by_type("IfcMapConversion") == ()
        assert list(_defs(f, "pcoords")) == [PC.ID]
        assert _defs(f, "pcoords")[PC.ID]["params"]["latitude"] == pytest.approx(PC.dms_to_deg(FOREIGN_LL[0], 90), abs=1e-12)
        # 채택을 풀면 처음 바이트
        ok(b.run("coords.set", {"reset": True}, project=FP))
        assert b.export("o2.ifc", FP).read_bytes() == base.read_bytes()
        # 채택한 프로젝트를 다시 가져와도 이어지고 바이트가 같다
        ok(b.run("coords.adopt", {}, project=FP))
        r = b.import_ifc("o1.ifc", "g.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert hs(b, "g.dobim") == hs(b)
        assert b.export("o3.ifc", "g.dobim").read_bytes() == out.read_bytes()
    finally:
        b.close()


def test_6_위치를_덮어쓰면_파일의_값을_바꾸고_풀면_처음_값으로_돌아온다_세션이_달라도(tmp_path):
    b = mk_site_foreign(tmp_path, lat=FOREIGN_LL[0], lon=FOREIGN_LL[1])
    try:
        base = b.export("o0.ifc", FP).read_bytes()
        ok(b.run("coords.adopt", {}, project=FP))
        ok(b.run("coords.set", {"latitude": 35.0, "longitude": 129.0}, project=FP))
        f, s = site_of(b.export("o1.ifc", FP))
        assert (list(s.RefLatitude), list(s.RefLongitude)) == ([35, 0, 0, 0], [129, 0, 0, 0])
        g = ok(b.run("coords.georef", {}, project=FP))                                                               # 읽기는 처음 외래 값을 보고한다
        assert g["site"]["latitude"]["raw"] == FOREIGN_LL[0] and g["adopted"] is False and g["adopt"]["latitude"] == pytest.approx(37.566388888889, abs=1e-9)
    finally:
        b.close()
    b2 = S.Bench(tmp_path)                                                                                           # 저장하고 다시 연 세션: 정의가 먼저 동기화돼도 기준은 파일을 연 직후의 값이다
    try:
        g = ok(b2.run("coords.georef", {}, project=FP))
        assert g["site"]["latitude"]["raw"] == FOREIGN_LL[0] and g["adopt"]["latitude"] == pytest.approx(37.566388888889, abs=1e-9)
        ok(b2.run("coords.set", {"reset": True}, project=FP))
        assert b2.export("o2.ifc", FP).read_bytes() == base                                                          # 처음 파일의 위경도(3개 목록)로 돌아온다
    finally:
        b2.close()


def test_6_외래_IfcMapConversion_이_있으면_위경도도_채택하고_내보낼_때_건드리지_않는다(tmp_path):
    import ifcopenshell
    b = mk_site_foreign(tmp_path, mc=GEOV, true_north=tn_of(ANG), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0)
    try:
        g = ok(b.run("coords.georef", {}, project=FP))
        assert g["adopt"]["latitude"] == pytest.approx(37.566422222222, abs=1e-9) and g["adopt"]["east"] == 2600000000.0
        base = b.export("o0.ifc", FP)
        want = _mc_state(ifcopenshell.open(str(base)))
        r = ok(b.run("coords.adopt", {}, project=FP))
        assert r["latitude"] == pytest.approx(37.566422222222, abs=1e-9) and r["longitude"] == pytest.approx(126.977777777778, abs=1e-9) and r["east"] == 2600000000.0
        out = b.export("o1.ifc", FP)
        f, s = site_of(out)
        assert _mc_state(f) == want and len(f.by_type("IfcProjectedCRS")) == 1                                       # 외래 변환·좌표계는 그대로
        assert (list(s.RefLatitude), list(s.RefLongitude), s.RefElevation) == ([37, 33, 59, 120000], [126, 58, 40, 0], 38000.0)
        assert _ifc_errors(f) == []
        r2 = b.import_ifc("o1.ifc", "g.dobim")
        assert r2["ok"] and not r2["result"]["warnings"], r2
        gg = ok(b.run("coords.georef", {}, project="g.dobim"))
        assert gg["adopted"] is True and hs(b, "g.dobim") == hs(b)                                                   # 다시 가져와도 채택 상태가 같다
        assert b.export("o2.ifc", "g.dobim").read_bytes() == out.read_bytes()
        err(b.run("coords.set", {"latitude": 1.0, "longitude": 2.0}, project=FP))                                    # 외래 값 위의 설정은 이전처럼 거절한다
    finally:
        b.close()


def test_6_위경도의_한쪽만_있거나_틀리면_위치로_채택하지_않는다(tmp_path):
    b = mk_site_foreign(tmp_path, mc=GEOV, lat=[37, 33, 59, 0])                                                      # 경도 없음
    try:
        g = ok(b.run("coords.georef", {}, project=FP))
        assert g["adoptable"] is True and "latitude" not in g["adopt"] and any(i["code"] == "latlong_incomplete" for i in g["issues"])
        r = b.run("coords.adopt", {}, project=FP)
        assert r["ok"] and r["result"]["latitude"] is None and any("위도와 경도 중 하나만" in w for w in r["warnings"])
    finally:
        b.close()
    d = tmp_path / "d2"
    d.mkdir()
    b = mk_site_foreign(d, mc=GEOV, lat=[95, 0, 0], lon=[126, 58, 40, 0])                                            # 위도가 틀렸다
    try:
        g = ok(b.run("coords.georef", {}, project=FP))
        assert g["adoptable"] is True and "latitude" not in g["adopt"] and "reflatitude" in [i["code"] for i in g["issues"] if i["level"] == "error"]
        assert ok(b.run("coords.adopt", {}, project=FP))["latitude"] is None
    finally:
        b.close()
    d = tmp_path / "d3"
    d.mkdir()
    b = mk_site_foreign(d, lat=[37, 33, 59, 0])                                                                      # IfcMapConversion 도 없고 위치도 한쪽뿐: 채택할 값이 없다
    try:
        assert ok(b.run("coords.georef", {}, project=FP))["adoptable"] is False
        err(b.run("coords.adopt", {}, project=FP), "NOT_FOUND")
    finally:
        b.close()


def test_6_이미_다른_위치가_있으면_overwrite_가_있어야_채택한다(tmp_path):
    b = mk_site_foreign(tmp_path, lat=FOREIGN_LL[0], lon=FOREIGN_LL[1])
    try:
        ok(b.run("coords.set", {"latitude": 10.0, "longitude": 20.0}, project=FP))
        e = err(b.run("coords.adopt", {}, project=FP))
        assert e["path"] == "/overwrite"
        r = ok(b.run("coords.adopt", {"overwrite": True}, project=FP))
        assert r["latitude"] == pytest.approx(37.566388888889, abs=1e-9)
        f, s = site_of(b.export("o.ifc", FP))
        assert list(s.RefLatitude) == FOREIGN_LL[0]                                                                  # 파일의 값과 같은 각이라 다시 쓰지 않았다
    finally:
        b.close()


def test_6_외래_파일의_위경도는_위치를_정하지_않으면_그대로_남는다(tmp_path):
    b = mk_site_foreign(tmp_path, lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0])
    try:
        f, s = site_of(b.export("o.ifc", FP))
        assert list(s.RefLatitude) == [37, 33, 59, 120000] and list(s.RefLongitude) == [126, 58, 40, 0]
        ok(b.run("coords.set", {"east": 5.0}, project=FP))                                                           # 다른 공유 좌표만 정해도 위경도는 그대로
        f, s = site_of(b.export("o1.ifc", FP))
        assert list(s.RefLatitude) == [37, 33, 59, 120000] and s.RefElevation is None
    finally:
        b.close()


# ---------------------------------------------------------------- 7. ifc.import adopt_georef
def _import_pair(tmp_path, **kw):
    b = mk_authored(tmp_path)
    b.export("t0.ifc")
    patch_foreign(tmp_path / "t0.ifc", tmp_path / "foreign.ifc", **kw)
    return b


def test_7_기본값은_이전과_같다_응답_키도_프로젝트도(tmp_path):
    b = _import_pair(tmp_path, mc=GEOV, true_north=tn_of(ANG), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0)
    try:
        r0 = b.run("ifc.import", {"source": "foreign.ifc", "path": "a.dobim"})
        r1 = b.run("ifc.import", {"source": "foreign.ifc", "path": "b.dobim", "adopt_georef": False})
        assert r0["ok"] and r1["ok"] and "georef" not in r0["result"] and "georef" not in r1["result"]
        assert {k: v for k, v in r0["result"].items() if k not in ("path", "project_uuid")} == {k: v for k, v in r1["result"].items() if k not in ("path", "project_uuid")}
        assert r0["result"]["rev"] == 0
        g = ok(b.run("coords.get", {}, project="a.dobim"))
        assert g["default"] is True and g["latitude"] is None
        assert b.export("a.ifc", "a.dobim").read_bytes() == b.export("b.ifc", "b.dobim").read_bytes()
    finally:
        b.close()


def test_7_true_면_가져온_직후_coords_adopt_와_같은_결과이고_한_번에_되돌려진다(tmp_path):
    b = _import_pair(tmp_path, mc=GEOV, true_north=tn_of(ANG), lat=[37, 33, 59, 120000], lon=[126, 58, 40, 0], ref_elev=38000.0)
    try:
        ok(b.run("ifc.import", {"source": "foreign.ifc", "path": "plain.dobim", "guid": GUID}))
        ok(b.run("coords.adopt", {}, project="plain.dobim"))                                                         # 가져온 뒤 명시 채택
        r = b.run("ifc.import", {"source": "foreign.ifc", "path": "auto.dobim", "guid": GUID, "adopt_georef": True})
        assert r["ok"], r
        res = r["result"]
        assert res["rev"] == 1 and res["georef"]["adopted"] is True and res["georef"]["east"] == 2600000000.0 and res["georef"]["crs"] == "EPSG:2056"
        assert res["georef"]["latitude"] == pytest.approx(37.566422222222, abs=1e-9) and res["georef"]["north_angle"] == pytest.approx(30.0, abs=1e-9)
        assert hs(b, "auto.dobim") == hs(b, "plain.dobim")                                                           # 모델 해시 3종이 같다
        assert b.export("x.ifc", "auto.dobim").read_bytes() == b.export("y.ifc", "plain.dobim").read_bytes()
        assert ok(b.run("coords.georef", {}, project="auto.dobim"))["adopted"] is True
        ok(b.run("history.undo", {}, project="auto.dobim"))                                                          # 채택만 되돌려진다(가져오기는 되돌리기 대상이 아니다)
        assert ok(b.run("coords.get", {}, project="auto.dobim"))["default"] is True
        ok(b.run("ifc.import", {"source": "foreign.ifc", "path": "dflt.dobim"}))
        assert hs(b, "auto.dobim") == hs(b, "dflt.dobim")                                                            # 되돌리면 기본 가져오기와 같다
    finally:
        b.close()


def test_7_채택하지_못해도_가져오기는_끝나고_경고로_알린다(tmp_path):
    b = _import_pair(tmp_path, mc=dict(GEOV, scale=1.0), lat=[37, 33, 59, 0], lon=[126, 58, 40, 0])               # 유효 배율 1000
    try:
        ok(b.run("ifc.import", {"source": "foreign.ifc", "path": "plain.dobim"}))
        r = b.run("ifc.import", {"source": "foreign.ifc", "path": "auto.dobim", "adopt_georef": True})
        assert r["ok"], r
        res = r["result"]
        assert res["rev"] == 0 and res["georef"]["adopted"] is False and res["georef"]["code"] == "CONSTRAINT" and "유효 배율" in res["georef"]["reason"]
        assert any("지리 참조를 채택하지 않았다" in w for w in res["warnings"]) and res["warnings_total"] == len(res["warnings"])
        assert hs(b, "auto.dobim") == hs(b, "plain.dobim") and ok(b.run("coords.get", {}, project="auto.dobim"))["default"] is True   # 프로젝트는 가져온 그대로
    finally:
        b.close()


def test_7_지리_참조가_없는_파일은_경고만_낸다(tmp_path):
    b = _import_pair(tmp_path)
    try:
        r = b.run("ifc.import", {"source": "foreign.ifc", "path": "auto.dobim", "adopt_georef": True})
        assert r["ok"], r
        res = r["result"]
        assert res["rev"] == 0 and res["georef"]["adopted"] is False and res["georef"]["code"] == "NOT_FOUND"
        assert any("채택하지 않았다" in w for w in res["warnings"])
    finally:
        b.close()


def test_7_IFC2X3_파일의_위경도만도_채택한다(tmp_path):
    import ifcopenshell
    b = mk_authored(tmp_path)
    try:
        _export2x3(b, "x3.ifc", "p.dobim")
        f = ifcopenshell.open(str(tmp_path / "x3.ifc"))
        s = f.by_type("IfcSite")[0]
        s.RefLatitude, s.RefLongitude = [37, 33, 59], [126, 58, 40]                                                    # IFC2x3 는 IfcMapConversion 이 없고 Revit 등이 위경도를 쓴다
        f.write(str(tmp_path / "foreign3.ifc"))
        r = b.run("ifc.import", {"source": "foreign3.ifc", "path": "auto.dobim", "adopt_georef": True})
        assert r["ok"], r
        res = r["result"]
        assert res["schema"] == "IFC2X3" and res["georef"]["adopted"] is True and res["georef"]["east"] == 0.0 and res["georef"]["latitude"] == pytest.approx(37.566388888889, abs=1e-9)
        out = b.export("o.ifc", "auto.dobim")
        f2, s2 = site_of(out)
        assert list(s2.RefLatitude) == [37, 33, 59] and kr11(out) == "pass" and _ifc_errors(f2) == []
    finally:
        b.close()


def test_7_DoBIM_이_위치를_싣고_내보낸_파일은_정의로_되살아나고_채택은_건너뛴다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SEOUL)
        b.export("a0.ifc")
        r = b.run("ifc.import", {"source": "a0.ifc", "path": "auto.dobim", "adopt_georef": True})
        assert r["ok"], r
        res = r["result"]
        assert res["georef"]["adopted"] is False and res["rev"] == 0
        g = ok(b.run("coords.get", {}, project="auto.dobim"))
        assert (g["latitude"], g["longitude"]) == SEOUL                                                              # 정의로 되살린 행이 그대로 있다
    finally:
        b.close()


def test_7_뼈대_대지가_없는_파일에는_위치를_정할_수_없다(tmp_path):
    import ifcopenshell
    import ifcopenshell.api.root
    b = mk_authored(tmp_path)
    try:
        b.export("t0.ifc")
        f = ifcopenshell.open(str(tmp_path / "t0.ifc"))
        site = f.by_type("IfcSite")[0]
        bld = f.by_type("IfcBuilding")[0]
        proj = f.by_type("IfcProject")[0]
        for rel in list(f.by_type("IfcRelAggregates")):                                                              # 대지가 없는 파일: 건물이 프로젝트 바로 아래
            if rel.RelatingObject == site:
                f.remove(rel)
            elif rel.RelatingObject == proj and site in rel.RelatedObjects:
                rel.RelatedObjects = [bld] + [o for o in rel.RelatedObjects if o != site]
        f.write(str(tmp_path / "nosite.ifc"))
        r = b.import_ifc("nosite.ifc", FP)
        if not r["ok"]:
            pytest.skip(f"대지 없는 합성 파일을 가져올 수 없다: {r['error']['message'][:80]}")
        if b.env.engine(FP).ifc.site_root is not None:
            pytest.skip("합성 파일에서 뼈대 대지를 지우지 못했다")
        e = err(b.run("coords.set", {"latitude": 1.0, "longitude": 2.0}, project=FP))
        assert "뼈대 대지" in e["message"] and e["path"] == "/latitude"
        assert ok(b.run("coords.set", {"east": 1.0}, project=FP))["changed"] is True                                 # 위치가 아니면 이전처럼 정할 수 있다
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 명령 스키마·동작 표
def test_8_명령_스키마_예시와_동작_표(tmp_path):
    from dobim_core import registry
    reg = registry.load()
    assert reg["coords.set"].since == "0.45" and reg["coords.set"].kind == "mutation" and reg["coords.set"].risk == "write"
    props = reg["coords.set"].args_model.model_json_schema()["properties"]
    assert {"latitude", "longitude", "clear_location"} <= set(props) and "adopt_georef" in reg["ifc.import"].args_model.model_json_schema()["properties"]
    assert reg["ifc.import"].args_model.model_json_schema()["properties"]["adopt_georef"]["default"] is False
    b = mk_authored(tmp_path)
    try:
        for ex in reg["coords.set"].examples:
            assert b.run("coords.set", ex)["ok"], ex
        assert ok(b.run("commands.describe", {"name": "coords.set"}))["name"] == "coords.set"
    finally:
        b.close()
    acts = json.loads((ROOT.parent / "s12-gui" / "gui" / "actions.json").read_text(encoding="utf-8"))["actions"]
    a = next(x for x in acts if x["id"] == "project.coords")
    assert a["commands"] == ["coords.get", "coords.set", "coords.transform", "coords.georef", "coords.adopt"] and "위도" in a["label"]
