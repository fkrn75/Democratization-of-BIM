# SPDX-License-Identifier: MPL-2.0
"""W2 쉰여덟 번째 PR 선택 기능(116.9: `coords.get` 의 위경도를 도·분·초 글로도 돌려주는 선택 인자 dms, baseline.md 117절).

1. 기준: dms 를 주지 않으면 응답 키·값·해시가 이전과 같다(십진 도 latitude·longitude 는 늘 그대로)
2. 글 규칙(coords.format_dms): 알려진 값 표·반구(0 도는 N·E)·초 소수 규칙·범위·parse_dms 와의 왕복(소수 12자리 십진 도 전부)
3. 명령: dms=true 의 키·위치 없음(null)·coords.set 이 그 글을 그대로 읽어 같은 저장 값·해시
4. 스키마·예시
합성 데이터만 쓴다."""
import json
import random

import pytest

import kit  # noqa: F401
from dobim_core import coords as PC
from dobim_core import registry
from test_w2_cad_import import err, hashes, ok, params

OLD_KEYS = {"east", "north", "elevation", "north_angle", "crs", "latitude", "longitude", "default", "id", "true_north", "east_axis", "external"}


# ---------------------------------------------------------------- 1. 기준
def test_1_dms_를_주지_않으면_응답이_이전과_같다(base):
    r = ok(base.run("coords.get", {}))
    assert set(r) == OLD_KEYS and r["latitude"] is None and r["longitude"] is None and r["default"] is True
    ok(base.run("coords.set", {"latitude": 37.5665, "longitude": 126.978}))
    r = ok(base.run("coords.get", {}))
    assert set(r) == OLD_KEYS and (r["latitude"], r["longitude"]) == (37.5665, 126.978)                            # 십진 도 그대로
    assert ok(base.run("coords.get", {"dms": False})) == r                                                         # 명시한 false 도 같다


def test_1_읽기만_하므로_프로젝트와_이력이_바뀌지_않는다(base):
    ok(base.run("coords.set", {"latitude": 37.5665, "longitude": 126.978, "east": 5000.0}))
    h, rev = hashes(base), base.eng.rev
    ok(base.run("coords.get", {"dms": True}))
    ok(base.run("coords.get", {}))
    assert hashes(base) == h and base.eng.rev == rev


# ---------------------------------------------------------------- 2. 글 규칙
@pytest.mark.parametrize("deg,kind,text", [
    (37.5665, "latitude", "37°33'59.4\"N"), (126.978, "longitude", "126°58'40.8\"E"),
    (-33.8688, "latitude", "33°52'7.68\"S"), (-70.6693, "longitude", "70°40'9.48\"W"),
    (0.0, "latitude", "0°0'0\"N"), (0.0, "longitude", "0°0'0\"E"), (-0.0, "latitude", "0°0'0\"N"),                    # 0 도는 북·동(부호 없는 0)
    (90.0, "latitude", "90°0'0\"N"), (-90.0, "latitude", "90°0'0\"S"), (180.0, "longitude", "180°0'0\"E"), (-180.0, "longitude", "180°0'0\"W"),
    (37.0, "latitude", "37°0'0\"N"), (37.5, "latitude", "37°30'0\"N"), (0.5, "longitude", "0°30'0\"E"),
    (0.016666666667, "latitude", "0°1'0.0000000012\"N"),                                                            # 소수 12자리 십진 도의 초 환산(소수 10자리)
    (0.000000000001, "longitude", "0°0'0.0000000036\"E"), (89.999999999999, "latitude", "89°59'59.9999999964\"N"),
    (-1e-13, "latitude", "0°0'0\"N"), (-0.0000000000004, "longitude", "0°0'0\"E")])                                 # 12자리 아래로 반올림되어 0 이 되면 부호도 없다
def test_2_알려진_값_표(deg, kind, text):
    assert PC.format_dms(deg, kind) == text


def test_2_초는_끝의_0을_떼고_정수_초는_소수점이_없다():
    for deg, want in ((10.255, "10°15'18\"N"), (10.2555, "10°15'19.8\"N"), (10.25555, "10°15'19.98\"N"), (10.2, "10°12'0\"N"), (10.2500005, "10°15'0.0018\"N")):   # 도로 정확히 떨어지는 값
        assert PC.format_dms(deg, "latitude") == want, deg

def test_2_범위를_넘거나_유한하지_않은_값은_거절한다():
    for deg, kind in ((90.000001, "latitude"), (-90.1, "latitude"), (180.5, "longitude"), (float("nan"), "latitude"), (float("inf"), "longitude")):
        with pytest.raises(ValueError):
            PC.format_dms(deg, kind)


def test_2_parse_dms_와_왕복한다_소수_12자리_십진_도_전부():
    rnd = random.Random(117)
    for kind, lim in (("latitude", 90), ("longitude", 180)):
        for _ in range(1500):
            x = round(rnd.uniform(-lim, lim), rnd.choice([0, 3, 6, 9, 12])) + 0.0
            t = PC.format_dms(x, kind)
            assert PC.parse_dms(t, kind) == x, (x, t)
            sec = t.split("'")[1].rstrip("\"NSEW")
            assert "." not in sec or len(sec.split(".")[1]) <= PC.DMS_OUT_DECIMALS and not sec.endswith("0")
    for t in ("37°33'59.4\"N", "126°58'40.8\"E", "33°52'7.68\"S", "70°40'9.48\"W", "0°0'0\"N", "180°0'0\"E"):                 # 글 -> 십진 도 -> 글도 같다
        kind = "latitude" if t[-1] in "NS" else "longitude"
        assert PC.format_dms(PC.parse_dms(t, kind), kind) == t


def test_2_초가_정확히_십진_계산이라_부동소수_잡음이_없다():
    for x in (37.5665, 126.978, 0.1, 0.2, 0.3, 12.345678901234):
        t = PC.format_dms(round(x, 12), "longitude")
        assert "99999" not in t and "00000" not in t, t


# ---------------------------------------------------------------- 3. 명령
def test_3_dms_는_위경도를_도_분_초_글로도_돌려준다(base):
    ok(base.run("coords.set", {"latitude": 37.5665, "longitude": 126.978}))
    r = ok(base.run("coords.get", {"dms": True}))
    assert r["latitude_dms"] == "37°33'59.4\"N" and r["longitude_dms"] == "126°58'40.8\"E" and (r["latitude"], r["longitude"]) == (37.5665, 126.978)
    assert set(r) == OLD_KEYS | {"latitude_dms", "longitude_dms"}
    ok(base.run("coords.set", {"latitude": -33.8688, "longitude": -70.6693}))
    r = ok(base.run("coords.get", {"dms": True}))
    assert (r["latitude_dms"], r["longitude_dms"]) == ("33°52'7.68\"S", "70°40'9.48\"W")


def test_3_위치가_없으면_null_이다(base):
    r = ok(base.run("coords.get", {"dms": True}))
    assert r["latitude_dms"] is None and r["longitude_dms"] is None and r["latitude"] is None
    ok(base.run("coords.set", {"east": 100.0}))                                                                    # 공유 좌표만 있고 위치가 없는 프로젝트
    r = ok(base.run("coords.get", {"dms": True}))
    assert r["latitude_dms"] is None and r["longitude_dms"] is None and r["east"] == 100.0


def test_3_돌려준_글을_coords_set_이_그대로_읽어_같은_저장_값과_해시가_된다(base):
    ok(base.run("coords.set", {"latitude": 35.123456789012, "longitude": -127.987654321098, "north": 7.0}))
    h, row = hashes(base), json.dumps(params(base, PC.ID), sort_keys=True)
    g = ok(base.run("coords.get", {"dms": True}))
    ok(base.run("coords.set", {"reset": True}))
    assert hashes(base) != h
    ok(base.run("coords.set", {"north": 7.0, "latitude": g["latitude_dms"], "longitude": g["longitude_dms"]}))
    assert hashes(base) == h and json.dumps(params(base, PC.ID), sort_keys=True) == row                             # 글 -> 저장 -> 글의 왕복


def test_3_위치를_지우면_dms_도_null_이다(base):
    ok(base.run("coords.set", {"latitude": 1.5, "longitude": 2.5}))
    ok(base.run("coords.set", {"clear_location": True}))
    r = ok(base.run("coords.get", {"dms": True}))
    assert r["latitude_dms"] is None and r["longitude_dms"] is None


def test_3_dms_값은_불리언만_받는다(base):
    for bad in ("maybe", "참", [1], {"a": 1}, 2):
        err(base.run("coords.get", {"dms": bad}), "SCHEMA_INVALID")


# ---------------------------------------------------------------- 4. 스키마·예시
def test_4_스키마와_예시():
    reg = registry.load()
    assert len(reg) == 448                                                                                         # 명령 9개를 더한 W2 예순 번째 PR 이 기대 개수를 417 -> 426 으로 고쳤고, 명령 12개를 더한 W2 예순두 번째 PR 이 426 -> 438 로, 명령 1개(dopt.work.set)를 더한 W2 예순세 번째 PR 이 438 -> 439 로 고쳤다, 명령 1개(dopt.copy)를 더한 W2 예순네 번째 PR 이 439 -> 440 으로 고쳤다, 명령 1개(schedule.compare)를 더한 W2 예순다섯 번째 PR 이 440 -> 441 로 고쳤다, 명령 1개(phase.follow_host)를 더한 W2 일흔 번째 PR 이 441 -> 442 로 고쳤다, 명령 2개(phase.filter.set·phase.graphic.set)를 더한 W2 일흔두 번째 PR 이 442 -> 444 로 고쳤다, 명령 1개(space.rebound)를 더한 W2 일흔네 번째 PR 이 444 -> 445 로 고쳤다, 명령 1개(phase.move)를 더한 W2 일흔여섯 번째 PR 이 445 -> 446 으로 고쳤다, 명령 2개(spacesep.create·spacesep.set)를 더한 W2 여든한 번째 PR 이 446 -> 448 로 고쳤다
    p = reg["coords.get"].args_model.model_json_schema()["properties"]
    assert p["dms"]["default"] is False and p["dms"]["type"] == "boolean"
    assert {} in reg["coords.get"].examples and {"dms": True} in reg["coords.get"].examples
    for ex in reg["coords.get"].examples:
        reg["coords.get"].args_model.model_validate(ex)
