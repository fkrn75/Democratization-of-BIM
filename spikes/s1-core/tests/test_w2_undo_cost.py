# SPDX-License-Identifier: MPL-2.0
"""W2 백열두 번째 PR(baseline.md 171절): 가져온 프로젝트의 되돌리기·롤백 뒤에 IFC 를 다시 만들지 않는 조건.

합성 좌표만 쓴다."""
import pytest

from dobim_core import fixture as F
from dobim_core.engine import Engine
from test_w2_defect_undo import ifc_hash, imported, reopened_hash, run
from test_w2_import_robust import clean  # noqa: F401  (픽스처)


def reparses(monkeypatch) -> list:
    """원본에서 IFC 를 다시 만든 횟수."""
    calls: list = []
    real = Engine._reproject
    monkeypatch.setattr(Engine, "_reproject", lambda self: (calls.append(1), real(self))[1])
    return calls


# ------------------------------------------------------------ 다시 만들지 않는 조건

VALUE_EDITS = [
    ("wall.set", {"id": F.W1, "height": 2700}),
    ("wall.set", {"id": F.W1, "name": "바꾼 이름"}),
    ("wall.move", {"id": F.W1, "dx": 0, "dy": 40}),
    ("element.delete", {"id": F.W2}),
    ("wall.create", {"level": F.LV1, "axis": [0, 12000, 4000, 12000], "thickness": 200}),
]


@pytest.mark.parametrize("name,args", VALUE_EDITS)
def test_투영_사이에_없던_편집의_되돌리기는_IFC_를_다시_만들지_않는다(tmp_path, clean, name, args, monkeypatch):
    """편집과 되돌리기 사이에 IFC 투영이 없었고 되돌리는 효과가 IFC 를 직접 고치지 않으면(관계·행 값) IFC 는 편집 전 그대로다."""
    w = imported(tmp_path, clean)
    before = ifc_hash(w)
    calls = reparses(monkeypatch)
    run(w, name, args)
    run(w, "history.undo")
    assert ifc_hash(w) == before
    if name in ("wall.set", "wall.move"):
        assert calls == []
    assert reopened_hash(w) == before


@pytest.mark.parametrize("name,args", VALUE_EDITS)
def test_해시를_본_뒤의_되돌리기와_되풀이_미리보기는_다시_연_것과_같다(tmp_path, clean, name, args, monkeypatch):
    """투영이 있었으면 살아 있는 IFC 를 그 상태의 의미 해시·개체 수와 견줘 같을 때만 남긴다."""
    w = imported(tmp_path, clean)
    before = ifc_hash(w)
    run(w, name, args)
    edited = ifc_hash(w)
    run(w, "history.undo")
    assert ifc_hash(w) == before
    run(w, "history.redo")
    assert ifc_hash(w) == edited
    run(w, "history.undo")
    assert ifc_hash(w) == before
    calls = reparses(monkeypatch)
    for _ in range(3):
        assert w.run(name, args, project="p.dobim", dry_run=True)["ok"]
        assert ifc_hash(w) == before
    assert calls == []
    assert reopened_hash(w) == before


def test_해시가_다르면_원본에서_다시_만든다(tmp_path, clean, monkeypatch):
    """견주기가 어긋나는 경우를 흉내 낸다: 기록한 해시를 망가뜨리면 다시 만들고 결과는 같다."""
    w = imported(tmp_path, clean)
    before = ifc_hash(w)
    run(w, "wall.set", {"id": F.W1, "height": 2700})
    ifc_hash(w)
    eng = w.env.engine("p.dobim")
    eng._clean = {k: ("0" * 64, *v[1:]) for k, v in eng._clean.items()}
    calls = reparses(monkeypatch)
    run(w, "history.undo")
    assert ifc_hash(w) == before
    assert calls == [1]
    assert eng._verify_off


def test_속성_효과의_되돌리기도_기록과_같으면_다시_만들지_않는다(tmp_path, clean, monkeypatch):
    """pset·재료 효과는 IFC 를 직접 고친다: 되돌린 값을 다시 열 때처럼 한 번 더 쓴 뒤, 직접 쓴 적 없는 투영의 기록과 견줘 같을 때만 둔다(172절)."""
    w = imported(tmp_path, clean)
    before = ifc_hash(w)
    run(w, "pset.set", {"id": F.W1, "pset": "Note", "prop": "memo", "value": "x"})
    ifc_hash(w)
    calls = reparses(monkeypatch)
    run(w, "history.undo")
    assert ifc_hash(w) == before
    assert calls == []
    assert reopened_hash(w) == before
