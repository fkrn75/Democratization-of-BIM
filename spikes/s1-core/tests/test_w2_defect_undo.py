# SPDX-License-Identifier: MPL-2.0
"""W2 백열한 번째 PR(baseline.md 170절): 가져온 IFC 의 편집을 되돌리면 편집 전과 같은 모델이다.

합성 좌표만 쓴다. 입력은 저작 모델을 내보낸 글의 인수를 바꿔 만든다(test_w2_import_robust 와 같은 방식)."""
import ifcopenshell
import pytest

from dobim_core import fixture as F
from dobim_core.engine import Engine
from test_w2_import_robust import S, clean, edit, first, ok  # noqa: F401  (clean 은 픽스처)

GUID = "5d0b1a50-0000-4a00-8000-0d0b1a500170"


def imported(tmp_path, text: str, **kw):
    w = S.Bench(tmp_path)
    (w.ws / "s.ifc").write_text(text, encoding="utf-8")
    w.imported = ok(w.run("ifc.import", {"source": "s.ifc", "path": "p.dobim", "guid": GUID, **kw}, project=None))
    return w


def run(w, name, args=None):
    r = w.run(name, args or {}, project="p.dobim")
    if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
        r = w.run(name, args or {}, project="p.dobim", confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], (name, r)
    return r["result"]


def ifc_hash(w) -> str:
    return run(w, "model.hash")["ifc"]


def exported(w, name: str) -> ifcopenshell.file:
    run(w, "ifc.export", {"path": name})
    return ifcopenshell.open(str(w.ws / name))


def reopened_hash(w) -> str:
    w.env.close()
    return ifc_hash(w)


def check_delete_undo_redo(w, eid: str) -> None:
    """지우기 -> 되돌리기가 편집 전과 같고(살아 있는 세션과 다시 연 세션 모두), 다시 실행은 지운 상태와 같다."""
    before = ifc_hash(w)
    run(w, "element.delete", {"id": eid})
    deleted = ifc_hash(w)
    run(w, "history.undo")
    assert ifc_hash(w) == before
    run(w, "history.redo")
    assert ifc_hash(w) == deleted
    assert reopened_hash(w) == deleted
    run(w, "history.undo")
    assert ifc_hash(w) == before
    assert reopened_hash(w) == before


def detached_first_wall(text: str) -> str:
    """첫 벽의 몸체 돌출 깊이를 바꿔 분리(동결) 벽이 되게 한다."""
    return edit(text, first(text, "IFCEXTRUDEDAREASOLID"), 3, "2500.")


def joins(f) -> list:
    return sorted((r.RelatingElement.GlobalId, r.RelatedElement.GlobalId) for r in f.by_type("IfcRelConnectsPathElements"))


def test_분리된_벽과의_조인_관계는_지웠다_되돌려도_남는다(tmp_path, clean):
    w = imported(tmp_path, detached_first_wall(clean))
    assert w.imported["elements"]["detached"] == 1
    before = joins(exported(w, "a.ifc"))
    assert before == [(F.W1, F.W2)]
    check_delete_undo_redo(w, F.W2)
    assert joins(exported(w, "b.ifc")) == before


def test_IFC2x3_에서_온_개구부의_빈_분류는_지웠다_되돌려도_빈_채다(tmp_path_factory, tmp_path):
    """2x3 파일의 개구부에는 분류가 없다: 지웠다 되돌릴 때 다시 투영하면 값이 생겼다(살아 있는 세션만)."""
    src = S.Bench(tmp_path_factory.mktemp("x3"))
    S.build_authored(src)
    ok(src.run("wall.reveal.create", {"id": F.WRV1, "host": F.W1, "face": "exterior", "depth": 15, "height": 25, "z": 1000}))
    ok(src.run("opening.wall", {"host": F.W2, "offset": 1000, "sill": 900, "width": 800, "height": 1200}))
    ok(src.destructive("ifc.export", {"path": "a3.ifc", "schema": "IFC2X3"}))
    w = imported(tmp_path, (src.ws / "a3.ifc").read_text(encoding="utf-8"))
    st = w.env.engine("p.dobim").st
    ids = sorted(st.by_kind.get("opening", set())) + sorted(e for e in st.by_kind.get("wallsweep", set()))
    assert ids
    kinds = lambda f: sorted((o.GlobalId, str(o.PredefinedType)) for o in f.by_type("IfcOpeningElement"))
    before = kinds(exported(w, "a.ifc"))
    for eid in ids:
        if st.el[eid]["origin"] == "authored":
            check_delete_undo_redo(w, eid)
            st = w.env.engine("p.dobim").st
    assert kinds(exported(w, "b.ifc")) == before

def _material_rel(text: str) -> str:
    return first(text, "IFCRELASSOCIATESMATERIAL")


def _wall_of(text: str, rel: str) -> str:
    f = ifcopenshell.file.from_string(text)
    return next(o.GlobalId for o in f.by_id(int(rel)).RelatedObjects if o.is_a("IfcWall"))


def _with_material(tmp_path_factory) -> str:
    w = S.Bench(tmp_path_factory.mktemp("mat"))
    S.build_authored(w)
    ok(w.run("material.set", {"id": F.W1, "name": "Concrete"}))
    return w.export("a.ifc").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def with_material(tmp_path_factory):
    return _with_material(tmp_path_factory)


@pytest.mark.parametrize("index,value", [(2, "point"), (3, "point")])
def test_재료_지정_관계의_깨진_이름은_지웠다_되돌려도_그대로다(tmp_path, with_material, index, value):
    """이름·설명 자리에 점이 든 파일: 지우기를 되돌릴 때 재료를 다시 지정하면 원본의 값이 사라졌다."""
    rel = _material_rel(with_material)
    text = edit(with_material, rel, index, "#" + first(with_material, "IFCCARTESIANPOINT"))
    w = imported(tmp_path, text)
    check_delete_undo_redo(w, _wall_of(text, rel))


def test_재료_지정_관계의_이력이_자기_자신이어도_지운_상태를_다시_열_수_있다(tmp_path, with_material):
    """훑기가 결함으로 보지 않는 파일: 지우기(또는 지운 뒤 다시 열기)가 INTERNAL 이었다(Instance #n not found)."""
    rel = _material_rel(with_material)
    w = imported(tmp_path, edit(with_material, rel, 1, f"#{rel}"))
    check_delete_undo_redo(w, _wall_of(with_material, rel))

def test_부속_여럿을_거는_재료_지정의_이력이_자기_자신이어도_지운_상태를_다시_만들_수_있다(tmp_path_factory, tmp_path):
    """커튼월 판 여럿이 한 재료 지정을 함께 쓰는 파일: 지운 뒤 로그에서 다시 만들 때 라이브러리가 그 지정을 '이력'으로 알고 판까지 지워 열 수 없었다."""
    src = S.Bench(tmp_path_factory.mktemp("cw"))
    S.build_authored(src)
    ok(src.run("curtain.create", {"id": "0" * 21 + "9", "level": F.LV1, "axis": [0, -8000, 6000, -8000], "height": 3000, "u_grid": {"rule": "count", "value": 3},
                                  "v_grid": {"rule": "count", "value": 2}}))
    text = src.export("a.ifc").read_text(encoding="utf-8")
    f = ifcopenshell.file.from_string(text)
    rel = next(r for r in f.by_type("IfcRelAssociatesMaterial") if len(r.RelatedObjects) > 1 and r.RelatedObjects[0].is_a("IfcPlate"))
    curtain = f.by_type("IfcCurtainWall")[0].GlobalId
    w = imported(tmp_path, edit(text, str(rel.id()), 1, f"#{rel.id()}"))
    check_delete_undo_redo(w, curtain)

@pytest.mark.parametrize("index,value", [(5, "$"), (0, ".T.")])
def test_깨진_재료_지정이_있어도_지우기와_되돌리기가_된다(tmp_path, with_material, index, value):
    """재료가 빈 지정·GlobalId 자리에 불리언: 고치기 전에는 element.delete 가 INTERNAL 이었다."""
    rel = _material_rel(with_material)
    w = imported(tmp_path, edit(with_material, rel, index, value))
    check_delete_undo_redo(w, _wall_of(with_material, rel))


def test_조인_관계의_GlobalId_가_깨져도_지우기가_된다(tmp_path, clean):
    rel = first(clean, "IFCRELCONNECTSPATHELEMENTS")
    text = edit(clean, rel, 0, "#" + first(clean, "IFCCARTESIANPOINT"))
    w = imported(tmp_path, text)
    run(w, "element.delete", {"id": F.W2})
    live = ifc_hash(w)
    assert reopened_hash(w) == live
    run(w, "history.undo")
    assert F.W2 in {e.GlobalId for e in exported(w, "a.ifc").by_type("IfcWall")}


def test_가져온_것이_없는_프로젝트는_되돌려도_투영을_다시_만들지_않는다(tmp_path, monkeypatch):
    w = S.Bench(tmp_path)
    S.build_authored(w)
    eng = w.env.engine("p.dobim")
    ok(w.run("wall.set", {"id": F.W1, "height": 2500}))
    ok(w.run("history.undo", {}))
    monkeypatch.setattr(Engine, "_heal", lambda self: pytest.fail("다시 만들었다") if self.tainted else None)
    ok(w.run("model.hash", {}))
    assert not eng._ifc_stale
