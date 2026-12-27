# SPDX-License-Identifier: MPL-2.0
"""W2 백열세 번째 PR(baseline.md 172절): 속성·재료 되돌리기도 살아 있는 투영을 견줘 둔다.

합성 좌표만 쓴다."""
import pytest

from dobim_core import dispatch, fixture as F
from dobim_core.engine import Engine
from test_w2_defect_undo import ifc_hash, imported, ok, reopened_hash, run
from test_w2_hash_cost import authored  # noqa: F401  (픽스처)
from test_w2_undo_cost import reparses


@pytest.fixture()
def project(tmp_path, authored):
    return imported(tmp_path, authored)


def test_속성과_벽을_섞은_여러_단계_되돌리기는_다시_만들지_않고_다시_연_것과_같다(project, monkeypatch):
    w = project
    before = ifc_hash(w)
    run(w, "pset.set", {"id": F.W3, "pset": "Note", "prop": "memo", "value": "x"})
    ifc_hash(w)
    run(w, "wall.set", {"id": F.W3, "height": 2700})
    after = ifc_hash(w)
    calls = reparses(monkeypatch)
    for _ in range(2):
        run(w, "history.undo")
    assert ifc_hash(w) == before
    assert calls == []
    for _ in range(2):
        run(w, "history.redo")
    assert ifc_hash(w) == after   # 다시 실행으로 가는 상태의 기록은 속성을 직접 쓴 투영의 것이라 한 번 다시 만든다
    for _ in range(2):
        run(w, "history.undo")
    assert ifc_hash(w) == before
    assert reopened_hash(w) == before


def test_재료_되돌리기와_다시_실행은_다시_연_것과_같다(project):
    """새 재료를 만들었다 되돌리면 남은 재료 개체 때문에 견주기가 어긋나 다시 만들 수 있다: 어느 길이든 결과는 같아야 한다."""
    w = project
    before = ifc_hash(w)
    run(w, "material.set", {"id": F.W3, "name": "Concrete"})
    after = ifc_hash(w)
    run(w, "history.undo")
    assert ifc_hash(w) == before
    run(w, "history.redo")
    assert ifc_hash(w) == after
    run(w, "history.undo")
    assert reopened_hash(w) == before


def test_속성을_고친_미리보기_뒤에는_다시_만들지_않고_같다(project, monkeypatch):
    w = project
    before = ifc_hash(w)
    calls = reparses(monkeypatch)
    for _ in range(3):
        ok(w.run("pset.set", {"id": F.W3, "pset": "Note", "prop": "memo", "value": "x"}, project="p.dobim", dry_run=True))
        assert ifc_hash(w) == before
    assert calls == []
    assert reopened_hash(w) == before


def test_직접_쓴_투영의_기록하고는_속성_되돌리기를_견주지_않는다(project, monkeypatch):
    """되돌아갈 상태의 기록이 속성을 직접 쓴 투영의 것뿐이면 원본에서 다시 만든다."""
    w = project
    run(w, "pset.set", {"id": F.W3, "pset": "Note", "prop": "memo", "value": "x"})
    first = ifc_hash(w)
    run(w, "pset.set", {"id": F.W3, "pset": "Note", "prop": "memo", "value": "y"})
    ifc_hash(w)
    calls = reparses(monkeypatch)
    run(w, "history.undo")
    assert ifc_hash(w) == first
    assert calls == [1]
    assert reopened_hash(w) == first


def test_다른_연결에서_이어_편집해도_새로_연_것과_같다(project):
    w = project
    run(w, "pset.set", {"id": F.W3, "pset": "Note", "prop": "memo", "value": "x"})
    ifc_hash(w)
    other = dispatch.Env(w.ws, "other")
    try:
        ok(dispatch.run(other, "history.undo", {}, project="p.dobim"))
    finally:
        other.close()
    got = ifc_hash(w)
    assert reopened_hash(w) == got
    assert isinstance(w.env.engine("p.dobim"), Engine)
