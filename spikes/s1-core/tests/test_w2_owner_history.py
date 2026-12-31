# SPDX-License-Identifier: MPL-2.0
"""W2 백열다섯 번째 PR(baseline.md 174절): OwnerHistory 가 깨진 파일에서도 저작·편집·되돌리기·내보내기가 내부 오류 없이 된다.

합성 좌표만 쓴다."""
import re

import ifcopenshell
import pytest

from dobim_core import fixture as F
from dobim_core.ifc_model import open_ifc_bytes

from test_w2_hash_order import clean, fresh_hashes, hashes, load, ok, run  # noqa: F401


def with_history(text: str) -> tuple[str, int]:
    """모든 IfcRoot 가 이력 하나를 같이 쓰게 한다."""
    f = ifcopenshell.file.from_string(text)
    oh = next(iter(f.by_type("IfcOwnerHistory")), None)
    if oh is None:
        org = f.create_entity("IfcOrganization", Name="o")
        pao = f.create_entity("IfcPersonAndOrganization", ThePerson=f.create_entity("IfcPerson", FamilyName="p"), TheOrganization=org)
        app = f.create_entity("IfcApplication", ApplicationDeveloper=org, Version="1", ApplicationFullName="a", ApplicationIdentifier="a")
        oh = f.create_entity("IfcOwnerHistory", OwningUser=pao, OwningApplication=app, ChangeAction="ADDED", CreationDate=1700000000)
    for r in f.by_type("IfcRoot"):
        r.OwnerHistory = oh
    return f.to_string(), oh.id()


def broken(text: str, target: str, value: str) -> str:
    text, oh = with_history(text)
    first = {n: re.search(rf"^#(\d+)={c}\(", text, re.M).group(1) for n, c in (("point", "IFCCARTESIANPOINT"), ("project", "IFCPROJECT"))}
    if target.startswith("attr"):
        line = re.search(rf"^#{oh}=IFCOWNERHISTORY\((.*)\);\s*$", text, re.M)
        args = line.group(1).split(",")
        args[int(target[4:])] = f"#{first['point']}" if value == "point" else value
        return text[:line.start(1)] + ",".join(args) + text[line.end(1):]

    def rep(m):
        return m.group(1) + ({"self": f"#{m.group(2)}"}.get(value) or (f"#{first[value]}" if value in first else value))

    out, n = re.subn(rf"^(#(\d+)={target}\('[^']{{22}}',)#{oh}(?=[,)])", rep, text, flags=re.M)
    assert n, target
    return out


CASES = [("IFC[A-Z]+", "project"), ("IFC[A-Z]+", "self"), ("IFC[A-Z]+", "'x'"), ("IFCRELAGGREGATES", "self"), ("IFCRELAGGREGATES", "point"),
         ("IFCRELCONTAINEDINSPATIALSTRUCTURE", "project"), ("IFCRELASSOCIATESMATERIAL", "self"), ("IFCPROPERTYSET", "self"), ("IFCWALL[A-Z]*", "'x'"),
         ("attr0", "'x'"), ("attr3", "point"), ("attr4", "'x'"), ("attr7", "point")]


@pytest.mark.parametrize("schema", ["IFC4", "IFC2X3"])
@pytest.mark.parametrize("target,value", CASES)
def test_깨진_이력의_파일에서_편집과_되돌리기와_내보내기(tmp_path, clean, target, value, schema):
    w = load(tmp_path, broken(clean[schema], target, value))
    before = hashes(w)
    steps = [("level.create", {"name": "Lx", "elevation": 9000}), ("wall.move", {"id": F.W2, "dx": 100, "dy": 0}),
             ("pset.set", {"id": F.W2, "pset": "Note", "prop": "memo", "value": "x"}), ("material.set", {"id": F.W1, "name": "m3"}),
             ("element.delete", {"id": F.D1}), ("element.delete", {"id": F.W2})]
    for name, args in steps:
        ok(run(w, name, args))
    after = hashes(w)
    assert after == fresh_hashes(w)
    for _ in steps:
        ok(run(w, "history.undo", {}))
    assert hashes(w) == before == fresh_hashes(w)
    w.export("back.ifc")


def test_온전한_파일은_읽어_들일_때_바뀌지_않는다(clean):
    for text in clean.values():
        for body in (text, with_history(text)[0]):
            data = body.encode("utf-8")
            assert open_ifc_bytes(data).to_string().split("DATA;")[1] == ifcopenshell.file.from_string(body).to_string().split("DATA;")[1]
