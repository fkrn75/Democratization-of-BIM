# SPDX-License-Identifier: MPL-2.0
"""W2 아흔 번째 PR(벽 T 조인 기존 결함 둘의 수정 + model.check 의 "금지한 끝에 걸린 조인", baseline.md 149절).

#164(148절)가 벽 끝마다 조인 금지(params.no_join)를 넣으며 기존 결함 둘을 찾았다:
(나) 양쪽 끝이 모두 줄기인 벽의 tee 가 sorted 로 ["end","start"] 가 돼 행 검사(tee_ok)를 통과하지 못했다: 그 벽은 복사·회전·대칭이 거절되고 IFC 로 내보냈다 다시 가져오면 그 벽과 몸통이 외래로 바뀐다.
(가) element.mirror 가 줄기의 tee 끝 이름을 뒤집지 않아 대칭한 줄기의 T 가 반대 끝에 걸린다(no_join 은 뒤집는다).
그리고 no_join 은 푸는 것이 wall.set 시점의 조인뿐이라 이후 편집으로 조인 지점이 금지한 끝으로 옮겨 가면 막지 못한다: model.check 항목이 필요하다.
1. tee 저장 순서(결함 나): 재현 / join.auto / 복사·회전·대칭·배열 / 한쪽 T 풀기·분할 / 옛 값(["end","start"]) 받아들임·정규화 / 열 때 바이트 / IFC 왕복
2. 대칭이 tee 끝 이름을 뒤집는다(결함 가): 재현(같은 물리 끝) / 축마다 / 둘 다·no_join 과 함께 / 이동·회전·복사·배열은 그대로
3. model.check wall_join_off: 재현 / 쓰지 않은 모델은 응답이 같다 / 끝마다·T 몸통 / 위상·옵션·뷰·레벨 / 응답 모양
합성 데이터만 쓴다."""
import dataclasses
import sys

import pytest

import kit
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import queries as Q
from dobim_core import registry
from dobim_core import xform as X
from dobim_core.engine import Engine

import ifcopenshell  # noqa: E402
import ifcopenshell.util.element  # noqa: E402
import ifcopenshell.validate  # noqa: E402

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

LV = F.LV1
H1, H2, ST = (kit.mkid("1", n) for n in (21, 22, 23))   # 몸통 둘(아래·위)과 그 사이를 잇는 줄기
JA, JB = kit.mkid("1", 31), kit.mkid("1", 32)           # 조인 점검용 두 벽
HB, SB = kit.mkid("1", 41), kit.mkid("1", 42)           # 대칭 시험용 몸통·줄기
P0, P1, P2 = "기존", "신설", "추후"
SET, OA, OB = "배치", "A안", "B안"


def ok(r):
    assert r["ok"], r
    return r["result"]


def bad(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def prm(s, w):
    return s.eng.st.el[w]["params"]


def g_of(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def joined(s, a, b):
    return max(a, b) in s.eng.st.out.get(("joins", min(a, b)), ())


def mkwall(s, w, axis, **kw):
    return ok(s.run("wall.create", {"id": w, "level": LV, "axis": axis, "thickness": 200, "height": 3000, **kw}))


def blank(s):
    """레벨 하나와 몸통 둘(y=0·y=3000, x 0~6000), 그 사이의 줄기(x=3000, y 0~3000)."""
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    mkwall(s, H1, [0, 0, 6000, 0])
    mkwall(s, H2, [0, 3000, 6000, 3000])
    mkwall(s, ST, [3000, 0, 3000, 3000])
    return s


def both_tee(s):
    """줄기의 양쪽 끝이 각각 몸통 가운데에 닿는 모델(결함 나의 재현 모델)."""
    blank(s)
    assert ok(s.run("join.tee", {"stem": ST, "host": H1}))["end"] == "start"
    assert ok(s.run("join.tee", {"stem": ST, "host": H2}))["end"] == "end"
    return s


def legacy(monkeypatch, run, w, tee=("end", "start")):
    """예전 버전이 저장하던 값(["end","start"])을 벽 w 에 직접 쓴다(명령 하나를 잠시 바꿔 기록 경로를 그대로 탄다)."""
    cmd = registry.load()["wall.move"]

    def seed(ctx, a):
        r = ctx.row(a.id)
        ctx.put_el(a.id, dict(r, params=dict(r["params"], tee=list(tee))))
        return {"id": a.id}

    monkeypatch.setitem(registry.REGISTRY, "wall.move", dataclasses.replace(cmd, func=seed))
    ok(run("wall.move", {"id": w, "dx": 1}))
    monkeypatch.undo()


# ---------------------------------------------------------------- 1. tee 저장 순서(결함 나)
def test_1_재현_양쪽_줄기_벽의_tee_는_start_end_순서로_저장되고_행_검사를_통과한다(sess):
    """main 에서는 sorted 로 ["end","start"] 가 저장돼 tee_ok·행 검사가 거절했다."""
    s = both_tee(sess)
    assert prm(s, ST)["tee"] == ["start", "end"]
    assert K.row_params_error("wall", prm(s, ST)) is None
    assert ok(s.run("model.validate", {}))["errors"] == 0


def test_1_재현_양쪽_줄기_벽을_복사_회전_대칭_배열이_받는다(sess):
    """main 에서는 행 검사가 거절해 복사·회전·대칭·배열이 모두 CONSTRAINT 였다."""
    s = both_tee(sess)
    n = ok(s.run("element.copy", {"ids": [ST], "dx": 0, "dy": 9000}))["ids"][0]
    assert prm(s, n)["tee"] == ["start", "end"]
    arr = ok(s.run("element.copy", {"ids": [ST], "dx": 500, "count": 3}))["ids"]
    assert len(arr) == 3 and all(prm(s, x)["tee"] == ["start", "end"] for x in arr)
    ok(s.run("element.rotate", {"ids": [ST], "center": [0, 0], "angle": 90}))
    assert prm(s, ST)["tee"] == ["start", "end"]
    ok(s.run("element.mirror", {"ids": [ST], "axis": [0, 5000, 6000, 5000]}))
    assert prm(s, ST)["tee"] == ["start", "end"]                                   # 둘 다 줄기면 이름을 바꿔도 같은 값
    k = ok(s.run("element.mirror", {"ids": [ST], "axis": [0, 5000, 6000, 5000], "keep": True}))["ids"][0]
    assert prm(s, k)["tee"] == ["start", "end"]
    assert ok(s.run("model.validate", {}))["errors"] == 0


def test_1_join_auto_tee_도_같은_순서로_저장한다(sess):
    s = blank(sess)
    r = ok(s.run("join.auto", {"level": LV, "tee": True}))
    assert sorted(map(sorted, r["tees"])) == sorted(map(sorted, [[ST, H1], [ST, H2]])), r
    assert prm(s, ST)["tee"] == ["start", "end"]
    assert K.row_params_error("wall", prm(s, ST)) is None


def test_1_한쪽_T_를_풀면_남은_끝만_남고_다시_걸면_같은_순서다(sess):
    s = both_tee(sess)
    ok(s.run("join.clear", {"a": ST, "b": H1}))
    assert prm(s, ST)["tee"] == ["end"]
    ok(s.run("join.tee", {"stem": ST, "host": H1}))
    assert prm(s, ST)["tee"] == ["start", "end"]
    ok(s.run("join.clear", {"a": ST, "b": H2}))
    assert prm(s, ST)["tee"] == ["start"]
    ok(s.run("join.clear", {"a": ST, "b": H1}))
    assert "tee" not in prm(s, ST)


def test_1_양쪽_줄기_벽을_분할하면_끝_쪽_표식은_새_벽이_가진다(sess):
    s = both_tee(sess)
    n = ok(s.run("wall.split", {"id": ST, "at": 1500}))["new"]
    assert prm(s, ST)["tee"] == ["start"] and prm(s, n)["tee"] == ["end"]
    assert ok(s.run("model.validate", {}))["errors"] == 0


def test_1_하나만_줄기인_벽과_기존_표식_값은_이전과_같다(sess):
    s = blank(sess)
    ok(s.run("join.tee", {"stem": ST, "host": H2}))
    assert prm(s, ST)["tee"] == ["end"]
    n = ok(s.run("element.copy", {"ids": [ST], "dx": 100}))["ids"][0]
    ok(s.run("element.rotate", {"ids": [n], "center": [0, 0], "angle": 90}))
    assert prm(s, n)["tee"] == ["end"] and prm(s, ST)["tee"] == ["end"]


def test_1_옛_값은_받아들이고_고칠_때_정규화한다(sess, monkeypatch):
    """예전 버전이 저장한 ["end","start"]: 행 검사가 받아들여 편집이 막히지 않고, 복사·회전·대칭·wall.set 이 쓸 때 start, end 로 정규화한다."""
    s = both_tee(sess)
    legacy(monkeypatch, s.run, ST)
    assert prm(s, ST)["tee"] == ["end", "start"]
    assert K.tee_ok(["end", "start"]) and K.row_params_error("wall", prm(s, ST)) is None
    assert K.tee_norm(["end", "start"]) == ["start", "end"] and K.tee_norm(["end"]) == ["end"]
    assert not K.tee_ok(["mid"]) and not K.tee_ok(["start", "start"]) and not K.tee_ok([]) and not K.tee_ok("end")
    n = ok(s.run("element.copy", {"ids": [ST], "dx": 0, "dy": 9000}))["ids"][0]
    assert prm(s, n)["tee"] == ["start", "end"] and prm(s, ST)["tee"] == ["end", "start"]    # 원본은 건드리지 않는다
    ok(s.run("wall.set", {"id": ST, "name": "줄기"}))
    assert prm(s, ST)["tee"] == ["start", "end"]
    legacy(monkeypatch, s.run, n)
    ok(s.run("element.rotate", {"ids": [n], "center": [0, 0], "angle": 90}))
    assert prm(s, n)["tee"] == ["start", "end"]
    legacy(monkeypatch, s.run, ST)
    ok(s.run("join.tee", {"stem": ST, "host": H1}))
    assert prm(s, ST)["tee"] == ["start", "end"]                                      # 다시 거는 join.tee 도 정규화한다
    assert ok(s.run("model.validate", {}))["errors"] == 0


def test_1_옛_값은_열_때_바이트를_건드리지_않는다(tmp_path, monkeypatch):
    s = kit.Session(tmp_path / "a.dobim")
    both_tee(s)
    legacy(monkeypatch, s.run, ST)
    h = s.eng.state_hash()
    s.close()
    e = Engine(tmp_path / "a.dobim", "t")
    try:
        assert e.st.el[ST]["params"]["tee"] == ["end", "start"] and e.state_hash() == h
    finally:
        e.close()


def test_1_저장_후_다시_열고_재생해도_같다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    both_tee(s)
    ok(s.run("element.mirror", {"ids": [ST, H1, H2], "axis": [0, 5000, 6000, 5000], "keep": True}))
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


def _bench_both(b):
    S.build_authored(b)
    for w, ax in ((H1, [0, 9000, 6000, 9000]), (H2, [0, 12000, 6000, 12000]), (ST, [3000, 9000, 3000, 12000])):
        ok(b.run("wall.create", {"id": w, "level": LV, "axis": ax, "thickness": 200, "height": 3000}))
    ok(b.run("join.tee", {"stem": ST, "host": H1}))
    ok(b.run("join.tee", {"stem": ST, "host": H2}))


def test_1_재현_양쪽_줄기_벽의_IFC_왕복은_저작_요소로_되살아나고_해시가_같다(tmp_path):
    """main 에서는 그 벽과 몸통 둘이 외래로 바뀌어(DoBIM_Intent 를 해석할 수 없다) 왕복 해시가 달랐다."""
    b = S.Bench(tmp_path)
    try:
        _bench_both(b)
        assert b.hashes() and prm_b(b, ST)["tee"] == ["start", "end"]
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert _file_errors(f) == []
        assert '"tee":["start","end"]' in ifcopenshell.util.element.get_psets(f.by_guid(ST))["DoBIM_Intent"]["Intent"]
        r3 = b.destructive("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        assert _file_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["foreign"] == 0, r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def prm_b(b, w):
    return ok(b.run("element.get", {"id": w}))["params"]


def test_1_옛_내보내기_파일도_가져오면_저작_벽으로_되살아나고_정규화된다(tmp_path, monkeypatch):
    """예전 버전이 만든 IFC 의 의도에는 "tee":["end","start"] 가 있다: 가져오기가 받아들여(외래로 두지 않는다) start, end 로 정규화한다."""
    b = S.Bench(tmp_path)
    try:
        _bench_both(b)
        legacy(monkeypatch, lambda n, a: b.run(n, a), ST)
        out = b.export("old.ifc")
        f = ifcopenshell.open(str(out))
        assert '"tee":["end","start"]' in ifcopenshell.util.element.get_psets(f.by_guid(ST))["DoBIM_Intent"]["Intent"]
        r = b.import_ifc("old.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["foreign"] == 0, r
        assert ok(b.run("element.get", {"id": ST}, project="imp.dobim"))["params"]["tee"] == ["start", "end"]
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


# ---------------------------------------------------------------- 2. 대칭이 tee 끝 이름을 뒤집는다(결함 가)
def _stem_model(s):
    """몸통 HB(y=8000)와 그 위로 서는 줄기 SB(시작 (3000,8000) 이 몸통에 닿는다)."""
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    mkwall(s, HB, [0, 8000, 6000, 8000])
    mkwall(s, SB, [3000, 8000, 3000, 10000])
    assert ok(s.run("join.tee", {"stem": SB, "host": HB}))["end"] == "start"
    return s


def test_2_재현_대칭하면_줄기의_T_가_같은_물리_끝에_걸린다(sess):
    """main 에서는 tee 가 그대로 ["start"] 라 대칭한 줄기의 T 가 몸통에서 먼 끝에 걸렸다(줄기가 몸통 면에서 멈추지 않는다)."""
    s = _stem_model(sess)
    before = g_of(s).q(Q.wall_extent, SB)
    assert before == (100.0, 2000.0)                                               # 시작 끝이 몸통 면(반 두께 100)에서 멈춘다
    ok(s.run("element.mirror", {"ids": [SB, HB], "axis": [0, 5000, 6000, 5000]}))
    p = prm(s, SB)
    assert p["axis"] == [3000.0, 0.0, 3000.0, 2000.0] and p["tee"] == ["end"]     # 축이 뒤집혀 몸통에 닿는 끝은 이제 끝 끝이다
    g = g_of(s)
    assert g.q(Q.wall_extent, SB) == (0.0, 1900.0)                                 # 몸통 면(y=1900)에서 멈춘다
    assert g.q(Q.wall_trim, HB)[:2] == (0.0, 6000.0)                               # 몸통은 자르지 않는다
    assert joined(s, SB, HB)


@pytest.mark.parametrize("axis", [[0, 5000, 6000, 5000], [1500, 0, 1500, 9000], [0, 0, 1, 1], [0, 2000, 4000, 7000]])
def test_2_어느_축으로_대칭해도_T_는_같은_물리_점에_남는다(sess, axis):
    s = _stem_model(sess)
    xf = X.mirror(*axis)
    want = xf.pt(3000.0, 8000.0)                                                   # 몸통에 닿던 점의 대칭 위치
    ok(s.run("element.mirror", {"ids": [SB, HB], "axis": axis}))
    p = prm(s, SB)
    ax = p["axis"]
    assert p["tee"] in (["start"], ["end"])
    got = ax[2:] if p["tee"] == ["end"] else ax[:2]                                  # tee 가 가리키는 끝의 좌표
    assert got == pytest.approx(want, abs=1e-6)
    g = g_of(s)
    ext = g.q(Q.wall_extent, SB)
    assert ext[1] - ext[0] == pytest.approx(1900.0)                               # 대칭 전 줄기 형상 길이(2000 - 100)와 같다
    assert g.q(Q.wall_trim, HB)[2] == "ok"


def test_2_keep_복사본도_뒤집고_원본은_그대로다(sess):
    s = _stem_model(sess)
    k = ok(s.run("element.mirror", {"ids": [SB, HB], "axis": [0, 5000, 6000, 5000], "keep": True}))["ids"]
    new_st = [x for x in k if "tee" in prm(s, x)]
    assert len(new_st) == 1 and prm(s, new_st[0])["tee"] == ["end"]
    assert prm(s, SB)["tee"] == ["start"] and prm(s, SB)["axis"] == [3000.0, 8000.0, 3000.0, 10000.0]
    assert joined(s, new_st[0], [x for x in k if x != new_st[0]][0])


def test_2_tee_와_no_join_을_함께_가진_줄기도_둘_다_뒤집는다(sess):
    s = _stem_model(sess)
    ok(s.run("wall.set", {"id": SB, "no_join": ["end"]}))
    ok(s.run("element.mirror", {"ids": [SB, HB], "axis": [0, 5000, 6000, 5000]}))
    p = prm(s, SB)
    assert p["tee"] == ["end"] and p["no_join"] == ["start"]
    ok(s.run("element.mirror", {"ids": [SB, HB], "axis": [0, 5000, 6000, 5000]}))
    p = prm(s, SB)
    assert p["tee"] == ["start"] and p["no_join"] == ["end"]                       # 두 번 대칭하면 원래대로


def test_2_이동_회전_복사_배열은_tee_와_no_join_을_바꾸지_않는다(sess):
    s = _stem_model(sess)
    ok(s.run("wall.set", {"id": SB, "no_join": ["end"]}))
    keep = (prm(s, SB)["tee"], prm(s, SB)["no_join"])
    arr = ok(s.run("element.copy", {"ids": [SB, HB], "dx": 800, "count": 3}))["ids"]
    assert [prm(s, x)["tee"] for x in arr if "tee" in prm(s, x)] == [keep[0]] * 3
    assert [prm(s, x)["no_join"] for x in arr if "no_join" in prm(s, x)] == [keep[1]] * 3
    ok(s.run("element.rotate", {"ids": [SB, HB], "center": [3000, 8000], "angle": 90}))
    assert (prm(s, SB)["tee"], prm(s, SB)["no_join"]) == keep
    ok(s.run("wall.move", {"id": SB, "dx": 10}))
    assert (prm(s, SB)["tee"], prm(s, SB)["no_join"]) == keep


def test_2_표식이_없는_벽의_대칭은_행에_새_키를_만들지_않는다(sess):
    s = blank(sess)
    before = set(prm(s, ST))
    ok(s.run("element.mirror", {"ids": [ST], "axis": [0, 5000, 6000, 5000]}))
    assert set(prm(s, ST)) == before and "tee" not in prm(s, ST) and "no_join" not in prm(s, ST)


def test_2_대칭_실행_취소와_전체_재생이_같다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    _stem_model(s)
    h0 = s.eng.state_hash()
    ok(s.run("element.mirror", {"ids": [SB, HB], "axis": [0, 5000, 6000, 5000]}))
    h1 = s.eng.state_hash()
    assert h1 != h0
    ok(s.run("history.undo"))
    assert s.eng.state_hash() == h0 and prm(s, SB)["tee"] == ["start"]
    ok(s.run("history.redo"))
    assert s.eng.state_hash() == h1 and prm(s, SB)["tee"] == ["end"]
    s.eng.sync()
    r = kit.full_check(s, tmp_path, validate=True)
    assert r["ok"], r["diffs"]
    s.close()


def test_2_곡선_벽_줄기도_대칭하면_끝_이름이_바뀐다(sess):
    s = sess
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    mkwall(s, HB, [0, 0, 6000, 0])
    q = ok(s.run("wall.arc", {"level": LV, "center": [5000, 0], "radius": 2000, "start_angle": 180, "end_angle": 120, "thickness": 200}))["id"]
    assert ok(s.run("join.tee", {"stem": q, "host": HB}))["end"] == "start" and prm(s, q)["tee"] == ["start"]
    ok(s.run("element.mirror", {"ids": [q, HB], "axis": [0, 1000, 6000, 1000]}))
    assert prm(s, q)["tee"] == ["end"]
    assert g_of(s).q(Q.wall_trim, q)[2] == "ok"


# ---------------------------------------------------------------- 3. model.check 의 wall_join_off
def joined_pair(s, a_axis=(0, 0, 3000, 0), b_axis=(3000, 0, 3000, 3000)):
    """A 의 끝과 B 의 시작이 (3000,0) 에서 만나 조인된 두 벽."""
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    mkwall(s, JA, list(a_axis))
    mkwall(s, JB, list(b_axis))
    ok(s.run("join.set", {"a": JA, "b": JB}))
    return s


def stale_join(s):
    """금지를 건 뒤 벽을 옮겨 조인 지점이 금지한 끝으로 간다(wall.set no_join 은 그때의 조인만 푼다): A 의 시작 금지, A 를 (3000,0)~(6000,0) 으로."""
    joined_pair(s)
    assert ok(s.run("wall.set", {"id": JA, "no_join": ["start"]})) == {"id": JA}    # 지금 조인 지점은 A 의 끝이라 풀리지 않는다
    ok(s.run("wall.set", {"id": JA, "axis": [3000, 0, 6000, 0]}))
    assert joined(s, JA, JB)
    return s


def chk(s, **kw):
    return ok(s.run("model.check", kw))


def rows(r, c="wall_join_off"):
    return [i for i in r["items"] if i["check"] == c]


def test_3_재현_금지를_건_뒤_옮겨_금지한_끝에_걸린_조인을_점검이_알려준다(sess):
    """main 에서는 wall_join_off 가 알 수 없는 항목(SCHEMA_INVALID)이고 기본 점검에도 이 조인이 나오지 않았다."""
    s = stale_join(sess)
    r = chk(s)
    assert r["counts"]["wall_join_off"] == 1 and r["problems"] >= 1
    (it,) = rows(r)
    assert it["ids"] == sorted([JA, JB]) and JA in it["msg"] and "start" in it["msg"] and "no_join" in it["msg"] and len(it["msg"]) <= 120
    assert rows(chk(s, checks=["wall_join_off"]))[0] == it
    ok(s.run("join.clear", {"a": JA, "b": JB}))                                    # 푸는 것은 join.clear
    assert chk(s)["counts"]["wall_join_off"] == 0 and not rows(chk(s))


def test_3_금지를_쓰지_않은_모델은_응답이_이전과_같다(sess):
    s = blank(sess)
    ok(s.run("join.tee", {"stem": ST, "host": H1}))
    r = chk(s)
    assert list(r["counts"]) == ["short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open"]   # 이전 여섯 항목만, 순서도 같다
    assert "wall_join_off" not in str(r)
    assert set(r) == {"counts", "problems", "items"} and r["items"] == []
    r2 = chk(s, checks=["wall_join_off"])                                          # 고르면 늘 본다
    assert r2["counts"] == {"wall_join_off": 0} and r2["items"] == []


def test_3_금지를_쓰면_항목이_기본에_들고_쓰지_않게_되면_다시_빠진다(sess):
    s = joined_pair(sess)
    assert "wall_join_off" not in chk(s)["counts"]
    ok(s.run("wall.set", {"id": JA, "no_join": ["start"]}))
    r = chk(s)
    assert list(r["counts"])[-1] == "wall_join_off" and r["counts"]["wall_join_off"] == 0   # 이전 항목 뒤에 붙는다
    ok(s.run("wall.set", {"id": JA, "no_join": []}))
    assert "wall_join_off" not in chk(s)["counts"]


def test_3_걸리지_않은_끝의_금지는_잡지_않는다(sess):
    s = joined_pair(sess)
    ok(s.run("wall.set", {"id": JA, "no_join": ["start"]}))                        # 조인 지점은 A 의 끝
    ok(s.run("wall.set", {"id": JB, "no_join": ["end"]}))                          # 조인 지점은 B 의 시작
    r = chk(s)
    assert r["counts"]["wall_join_off"] == 0 and joined(s, JA, JB)


def test_3_양쪽이_모두_금지한_끝에_걸리면_한_줄에_두_끝을_적는다(sess):
    s = stale_join(sess)
    ok(s.run("wall.set", {"id": JB, "no_join": ["end"]}))                          # B 의 끝 (3000,3000) 은 조인 지점이 아니다
    ok(s.run("wall.set", {"id": JB, "axis": [3000, 3000, 3000, 0]}))               # B 의 끝이 (3000,0) 으로 간다
    r = chk(s)
    (it,) = rows(r)
    assert r["counts"]["wall_join_off"] == 1 and it["ids"] == sorted([JA, JB])
    assert JA in it["msg"] and JB in it["msg"] and "start" in it["msg"] and "end" in it["msg"] and len(it["msg"]) <= 120


def test_3_T_몸통의_끝_금지는_줄기를_잡지_않는다(sess):
    """T 몸통은 끝이 걸리지 않는다(commands._join_end 와 같은 규칙)."""
    s = blank(sess)
    ok(s.run("join.tee", {"stem": ST, "host": H1}))
    ok(s.run("wall.set", {"id": H1, "no_join": ["start", "end"]}))
    assert joined(s, ST, H1) and chk(s)["counts"]["wall_join_off"] == 0


def test_3_T_줄기_끝이_금지한_끝이_되면_잡는다(sess):
    s = blank(sess)
    ok(s.run("wall.set", {"id": ST, "no_join": ["end"]}))                          # T 가 걸릴 시작 끝은 허용
    ok(s.run("join.tee", {"stem": ST, "host": H1}))
    assert chk(s)["counts"]["wall_join_off"] == 0
    ok(s.run("wall.set", {"id": ST, "axis": [3000, 3000, 3000, 0]}))               # 줄기를 뒤집어 H1 에 닿는 끝이 금지한 끝이 된다
    (it,) = rows(chk(s))
    assert it["ids"] == sorted([ST, H1]) and ST in it["msg"] and "end" in it["msg"]


def test_3_점검은_아무것도_바꾸지_않고_증분과_전체가_같다(sess):
    s = stale_join(sess)
    h = s.eng.hashes()
    chk(s)
    assert s.eng.hashes() == h
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)


def test_3_레벨_인자는_금지를_건_벽의_레벨만_본다(sess):
    s = stale_join(sess)
    ok(s.run("level.create", {"id": F.LV2, "name": "2F", "elevation": 3000}))
    assert chk(s, level=LV)["counts"]["wall_join_off"] == 1
    r = chk(s, level=F.LV2)
    assert r["counts"]["wall_join_off"] == 0 and not r["items"]


def _phased(s):
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.add", {"name": P2}))
    return s


def test_3_위상_금지를_건_벽이_범위에_있으면_상대가_철거돼도_보고한다(sess):
    """조인은 뷰·위상과 무관한 모델 기하(124.5)라 상대 벽(B)이 그 위상에 없어도 금지한 벽(A)이 범위에 있으면 보고한다."""
    s = stale_join(sess)
    _phased(s)
    ok(s.run("phase.set", {"ids": [JB], "demolished": P1}))
    r = chk(s, phase=P1)
    assert r["counts"]["wall_join_off"] == 1 and rows(r)[0]["ids"] == sorted([JA, JB])
    assert r["skipped_by_phase"]["elements"] == 1                                  # 뺀 요소는 B 하나다(점검 범위 밖)
    assert chk(s)["counts"]["wall_join_off"] == 1                                  # phase 인자가 없어도 같다


def test_3_위상_금지를_건_벽이_범위_밖이면_보고하지_않는다(sess):
    s = stale_join(sess)
    _phased(s)
    ok(s.run("phase.set", {"ids": [JA], "created": P2}))
    assert chk(s, phase=P1)["counts"]["wall_join_off"] == 0                        # 신설이 끝났을 때 A 는 아직 없다
    assert chk(s, phase=P2)["counts"]["wall_join_off"] == 1
    assert chk(s)["counts"]["wall_join_off"] == 1


def _opts(s):
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    ok(s.run("dopt.assign", {"ids": [JA], "set": SET, "option": OA}))
    ok(s.run("dopt.assign", {"ids": [JB], "set": SET, "option": OB}))
    return s


def test_3_옵션_금지를_건_벽이_구성에_있으면_다른_옵션의_상대도_보고한다(sess):
    s = _opts(stale_join(sess))
    r = chk(s, options={SET: OA})
    assert r["counts"]["wall_join_off"] == 1 and r["design_options"]["excluded"] == 1       # B(B안)는 구성 밖이지만 A 의 금지는 범위 안
    assert chk(s, options={SET: OB})["counts"]["wall_join_off"] == 0                        # A(A안)가 구성 밖
    assert chk(s, options="all")["counts"]["wall_join_off"] == 1


def test_3_뷰는_그_뷰의_위상과_옵션을_따른다(sess):
    s = _opts(_phased(stale_join(sess)))
    ok(s.run("phase.set", {"ids": [JA], "created": P2}))
    V1, V2 = kit.mkid("4", 1401), kit.mkid("4", 1402)
    for v, ph, op in ((V1, P1, OA), (V2, P2, OA)):
        ok(s.run("view.create", {"id": v, "name": f"뷰 {ph}", "type": "plan", "level": LV, "cut_height": 1200}))
        ok(s.run("view.phase.set", {"id": v, "phase": ph}))
        ok(s.run("view.dopt.set", {"id": v, "set": SET, "option": op}))

    def body(r):
        return {k: v for k, v in r.items() if k != "design_options"}

    assert chk(s, view=V1)["counts"]["wall_join_off"] == 0 and body(chk(s, view=V1)) == body(chk(s, phase=P1, options={SET: OA}))
    assert chk(s, view=V2)["counts"]["wall_join_off"] == 1 and body(chk(s, view=V2)) == body(chk(s, phase=P2, options={SET: OA}))


def test_3_항목을_고르는_인자_검사(sess):
    s = stale_join(sess)
    bad(s.run("model.check", {"checks": ["wall_join_offf"]}), "SCHEMA_INVALID")
    r = chk(s, checks=["short_wall", "wall_join_off"])
    assert list(r["counts"]) == ["short_wall", "wall_join_off"]                    # 항목 순서는 고정 순서
    r = chk(s, checks=["short_wall", "overlap_wall"])
    assert "wall_join_off" not in r["counts"]                                      # 고르지 않으면 안 본다
