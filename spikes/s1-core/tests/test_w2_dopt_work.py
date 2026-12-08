# SPDX-License-Identifier: MPL-2.0
"""W2 예순세 번째 PR 기능 2(작업 옵션, baseline.md 122절).

dopt.work.set 으로 현재 작업 옵션(없음 = 주 모델)을 정하면 *.create·*.place 로 만든 새 요소가 같은 트랜잭션에서 그 옵션에 소속된다.
1. 재현(이전 동작): 작업 옵션이 없으면 새 요소는 주 모델이다
2. 명령: 정하기·없애기·검사·dry_run·같은 값, 저장 규약(키가 없으면 이전과 같다)
3. 새 요소 표시: 어떤 명령이 표시하나·복사해 온 소속은 그대로·한 번의 실행 취소·위상과 함께
4. 이름 바꾸기가 따라가고 지우기는 거절한다(DOPT_IN_USE)
5. 저장·재열기·IFC 왕복·하위호환
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import dopts as DO
from dobim_core import fixture as F
from dobim_core import phases as PH

SET, A, B = "로비 배치", "A안", "B안"
N1, N2, N3 = kit.mkid("1", 801), kit.mkid("1", 802), kit.mkid("1", 803)
SO = kit.mkid("f", 801)


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def mkwall(s, eid, y=5000):
    return s.run("wall.create", {"id": eid, "level": F.LV1, "axis": [0, y, 3000, y], "thickness": 200, "height": 3000})


def own(s, eid):
    return ok(s.run("element.get", {"id": eid}))["psets"].get("DesignOption")


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


@pytest.fixture
def op(base):
    ok(base.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    return base


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_작업_옵션이_없으면_새_요소는_주_모델이다(op):
    ok(mkwall(op, N1))
    assert own(op, N1) is None                                           # 옵션에 넣지 않은 요소는 속성셋 자체가 없다
    assert "work" not in ok(op.run("dopt.list", {}))                     # 작업 옵션이 없으면 응답에 키가 없다
    assert "work" not in op.eng.st.el[DO.ID]["params"]


# ---------------------------------------------------------------- 2. 명령
def test_2_정하면_새_요소가_그_옵션에_속한다_없애면_다시_주_모델이다(op):
    r = ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    assert r == {"work": {"set": SET, "option": B}, "changed": True}
    assert ok(op.run("dopt.list", {}))["work"] == {"set": SET, "option": B}
    ok(mkwall(op, N1))
    assert own(op, N1) == {"OptionSet": SET, "Option": B}
    assert ok(op.run("dopt.work.set", {"reset": True})) == {"work": None, "changed": True}
    ok(mkwall(op, N2, 6000))
    assert own(op, N2) is None
    assert own(op, N1) == {"OptionSet": SET, "Option": B}                # 이미 만든 요소는 그대로


def test_2_같은_값은_바뀌지_않고_없는_세트_옵션은_거절한다(op):
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    assert ok(op.run("dopt.work.set", {"set": SET, "option": B}))["changed"] is False
    err(op.run("dopt.work.set", {"set": "없는 세트", "option": B}), "DOPT_UNKNOWN")
    err(op.run("dopt.work.set", {"set": SET, "option": "없는 옵션"}), "DOPT_UNKNOWN")
    for bad in ({}, {"set": SET}, {"option": B}, {"set": SET, "option": B, "reset": True}):
        assert not op.run("dopt.work.set", bad)["ok"]
    assert ok(op.run("dopt.work.set", {"reset": True}))["changed"] is True
    assert ok(op.run("dopt.work.set", {"reset": True}))["changed"] is False


def test_2_옵션_세트가_없는_프로젝트의_reset_은_아무것도_바꾸지_않는다(base):
    h = hashes(base)
    assert ok(base.run("dopt.work.set", {"reset": True})) == {"work": None, "changed": False}
    assert hashes(base) == h and DO.ID not in base.eng.st.el
    err(base.run("dopt.work.set", {"set": SET, "option": A}), "DOPT_UNKNOWN")


def test_2_dry_run_은_저장하지_않는다(op):
    h = hashes(op)
    r = op.run("dopt.work.set", {"set": SET, "option": B}, dry_run=True)
    assert r["ok"] and hashes(op) == h and "work" not in op.eng.st.el[DO.ID]["params"]


def test_2_주_옵션을_작업_옵션으로_해도_소속이_표시된다(op):
    ok(op.run("dopt.work.set", {"set": SET, "option": A}))
    ok(mkwall(op, N1))
    assert own(op, N1) == {"OptionSet": SET, "Option": A}


# ---------------------------------------------------------------- 3. 새 요소 표시
def test_3_만드는_명령_묶음만_표시한다_위상과_같다(op):
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    ok(op.run("solid.create", {"id": SO, "level": F.LV1, "form": "prism", "polygon": [[0, 0], [100, 0], [100, 100]], "z0": 0, "z1": 100}))
    assert own(op, SO) == {"OptionSet": SET, "Option": B}
    ok(mkwall(op, N1))
    ok(op.run("pset.set", {"id": F.W1, "pset": "Pset_WallCommon", "prop": "IsExternal", "value": True}))   # 기존 요소를 고치는 명령은 표시하지 않는다
    assert own(op, F.W1) is None


def test_3_복사해_온_소속은_그대로_두고_옵션_명령은_표시하지_않는다(op):
    ok(op.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": A}))
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    ok(op.run("dopt.unassign", {"ids": [F.W1]}))                         # dopt.* 는 새 요소를 만들지 않는다
    assert own(op, F.W1) is None
    ok(op.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": A}))
    assert own(op, F.W1) == {"OptionSet": SET, "Option": A}              # 작업 옵션이 B 여도 명시한 소속이 이긴다


def test_3_한_번의_실행_취소로_새_요소와_소속이_함께_돌아온다(op):
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    before = hashes(op)
    ok(mkwall(op, N1))
    assert own(op, N1) is not None
    ok(op.run("history.undo", {}))
    assert N1 not in op.eng.st.el and hashes(op) == before
    assert ok(op.run("dopt.list", {}))["work"] == {"set": SET, "option": B}   # 작업 옵션은 그대로
    ok(op.run("history.redo", {}))
    assert own(op, N1) == {"OptionSet": SET, "Option": B}


def test_3_위상의_생성_위상_표시와_함께_쓴다(op):
    ok(op.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(op.run("phase.add", {"name": "신설"}))
    ok(op.run("phase.work.set", {"phase": "신설"}))
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    ok(mkwall(op, N1))
    assert own(op, N1) == {"OptionSet": SET, "Option": B}
    assert ok(op.run("element.get", {"id": N1}))["psets"][PH.PSET][PH.P_CREATED] == "신설"


def test_3_작업_옵션의_새_요소는_뷰가_그_옵션을_고를_때만_보인다(op):
    V = F.V1
    ok(op.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    ok(mkwall(op, N1))
    op.eng.sync()
    from dobim_core import viewopt as OPV
    assert N1 in op.eng.g.q(OPV.hidden_set, V)                           # 뷰가 주 옵션(A안)을 보므로 B안에 만든 벽은 숨는다
    ok(op.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    op.eng.sync()
    assert not op.eng.g.q(OPV.hidden_set, V)


# ---------------------------------------------------------------- 4. 이름 바꾸기·지우기
def test_4_이름을_바꾸면_작업_옵션이_따라간다(op):
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    ok(op.run("dopt.rename", {"set": SET, "name": B, "new_name": "B2안"}))
    assert ok(op.run("dopt.list", {}))["work"] == {"set": SET, "option": "B2안"}
    ok(op.run("dopt.set.rename", {"name": SET, "new_name": "로비"}))
    assert ok(op.run("dopt.list", {}))["work"] == {"set": "로비", "option": "B2안"}
    ok(mkwall(op, N1))
    assert own(op, N1) == {"OptionSet": "로비", "Option": "B2안"}
    ok(op.run("history.undo", {}))
    ok(op.run("history.undo", {}))
    assert ok(op.run("dopt.list", {}))["work"] == {"set": SET, "option": "B2안"}   # 이름 바꾸기 한 번이 한 번의 실행 취소


def test_4_작업_옵션으로_쓰는_옵션과_세트는_지울_수_없다(op):
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    e = err(op.run("dopt.delete", {"set": SET, "name": B}), "DOPT_IN_USE")
    assert e["details"]["work"] is True and "작업 옵션" in e["message"]
    err(op.run("dopt.set.delete", {"name": SET}), "DOPT_IN_USE")
    ok(op.run("dopt.add", {"set": SET, "name": "C안"}))
    ok(op.run("dopt.delete", {"set": SET, "name": "C안"}))               # 작업 옵션이 아닌 옵션은 지워진다
    ok(op.run("dopt.work.set", {"reset": True}))
    ok(op.run("dopt.delete", {"set": SET, "name": B}))                   # 없앤 뒤에는 지워진다


def test_4_주_옵션을_바꾸거나_옵션을_더해도_작업_옵션은_그대로다(op):
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    ok(op.run("dopt.main", {"set": SET, "name": B}))
    ok(op.run("dopt.add", {"set": SET, "name": "C안"}))
    assert ok(op.run("dopt.list", {}))["work"] == {"set": SET, "option": B}


# ---------------------------------------------------------------- 5. 저장·왕복·하위호환
def test_5_저장하고_다시_열어도_작업_옵션이_남는다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    for n, a in F.SCRIPT:
        ok(s.run(n, a))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.work.set", {"set": SET, "option": B}))
    ok(mkwall(s, N1))
    h = hashes(s)
    s.close()
    s = kit.Session(tmp_path / "a.dobim", create=False)
    try:
        assert hashes(s) == h and ok(s.run("dopt.list", {}))["work"] == {"set": SET, "option": B}
        assert own(s, N1) == {"OptionSet": SET, "Option": B}
        assert ok(s.run("model.validate", {}))["errors"] == 0
        ok(mkwall(s, N2, 6000))
        assert own(s, N2) == {"OptionSet": SET, "Option": B}
    finally:
        s.close()


def test_5_ifc_왕복에서_작업_옵션_정의가_되살아난다(tmp_path):
    from dobim_core import dispatch
    s = kit.Session(tmp_path / "a.dobim")
    for n, a in F.SCRIPT:
        ok(s.run(n, a))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.work.set", {"set": SET, "option": B}))
    r = s.run("ifc.export", {"path": "o.ifc", "design_options": "all"})
    if not r["ok"]:
        r = s.run("ifc.export", {"path": "o.ifc", "design_options": "all"}, confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], r
    s.close()
    env = dispatch.Env(tmp_path, "t")
    try:
        r = dispatch.run(env, "ifc.import", {"source": "o.ifc", "path": "b.dobim"})
        assert r["ok"], r
        r = dispatch.run(env, "dopt.list", {}, project="b.dobim")
        assert r["ok"] and r["result"]["work"] == {"set": SET, "option": B}, r
    finally:
        env.close()


def test_5_정했다_없앤_프로젝트는_처음과_같은_저장_상태다(op):
    h = hashes(op)
    ok(op.run("dopt.work.set", {"set": SET, "option": B}))
    assert hashes(op) != h
    ok(op.run("dopt.work.set", {"reset": True}))
    assert hashes(op) == h and "work" not in op.eng.st.el[DO.ID]["params"]


def test_5_옵션을_쓰지_않은_프로젝트는_새_요소_표시_분기를_타지_않는다(base):
    h = hashes(base)
    ok(mkwall(base, N1))
    assert own(base, N1) is None and DO.ID not in base.eng.st.el and not base.eng.st.do
    ok(base.run("history.undo", {}))
    assert hashes(base) == h


def test_5_행_검사는_작업_옵션_모양을_본다():
    good = {"name": "doptions", "sets": [{"name": SET, "options": [A, B], "main": A}]}
    assert DO.params_error({**good, "work": {"set": SET, "option": B}}) is None
    for bad in ({"set": SET}, {"set": SET, "option": "없음"}, {"set": "없음", "option": B}, {"set": SET, "option": B, "x": 1}, "B", None):
        assert DO.params_error({**good, "work": bad}) is not None, bad
    assert DO.params_of(good["sets"], (SET, B))["work"] == {"set": SET, "option": B}
    assert "work" not in DO.params_of(good["sets"])
    assert DO.work_of(None) is None and DO.work_of(good) is None and DO.work_of({**good, "work": {"set": SET, "option": B}}) == (SET, B)
