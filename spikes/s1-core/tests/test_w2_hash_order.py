# SPDX-License-Identifier: MPL-2.0
"""W2 백열다섯 번째 PR(baseline.md 174절): 되돌리기 직후에도 model.hash·조회·편집이 다시 연 세션과 같다.

합성 좌표만 쓴다."""
import re
import sys
from pathlib import Path

import ifcopenshell
import ifcopenshell.guid
import pytest

from dobim_core import dispatch, fixture as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402


PROJECT = "p.dobim"


def ok(r):
    assert r["ok"], r
    return r["result"]


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    w = S.Bench(tmp_path_factory.mktemp("hashorder"))
    S.build_authored(w)
    out = {}
    for schema in ("IFC4", "IFC2X3"):
        assert w.destructive("ifc.export", {"path": f"{schema}.ifc", "schema": schema})["ok"]
        out[schema] = (w.ws / f"{schema}.ifc").read_text(encoding="utf-8")
    return out

def parse(text: str):
    return ifcopenshell.file.from_string(text)


def load(tmp_path, text: str) -> S.Bench:
    w = S.Bench(tmp_path)
    (w.ws / "s.ifc").write_text(text, encoding="utf-8")
    ok(w.import_ifc("s.ifc", guid=F.GUID))
    return w


def run(w, name, args, **kw):
    r = w.run(name, args, **kw)
    if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
        r = w.run(name, args, confirm=r["error"]["details"]["confirm_token"])
    return r


def hashes(w) -> dict:
    return {k: v for k, v in ok(w.run("model.hash", {})).items() if k != "rev"}


def reopen(w) -> None:
    w.env.close()
    w.env = dispatch.Env(w.ws, "s2")


def fresh(w, name, args):
    """지금 프로젝트를 새로 연 세션에서 조회한다(살아 있는 세션은 두고)."""
    env = dispatch.Env(w.ws, "u")
    try:
        return dispatch.run(env, name, args, project=PROJECT)["result"]
    finally:
        env.close()


def fresh_hashes(w) -> dict:
    return {k: v for k, v in fresh(w, "model.hash", {}).items() if k != "rev"}


def single(f, name, measure, value):
    return f.create_entity("IfcPropertySingleValue", Name=name, NominalValue=None if value is None else f.create_entity(measure, value))


def add_raw(f, products, name, *props):
    wall = products[0]
    ps = f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), OwnerHistory=wall.OwnerHistory, Name=name, HasProperties=list(props))
    f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), OwnerHistory=wall.OwnerHistory,
                    RelatedObjects=list(products), RelatingPropertyDefinition=ps)
    return ps


def text_of(f) -> str:
    return f.to_string()


def empty_prop(text: str) -> str:
    f = parse(text)
    add_raw(f, [f.by_guid(F.W2)], "Probe", single(f, "E", "IfcLabel", None), single(f, "V", "IfcLabel", "a"))
    return text_of(f)


def broken_material_guid(text: str) -> str:
    """벽 F.W1 의 재료 지정 관계의 GlobalId 자리에 참거짓을 넣는다(b00433 의 변조)."""
    f = parse(text)
    wall = f.by_guid(F.W1)
    rel = next(r for r in wall.HasAssociations if r.is_a("IfcRelAssociatesMaterial"))
    out, n = re.subn(rf"^(#{rel.id()}=IFCRELASSOCIATESMATERIAL\()'[^']*'", r"\1.T.", text_of(f), flags=re.M)
    assert n == 1
    return out


# ---------------------------------------------------------------- 1. 되돌린 직후
def check_step(w, op):
    ok(run(w, op, {}))
    first = hashes(w)
    assert first == hashes(w) == fresh_hashes(w)


def test_빈_속성의_지우기를_되돌린_직후_해시가_다시_연_것과_같다(tmp_path, clean):
    w = load(tmp_path, empty_prop(clean["IFC4"]))
    before = hashes(w)
    ok(run(w, "element.delete", {"id": F.W2}))
    check_step(w, "history.undo")
    assert hashes(w) == before
    check_step(w, "history.redo")
    check_step(w, "history.undo")


def test_결함_파일의_재료와_속성을_되돌리고_다시_실행한_직후_해시(tmp_path, clean):
    w = load(tmp_path, broken_material_guid(clean["IFC4"]))
    hashes(w)
    ok(run(w, "material.set", {"id": F.W1, "name": "시험재료"}))
    ok(run(w, "pset.set", {"id": F.W1, "pset": "Zz_Survey", "prop": "a", "value": "1"}))
    for op in ("history.undo", "history.undo", "history.redo", "history.redo"):
        check_step(w, op)


QUERIES = [("element.get", {"id": F.W2}), ("element.query", {"limit": 100}), ("relation.list", {"id": F.W2}), ("schedule.rows", {"kind": "wall"}),
           ("model.check", {})]


@pytest.mark.parametrize("history", ["undo", "redo-undo", "dry_run", "batch-undo"])
def test_되돌린_직후의_첫_조회와_편집이_다시_연_것과_같다(tmp_path, clean, history):
    text = empty_prop(clean["IFC4"])
    for i, (name, args) in enumerate(QUERIES):
        w = load(tmp_path / str(i), text)
        hashes(w)
        if history == "dry_run":
            r = run(w, "element.delete", {"id": F.W2}, dry_run=True)
            assert r["ok"], r
        elif history == "batch-undo":
            assert dispatch.run_batch(w.env, [{"command": "element.delete", "args": {"id": F.W2}}], project=PROJECT)["ok"]
            ok(run(w, "history.undo", {}))
        else:
            ok(run(w, "element.delete", {"id": F.W2}))
            ok(run(w, "history.undo", {}))
            if history == "redo-undo":
                ok(run(w, "history.redo", {}))
                ok(run(w, "history.undo", {}))
        got = ok(run(w, name, args))
        assert got == fresh(w, name, args), name


@pytest.mark.parametrize("edit", [("element.copy", {"ids": [F.W2], "dx": 0, "dy": 9000}), ("pset.set", {"id": F.W2, "pset": "Probe", "prop": "E", "value": "x"}),
                                  ("element.delete", {"id": F.W2})], ids=["copy", "pset", "delete"])
def test_되돌린_직후의_편집은_해시를_읽고_한_편집과_같다(tmp_path, clean, edit):
    got = []
    for read_first in (False, True):
        w = load(tmp_path / str(read_first), empty_prop(clean["IFC4"]))
        ok(run(w, "element.delete", {"id": F.W2}))
        ok(run(w, "history.undo", {}))
        if read_first:
            hashes(w)
        ok(run(w, *edit))
        after = hashes(w)
        assert after == fresh_hashes(w)
        ok(run(w, "history.undo", {}))
        got.append((after["state"], hashes(w)["state"]))
    assert got[0] == got[1]


def test_값만_바꾼_편집을_되돌리고_편집해도_투영을_다시_만들지_않는다(tmp_path, clean, monkeypatch):
    from dobim_core import engine as E

    w = load(tmp_path, clean["IFC4"])
    hashes(w)
    count = []
    real = E.Engine._reproject
    monkeypatch.setattr(E.Engine, "_reproject", lambda self: (count.append(1), real(self)))
    for _ in range(3):
        ok(run(w, "wall.set", {"id": F.W2, "height": 2900}))
        ok(run(w, "history.undo", {}))
        ok(run(w, "element.get", {"id": F.W2}))
    assert not count
