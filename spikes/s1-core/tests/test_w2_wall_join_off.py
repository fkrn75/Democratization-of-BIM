# SPDX-License-Identifier: MPL-2.0
"""W2 여든아홉 번째 PR(벽 접합 124.5 의 첫 조각: 벽 끝마다 조인 허용/금지, baseline.md 148절).

벽 접합은 두 벽의 조인 관계(joins)와 T 줄기 표식(params.tee)뿐이라, 조인을 푼 쌍도 join.auto 가 다시 걸었고 "이 끝은 잇지 않는다"를 적어 둘 곳이 없었다.
이번 조각은 벽 매개변수 no_join(["start"]·["end"]·둘 다. 키가 없으면 양쪽 끝 모두 허용 = 지금 동작)을 더하고 wall.set 의 no_join 인자로 고친다.
1. 재현·기본 동작: 금지한 끝의 기존 조인을 풀고, join.set 은 거절, join.auto 는 건너뛰고(skipped), 다시 허용하면 이전과 같다
2. 끝마다: 다른 쪽 끝·T 몸통(상대 줄기가 닿는 벽)은 상관없다, T 줄기 끝은 막힌다, 곡선 벽, wall.corner
3. 따라가기: 분할·대칭·복사, 인자 오류
4. 하위호환·실행 취소·저장·전체 재생·IFC 왕복
합성 데이터만 쓴다."""
import sys

import kit
from dobim_core import fixture as F
from dobim_core import kinds as K

import ifcopenshell  # noqa: E402
import ifcopenshell.util.element  # noqa: E402
import ifcopenshell.validate  # noqa: E402
from conftest import ROOT  # noqa: E402

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

W1, W2, W3 = F.W1, F.W2, F.W3                  # 기준 프로젝트: W1 (0,0)->(6000,0), W2 (6000,0)->(6000,4000), W3 (6000,4000)->(0,4000). W1-W2 만 조인
W5, W6 = kit.mkid("1", 5), kit.mkid("1", 6)    # T 줄기 시험 벽
CA, CB = kit.mkid("1", 10), kit.mkid("1", 11)  # wall.corner 시험 벽
AR, SB = kit.mkid("1", 12), kit.mkid("1", 13)  # 곡선 벽·그 끝에 닿는 직선 벽


def ok(r):
    assert r["ok"], r
    return r["result"]


def bad(r, code="CONSTRAINT", path=None):
    assert not r["ok"], r
    e = r["error"]
    assert e["code"] == code, e
    if path is not None:
        assert e["path"] == path, e
    return e


def joined(s, a, b):
    lo, hi = min(a, b), max(a, b)
    return hi in s.eng.st.out.get(("joins", lo), ())


def prm(s, w):
    return s.eng.st.el[w]["params"]


def off(s, w, ends):
    return ok(s.run("wall.set", {"id": w, "no_join": ends}))


# ---------------------------------------------------------------- 1. 재현·기본 동작
def test_1_재현_금지한_끝은_기존_조인이_풀리고_다시_걸리지_않는다(base):
    """main 에서는 no_join 이 알 수 없는 인자(SCHEMA_INVALID)이고, 조인을 푼 쌍은 join.auto 가 다시 걸었다."""
    s = base
    assert joined(s, W1, W2)
    r = off(s, W1, ["end"])                                                   # W1 의 끝(6000,0)이 W2 와의 조인 지점이다
    assert r == {"id": W1, "unjoined": [W2]} and prm(s, W1)["no_join"] == ["end"]
    assert not joined(s, W1, W2)
    e = bad(s.run("join.set", {"a": W1, "b": W2}), path="/a")
    assert "end" in e["message"] and W1 in e["message"]
    r = ok(s.run("join.auto", {"level": F.LV1}))
    assert r["joined"] == [[W2, W3]] and r["skipped"] == [[W1, W2]] and r["count"] == 1
    assert not joined(s, W1, W2) and joined(s, W2, W3)


def test_1_다시_허용하면_이전과_같다_빈_목록은_키를_뗀다(base):
    s = base
    h0 = s.eng.state_hash()
    off(s, W1, ["end"])
    assert s.eng.state_hash() != h0
    assert off(s, W1, []) == {"id": W1}
    assert "no_join" not in prm(s, W1) and not joined(s, W1, W2)             # 푼 조인은 저절로 돌아오지 않는다(join.set·auto 로 다시 건다)
    ok(s.run("join.set", {"a": W1, "b": W2}))
    assert s.eng.state_hash() == h0


def test_1_조인이_없는_벽에_금지를_걸어도_응답에_unjoined_가_없다(base):
    s = base
    assert off(s, W3, ["start", "end"]) == {"id": W3} and prm(s, W3)["no_join"] == ["start", "end"]
    assert joined(s, W1, W2)


# ---------------------------------------------------------------- 2. 끝마다
def test_2_다른_쪽_끝을_금지해도_조인은_그대로다(base):
    s = base
    assert off(s, W1, ["start"]) == {"id": W1} and joined(s, W1, W2)         # W1 의 시작 끝은 조인 지점이 아니다
    assert off(s, W2, ["end"]) == {"id": W2} and joined(s, W1, W2)           # W2 의 끝 끝도 아니다(W2 의 조인 지점은 시작 끝)
    r = ok(s.run("join.auto", {"level": F.LV1}))
    assert r["joined"] == [] and r["skipped"] == [[W2, W3]] and joined(s, W1, W2)    # W2 끝(6000,4000)은 W3 와의 조인 지점이라 금지가 막는다


def test_2_이웃_조인을_가진_끝만_푼다(base):
    s = base
    ok(s.run("join.set", {"a": W2, "b": W3}))
    assert off(s, W2, ["start", "end"]) == {"id": W2, "unjoined": [W1, W3]}
    assert not joined(s, W1, W2) and not joined(s, W2, W3)


def test_2_상대_벽의_금지도_막는다(base):
    s = base
    ok(s.run("join.clear", {"a": W1, "b": W2}))
    off(s, W2, ["start"])
    bad(s.run("join.set", {"a": W1, "b": W2}), path="/b")                     # W2 의 시작 끝이 조인 지점
    r = ok(s.run("join.auto", {"level": F.LV1}))
    assert r["skipped"] == [[W1, W2]]


def test_2_T_몸통은_끝_금지와_상관없다(base):
    s = base
    ok(s.run("wall.create", {"id": W5, "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000}))
    off(s, W1, ["start"])
    r = ok(s.run("join.tee", {"stem": W5, "host": W1}))
    assert r["end"] == "start" and prm(s, W5)["tee"] == ["start"]
    assert off(s, W1, ["start", "end"]) == {"id": W1, "unjoined": [W2]}      # W5 는 풀리지 않는다: W1 은 몸통이다(몸통 끝은 조인 지점이 아니다)
    assert joined(s, W1, W5) and prm(s, W5)["tee"] == ["start"]


def test_2_몸통_끝_가까이의_T_도_몸통_금지는_줄기를_막지_않는다(base):
    s = base
    ok(s.run("wall.create", {"id": W6, "level": F.LV1, "axis": [5200, 3000, 5200, 4000], "thickness": 100, "height": 3000}))
    off(s, W3, ["start"])                                                     # W3 시작(6000,4000)에서 800mm: 조인 거리(1000) 안
    bad(s.run("join.set", {"a": W6, "b": W3}), path="/b")                     # 표식 없는 조인은 W3 시작 끝이 조인 지점이다(몸통이 잘린다)
    r = ok(s.run("join.auto", {"level": F.LV1, "tee": True}))
    assert [W6, W3] in r["tees"] or [W3, W6] in r["tees"]
    assert prm(s, W6)["tee"] == ["end"]                                       # T 로 걸면 W3 는 몸통이라 막지 않는다
    assert off(s, W3, ["start"]) == {"id": W3}                                # 이미 있는 T 는 풀리지 않는다


def test_2_T_줄기_끝_금지는_join_tee_를_막고_join_auto_tee_가_건너뛴다(base):
    s = base
    ok(s.run("wall.create", {"id": W5, "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000}))
    off(s, W5, ["start"])                                                     # 줄기 끝(4500,0)이 몸통에 닿는 끝
    bad(s.run("join.tee", {"stem": W5, "host": W1}), path="/stem")
    assert "tee" not in prm(s, W5) and not joined(s, W1, W5)
    r = ok(s.run("join.auto", {"level": F.LV1, "tee": True}))
    assert r["skipped"] == [[W1, W5]] and r["tees"] == []
    off(s, W5, ["end"])                                                       # 반대쪽 끝은 줄기 끝이 아니다
    r = ok(s.run("join.tee", {"stem": W5, "host": W1}))
    assert r["end"] == "start" and joined(s, W1, W5)


def test_2_줄기_끝을_금지하면_T_조인과_표식이_풀린다(base):
    s = base
    ok(s.run("wall.create", {"id": W5, "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000}))
    ok(s.run("join.tee", {"stem": W5, "host": W1}))
    assert prm(s, W5)["tee"] == ["start"]
    assert off(s, W5, ["start"]) == {"id": W5, "unjoined": [W1]}
    assert "tee" not in prm(s, W5) and prm(s, W5)["no_join"] == ["start"] and not joined(s, W1, W5)
    assert joined(s, W1, W2)


def test_2_wall_corner_는_모서리를_맞추되_금지한_끝은_잇지_않는다(base):
    s = base
    ok(s.run("wall.create", {"id": CA, "level": F.LV1, "axis": [0, 5000, 2900, 5000], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": CB, "level": F.LV1, "axis": [3000, 4000, 3000, 4900], "thickness": 200, "height": 3000}))
    off(s, CA, ["end"])
    r = s.run("wall.corner", {"a": CA, "b": CB})
    res = ok(r)
    assert res["point"] == [3000.0, 5000.0] and res["joined"] is False
    assert prm(s, CA)["axis"] == [0.0, 5000.0, 3000.0, 5000.0] and prm(s, CB)["axis"][3] == 5000.0   # 자르기·늘이기는 한다
    assert not joined(s, CA, CB) and [w for w in r.get("warnings", []) if "조인이 금지" in w]
    off(s, CA, [])
    assert ok(s.run("wall.corner", {"a": CA, "b": CB}))["joined"] is True and joined(s, CA, CB)


def test_2_곡선_벽도_끝마다_금지한다(base):
    s = base
    ok(s.run("wall.arc", {"id": AR, "level": F.LV1, "points": [[0, 8000], [1500, 9500], [3000, 8000]], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": SB, "level": F.LV1, "axis": [3000, 8000, 6000, 8000], "thickness": 200, "height": 3000}))
    r = ok(s.run("join.auto", {"level": F.LV1}))
    assert [AR, SB] in r["joined"] and joined(s, AR, SB)                      # 곡선 벽 끝(3000,8000)이 직선 벽 시작에 닿는다
    assert off(s, AR, ["end"]) == {"id": AR, "unjoined": [SB]}
    assert ok(s.run("join.auto", {"level": F.LV1}))["skipped"] == [[AR, SB]]
    bad(s.run("join.set", {"a": AR, "b": SB}), path="/a")
    off(s, AR, ["start"])                                                     # 시작 끝만 금지: 끝 끝은 허용
    assert [AR, SB] in ok(s.run("join.auto", {"level": F.LV1}))["joined"]
    assert off(s, SB, ["start"]) == {"id": SB, "unjoined": [AR]} and not joined(s, AR, SB)   # 직선 쪽 시작이 닿는 끝이라 풀린다


# ---------------------------------------------------------------- 3. 따라가기·인자 오류
def test_3_분할은_금지_끝을_가진_쪽_벽에_남긴다(base):
    s = base
    ok(s.run("join.clear", {"a": W1, "b": W2}))
    off(s, W1, ["start", "end"])
    n = ok(s.run("wall.split", {"id": W1, "at": 3000}))["new"]
    assert prm(s, W1)["no_join"] == ["start"] and prm(s, n)["no_join"] == ["end"]
    ok(s.run("join.clear", {"a": W1, "b": W2}))
    for ends, want_w, want_n in ((["start"], ["start"], None), (["end"], None, ["end"])):
        t = kit.Session(s.path.parent / f"x{ends[0]}.dobim")
        for name, a in F.SCRIPT:
            ok(t.run(name, a))
        ok(t.run("join.clear", {"a": W1, "b": W2}))
        off(t, W1, ends)
        n2 = ok(t.run("wall.split", {"id": W1, "at": 2000}))["new"]
        assert prm(t, W1).get("no_join") == want_w and prm(t, n2).get("no_join") == want_n
        assert ok(t.run("model.validate", {}))["errors"] == 0
        t.close()
    assert ok(s.run("model.validate", {}))["errors"] == 0


def test_3_대칭은_축이_뒤집히므로_끝_이름도_바뀐다(base):
    s = base
    off(s, W3, ["start"])
    ok(s.run("element.mirror", {"ids": [W3], "axis": [3000, 0, 3000, 4000]}))
    assert prm(s, W3)["axis"] == [6000.0, 4000.0, 0.0, 4000.0] and prm(s, W3)["no_join"] == ["end"]   # 원래 시작(6000,4000) 자리가 반사돼 끝이 된다
    off(s, W3, ["start", "end"])
    ok(s.run("element.mirror", {"ids": [W3], "axis": [3000, 0, 3000, 4000]}))
    assert prm(s, W3)["no_join"] == ["start", "end"]
    ok(s.run("element.mirror", {"ids": [W3], "axis": [0, 2000, 6000, 2000]}))
    assert ok(s.run("model.validate", {}))["errors"] == 0


def test_3_복사와_회전은_같은_끝을_따라간다(base):
    s = base
    off(s, W3, ["end"])
    n = ok(s.run("element.copy", {"ids": [W3], "dx": 0, "dy": 3000}))["ids"][0]
    assert prm(s, n)["no_join"] == ["end"] and prm(s, W3)["no_join"] == ["end"]
    ok(s.run("element.rotate", {"ids": [n], "center": [3000, 5500], "angle": 90}))
    assert prm(s, n)["no_join"] == ["end"]


def test_3_인자_오류(base):
    s = base
    for v in (["mid"], ["end", "end"], ["end", "start", "end"], "end", [1], None):
        r = s.run("wall.set", {"id": W1, "no_join": v})
        assert not r["ok"] and r["error"]["code"] == "SCHEMA_INVALID", (v, r)
    assert "no_join" not in prm(s, W1)
    r = s.run("wall.set", {"id": F.D1, "no_join": ["end"]})
    assert not r["ok"]                                                         # 문은 벽이 아니다
    assert off(s, W1, ["end", "start"]) == {"id": W1, "unjoined": [W2]} and prm(s, W1)["no_join"] == ["start", "end"]   # 순서는 정규화된다
    assert K.row_params_error("wall", dict(prm(s, W1), no_join=["end", "start"])) is not None   # 정규화되지 않은 값은 행 검사가 거절한다
    assert K.row_params_error("wall", dict(prm(s, W1), no_join=[])) is not None


# ---------------------------------------------------------------- 4. 하위호환·실행 취소·저장·IFC
def test_4_금지를_쓰지_않으면_응답과_행이_이전과_같다(base):
    s = base
    assert ok(s.run("wall.set", {"id": W1, "name": "다른 이름"})) == {"id": W1}
    r = ok(s.run("join.auto", {"level": F.LV1}))
    assert set(r) == {"joined", "count"} and r["joined"] == [[W2, W3]]
    assert all("no_join" not in v["params"] for v in s.eng.st.el.values() if v["kind"] == "wall")
    r2 = ok(s.run("wall.corner", {"a": W2, "b": W3}))
    assert set(r2) == {"point", "ends", "joined"}


def test_4_실행_취소와_다시_실행(base):
    s = base
    h0 = s.eng.state_hash()
    off(s, W1, ["end"])
    h1 = s.eng.state_hash()
    assert h1 != h0 and not joined(s, W1, W2)
    ok(s.run("history.undo"))
    assert s.eng.state_hash() == h0 and joined(s, W1, W2) and "no_join" not in prm(s, W1)   # 조인도 같이 돌아온다(한 번에)
    ok(s.run("history.redo"))
    assert s.eng.state_hash() == h1 and not joined(s, W1, W2) and prm(s, W1)["no_join"] == ["end"]


def test_4_전체_재생과_새로_열기와_IFC_검증이_같다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    for name, a in F.SCRIPT:
        ok(s.run(name, a))
    ok(s.run("wall.create", {"id": W5, "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000}))
    ok(s.run("join.tee", {"stem": W5, "host": W1}))
    off(s, W3, ["start"])
    off(s, W5, ["end"])
    ok(s.run("element.mirror", {"ids": [W3], "axis": [3000, 0, 3000, 4000], "keep": True}))
    ok(s.run("history.undo"))
    ok(s.run("history.redo"))
    s.eng.sync()
    r = kit.full_check(s, tmp_path, validate=True)
    assert r["ok"], r["diffs"]
    s.close()


def _file_errors(f) -> list:
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]


def test_4_IFC_왕복은_해시가_같고_의도에_금지가_실린다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("wall.set", {"id": W1, "no_join": ["end"]}))
        ok(b.run("wall.set", {"id": W3, "no_join": ["start", "end"]}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert _file_errors(f) == []
        intent = ifcopenshell.util.element.get_psets(f.by_guid(W1))["DoBIM_Intent"]["Intent"]
        assert '"no_join":["end"]' in intent
        r3 = b.destructive("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        assert _file_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_4_금지를_쓰고_되돌린_모델은_쓰지_않은_모델과_바이트까지_같다(tmp_path):
    a = kit.Session(tmp_path / "a.dobim")
    b = kit.Session(tmp_path / "b.dobim")
    for t in (a, b):
        for name, args in F.SCRIPT:
            ok(t.run(name, args))
    off(b, W2, ["start", "end"])
    off(b, W2, [])
    ok(b.run("join.set", {"a": W1, "b": W2}))
    for k in ("state", "derived", "ifc"):
        assert getattr(a.eng, f"{k}_hash")() == getattr(b.eng, f"{k}_hash")(), k
    a.close(), b.close()
