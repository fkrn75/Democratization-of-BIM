# SPDX-License-Identifier: MPL-2.0
"""W2 쉰일곱 번째 PR(113.9·114.9 후속 위경도 도·분·초 입력, 112.9 후속 CAD 링크 회전 기준점, baseline.md 116절).

기능 1: coords.set 위경도 도·분·초 글 입력
  1. 재현(이전 동작): 숫자(와 숫자 글자) 입력은 십진 도로 받았고 도·분·초 글은 거절됐다. 숫자 입력의 결과·해시·IFC 바이트는 그대로다
  2. 형식표: 받는 글(기호 변형·공백·반구·부호)과 거절하는 글(이유를 말한다), 범위, 환산 정밀도(십진 정확 계산)
  3. 명령: 십진 입력과 같은 저장 값·해시·IFC 바이트, 잘못된 입력은 아무것도 바꾸지 않는다, dry_run·한쪽만 바꾸기, CLI 인자·JSON 스키마
  4. IFC 왕복: IfcSite.RefLatitude·RefLongitude(도·분·초·백만분초 정수 목록)
기능 2: cad.link·cad.set 의 회전 기준점 pivot
  5. 재현·하위호환: pivot 이 없으면 저장 키·그림 항목·응답이 이전과 같다
  6. 기준점 규칙(origin·center·[x, y]), 맞춤·단위·오프셋과의 순서, 정규형·검사
  7. cad.set·cad.list·cad.reload·실행 취소·증분 그래프 == 기준 그래프
  8. 출력(SVG·explode)·복사(copy_to_view·view.duplicate with_links·종속 뷰 상속·detach)·저장·IFC 왕복
합성 데이터만 쓴다."""
import json
import random
from fractions import Fraction
from math import cos, radians, sin

import pytest

import kit  # noqa: F401
from dobim_core import cadlink as CL
from dobim_core import coords as PC
from dobim_core import drafting as DR
from dobim_core import fixture as F
from test_w2_cad_import import (LINE, LWP, MM, TEXT, CIRCLE, _defs, _ifc_errors, dxf, err, export, hashes, items, lines, link, ok, params, put, ref, reopen, rich)
from test_w2_site_latlong import FP, SEOUL, SEOUL_DMS, SOUTH_WEST, hs_main, mk_authored, set_ll, site_of

V = F.V1
OLD_KEYS = {"name", "view", "path", "sha256", "bytes", "unit", "align", "rev"}


@pytest.fixture
def vb(base):
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def exact(d, m=0, s="0", sign=1):
    """독립 계산: 도 + 분/60 + 초/3600 을 유리수로 구해 소수 12자리에서 반올림한 실수(파서와 다른 길)."""
    total = Fraction(d) + Fraction(m, 60) + Fraction(s) / 3600
    q = round(total * 10 ** 12)
    return sign * float(Fraction(q, 10 ** 12)) + 0.0


# ================================================================ 1. 재현(이전 동작)
def test_1_재현_숫자_입력은_십진_도로_받고_숫자_글자도_받는다(base):
    h0 = hashes(base)
    ok(base.run("coords.set", {"latitude": 37.5665, "longitude": 126.978}))
    h1 = hashes(base)
    assert h1 != h0
    for lat, lon in ((37.5665, 126.978), ("37.5665", "126.978"), (" 37.5665 ", "1.26978e2"), (37.5665, "126.978")):
        ok(base.run("coords.set", {"reset": True}))
        r = ok(base.run("coords.set", {"latitude": lat, "longitude": lon}))
        assert (r["latitude"], r["longitude"]) == (37.5665, 126.978) and hashes(base) == h1                       # 숫자·숫자 글자는 이전과 같은 저장 값·해시
    ok(base.run("coords.set", {"reset": True}))
    r = ok(base.run("coords.set", {"latitude": 37, "longitude": -127}))                                            # 정수도 받는다(이전과 같다)
    assert (r["latitude"], r["longitude"]) == (37.0, -127.0) and type(r["latitude"]) is float


def test_1_재현_범위와_숫자가_아닌_값은_이전처럼_거절한다(base):
    h0 = hashes(base)
    for bad in ({"latitude": 91.0, "longitude": 0.0}, {"latitude": -90.5, "longitude": 0.0}, {"latitude": 0.0, "longitude": 180.01}, {"latitude": "91", "longitude": 0.0},
                {"latitude": "nan", "longitude": 0.0}, {"latitude": float("inf"), "longitude": 0.0}, {"latitude": "x", "longitude": 1.0}, {"latitude": None, "longitude": 1.0},
                {"latitude": [1], "longitude": 1.0}, {"latitude": {}, "longitude": 1.0}):
        err(base.run("coords.set", bad), "SCHEMA_INVALID")
    assert hashes(base) == h0


def test_1_재현_도_분_초_글은_이전에는_거절됐고_이제_십진_도로_받는다(base):
    r = ok(base.run("coords.set", {"latitude": "37°33'59.4\"N", "longitude": "126°58'40.8\"E"}))
    assert (r["latitude"], r["longitude"]) == SEOUL and r["changed"] is True


# ================================================================ 2. 형식표
LAT_OK = [
    ("37°33'59.4\"N", 37.5665), ("37 33 59.4 N", 37.5665), ("-37°33'59.4\"", -37.5665), ("37°33.99'N", 37.5665),                  # 요구 예시
    ("37º33′59.4″N", 37.5665), ("37˚33’59.4”N", 37.5665), ("37°33'59.4''N", 37.5665), ("37°33′59.4′′N", 37.5665), ("37°33’59.4’’N", 37.5665),   # 기호 변형
    ("37° 33' 59.4\" N", 37.5665), ("  37 33 59.4 N  ", 37.5665), ("37:33:59.4", 37.5665), ("37:33:59.4 N", 37.5665), ("37°33 59.4\"N", 37.5665),   # 공백·콜론·기호 일부 생략
    ("N 37 33 59.4", 37.5665), ("N37°33'59.4\"", 37.5665), ("n37 33 59.4", 37.5665), ("37 33 59.4 n", 37.5665), ("37°33'59.4\"s", -37.5665),     # 반구 앞·뒤·대소문자
    ("+37°33'59.4\"", 37.5665), ("−37°33'59.4\"", -37.5665),                                                                # 부호(유니코드 마이너스 포함)
    ("37.5665N", 37.5665), ("37.5665° N", 37.5665), ("37.5665°", 37.5665), ("37º", 37.0), ("37N", 37.0), ("37 33 N", exact(37, 33)),   # 도만·도 분
    ("0°0'0\"N", 0.0), ("0°0'0\"S", 0.0), ("-0°0'0\"", 0.0), ("90°N", 90.0), ("90°0'0\"S", -90.0), ("89°59'59.999999\"N", exact(89, 59, "59.999999")),
    ("00037°033'059.4\"N", 37.5665), ("37°33'59\"N", exact(37, 33, "59")), ("37°0'0.000001\"N", exact(37, 0, "0.000001")), ("37°33'59.4000000000000000\"N", 37.5665),
]
LON_OK = [
    ("126°58'40.6\"E", exact(126, 58, "40.6")), ("126 58 40.6 E", exact(126, 58, "40.6")), ("126°58'40.6\"W", -exact(126, 58, "40.6")), ("-126°58'40.6\"", -exact(126, 58, "40.6")),
    ("126°58.6767'E", 126.977945), ("180°E", 180.0), ("180°W", -180.0), ("180°0'0\"E", 180.0), ("-180°", -180.0), ("0°E", 0.0), ("0 0 0 W", 0.0),
    ("W 70 40 9.48", -70.6693), ("70°40'9.48\"W", -70.6693), ("179°59'59.999999\"E", exact(179, 59, "59.999999")),
]


@pytest.mark.parametrize("text, want", LAT_OK)
def test_2_위도_글은_십진_도로_읽는다(text, want):
    got = PC.parse_dms(text, "latitude")
    assert got == want and type(got) is float and str(got) != "-0.0"


@pytest.mark.parametrize("text, want", LON_OK)
def test_2_경도_글은_십진_도로_읽는다(text, want):
    got = PC.parse_dms(text, "longitude")
    assert got == want and type(got) is float and str(got) != "-0.0"


LAT_BAD = [
    ("", "값이 없다"), ("   ", "값이 없다"), ("N", "도 값이 없다"), ("°", "읽을 수 없다"), ("x", "반구 문자"), ("37°33'59.4\"E", "위도에 쓸 수 없다"), ("37 W", "위도에 쓸 수 없다"),   # 형식·반구
    ("-37°33'59.4\"S", "함께 쓸 수 없다"), ("+37 N", "함께 쓸 수 없다"), ("N -37", "함께 쓸 수 없다"), ("S+37", "함께 쓸 수 없다"),            # 부호와 반구
    ("N37°33'E", "앞뒤"), ("N37°S", "앞뒤"),
    ("37°60'N", "분은 60 미만"), ("37°33'60\"N", "초는 60 미만"), ("37 33 60 N", "초는 60 미만"), ("37°99'N", "분은 60 미만"), ("37°33'61.5\"", "초는 60 미만"),   # 분·초 범위
    ("90°0'1\"N", "90 도를 넘는다"), ("91°N", "90 도를 넘는다"), ("-90.0000001", None), ("90°0'0.000001\"S", "90 도를 넘는다"), ("100 N", "90 도를 넘는다"),
    ("37.5°33'N", "소수는 마지막"), ("37°33.5'59\"N", "소수는 마지막"), ("37.5 33 N", "소수는 마지막"),                                  # 소수 위치
    ("37°33\"N", "2번째 성분"), ("37'33'N", "1번째 성분"), ("37°33°N", "2번째 성분"), ("37°33'59.4'N", "3번째 성분"), ("37 33\" 59", "2번째 성분"),      # 기호 자리
    ("37°33'59.4\"12N", "3개를 넘는다"), ("37 33 59 12 N", "3개를 넘는다"),
    ("37,5N", "글자 ','"), ("37°-33'N", "글자 '-'"), ("37.N", "글자 '.'"), (".5N", "글자 '.'"), ("３７°N", "글자"), ("37°33'59.4\"N!", None), ("북위 37", None),   # 못 읽는 글자
    ("1e1N", "글자 'e'"), ("--37", None), ("37 N N", None), ("37°N°", None),
    ("1" * 63 + "N", "90 도를 넘는다"), ("1" * 65 + "N", "64자를 넘는다"), ("N" * 70, "64자를 넘는다"),
]


@pytest.mark.parametrize("text, why", LAT_BAD)
def test_2_잘못된_위도_글은_무엇이_틀렸는지_말하고_거절한다(text, why):
    if text == "-90.0000001":
        assert PC.plain_number_text(text)                                                                              # 숫자 글자는 도·분·초로 풀지 않는다(기존 숫자 검증이 범위를 본다)
        return
    with pytest.raises(ValueError) as ex:
        PC.parse_dms(text, "latitude")
    if why:
        assert why in str(ex.value), str(ex.value)
    assert str(ex.value).startswith("위도 ") or "글이" in str(ex.value)


def test_2_경도_글의_반구와_범위(base):
    for text, why in (("126°58'40.6\"N", "경도에 쓸 수 없다"), ("180°0'0.000001\"E", "180 도를 넘는다"), ("181 E", "180 도를 넘는다"), ("126°58'60\"E", "초는 60 미만"), ("-126°58'40.6\"W", "함께 쓸 수 없다")):
        with pytest.raises(ValueError) as ex:
            PC.parse_dms(text, "longitude")
        assert why in str(ex.value) and str(ex.value).startswith("경도 ")


def test_2_숫자_글자는_도_분_초로_풀지_않는다():
    for v in ("37.5665", " 37.5665 ", "-37", "1e1", "1_0", "nan", "inf", "+5", "5.", ".5"):
        assert PC.plain_number_text(v) and PC.deg_input("latitude")(v) == v                                            # 기존 숫자 검증(pydantic)에 그대로 맡긴다
    assert PC.deg_input("latitude")(37.5) == 37.5 and PC.deg_input("latitude")(None) is None and PC.deg_input("latitude")(True) is True
    assert not PC.plain_number_text("37 33 59.4") and not PC.plain_number_text("37.5N") and not PC.plain_number_text("N 37")


def test_2_환산_정밀도는_십진_정확_계산이고_십진_입력과_같은_실수가_된다():
    """도 + 분/60 + 초/3600 을 정확히 계산해 소수 12자리에서 반올림한다. 십진으로 정확히 떨어지는 글은 그 십진 숫자를 쓴 것과 같은 실수다(float 오차가 없다)."""
    rnd = random.Random(57)
    for _ in range(300):
        d, m = rnd.randrange(0, 90), rnd.randrange(0, 60)
        s = f"{rnd.randrange(0, 60)}.{rnd.randrange(0, 10 ** rnd.randrange(1, 7)):0{rnd.randrange(1, 7)}d}"
        s = s.rstrip(".")
        want = exact(d, m, s)
        assert PC.parse_dms(f"{d}°{m}'{s}\"N", "latitude") == want
        assert PC.parse_dms(f"{d} {m} {s} S", "latitude") == -want or want == 0.0
    for text, dec in (("37°33'59.4\"N", 37.5665), ("37°33'36\"N", 37.56), ("10°30'N", 10.5), ("126°58'40.8\"E", 126.978), ("45°15'36\"N", 45.26), ("0°0'0.36\"N", 0.0001)):
        assert PC.parse_dms(text, "latitude" if "E" not in text else "longitude") == dec                                 # 같은 숫자를 쓴 것과 같은 실수
    assert PC.parse_dms("37°33'59\"N", "latitude") == 37.566388888889                                                 # 반복 소수는 소수 12자리에서 반올림
    assert PC.parse_dms("0°0'0.000000001\"N", "latitude") == 0.0                                                      # 소수 12자리 아래는 0 (1e-9 초 = 2.8e-13 도)
    assert PC.parse_dms("0°0'0.0000006\"N", "latitude") == exact(0, 0, "0.0000006") == 1.67e-10        # 6e-7 초 = 1.6667e-10 도 -> 소수 12자리 반올림


def test_2_글_입력은_IFC_백만분초_목록과_왕복한다():
    """입력 글의 초가 소수 6자리 이하이면 IFC 백만분초 정수 목록이 입력을 그대로 담는다(deg_to_dms -> dms_to_deg 왕복이 허용 오차 안)."""
    rnd = random.Random(58)
    for _ in range(200):
        d, m, s, u = rnd.randrange(0, 90), rnd.randrange(0, 60), rnd.randrange(0, 60), rnd.randrange(0, 10 ** 6)
        deg = PC.parse_dms(f"{d}°{m}'{s}.{u:06d}\"N", "latitude")
        lst = PC.deg_to_dms(deg)
        assert lst == ([d, m, s, u] if (d or m or s or u) else [0, 0, 0, 0]) or (d == 0 and lst[0] == 0)
        assert abs(PC.dms_to_deg(lst, 90) - deg) <= PC.LATLON_TOL
    assert PC.deg_to_dms(PC.parse_dms("37°33'59.4\"N", "latitude")) == [37, 33, 59, 400000]


# ================================================================ 3. 명령
def test_3_도_분_초_입력은_십진_입력과_같은_저장_값과_해시다(base):
    ok(base.run("coords.set", {"latitude": SEOUL[0], "longitude": SEOUL[1]}))
    h_dec, row_dec = hashes(base), json.dumps(params(base, PC.ID), sort_keys=True)
    ok(base.run("coords.set", {"reset": True}))
    assert hashes(base) != h_dec
    for lat, lon in (("37°33'59.4\"N", "126°58'40.8\"E"), ("37 33 59.4 N", "126 58 40.8 E"), ("37°33.99'N", "126°58.68'E"), ("N 37°33'59.4\"", "E 126°58'40.8\""),
                     ("37.5665N", "126.978E"), ("37°33'59.4\"N", 126.978), (37.5665, "126°58'40.8\"E")):
        ok(base.run("coords.set", {"reset": True}))
        r = ok(base.run("coords.set", {"latitude": lat, "longitude": lon}))
        assert (r["latitude"], r["longitude"]) == SEOUL and json.dumps(params(base, PC.ID), sort_keys=True) == row_dec and hashes(base) == h_dec
        assert ok(base.run("coords.get", {}))["latitude"] == SEOUL[0]                                                    # 출력은 십진 도 그대로
    ok(base.run("coords.set", {"reset": True}))
    r = ok(base.run("coords.set", {"latitude": "33°52'7.68\"S", "longitude": "70°40'9.48\"W"}))
    assert (r["latitude"], r["longitude"]) == SOUTH_WEST                                                                # 남위·서경


def test_3_잘못된_글은_스키마_오류로_거절하고_아무것도_바꾸지_않는다(base):
    ok(base.run("coords.set", {"east": 5000.0, "latitude": 10.0, "longitude": 20.0}))
    h0, rows0 = hashes(base), json.dumps(params(base, PC.ID), sort_keys=True)
    for bad, why in (({"latitude": "37°60'N", "longitude": 1.0}, "분은 60 미만"), ({"latitude": 1.0, "longitude": "126°58'40.8\"N"}, "경도에 쓸 수 없다"),
                     ({"east": 1.0, "latitude": "37°33'59.4\"E", "longitude": 1.0}, "위도에 쓸 수 없다"), ({"latitude": "-37 S", "longitude": 1.0}, "함께 쓸 수 없다"),
                     ({"latitude": "91°N", "longitude": 1.0}, "90 도를 넘는다"), ({"longitude": "180°0'1\"E"}, "180 도를 넘는다"), ({"latitude": "x", "longitude": 1.0}, "반구 문자")):
        e = err(base.run("coords.set", bad), "SCHEMA_INVALID")
        assert why in json.dumps(e, ensure_ascii=False), e
        assert hashes(base) == h0 and json.dumps(params(base, PC.ID), sort_keys=True) == rows0                          # 아무것도 바꾸지 않았다(east 도 그대로)
    e = err(base.run("coords.set", {"latitude": "37°60'N", "longitude": 1.0}), "SCHEMA_INVALID")
    assert "latitude" in json.dumps(e, ensure_ascii=False)                                                              # 어느 인자인지 알린다


def test_3_dry_run_과_한쪽만_바꾸기와_실행_취소(base):
    h0 = hashes(base)
    r = base.run("coords.set", {"latitude": "37°33'59.4\"N", "longitude": "126°58'40.8\"E"}, dry_run=True)
    assert r["ok"] and hashes(base) == h0
    ok(base.run("coords.set", {"latitude": "37°33'59.4\"N", "longitude": "126°58'40.8\"E"}))
    h1 = hashes(base)
    r = ok(base.run("coords.set", {"latitude": "35°0'0\"N"}))                                                          # 하나만 바꾼다(이미 위치가 있다)
    assert (r["latitude"], r["longitude"]) == (35.0, SEOUL[1])
    r = ok(base.run("coords.set", {"longitude": "129°E"}))
    assert (r["latitude"], r["longitude"]) == (35.0, 129.0)
    ok(base.run("history.undo", {}))
    ok(base.run("history.undo", {}))
    assert hashes(base) == h1                                                                                           # 한 번에 한 단위
    ok(base.run("coords.set", {"clear_location": True}))
    e = err(base.run("coords.set", {"latitude": "37°33'59.4\"N"}))                                                      # 위치가 없으면 하나만 정할 수 없다(이전 규칙 그대로)
    assert e["path"] == "/longitude"
    same = ok(base.run("coords.set", {"latitude": "37°33'59.4\"N", "longitude": "126°58'40.8\"E"}))
    again = ok(base.run("coords.set", {"latitude": 37.5665, "longitude": "126°58'40.8\"E"}))
    assert same["changed"] is True and again["changed"] is False                                                        # 같은 값이면 쓰지 않는다


def test_3_CLI_인자와_JSON_스키마가_글을_받는다(base):
    from dobim_core import cli, registry
    kv = cli._parse_kv(["latitude=37°33'59.4\"N", "longitude=126°58'40.8\"E"], "coords.set")
    assert kv == {"latitude": "37°33'59.4\"N", "longitude": "126°58'40.8\"E"}                                           # 따옴표 글은 JSON 이 아니라 글로 남는다
    assert cli._parse_kv(["latitude=37.5665", "longitude=126.978"], "coords.set") == {"latitude": 37.5665, "longitude": 126.978}
    assert ok(base.run("coords.set", kv))["latitude"] == SEOUL[0]
    props = registry.load()["coords.set"].args_model.model_json_schema()["properties"]
    for k, lim in (("latitude", 90.0), ("longitude", 180.0)):
        subs = props[k]["anyOf"]
        assert {"type": "number", "minimum": -lim, "maximum": lim} in subs and any(x.get("type") == "string" for x in subs) and {"type": "null"} in subs   # 숫자(범위)·글·null
        assert "도·분·초" in props[k]["description"]
    assert cli._types_of(props["latitude"]) >= {"number", "string"}


def test_3_예시와_요약이_도_분_초_입력을_알린다():
    from dobim_core import registry
    c = registry.load()["coords.set"]
    assert any(isinstance(e.get("latitude"), str) for e in c.examples) and "도·분·초" in c.summary
    for e in c.examples:
        c.args_model.model_validate(e)                                                                                  # 모든 예시가 검증을 통과한다


# ================================================================ 4. IFC 왕복
def test_4_도_분_초_입력의_IFC_는_십진_입력과_같은_바이트고_백만분초_목록으로_실린다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        set_ll(b, *SEOUL)
        out = b.export("a0.ifc")
        h0 = hs_main(b)
        ok(b.run("coords.set", {"reset": True}))
        ok(b.run("coords.set", {"latitude": "37°33'59.4\"N", "longitude": "126°58'40.8\"E"}))
        assert hs_main(b) == h0 and b.export("a1.ifc").read_bytes() == out.read_bytes()                                  # 숫자로 입력한 경로의 IFC 바이트와 같다
        f, s = site_of(tmp_path / "a1.ifc")
        assert (list(s.RefLatitude), list(s.RefLongitude)) == SEOUL_DMS and _ifc_errors(f) == []
        ok(b.run("coords.set", {"reset": True}))
        ok(b.run("coords.set", {"latitude": "33°52'7.68\"S", "longitude": "70°40'9.48\"W"}))
        f2, s2 = site_of(b.export("a2.ifc"))
        assert list(s2.RefLatitude) == [-33, -52, -7, -680000] and list(s2.RefLongitude) == [-70, -40, -9, -480000] and _ifc_errors(f2) == []
    finally:
        b.close()


def test_4_내보낸_IFC_를_가져오면_같은_위치이고_coords_georef_가_도_분_초_목록을_읽는다(tmp_path):
    b = mk_authored(tmp_path)
    try:
        ok(b.run("coords.set", {"latitude": "37°33'59.4\"N", "longitude": "126°58'40.6\"E"}))
        want = (37.5665, PC.parse_dms("126°58'40.6\"E", "longitude"))
        out = b.export("a0.ifc")
        r = b.import_ifc("a0.ifc", FP)
        assert r["ok"] and not r["result"]["warnings"], r
        g = ok(b.run("coords.get", {}, project=FP))
        assert (g["latitude"], g["longitude"]) == want and {k: v for k, v in b.hashes(FP).items() if k != "rev"} == hs_main(b)
        assert b.export("a1.ifc", FP).read_bytes() == out.read_bytes()
        gg = ok(b.run("coords.georef", {}, project=FP))
        assert gg["site"]["latitude"]["raw"] == [37, 33, 59, 400000] and gg["site"]["longitude"]["raw"] == [126, 58, 40, 600000]
        assert gg["site"]["longitude"]["deg"] == pytest.approx(want[1], abs=PC.LATLON_TOL)
        import ifcopenshell
        assert _ifc_errors(ifcopenshell.open(str(out))) == []
    finally:
        b.close()


# ================================================================ 5. 회전 기준점: 재현·하위호환
def rot(p, a, deg):
    """점 p 를 점 a 둘레로 deg 도(반시계) 돌린다(시험용 독립 계산)."""
    c, s = cos(radians(deg)), sin(radians(deg))
    dx, dy = p[0] - a[0], p[1] - a[1]
    return (a[0] + dx * c - dy * s, a[1] + dx * s + dy * c)


def lk(s, path="a.dxf", **kw):
    return ok(s.run("cad.link", {"view": V, "path": path, **kw}))


def seg(its, layer="CAD-WALL", k=0):
    return lines(its, layer)[k]


def noid(its):
    """링크 id 칸(두 번째)을 뺀 항목: 다른 링크의 같은 그림을 비교한다."""
    return [it[:1] + it[2:] for it in its]


def test_5_재현_pivot_이_없으면_회전은_맞춰진_기준점_둘레이고_저장_키와_응답이_이전과_같다(vb):
    a = link(vb, "r.dxf", rich(), rotation=90)["id"]
    assert set(params(vb, a)) == OLD_KEYS | {"rotation"} and "pivot" not in params(vb, a)
    its = items(vb, a)
    assert seg(its) == (0.0, 0.0, 0.0, 6000.0) and [it for it in its if it[0] == "text"][0][4:6] == (-100.0, 100.0)    # 112 의 값 그대로(도면 원점 둘레)
    c = lk(vb, "r.dxf", align="center", rotation=90)["id"]
    assert seg(items(vb, c)) == pytest.approx((1500.0, -3000.0, 1500.0, 3000.0), abs=1e-3)                              # center: 범위 중심 둘레
    r = ok(vb.run("cad.set", {"id": a, "offset": [10, 20]}))
    assert "pivot" not in r
    row = {x["id"]: x for x in ok(vb.run("cad.list", {}))["items"]}[a]
    assert set(row) == {"id", "name", "view", "path", "unit", "align", "layers", "rev", "status", "prims", "offset", "rotation", "extents_mm"}   # 새 키(pivot·pivot_view)가 없다
    assert "pivot" not in lk(vb, "r.dxf", rotation=15)


def test_5_재현_회전_없는_링크에_기준점은_뜻이_없어_거절한다(vb):
    put(vb, "a.dxf", rich())
    h0 = hashes(vb)
    e = err(vb.run("cad.link", {"view": V, "path": "a.dxf", "pivot": "center"}))
    assert e["path"] == "/pivot" and "회전" in e["message"] and hashes(vb) == h0
    err(vb.run("cad.link", {"view": V, "path": "a.dxf", "pivot": [10, 20], "rotation": 360}))                         # 360 도는 0 도(키 없음)
    ok(vb.run("cad.link", {"view": V, "path": "a.dxf", "pivot": "auto"}))                                                # auto 는 생략과 같아 회전이 없어도 된다
    ok(vb.run("cad.link", {"view": V, "path": "a.dxf", "pivot": "auto", "rotation": 30}))


# ================================================================ 6. 기준점 규칙
def test_6_origin_은_도면_원점_둘레고_internal_과_shared_의_기본과_같은_결과다(vb):
    src = dxf(LINE("A", (0, 0), (6000, 0)), LINE("A", (1000, 1000), (1000, 3000)), TEXT("A", (100, 100), 250, "T", 10), header=MM)
    put(vb, "o.dxf", src)
    base_ = lk(vb, "o.dxf", rotation=33, name="b")
    o = lk(vb, "o.dxf", rotation=33, pivot="origin", name="o")
    assert o["pivot"] == "origin" and params(vb, o["id"])["pivot"] == "origin" and noid(items(vb, o["id"])) == noid(items(vb, base_["id"]))   # 기본과 같은 계산(튜플 같음)
    ok(vb.run("coords.set", {"east": 1000.0, "north": 2000.0, "north_angle": 25.0}))
    sh = lk(vb, "o.dxf", align="shared", rotation=40, offset=[10, -20], name="s")["id"]
    sho = lk(vb, "o.dxf", align="shared", rotation=40, offset=[10, -20], pivot="origin", name="so")["id"]
    assert noid(items(vb, sho)) == noid(items(vb, sh))
    c = lk(vb, "o.dxf", align="center", rotation=90, name="c")["id"]
    co = lk(vb, "o.dxf", align="center", rotation=90, pivot="origin", name="co")["id"]                                   # center 맞춤에서 origin 은 범위 중심이 아니라 도면 원점이다
    plain = items(vb, lk(vb, "o.dxf", align="center", name="p")["id"])
    ox, oy = -3000.0, -1500.0                                                                                          # 범위 (0,0)-(6000,3000) 의 중심(3000,1500)을 원점에 놓으면 도면 원점은 (-3000,-1500)
    p0, p1 = seg(plain, "CAD-A"), seg(items(vb, co), "CAD-A")
    assert (p1[0], p1[1]) == pytest.approx(rot((p0[0], p0[1]), (ox, oy), 90), abs=1e-3) and (p1[2], p1[3]) == pytest.approx(rot((p0[2], p0[3]), (ox, oy), 90), abs=1e-3)
    assert seg(items(vb, c), "CAD-A") != seg(items(vb, co), "CAD-A")


def test_6_center_는_원본_전체_범위의_중심_둘레이고_보일_층과_무관하다(vb):
    put(vb, "c.dxf", rich())
    cen = lk(vb, "c.dxf", rotation=90, pivot="center", name="c")["id"]                                                   # internal 맞춤: 도면 좌표 (3000, 1500) 둘레
    plain = lk(vb, "c.dxf", name="p")["id"]
    a, b = seg(items(vb, plain))[:2], seg(items(vb, plain))[2:]
    got = seg(items(vb, cen))
    assert (got[0], got[1]) == pytest.approx(rot(a, (3000.0, 1500.0), 90), abs=1e-3) and (got[2], got[3]) == pytest.approx(rot(b, (3000.0, 1500.0), 90), abs=1e-3)
    only = lk(vb, "c.dxf", rotation=90, pivot="center", layers=["COL"], name="l")["id"]                                  # 층을 COL 만 골라도 중심은 같다
    assert [it for it in items(vb, only) if it[0] == "circle"][0][5:7] == pytest.approx(rot((2000.0, 1500.0), (3000.0, 1500.0), 90), abs=1e-3)
    ca = lk(vb, "c.dxf", align="center", rotation=90, pivot="center", name="ca")["id"]                                   # center 맞춤에서는 기본(auto)과 같다
    cb = lk(vb, "c.dxf", align="center", rotation=90, name="cb")["id"]
    assert noid(items(vb, ca)) == noid(items(vb, cb))
    row = {x["id"]: x for x in ok(vb.run("cad.list", {}))["items"]}[cen]
    assert row["pivot"] == "center" and row["pivot_view"] == [3000.0, 1500.0]                                            # 회전해도 움직이지 않는 점(뷰 좌표)


def test_6_점_기준점은_원본_도면_좌표이고_맞춤_단위_오프셋과_함께_도면_점에_붙어_있다(vb):
    src = dxf(LINE("A", (0, 0), (6000, 0)), LINE("A", (0, 0), (0, 2000)), header=MM)
    put(vb, "p.dxf", src)
    p = lk(vb, "p.dxf", rotation=90, pivot=[1000, 0], name="p")
    assert p["pivot"] == [1000.0, 0.0]
    got = lines(items(vb, p["id"]), "CAD-A")
    assert got[0] == pytest.approx((*rot((0, 0), (1000, 0), 90), *rot((6000, 0), (1000, 0), 90)), abs=1e-3) and got[0][:2] == pytest.approx((1000.0, -1000.0), abs=1e-3)
    assert got[1] == pytest.approx((*rot((0, 0), (1000, 0), 90), *rot((0, 2000), (1000, 0), 90)), abs=1e-3)
    # 맞춤 center: 점은 여전히 원본 도면 좌표 (1000, 0) 이 놓인 자리다(범위 중심 (3000, 1000) 을 뷰 원점에 놓은 뒤)
    c = lk(vb, "p.dxf", align="center", rotation=90, pivot=[1000, 0], name="c")["id"]
    plain = lines(items(vb, lk(vb, "p.dxf", align="center", name="cp")["id"]), "CAD-A")
    anchor = (1000.0 - 3000.0, 0.0 - 1000.0)
    assert lines(items(vb, c), "CAD-A")[0] == pytest.approx((*rot(plain[0][:2], anchor, 90), *rot(plain[0][2:], anchor, 90)), abs=1e-3)
    # 오프셋은 마지막에 더한다(돌리지 않는다)
    o = lk(vb, "p.dxf", rotation=90, pivot=[1000, 0], offset=[100, 200], name="o")["id"]
    assert lines(items(vb, o), "CAD-A")[0] == pytest.approx(tuple(v + d for v, d in zip(got[0], (100, 200, 100, 200))), abs=1e-3)
    row = {x["id"]: x for x in ok(vb.run("cad.list", {}))["items"]}[o]
    assert row["pivot"] == [1000.0, 0.0] and row["pivot_view"] == pytest.approx([1100.0, 200.0], abs=1e-3)
    # 단위: 점은 파일 단위(단위 환산 전)다 — 인치 도면의 (10, 0) 은 254 mm
    put(vb, "i.dxf", dxf(LINE("A", (0, 0), (20, 0)), header=[("$INSUNITS", 70, 1)]))
    i = lk(vb, "i.dxf", rotation=180, pivot=[10, 0], name="i")["id"]
    assert lines(items(vb, i), "CAD-A")[0] == pytest.approx((508.0, 0.0, 0.0, 0.0), abs=1e-3)
    ok(vb.run("cad.set", {"id": i, "unit": "cm"}))                                                                       # 단위를 바꿔도 점은 도면 위의 같은 점(10 cm 의 자리)
    assert lines(items(vb, i), "CAD-A")[0] == pytest.approx((200.0, 0.0, 0.0, 0.0), abs=1e-3)


@pytest.mark.parametrize("angle", [0.0, 30.0, -45.0])
def test_6_shared_맞춤의_점_기준점은_공유_좌표로_놓인_도면_점이다(vb, angle):
    ok(vb.run("coords.set", {"east": 1000.0, "north": 2000.0, "north_angle": angle}))
    src = dxf(LINE("A", (1000, 2000), (2000, 2500)), TEXT("A", (1500, 2100), 250, "N", 20), header=MM)
    plain = lk(vb, "s.dxf", align="shared", name="p") if put(vb, "s.dxf", src) else None
    placed = lk(vb, "s.dxf", align="shared", rotation=40, pivot=[1500, 2100], offset=[10, -20], name="q")["id"]
    eff = PC.effective(vb.eng.st.el[PC.ID]["params"])
    anchor = PC.to_internal(eff, 1500.0, 2100.0)[:2]                                                                     # 공유 좌표 (1500, 2100) 가 내부 좌표로 놓인 자리
    p0, p1 = items(vb, plain["id"]), items(vb, placed)
    a, b = seg(p0, "CAD-A")[:2], seg(p0, "CAD-A")[2:]
    want = [(q[0] + 10, q[1] - 20) for q in (rot(a, anchor, 40), rot(b, anchor, 40))]
    got = seg(p1, "CAD-A")
    assert (got[0], got[1]) == pytest.approx(want[0], abs=0.01) and (got[2], got[3]) == pytest.approx(want[1], abs=0.01)
    t0, t1 = next(it for it in p0 if it[0] == "text"), next(it for it in p1 if it[0] == "text")
    assert t1[9] == pytest.approx((t0[9] + 40.0) % 360.0, abs=1e-3)                                                      # 글 회전각은 기준점과 무관하게 회전을 더한다


def test_6_변환_순서는_원본_맞춤_회전_기준점_오프셋이다(vb):
    a = link(vb, "l.dxf", dxf(LINE("A", (0, 0), (6000, 0)), header=MM), align="center", rotation=90, pivot="origin", offset=[100, 200])["id"]
    # 중심 (3000, 0) 을 원점에 놓으면 선은 (-3000,0)~(3000,0), 도면 원점은 (-3000, 0). 그 둘레로 90 도: (-3000, 0)~(-3000, 6000), 마지막에 오프셋
    assert seg(items(vb, a), "CAD-A") == pytest.approx((-3000.0 + 100, 0.0 + 200, -3000.0 + 100, 6000.0 + 200), abs=1e-3)
    b = lk(vb, "l.dxf", align="center", rotation=90, pivot=[6000, 0], offset=[100, 200])["id"]                          # 원본 (6000, 0) = 맞춘 뒤 (3000, 0) 둘레
    assert seg(items(vb, b), "CAD-A") == pytest.approx((3000.0 + 100, -6000.0 + 200, 3000.0 + 100, 0.0 + 200), abs=1e-3)


def test_6_글_회전각은_기준점이_달라도_같다_기준점_위의_점은_움직이지_않는다(vb):
    src = dxf(LINE("A", (0, 0), (6000, 0)), TEXT("A", (500, 500), 250, "T", 15), header=MM)
    put(vb, "t.dxf", src)
    angs = {k: next(it for it in items(vb, lk(vb, "t.dxf", rotation=70, **kw, name=k)["id"]) if it[0] == "text")[9] for k, kw in
            (("a", {}), ("b", {"pivot": "center"}), ("c", {"pivot": [123, -45]}))}
    assert set(angs.values()) == {85.0}
    f = lk(vb, "t.dxf", rotation=70, pivot=[2000, 0], name="f")["id"]                                                    # 선 위의 점 (2000, 0) 은 제자리
    x0, y0, x1, y1 = seg(items(vb, f), "CAD-A")
    assert (x0, y0) == pytest.approx(rot((0, 0), (2000, 0), 70), abs=1e-3) and (x1, y1) == pytest.approx(rot((6000, 0), (2000, 0), 70), abs=1e-3)
    assert {x["id"]: x for x in ok(vb.run("cad.list", {}))["items"]}[f]["pivot_view"] == [2000.0, 0.0]


def test_6_저장_형식은_정규형이다(vb):
    put(vb, "a.dxf", rich())
    z = lk(vb, rotation=10, pivot="auto")
    assert "pivot" not in z and "pivot" not in params(vb, z["id"])                                                      # auto 는 키를 두지 않는다
    a = lk(vb, rotation=10, pivot=[0, 0])["id"]
    assert params(vb, a)["pivot"] == "origin"                                                                           # [0, 0] 은 origin 으로(같은 점의 두 표기를 하나로)
    b = lk(vb, rotation=10, pivot=[-0.0, 1234.5678901])["id"]
    assert params(vb, b)["pivot"] == [0.0, 1234.56789] and "-0.0" not in json.dumps(params(vb, b))                       # 소수 6자리·-0.0 은 0.0
    c = lk(vb, rotation=10, pivot=[1e-7, 0])["id"]
    assert params(vb, c)["pivot"] == "origin"                                                                           # 반올림해 [0, 0] 이면 origin
    d = lk(vb, rotation=10, pivot=[5, 7])["id"]
    assert params(vb, d)["pivot"] == [5.0, 7.0] and type(params(vb, d)["pivot"][0]) is float
    assert lk(vb, rotation=10, pivot="center")["pivot"] == "center"
    for bad in ("x", "", "AUTO", "Origin", [1], [1, 2, 3], ["a", 1], [1e13, 0], [0, -1e13], {"x": 1}, 5, True, [[1, 2], [3, 4]]):
        err(vb.run("cad.link", {"view": V, "path": "a.dxf", "rotation": 10, "pivot": bad}), "SCHEMA_INVALID")
    err(vb.run("cad.link", {"view": V, "path": "a.dxf", "rotation": 10, "pivot": [float("nan"), 0]}), "SCHEMA_INVALID")
    err(vb.run("cad.link", {"view": V, "path": "a.dxf", "rotation": 10, "pivot": None}), "SCHEMA_INVALID")             # null 은 허용하지 않는다(생략하면 기본)


def test_6_링크_정의_검사는_pivot_의_정규형을_본다():
    good = {"name": "a", "view": "8" * 22, "path": "a.dxf", "sha256": "a" * 64, "bytes": 10, "unit": "mm", "align": "center", "rev": 1, "rotation": 12.5}
    for ok_ in ("origin", "center", [1.5, 0], [0, -2], [1e12, -1e12], [1, 2.5]):
        assert CL.params_error({**good, "pivot": ok_}) is None, ok_
    assert CL.params_error({**good, "offset": [1, 2], "pivot": [3, 4], "clip": True, "layers": ["A"]}) is None
    for bad in ("auto", "", "Origin", "x", [0, 0], [0.0, -0.0], [1], [1, 2, 3], ["a", 1], [True, 1], [1e13, 0], [float("nan"), 0], (1, 2), {"x": 1}, 5, True, None, [10 ** 400, 0], [[1, 2], [3, 4]]):
        assert CL.params_error({**good, "pivot": bad}) is not None, bad
    no_rot = {k: v for k, v in good.items() if k != "rotation"}
    assert CL.params_error({**no_rot, "pivot": "center"}) is not None                                                  # 회전이 없으면 키를 두지 않는다
    assert CL.params_error(no_rot) is None and CL.params_error({**good, "extra": 1}) is not None


def test_6_범위_검사는_기준점이_돌려_멀리_보내는_도면도_거절한다(vb):
    put(vb, "a.dxf", dxf(LINE("A", (0, 0), (6000, 0)), header=MM))
    h0 = hashes(vb)
    e = err(vb.run("cad.link", {"view": V, "path": "a.dxf", "rotation": 90, "pivot": [1e11, 0]}))                        # 기준점이 멀리 있으면 돌린 도면이 뷰 상한 밖이다
    assert e["path"] == "/pivot" and "상한" in e["message"] and hashes(vb) == h0
    a = lk(vb, rotation=90, pivot=[3000, 0])["id"]
    e = err(vb.run("cad.set", {"id": a, "pivot": [1e10, 0]}))
    assert e["path"] == "/pivot" and params(vb, a)["pivot"] == [3000.0, 0.0]                                            # 거절하면 링크는 그대로


# ================================================================ 7. 편집·상태
def test_7_cad_set_은_기준점을_바꾸고_지운다_주지_않으면_그대로다(vb):
    a = link(vb, "a.dxf", rich(), rotation=30)["id"]
    w0 = items(vb, a)
    r = ok(vb.run("cad.set", {"id": a, "pivot": "center"}))
    assert r["pivot"] == "center" and params(vb, a)["pivot"] == "center" and items(vb, a) != w0
    r = ok(vb.run("cad.set", {"id": a, "rotation": 45}))                                                                 # 회전만 바꾸면 기준점은 그대로
    assert r["pivot"] == "center" and params(vb, a)["rotation"] == 45.0
    ok(vb.run("cad.set", {"id": a, "offset": [5, 6], "align": "center"}))
    assert params(vb, a)["pivot"] == "center" and params(vb, a)["align"] == "center"
    r = ok(vb.run("cad.set", {"id": a, "pivot": [10, 20]}))
    assert r["pivot"] == [10.0, 20.0]
    r = ok(vb.run("cad.set", {"id": a, "pivot": "auto"}))                                                                # auto: 맞춤 기준점으로 되돌린다
    assert "pivot" not in r and "pivot" not in params(vb, a)
    ok(vb.run("cad.set", {"id": a, "pivot": "origin", "offset": [0, 0], "align": "internal", "rotation": 30}))
    assert params(vb, a)["pivot"] == "origin"
    ok(vb.run("cad.set", {"id": a, "rotation": 0}))                                                                      # 회전을 없애면 기준점도 없어진다(정규형)
    assert "pivot" not in params(vb, a) and "rotation" not in params(vb, a) and set(params(vb, a)) == OLD_KEYS
    assert noid(items(vb, a)) == noid(items(vb, lk(vb, "a.dxf", name="plain")["id"])) and noid(items(vb, a)) != noid(w0)   # 회전 없는 링크와 같은 그림


def test_7_회전이_없는데_기준점을_주면_거절하고_아무것도_바꾸지_않는다(vb):
    a = link(vb, text=rich())["id"]
    h0 = hashes(vb)
    for args in ({"pivot": "center"}, {"pivot": [1, 2]}, {"pivot": "origin", "rotation": 0}, {"pivot": "center", "rotation": 360}):
        e = err(vb.run("cad.set", {"id": a, **args}))
        assert e["path"] == "/pivot" and hashes(vb) == h0, args
    b = link(vb, "a.dxf", None, rotation=20, pivot="center")["id"]
    h1 = hashes(vb)
    err(vb.run("cad.set", {"id": b, "pivot": "origin", "rotation": 0}))                                                  # 회전을 없애면서 기준점을 주는 것도 거절
    assert hashes(vb) == h1 and params(vb, b)["pivot"] == "center" and params(vb, b)["rotation"] == 20.0
    ok(vb.run("cad.set", {"id": b, "pivot": "auto", "rotation": 0}))                                                     # 둘 다 없애는 것은 된다
    assert set(params(vb, b)) == OLD_KEYS
    ok(vb.run("cad.set", {"id": a, "pivot": "auto"}))                                                                    # 기준점이 없는 링크에 auto 는 아무 일도 아니다
    err(vb.run("cad.set", {"id": a, "pivot": "x"}), "SCHEMA_INVALID")
    err(vb.run("cad.set", {"id": a, "pivot": None}), "SCHEMA_INVALID")


def test_7_cad_list_는_기준점이_있는_링크만_pivot_과_pivot_view_를_낸다(vb):
    put(vb, "a.dxf", rich())
    a = lk(vb, name="plain")["id"]
    b = lk(vb, rotation=90, name="rot")["id"]
    c = lk(vb, rotation=90, pivot=[1000, 0], offset=[5, 6], name="piv")["id"]
    d = lk(vb, rotation=90, pivot="center", align="center", name="cen")["id"]
    env = vb.run("cad.list", {})
    rows = {x["id"]: x for x in ok(env)["items"]}
    assert "pivot" not in rows[a] and "pivot" not in rows[b] and "pivot_view" not in rows[b]
    assert rows[c]["pivot"] == [1000.0, 0.0] and rows[c]["pivot_view"] == pytest.approx([1005.0, 6.0], abs=1e-3)
    assert rows[d]["pivot"] == "center" and rows[d]["pivot_view"] == [0.0, 0.0]
    assert len(json.dumps(env, ensure_ascii=False).encode()) < 6000


def test_7_cad_reload_는_기준점을_그대로_두고_center_는_새_파일의_중심을_따른다(vb):
    a = link(vb, "a.dxf", dxf(LINE("A", (0, 0), (6000, 0)), header=MM), rotation=90, pivot="center")["id"]
    b = lk(vb, rotation=90, pivot=[3000, 0], name="b")["id"]
    assert seg(items(vb, a), "CAD-A") == pytest.approx((3000.0, -3000.0, 3000.0, 3000.0), abs=1e-3) and noid(items(vb, a)) == noid(items(vb, b))
    put(vb, "a.dxf", dxf(LINE("A", (0, 0), (2000, 0)), header=MM))
    ok(vb.run("cad.reload", {"id": a}))
    ok(vb.run("cad.reload", {"id": b}))
    assert params(vb, a)["pivot"] == "center" and params(vb, b)["pivot"] == [3000.0, 0.0]
    assert seg(items(vb, a), "CAD-A") == pytest.approx((1000.0, -1000.0, 1000.0, 1000.0), abs=1e-3)                    # center: 새 범위 중심 (1000, 0)
    assert seg(items(vb, b), "CAD-A") == pytest.approx((3000.0, -3000.0, 3000.0, -1000.0), abs=1e-3)                    # 점: 같은 도면 좌표 (3000, 0)
    s2 = reopen(vb)
    try:
        assert params(s2, a)["pivot"] == "center" and params(s2, b)["pivot"] == [3000.0, 0.0]
    finally:
        s2.close()


def test_7_실행_취소_다시_하기_dry_run_은_한_단위다(vb):
    a = link(vb, text=rich(), rotation=30, offset=[5, 6])["id"]
    h0, w0 = hashes(vb), items(vb, a)
    ok(vb.run("cad.set", {"id": a, "pivot": [1000, 1000]}))
    h1, w1 = hashes(vb), items(vb, a)
    assert h1 != h0 and w1 != w0
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and items(vb, a) == w0 and "pivot" not in params(vb, a)                                       # 한 번의 실행 취소
    ok(vb.run("history.redo", {}))
    assert hashes(vb) == h1 and items(vb, a) == w1
    r = vb.run("cad.set", {"id": a, "pivot": "center"}, dry_run=True)
    assert r["ok"] and r["result"]["pivot"] == "center" and hashes(vb) == h1
    r = vb.run("cad.link", {"view": V, "path": "a.dxf", "rotation": 10, "pivot": "origin"}, dry_run=True)
    assert r["ok"] and hashes(vb) == h1
    n = link(vb, "a.dxf", None, rotation=10, pivot=[1, 2])["id"]
    ok(vb.run("history.undo", {}))
    ok(vb.run("history.redo", {}))
    assert params(vb, n)["pivot"] == [1.0, 2.0]                                                                          # 다시 하기가 같은 링크를 만든다


def test_7_무작위_편집_뒤에도_증분_그래프는_기준_그래프와_같다(vb):
    a = link(vb, text=rich())["id"]
    rnd = random.Random(57)
    n_ok = 0
    for _ in range(40):
        args = {"id": a}
        for k, gen in (("align", lambda: rnd.choice(["internal", "center"])), ("offset", lambda: [rnd.choice([0, 100, -250.5]), rnd.choice([0, 7])]),
                       ("rotation", lambda: rnd.choice([0, 15, 90, 359.5])), ("unit", lambda: rnd.choice(["mm", "cm", "in"])),
                       ("pivot", lambda: rnd.choice(["auto", "origin", "center", [1000, 500], [-30, 4.5]]))):
            if rnd.random() < 0.5:
                args[k] = gen()
        if len(args) == 1:
            args["pivot"] = rnd.choice(["origin", "center", "auto"])
        r = vb.run("cad.set", args)
        if not r["ok"]:
            assert r["error"]["code"] == "CONSTRAINT"                                                                     # 범위를 넘거나 회전이 없는데 기준점을 줬다(상태는 그대로)
            continue
        n_ok += 1
        vb.eng.sync()
        assert vb.eng.g.q(DR.cad_items, a) == ref(vb).q(DR.cad_items, a) and list(vb.eng.g.q(DR.view_drafts, V)) == items(vb, a)
        p = params(vb, a)
        assert ("pivot" in p) <= ("rotation" in p)                                                                        # 정규형: 기준점은 회전이 있을 때만
    assert n_ok > 10


# ================================================================ 8. 출력·복사·저장·IFC
def _premade(m_pivot, off):
    """링크(회전 90, 기준점 (1000, 0), 오프셋)를 좌표에 미리 적용한 같은 도면."""
    def m(x, y):
        q = rot((x, y), m_pivot, 90)
        return (q[0] + off[0], q[1] + off[1])
    ln = [m(0, 0), m(6000, 0)]
    rect = [m(0, 0), m(4000, 0), m(4000, 3000), m(0, 3000)]
    return dxf(LINE("A", ln[0], ln[1]), LWP("A", rect, closed=True), CIRCLE("A", m(2000, 1500), 150), TEXT("A", m(100, 100), 250, "T", 90), header=MM)


def test_8_SVG_는_미리_변환한_도면과_같은_바이트고_explode_도_같은_좌표다(vb):
    src = dxf(LINE("A", (0, 0), (6000, 0)), LWP("A", [(0, 0), (4000, 0), (4000, 3000), (0, 3000)], closed=True), CIRCLE("A", (2000, 1500), 150), TEXT("A", (100, 100), 250, "T"), header=MM)
    put(vb, "x.dxf", src)
    rid = lk(vb, "x.dxf", rotation=90, pivot=[1000, 0], offset=[10, 20], name="x")["id"]
    _, svg1 = export(vb, "p1.svg")
    assert b"CAD-A" in svg1
    want = items(vb, rid)
    ok(vb.run("cad.unlink", {"id": rid}))
    put(vb, "y.dxf", _premade((1000.0, 0.0), (10, 20)))
    ok(vb.run("cad.link", {"id": rid, "view": V, "path": "y.dxf", "name": "x"}))
    _, svg2 = export(vb, "p2.svg")
    assert svg1 == svg2                                                                                                   # 변환한 좌표로 그린다(같은 id·이름이면 바이트가 같다)
    ok(vb.run("cad.unlink", {"id": rid}))
    lk(vb, "x.dxf", rotation=90, pivot=[1000, 0], offset=[10, 20], name="x", id=rid)
    ok(vb.run("cad.explode", {"id": rid}))
    ps = [params(vb, i) for i in vb.eng.st.by_kind["draft"]]
    ln = next(p for p in ps if p["shape"] == "line")
    assert [v for q in ln["pts"] for v in q] == pytest.approx(list(seg(want, "CAD-A")), abs=1e-3)
    tx = next(p for p in ps if p["shape"] == "text")
    assert tx["a0"] == pytest.approx([it for it in want if it[0] == "text"][0][9], abs=1e-3)


def test_8_장면과_집기는_기준점으로_돌린_좌표를_쓴다(vb):
    rid = link(vb, text=dxf(LINE("A", (0, 2000), (6000, 2000)), header=MM), rotation=90, pivot=[0, 2000])["id"]          # (0, 2000) 둘레로 90 도: 선은 x=0 에서 위로
    sc = ok(vb.run("view.scene", {"id": V}))
    row = next(x for x in sc["items"] if x["id"] == rid)
    assert row["bb"] == pytest.approx([0.0, 2000.0, 0.0, 8000.0], abs=0.1)
    pk = ok(vb.run("view.pick", {"id": V, "x": 0.0, "y": 5000.0, "tol": 50.0}))
    assert [(h["id"], h["kind"]) for h in pk["items"]] == [(rid, "draft")]
    assert ok(vb.run("view.pick", {"id": V, "x": -2000.0, "y": 3000.0, "tol": 50.0}))["items"] == []                      # 기준점 없이 돌린 자리에는 없다


def test_8_링크를_복사하는_길은_기준점을_그대로_복사한다(vb):
    a = link(vb, text=rich(), rotation=30, pivot=[1500, 700], offset=[3, 4], layers=["WALL"])["id"]
    ok(vb.run("view.create", {"id": F.V2, "name": "A-A 단면", "type": "section", "p1": [3000, -2000], "p2": [3000, 6000]}))
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": F.V2}))["id"]
    assert params(vb, c)["pivot"] == [1500.0, 700.0] and {**params(vb, c), "view": V} == params(vb, a) and noid(items(vb, c)) == noid(items(vb, a))
    d = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "with_links": True, "name": "상세"}))
    new = [i for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == d["id"]]
    assert len(new) == 1 and params(vb, new[0])["pivot"] == [1500.0, 700.0] and noid(items(vb, new[0])) == noid(items(vb, a))
    cc = ok(vb.run("view.callout", {"id": F.VC1, "parent": V, "rect": [0, 0, 500, 500], "name": "C1"}))["id"]
    b = ok(vb.run("cad.link", {"view": cc, "path": "a.dxf", "rotation": 20, "pivot": "center"}))["id"]
    d2 = ok(vb.run("view.duplicate", {"id": V, "mode": "detailing", "with_callouts": True, "with_links": True}))
    assert d2["copied"]["link"] == 2 and "center" in [params(vb, i).get("pivot") for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] not in (V, cc, F.V2, d["id"])] and b


def test_8_종속_뷰는_기준점이_있는_부모_링크를_이어받고_분리하면_기준점까지_복사한다(vb):
    a = link(vb, text=rich(), rotation=90, pivot=[1000, 0], offset=[10, 20])["id"]
    dep = ok(vb.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-20000, -20000, 20000, 20000]}))["id"]       # 자르기가 전부 포함: 부모와 같은 그림
    vb.eng.sync()
    inh = [it for it in vb.eng.g.q(DR.view_drafts, dep) if it[1] == a]
    assert inh and inh == items(vb, a)
    small = ok(vb.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-2000, -2000, 1000, 1500]}))["id"]         # 좁은 자르기: 돌린 선분을 자른다
    vb.eng.sync()
    got = [it for it in vb.eng.g.q(DR.view_drafts, small) if it[1] == a and it[0] == "line"]
    assert got and all(-2000 - 1e-6 <= v <= 1500 + 1e-6 for it in got for v in (it[5], it[6], it[7], it[8]))
    det = ok(vb.run("view.dependent.detach", {"id": dep}))
    assert det["copied"]["link"] == 1
    cp = next(i for i in vb.eng.st.by_kind["cadlink"] if params(vb, i)["view"] == dep)
    assert params(vb, cp)["pivot"] == [1000.0, 0.0] and params(vb, cp)["rotation"] == 90.0 and params(vb, cp)["clip"] is True
    assert noid(items(vb, cp)) == noid(items(vb, a))                                                                      # 분리 전후 같은 선(자르기가 전부 포함)


def test_8_저장하고_다시_열어도_기준점이_이어진다(vb):
    a = link(vb, text=rich(), rotation=33.5, pivot="center", offset=[12.5, -7])["id"]
    b = lk(vb, rotation=10, pivot=[1.25, -3.5], name="b")["id"]
    want, h = (items(vb, a), items(vb, b)), hashes(vb)
    s2 = reopen(vb)
    try:
        assert hashes(s2) == h and (items(s2, a), items(s2, b)) == want and params(s2, a)["pivot"] == "center" and params(s2, b)["pivot"] == [1.25, -3.5]
        assert ok(s2.run("model.validate", {}))["errors"] == 0
    finally:
        s2.close()


def test_8_IFC_왕복은_기준점을_정의로_되살리고_해시와_바이트가_같다(tmp_path):
    import ifcopenshell
    from dobim_core import viewdefs as VD
    from test_w2_cad_import import S
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        (tmp_path / "a.dxf").write_text(rich(), encoding="utf-8", newline="")
        ids = [ok(b.run("cad.link", {"view": V, "path": "a.dxf", "name": n, **kw}))["id"] for n, kw in
               (("o", {"rotation": 90, "pivot": "origin"}), ("c", {"rotation": 12.5, "pivot": "center", "align": "center", "offset": [-5, 5]}), ("p", {"rotation": 1, "pivot": [123.456789, -0.5]}),
                ("n", {"rotation": 5}))]
        h = b.hashes()
        out = b.export("t.ifc")
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {x: v for x, v in b.hashes("imp.dobim").items() if x != "rev"} == {x: v for x, v in h.items() if x != "rev"}
        for e in ids:
            assert b.run("element.get", {"id": e}, project="imp.dobim")["result"]["params"] == b.run("element.get", {"id": e})["result"]["params"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes() and ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        f = ifcopenshell.open(str(out))
        assert _ifc_errors(f) == []                                                                                       # IFC4 검증 오류 0
        defs = _defs(f, "cadlink")
        assert [defs[e]["params"].get("pivot") for e in ids] == ["origin", "center", [123.456789, -0.5], None]
        assert all(len(VD.def_text(e, {"kind": "cadlink", "family_id": "cad.link", "params": defs[e]["params"]})) <= VD.MAX_DEF_CHARS for e in defs)
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []                                # IFC2X3 검증 오류 0
        e, e0 = b.env.engine("imp.dobim"), b.env.engine("p.dobim")                                                         # 가져온 프로젝트에서도 같이 그린다
        e.sync()
        e0.sync()
        for x in ids:
            assert e.g.q(DR.cad_items, x) == e0.g.q(DR.cad_items, x) and e.g.q(DR.cad_items, x)
    finally:
        b.close()


def test_8_변조하거나_올바르지_않은_기준점_정의는_되살리지_않는다():
    from dobim_core import kinds as K
    from dobim_core import viewdefs as VD
    eid = "9" * 22
    good = {"name": "a", "view": "8" * 22, "path": "sub/a.dxf", "sha256": "a" * 64, "bytes": 10, "unit": "mm", "align": "center", "rev": 1, "rotation": 45.5, "pivot": [1.5, -2.0]}

    def parse(p):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": "cadlink", "family_id": "cad.link", "params": p}))
    assert parse(good)["params"] == good and parse({**good, "pivot": "center"})["params"]["pivot"] == "center"
    old = {k: v for k, v in good.items() if k not in ("rotation", "pivot")}
    assert parse({**old, "rotation": 45.5})["params"]["rotation"] == 45.5                                                  # pivot 이 없는 이전 정의 그대로 읽는다
    for bad in ({**good, "pivot": [0, 0]}, {**good, "pivot": "auto"}, {**good, "pivot": [1]}, {**good, "pivot": "x"}, {**old, "pivot": "center"}):
        with pytest.raises(ValueError):
            parse(bad)
    t = VD.def_text(eid, {"kind": "cadlink", "family_id": "cad.link", "params": good})
    with pytest.raises(ValueError):
        VD.parse_def(eid, t.replace("[1.5,-2.0]", "[1.5,-3.0]"))                                                           # 변조(check 불일치)
    assert K.row_params_error("cadlink", good) is None
