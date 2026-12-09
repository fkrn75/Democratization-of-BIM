# SPDX-License-Identifier: MPL-2.0
"""W2 예순네 번째 PR 기능 3(옵션 간 복사 dopt.copy, baseline.md 123절).

한 옵션의 요소들을 같은 세트의 다른 옵션으로 복사한다(호스트된 문·창 포함, 새 id, 한 트랜잭션, 한 번의 실행 취소).
1. 복사: 같은 자리·같은 값으로 새 id 에 복사하고 복사본만 대상 옵션에 속한다(원본은 그대로), 문·창은 새 벽에 놓인다
2. 고르기: 생략하면 원본 옵션의 복사할 수 있는 요소 전부(호스트 없는 문·창은 건너뛰고 알린다), ids 를 주면 그것만
3. 거절: 없는 세트·옵션 DOPT_UNKNOWN, 원본 = 대상·원본 옵션에 없는 요소·호스트 없는 문 CONSTRAINT
4. 한 트랜잭션: 실행 취소 한 번에 모두 돌아온다, dry_run·저장·재열기·위상 속성 이어받기
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import dopts as DO
from dobim_core import fixture as F
from dobim_core import viewopt as OPV

SET, SET2, A, B, C3 = "로비 배치", "외벽 안", "A안", "B안", "C안"
VP = kit.mkid("4", 901)


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def own(s, eid):
    return ok(s.run("element.get", {"id": eid}))["psets"].get("DesignOption")


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


@pytest.fixture
def op(base):
    """세트 하나(A안·B안·C안, 주 옵션 A안) + B안에 속한 벽 W1 과 호스트된 문 D1."""
    ok(base.run("dopt.set.add", {"name": SET, "options": [A, B, C3]}))
    assert ok(base.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": B}))["hosted"] == [F.D1]
    return base


# ---------------------------------------------------------------- 1. 복사
def test_1_복사본은_새_id_로_같은_자리에_생기고_대상_옵션에_속한다_원본은_그대로(op):
    r = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A}))
    assert r["count"] == 2 and r["sources"] == [F.W1, F.D1] and r["skipped"] == []
    nw, nd = r["ids"]
    assert F.W1 not in r["ids"] and F.D1 not in r["ids"] and nw != nd
    w0, w1 = op.eng.st.el[F.W1], op.eng.st.el[nw]
    assert w1["kind"] == "wall" and w1["params"]["axis"] == w0["params"]["axis"] and w1["params"]["thickness"] == w0["params"]["thickness"] and w1["params"]["height"] == w0["params"]["height"]
    d1 = ok(op.run("element.get", {"id": nd}))
    assert d1["kind"] == "door" and d1["relations"]["hosts"] == [f"<-{nw}"]                    # 문은 새 벽에 놓인다
    assert d1["params"]["offset"] == op.eng.st.el[F.D1]["params"]["offset"] and d1["params"]["width"] == op.eng.st.el[F.D1]["params"]["width"]
    assert own(op, nw) == own(op, nd) == {"OptionSet": SET, "Option": A}                        # 복사본은 대상 옵션
    assert own(op, F.W1) == own(op, F.D1) == {"OptionSet": SET, "Option": B}                  # 원본은 그대로
    assert ok(op.run("model.validate", {}))["errors"] == 0


def test_1_뷰가_고른_옵션에_따라_원본과_복사본이_번갈아_보인다(op):
    r = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A}))
    nw = r["ids"][0]
    ok(op.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": F.LV1}))
    for opt, shown, hidden in ((A, nw, F.W1), (B, F.W1, nw)):
        ok(op.run("view.dopt.set", {"id": VP, "set": SET, "option": opt}))
        op.eng.sync()
        hs = op.eng.g.q(OPV.hidden_set, VP)
        assert hidden in hs and shown not in hs, opt
    st = ok(op.run("dopt.list", {}))["sets"][0]
    assert {o["name"]: o["elements"] for o in st["options"]} == {A: 2, B: 2, C3: 0}


def test_1_다른_옵션으로도_복사하고_원본_옵션이_주_옵션이어도_된다(op):
    r = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": C3}))
    assert own(op, r["ids"][0]) == {"OptionSet": SET, "Option": C3}
    r2 = ok(op.run("dopt.copy", {"set": SET, "from_option": A, "to_option": B}))               # A안(주 옵션)에는 소속 요소가 없다
    assert r2["count"] == 0 and r2["ids"] == []


def test_1_위상_속성은_복사본이_이어받는다(op):
    ok(op.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(op.run("phase.add", {"name": "신설"}))
    ok(op.run("phase.set", {"ids": [F.W1], "created": "신설"}))
    r = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A, "ids": [F.W1]}))
    pw = ok(op.run("element.get", {"id": r["ids"][0]}))["psets"]
    assert pw["Phasing"] == ok(op.run("element.get", {"id": F.W1}))["psets"]["Phasing"]
    assert pw["DesignOption"]["Option"] == A


# ---------------------------------------------------------------- 2. 고르기
def test_2_ids_를_주면_그_요소만_복사하고_벽의_문은_함께_간다(op):
    ok(op.run("wall.create", {"id": kit.mkid("1", 901), "level": F.LV1, "axis": [0, 9000, 3000, 9000], "thickness": 200, "height": 3000}))
    ok(op.run("dopt.assign", {"ids": [kit.mkid("1", 901)], "set": SET, "option": B}))
    r = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A, "ids": [kit.mkid("1", 901)]}))
    assert r["count"] == 1 and r["sources"] == [kit.mkid("1", 901)]                                # 다른 벽의 W1·D1 은 가지 않는다
    r2 = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": C3, "ids": [F.W1]}))
    assert r2["count"] == 2 and r2["sources"] == [F.W1, F.D1]


def test_2_호스트가_원본_옵션에_없는_문은_생략_때_건너뛰고_알린다(op):
    ok(op.run("dopt.unassign", {"ids": [F.W1], "hosted": False}))                                  # 벽은 주 모델로, 문은 B안에 남긴다
    assert own(op, F.W1) is None and own(op, F.D1) == {"OptionSet": SET, "Option": B}
    r = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A}))
    assert r["count"] == 0 and [(x["id"], x["kind"]) for x in r["skipped"]] == [(F.D1, "door")]
    err(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A, "ids": [F.D1]}), "CONSTRAINT")   # 직접 고르면 호스트와 함께 고르라고 거절한다


# ---------------------------------------------------------------- 3. 거절
def test_3_없는_세트_옵션은_DOPT_UNKNOWN(op):
    h = hashes(op)
    err(op.run("dopt.copy", {"set": "없는 세트", "from_option": B, "to_option": A}), "DOPT_UNKNOWN")
    err(op.run("dopt.copy", {"set": SET, "from_option": "없는 옵션", "to_option": A}), "DOPT_UNKNOWN")
    e = err(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": "없는 옵션"}), "DOPT_UNKNOWN")
    assert e["details"]["options"] == [A, B, C3]
    assert hashes(op) == h


def test_3_다른_세트의_옵션으로는_복사하지_않는다(op):
    ok(op.run("dopt.set.add", {"name": SET2, "options": ["가안", "나안"]}))
    h = hashes(op)
    err(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": "나안"}), "DOPT_UNKNOWN")      # 대상 옵션이 다른 세트의 것
    err(op.run("dopt.copy", {"set": SET2, "from_option": "가안", "to_option": "나안", "ids": [F.W1]}), "CONSTRAINT")   # 요소가 다른 세트 소속
    assert hashes(op) == h


def test_3_원본_옵션과_대상_옵션이_같거나_원본_옵션에_없는_요소는_거절한다(op):
    h = hashes(op)
    err(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": B}), "CONSTRAINT")
    e = err(op.run("dopt.copy", {"set": SET, "from_option": A, "to_option": C3, "ids": [F.W1]}), "CONSTRAINT")
    assert e["details"]["option"] == B and e["details"]["element"] == F.W1
    err(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A, "ids": [F.W2]}), "CONSTRAINT")   # 주 모델 요소
    err(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A, "ids": ["9" * 22]}), "NOT_FOUND")
    assert hashes(op) == h


def test_3_옵션을_쓰지_않은_프로젝트는_거절한다(base):
    h = hashes(base)
    err(base.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A}), "DOPT_UNKNOWN")
    assert hashes(base) == h and DO.ID not in base.eng.st.el


# ---------------------------------------------------------------- 4. 한 트랜잭션·id·저장
def test_4_실행_취소_한_번에_복사본이_모두_사라진다(op):
    h = hashes(op)
    r = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A}))
    assert hashes(op) != h and all(i in op.eng.st.el for i in r["ids"])
    ok(op.run("history.undo", {}))
    assert hashes(op) == h and not any(i in op.eng.st.el for i in r["ids"])
    ok(op.run("history.redo", {}))
    assert all(i in op.eng.st.el for i in r["ids"])


def test_4_dry_run_은_아무것도_바꾸지_않는다(op):
    h = hashes(op)
    r = op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A}, dry_run=True)
    assert r["ok"] and hashes(op) == h


def test_4_new_ids_를_주면_그_id_를_쓴다(op):
    n1, n2 = kit.mkid("1", 911), kit.mkid("2", 911)
    r = ok(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A, "new_ids": [n1, n2]}))
    assert r["ids"] == [n1, n2] and op.eng.st.el[n1]["kind"] == "wall"
    err(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": C3, "new_ids": [kit.mkid("1", 912)]}), "CONSTRAINT")   # 개수가 다르다
    err(op.run("dopt.copy", {"set": SET, "from_option": B, "to_option": C3, "new_ids": [n1, kit.mkid("2", 912)]}), "CONSTRAINT")   # 이미 있는 id


def test_4_저장하고_다시_열어도_같다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    for n, a in F.SCRIPT:
        ok(s.run(n, a))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": B}))
    r = ok(s.run("dopt.copy", {"set": SET, "from_option": B, "to_option": A}))
    h = hashes(s)
    s.close()
    s = kit.Session(tmp_path / "a.dobim", create=False)
    try:
        assert hashes(s) == h and own(s, r["ids"][0]) == {"OptionSet": SET, "Option": A}
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()
