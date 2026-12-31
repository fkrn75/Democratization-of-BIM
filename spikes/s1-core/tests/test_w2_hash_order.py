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


# ---------------------------------------------------------------- 마치는 것은 달라졌을 수 있는 것을 읽을 때만
@pytest.fixture
def counted(monkeypatch):
    """(투영을 마친 횟수, 로그에서 다시 만든 횟수)를 적는다: 마치기는 큰 모델에서 수 초라 횟수로 고정한다."""
    from dobim_core import engine as E

    seen = {"flush": 0, "reproject": 0}
    for key, name in (("flush", "_flush_ifc"), ("reproject", "_reproject")):
        real = getattr(E.Engine, name)

        def wrapped(self, key=key, real=real):
            seen[key] += 1
            return real(self)

        monkeypatch.setattr(E.Engine, name, wrapped)
    return seen


def reset(seen) -> None:
    seen.update(flush=0, reproject=0)


def same(w, name, args):
    got = ok(run(w, name, args))
    assert got == fresh(w, name, args), (name, args)
    return got


@pytest.mark.parametrize("history", ["delete", "two", "create", "dry_run", "pset", "material"])
def test_되돌린_뒤_상관없는_요소도_바뀐_그_요소도_마치지_않고_읽는다(tmp_path, clean, counted, history):
    w = load(tmp_path, clean["IFC4"])
    hashes(w)
    if history == "create":
        level = ok(run(w, "element.query", {"kind": "level", "limit": 1}))["items"][0]["id"]
        ok(run(w, "wall.create", {"level": level, "axis": [0, 9000, 4000, 9000], "thickness": 200, "height": 2700}))
        ok(run(w, "history.undo", {}))
    elif history == "dry_run":
        assert run(w, "element.delete", {"id": F.W2}, dry_run=True)["ok"]
    else:
        edit = {"delete": ("element.delete", {"id": F.W2}), "two": ("element.delete", {"id": F.W2}),
                "pset": ("pset.set", {"id": F.W2, "pset": "Probe", "prop": "n", "value": "1"}),
                "material": ("material.set", {"id": F.W2, "name": "시험재료"})}[history]
        ok(run(w, *edit))
        if history == "two":
            ok(run(w, "element.delete", {"id": F.W1}))
            ok(run(w, "history.undo", {}))
        ok(run(w, "history.undo", {}))
    reset(counted)
    ids = [F.W1, F.W2] + [F.W2, F.W1]
    got = [ok(run(w, "element.get", {"id": i})) for i in ids]
    ok(run(w, "element.query", {"limit": 100}))
    assert counted == {"flush": 0, "reproject": 0}
    assert got == [fresh(w, "element.get", {"id": i}) for i in ids]
    ok(run(w, "wall.set", {"id": F.W1, "height": 2900}))   # 상관없는 편집도
    assert counted == {"flush": 0, "reproject": 0}
    assert hashes(w) == fresh_hashes(w)


def test_빈_속성의_요소는_그_요소를_읽을_때만_다시_만든다(tmp_path, clean, counted):
    w = load(tmp_path, empty_prop(clean["IFC4"]))
    hashes(w)
    ok(run(w, "element.delete", {"id": F.W2}))
    ok(run(w, "history.undo", {}))
    reset(counted)
    same(w, "element.get", {"id": F.W1})
    ok(run(w, "pset.set", {"id": F.W1, "pset": "Probe", "prop": "n", "value": "1"}))
    ok(run(w, "history.undo", {}))
    same(w, "element.get", {"id": F.W1})
    assert counted == {"flush": 0, "reproject": 0}
    same(w, "element.get", {"id": F.W2})
    assert counted == {"flush": 1, "reproject": 1}
    same(w, "schedule.rows", {"kind": "wall"})
    assert counted == {"flush": 1, "reproject": 1}


@pytest.mark.parametrize("edit", [("pset.set", {"id": F.W2, "pset": "Probe", "prop": "E", "value": "x"}), ("element.delete", {"id": F.W2}),
                                  ("element.copy", {"ids": [F.W2], "dx": 0, "dy": 9000})], ids=["pset", "delete", "copy"])
def test_편집이_달라진_요소를_읽으면_버리고_마친_뒤_다시_한다(tmp_path, clean, counted, edit):
    """편집은 트랜잭션 안에서 다시 만들 수 없다: 시도를 되돌리고 밖에서 마친 뒤 처음부터 한다. 로그에는 한 번만 남는다."""
    w = load(tmp_path, empty_prop(clean["IFC4"]))
    hashes(w)
    ok(run(w, "element.delete", {"id": F.W2}))
    ok(run(w, "history.undo", {}))
    rev = ok(run(w, "model.hash", {}))["rev"] if False else w.env.engine(PROJECT).head
    reset(counted)
    ok(run(w, *edit))
    assert counted["reproject"] == 1
    assert w.env.engine(PROJECT).head == rev + 1
    assert hashes(w) == fresh_hashes(w)


def shared_pset(text: str) -> str:
    """벽 F.W1·F.W2 가 속성 관계 하나로 속성셋을 함께 쓴다."""
    f = parse(text)
    add_raw(f, [f.by_guid(F.W1), f.by_guid(F.W2)], "Shared", single(f, "n", "IfcLabel", "x"))
    return text_of(f)


def test_함께_쓰는_속성셋의_다른_요소를_고치고_모두_되돌려도_다시_열린다(tmp_path, clean):
    w = load(tmp_path, shared_pset(clean["IFC4"]))
    before = hashes(w)
    ok(run(w, "element.delete", {"id": F.W2}))
    ok(run(w, "pset.set", {"id": F.W1, "pset": "Shared", "prop": "n", "value": "y"}))
    ok(run(w, "history.undo", {}))
    ok(run(w, "history.undo", {}))
    assert hashes(w) == before
    reopen(w)
    assert hashes(w) == before


@pytest.mark.parametrize("target", [F.W1, F.W2], ids=["남은_요소", "되살린_요소"])
def test_되살린_뒤_함께_쓰는_속성셋의_쓰기는_다시_연_것처럼_거절한다(tmp_path, clean, target):
    w = load(tmp_path, shared_pset(clean["IFC4"]))
    hashes(w)
    ok(run(w, "element.delete", {"id": F.W2}))
    ok(run(w, "history.undo", {}))
    edit = {"id": target, "pset": "Shared", "prop": "n", "value": "y"}
    r = run(w, "pset.set", edit)
    env = dispatch.Env(w.ws, "u")
    try:
        want = dispatch.run(env, "pset.set", edit, project=PROJECT)
    finally:
        env.close()
    assert not r["ok"] and not want["ok"] and r["error"]["code"] == want["error"]["code"] == "UNSUPPORTED"
    assert hashes(w) == fresh_hashes(w)

@pytest.mark.parametrize("edit", [("element.delete", {"id": F.W2}), ("pset.set", {"id": F.W2, "pset": "Probe", "prop": "n", "value": "1"}),
                                  ("material.set", {"id": F.W2, "name": "시험재료"})], ids=["delete", "pset", "material"])
@pytest.mark.parametrize("history", ["delete", "dry_run"])
def test_똑같이_되살린_요소에_쓰는_것도_마치지_않는다(tmp_path, clean, counted, history, edit):
    """속성·재료와 지우기가 로그에 뜨는 부속이 고치기 전과 같으면, 새 개체가 됐어도 다시 만들지 않고 쓴다. 결과는 다시 연 세션에서 한 것과 같다."""
    w, other = load(tmp_path / "a", clean["IFC4"]), load(tmp_path / "b", clean["IFC4"])
    for x in (w, other):
        hashes(x)
        if history == "delete":
            ok(run(x, "element.delete", {"id": F.W2}))
            ok(run(x, "history.undo", {}))
        else:
            assert run(x, "element.delete", {"id": F.W2}, dry_run=True)["ok"]
    reopen(other)
    reset(counted)
    ok(run(w, *edit))
    assert counted == {"flush": 0, "reproject": 0}
    ok(run(other, *edit))
    assert hashes(w) == hashes(other)
    ok(run(w, "history.undo", {}))
    ok(run(other, "history.undo", {}))
    assert hashes(w) == hashes(other) == fresh_hashes(w)