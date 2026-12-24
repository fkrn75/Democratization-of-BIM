# SPDX-License-Identifier: MPL-2.0
"""W2 백여덟 번째 PR(baseline.md 167절): 모양 개구부의 변조 판정.

합성 좌표만 쓴다."""
import sqlite3
import sys
from pathlib import Path

import ifcopenshell
import ifcopenshell.guid
import pytest

from dobim_core import fixture as F, globalid as GI
from dobim_core.engine import Engine
from dobim_core.foreign import plan_import

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

N = "2" + "0" * 19
W, AW, SL, RF, FR, CE, LO, HI, WIN, RV = (N + x for x in ("t1", "t2", "t3", "t4", "t5", "t6", "t7", "t8", "t9", "ta"))
HOSTS = {"wall": W, "arc": AW, "gable": RF, "flat": FR, "ceiling": CE, "xcut": HI}


def ok(r):
    assert r["ok"], r
    return r["result"]


def square(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def build(w):
    """채우는 요소가 없는 개구부를 가지는 저작 종류를 모두 담는다(벽의 모양 개구부·독립 개구·리빌·함께 자르기, 곡선 벽, 지붕, 천장판)."""
    S.build_authored(w)

    def run(n, a):
        return ok(w.run(n, a))

    run("wall.create", {"id": W, "level": F.LV1, "axis": [0, 8000, 9000, 8000], "thickness": 200, "height": 3000})
    run("wall.set", {"id": W, "openings": [{"shape": "rect", "offset": 1000, "sill": 900, "width": 800, "height": 1200},
                                            {"shape": "circle", "offset": 3000, "sill": 1500, "width": 600, "height": 600}]})
    run("opening.wall", {"host": W, "offset": 6500, "sill": 900, "width": 800, "height": 1200})
    run("wall.reveal.create", {"id": RV, "host": W, "depth": 20, "height": 40, "z": 2600})
    run("wall.arc", {"id": AW, "level": F.LV1, "points": [[0, 14000], [4000, 16000], [8000, 14000]], "thickness": 200, "height": 3000})
    run("wall.set", {"id": AW, "openings": [{"shape": "rect", "offset": 2000, "sill": 900, "width": 800, "height": 1000}]})
    run("wall.create", {"id": LO, "level": F.LV1, "axis": [0, 20000, 8000, 20000], "thickness": 200, "height": 1500})
    run("wall.create", {"id": HI, "level": F.LV1, "axis": [0, 20000, 8000, 20000], "thickness": 200, "height": 1500})
    run("wall.set", {"id": HI, "base_offset": 1500})
    run("family.place", {"id": WIN, "family": "window.framed", "type_values": {"width": 1200, "height": 1200}, "host": LO, "offset": 3000,
                         "elevation": 800, "also_cuts": [HI]})
    run("slab.create", {"id": SL, "level": F.LV1, "boundary": square(0, 30000, 5000, 34000), "thickness": 200, "openings": [square(500, 30500, 1500, 31500)]})
    run("roof.create", {"id": RF, "level": F.LV1, "boundary": square(0, 40000, 6000, 44000), "thickness": 200, "form": "gable", "pitch": 30})
    run("opening.vertical", {"host": RF, "boundary": square(1000, 40500, 2000, 41500)})
    run("opening.face", {"host": RF, "boundary": square(3500, 42500, 4500, 43500)})
    run("roof.create", {"id": FR, "level": F.LV1, "boundary": square(0, 50000, 6000, 54000), "thickness": 200, "form": "flat"})
    run("opening.vertical", {"host": FR, "boundary": square(1000, 50500, 2000, 51500)})
    run("solid.create", {"id": CE, "level": F.LV1, "category": "ceiling", "form": "plate", "polygon": square(0, 60000, 3000, 63000),
                         "thickness": 20, "base": [0, 60000, 2720], "pitch": 0, "dir": 0})
    run("opening.vertical", {"host": CE, "boundary": square(1000, 60500, 2000, 61000)})


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    w = S.Bench(tmp_path_factory.mktemp("trust"))
    build(w)
    text = w.export("a.ifc").read_text(encoding="utf-8")
    ok(w.destructive("ifc.export", {"path": "x.ifc", "schema": "IFC2X3"}))
    return {"IFC4": text, "IFC2X3": (w.ws / "x.ifc").read_text(encoding="utf-8"), "hashes": w.hashes()}


def host(op):
    return op.VoidsElements[0].RelatingBuildingElement


def unfilled(f, key):
    """key 요소(지붕은 그 면)를 뚫는, 채우는 요소가 없는 개구부들."""
    f2 = ifcopenshell.file.from_string(f.to_string())
    GI.restore_ids(f2)
    gid = HOSTS[key]
    out = []
    for op in f2.by_type("IfcOpeningElement"):
        h = host(op)
        owner = h.Decomposes[0].RelatingObject if h.Decomposes and h.Decomposes[0].RelatingObject.is_a("IfcRoof") else h
        if not op.HasFillings and owner.GlobalId == gid:
            out.append(op)
    return f2, out


def move(f, op, dz=30.0):
    a = op.ObjectPlacement.RelativePlacement
    p = list(a.Location.Coordinates)
    p[2] += dz
    op.ObjectPlacement.RelativePlacement = f.create_entity("IfcAxis2Placement3D", f.create_entity("IfcCartesianPoint", p), a.Axis, a.RefDirection)


def reshape(f, op):
    item = op.Representation.Representations[0].Items[0]
    if item.is_a("IfcExtrudedAreaSolid"):
        item.Depth = item.Depth + 30.0
    else:
        pt = [x for x in f.traverse(item) if x.is_a("IfcCartesianPoint")][0]
        pt.Coordinates = (pt.Coordinates[0] + 30.0, *pt.Coordinates[1:])


def import_text(tmp_path, text):
    w = S.Bench(tmp_path)
    (tmp_path / "s.ifc").write_text(text, encoding="utf-8")
    r = ok(w.import_ifc("s.ifc"))
    return w, r


def origin(w, eid):
    return ok(w.run("element.get", {"id": eid}))["origin"]


def test_그대로_다시_가져오면_모두_저작이다(tmp_path, exported):
    w, r = import_text(tmp_path, exported["IFC4"])
    assert r["detached_total"] == 0 and not [x for x in r["warnings"] if "분리" in x], r["warnings"]
    for g in [*HOSTS.values(), SL]:
        assert origin(w, g) == "authored"
    assert {k: v for k, v in w.hashes().items() if k != "rev"} == {k: v for k, v in exported["hashes"].items() if k != "rev"}


def test_IFC2X3_내보내기는_대조_때문에_더_분리되지_않는다(exported):
    """IFC2x3 로 내보낸 파일은 형식의 한계로 일부가 분리된다(창 유형 클래스 등). 개구 대조가 그 목록을 바꾸지 않는다."""
    from dobim_core import ifc2x3 as X2
    from dobim_core.ifc_model import open_ifc_bytes
    f4, _ = X2.to_ifc4(open_ifc_bytes(exported["IFC2X3"].encode("utf-8")))
    data = GI.prepare_import(f4.to_string().encode("utf-8"))
    assert plan_import(data).detached == plan_import(data, check_voids=False).detached


@pytest.mark.parametrize("edit", [move, reshape])
@pytest.mark.parametrize("key", list(HOSTS))
def test_형상과_배치만_바꾼_개구부는_호스트를_분리한다(tmp_path, exported, key, edit):
    f = ifcopenshell.file.from_string(exported["IFC4"])
    count = len(unfilled(f, key)[1])
    assert count, key
    for i in range(count):
        f2, ops = unfilled(f, key)
        edit(f2, ops[i])
        w, r = import_text(tmp_path / str(i), f2.to_string())
        assert origin(w, HOSTS[key]) == "detached", (key, i, r["warnings"])
        assert any(HOSTS[key] in x and "개구부의 형상·배치" in x for x in r["warnings"]), r["warnings"]
        assert r["detached_total"] == 1, r["detached"]


def test_개구부의_이름만_바꾸면_저작_그대로다(tmp_path, exported):
    f = ifcopenshell.file.from_string(exported["IFC4"])
    for op in f.by_type("IfcOpeningElement"):
        h = host(op)
        if not op.HasFillings and not (h.is_a("IfcSlab") and not h.Decomposes):   # 슬래브 구멍의 이름은 전부터 클로저가 본다
            op.Name = "renamed"
    w, r = import_text(tmp_path, f.to_string())
    assert r["detached_total"] == 0, r["detached"]


@pytest.mark.parametrize("key", ["gable", "flat"])
@pytest.mark.parametrize("change", ["delete", "add"])
def test_지붕_개구부의_수가_달라지면_분리한다(tmp_path, exported, key, change):
    f, ops = unfilled(ifcopenshell.file.from_string(exported["IFC4"]), key)
    op = ops[0]
    if change == "delete":
        for rel in list(op.VoidsElements):
            f.remove(rel)
        f.remove(op)
    else:
        copy = f.create_entity("IfcOpeningElement", ifcopenshell.guid.new(), None, "extra", None, None, op.ObjectPlacement, op.Representation)
        f.create_entity("IfcRelVoidsElement", ifcopenshell.guid.new(), None, None, None, host(op), copy)
    w, r = import_text(tmp_path, f.to_string())
    assert origin(w, HOSTS[key]) == "detached"
    assert any(HOSTS[key] in x and "뚫린 개구부의 수" in x for x in r["warnings"]), r["warnings"]


def test_의도의_값만_바꾸면_분리한다(tmp_path, exported):
    f = ifcopenshell.file.from_string(exported["IFC4"])
    props = [x for x in f.by_type("IfcPropertySingleValue") if isinstance(x.NominalValue.wrappedValue, str)
             and '"circle"' in x.NominalValue.wrappedValue and '"sill":900.0' in x.NominalValue.wrappedValue]
    assert len(props) == 1
    props[0].NominalValue = f.create_entity(props[0].NominalValue.is_a(), props[0].NominalValue.wrappedValue.replace('"sill":900.0', '"sill":1000.0'))
    w, r = import_text(tmp_path, f.to_string())
    assert origin(w, W) == "detached" and any(W in x and "개구부의 형상·배치" in x for x in r["warnings"]), r["warnings"]


def test_옛_해시_형식의_프로젝트를_열어도_저작을_분리하지_않는다(tmp_path, exported):
    """이 대조가 없던 때 가져온 프로젝트(여기서는 대조를 끈 계획)는 해시 형식이 바뀌어 다시 판정해도 저작 그대로다."""
    f, ops = unfilled(ifcopenshell.file.from_string(exported["IFC4"]), "wall")
    move(f, ops[0])
    data = GI.prepare_import(f.to_string().encode("utf-8"))
    assert [d["id"] for d in plan_import(data).detached] == [W]
    plan = plan_import(data, check_voids=False)
    assert not plan.detached
    path = tmp_path / "old.dobim"
    Engine.create_imported(path, data, plan, "t", guid=F.GUID).close()
    c = sqlite3.connect(path)
    c.execute("UPDATE meta SET value='14' WHERE key='closure_format'")
    c.commit()
    c.close()
    eng = Engine(path, "t")
    try:
        assert eng.rejudged == [] and eng.st.el[W]["origin"] == "authored"
    finally:
        eng.close()
