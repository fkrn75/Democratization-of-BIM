# SPDX-License-Identifier: MPL-2.0
"""W2 백열한 번째 PR(baseline.md 170절): 가져온 프로젝트에서 되돌리기 뒤에는 IFC 투영만 다시 만든다. 상태·그래프(도면 캐시)·외래 형상은 살아 있고,
결과는 새로 연 것과 같다. 다시 만들기에 실패하면 전체 복구, 그것도 실패하면 ENGINE_TAINTED 다.

합성 좌표만 쓴다."""
import ifcopenshell
import pytest

from dobim_core import dispatch, fixture as F, foreign_geom as FG
from dobim_core.engine import Engine
from test_w2_defect_undo import S, imported, ok, run

VIEW = "4000000000000000000200"


@pytest.fixture(scope="module")
def mixed_text(tmp_path_factory) -> str:
    """저작 픽스처를 내보낸 뒤 벽 하나의 의도를 떼어 만든 파일(외래 요소와 저작 벽 W3 가 섞인다)."""
    src = S.Bench(tmp_path_factory.mktemp("src"))
    S.build_authored(src)
    f = ifcopenshell.file.from_string(src.export("a.ifc").read_text(encoding="utf-8"))
    wall = f.by_guid(F.W2)
    for rel in list(wall.IsDefinedBy):
        if getattr(rel, "RelatingPropertyDefinition", None) is not None and rel.RelatingPropertyDefinition.Name == "DoBIM_Intent":
            f.remove(rel)
    return f.to_string()


def linework(w) -> dict:
    return run(w, "view.linework", {"id": VIEW})


def opened(tmp_path, text):
    w = imported(tmp_path, text)
    run(w, "view.create", {"id": VIEW, "name": "EN", "type": "elevation", "dir": "N"})
    run(w, "model.hash")
    linework(w)
    eng = w.env.engine("p.dobim")
    assert eng.st.el[F.W2]["origin"] == "foreign" and eng.st.el[F.W3]["origin"] == "authored"
    return w, eng


def fresh(w) -> tuple:
    env = dispatch.Env(w.ws, "fresh")
    try:
        got = [dispatch.run(env, n, a, project="p.dobim") for n, a in (("model.hash", {}), ("view.linework", {"id": VIEW}))]
        assert all(r["ok"] for r in got), got
        return got[0]["result"]["ifc"], got[1]["result"]
    finally:
        env.close()


def edit_and_undo(w):
    run(w, "pset.set", {"id": F.W3, "pset": "Note", "prop": "memo", "value": "x"})
    linework(w)
    run(w, "history.undo")
    w.env.engine("p.dobim")._clean.clear()   # 견줄 기록이 없으면 다시 만든다(172절부터 속성 되돌리기도 기록과 같으면 살아 있는 투영을 둔다)


def test_되돌리기_뒤_해시해도_그래프와_도면_캐시와_외래_형상이_살아_있다(tmp_path, mixed_text):
    w, eng = opened(tmp_path, mixed_text)
    before = run(w, "model.hash")["ifc"]
    edit_and_undo(w)
    graph, old, store, count = eng.g, eng.ifc, getattr(eng.ifc, FG._STORE), eng.g.recomputes
    drawn = linework(w)   # 속성을 되돌린 뒤의 첫 조회가 투영을 다시 만든다(백열다섯 번째 PR, baseline.md 174절: 조회가 속성을 읽기 전에)
    assert eng.ifc is not old and eng.g is graph
    assert getattr(eng.ifc, FG._STORE) is store   # 정리 메시는 새 모델에 이어 붙인다
    assert run(w, "model.hash")["ifc"] == before
    after = eng.g.recomputes
    assert linework(w) == drawn
    assert eng.g.recomputes == after   # 다시 투영한 뒤의 도면은 캐시에서 나온다
    assert after - count < 50   # 다시 투영하며 벽 명세를 처음부터 계산하지 않는다
    assert (before, drawn) == fresh(w)


def test_롤백_뒤_해시도_그래프를_둔다(tmp_path, mixed_text):
    w, eng = opened(tmp_path, mixed_text)
    before = run(w, "model.hash")["ifc"]
    ok(w.run("wall.set", {"id": F.W3, "height": 2900}, project="p.dobim", dry_run=True))
    graph = eng.g
    assert run(w, "model.hash")["ifc"] == before
    assert eng.g is graph and (before, linework(w)) == fresh(w)


def test_다른_연결의_편집과_되돌리기를_따라잡은_뒤에도_새로_연_것과_같다(tmp_path, mixed_text):
    w, eng = opened(tmp_path, mixed_text)
    edit_and_undo(w)   # 이 연결은 낡음 표시를 쥔 채
    other = dispatch.Env(w.ws, "other")
    try:
        for name, args in (("wall.set", {"id": F.W3, "height": 3100}), ("wall.set", {"id": F.W3, "thickness": 260}), ("history.undo", {})):
            ok(dispatch.run(other, name, args, project="p.dobim"))
    finally:
        other.close()
    graph = eng.g
    got = run(w, "model.hash")["ifc"]
    assert eng.g is graph and (got, linework(w)) == fresh(w)


def test_다시_투영에_실패하면_전체_복구로_넘어간다(tmp_path, mixed_text, monkeypatch):
    w, eng = opened(tmp_path, mixed_text)
    before = run(w, "model.hash")["ifc"]
    edit_and_undo(w)

    def boom(self):
        raise RuntimeError("주입")

    monkeypatch.setattr(Engine, "_reproject", boom)
    graph = eng.g
    assert run(w, "model.hash")["ifc"] == before
    assert eng.g is not graph and eng.tainted is None and not eng._ifc_stale


def test_전체_복구도_실패하면_ENGINE_TAINTED_이고_원인이_사라지면_회복한다(tmp_path, mixed_text, monkeypatch):
    w, eng = opened(tmp_path, mixed_text)
    before = run(w, "model.hash")["ifc"]
    edit_and_undo(w)

    def boom(self):
        raise RuntimeError("주입")

    monkeypatch.setattr(Engine, "_reproject", boom)
    monkeypatch.setattr(Engine, "_load", boom)
    r = w.run("model.hash", {}, project="p.dobim")
    assert not r["ok"] and r["error"]["code"] == "ENGINE_TAINTED"
    monkeypatch.undo()
    assert run(w, "model.hash")["ifc"] == before
