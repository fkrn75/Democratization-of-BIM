# SPDX-License-Identifier: MPL-2.0
"""W2 백열여섯 번째 PR(baseline.md 175절): 지정 관계가 깨진 파일에서 재료를 바꿔도 다른 지정이 남고, 편집·지우기·되돌리기가 내부 오류 없이 된다.

합성 좌표만 쓴다. 깨진 파일은 저작 모델을 내보낸 글의 관계 한 줄을 바꿔 만든다."""
import re
import sys
from pathlib import Path

import ifcopenshell
import ifcopenshell.guid
import ifcopenshell.util.element as ue
import pytest

from dobim_core import dispatch, fixture as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

from test_w2_import_robust import args_of, ok  # noqa: E402

W1, W2, D1, LV = F.W1, F.W2, F.D1, F.LV1


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    """벽 둘에 재료·전용 속성셋·함께 쓰는 속성셋·분류·유형·벽 조인이 걸린 IFC4·IFC2X3 글."""
    out = {}
    for schema in ("IFC4", "IFC2X3"):
        w = S.Bench(tmp_path_factory.mktemp("rels"))
        S.build_authored(w)
        for i, material in ((W1, "Concrete"), (W2, "Steel")):   # 관계마다 대상이 하나여야 떼면서 관계를 지운다
            ok(w.run("material.set", {"id": i, "name": material}))
        r = w.destructive("ifc.export", {"path": "a.ifc", "schema": schema})
        assert r["ok"], r
        w.env.close()
        f = ifcopenshell.open(str(w.ws / "a.ifc"))
        w1, w2 = f.by_guid(W1), f.by_guid(W2)

        def pset(objs, name, value):
            prop = f.create_entity("IfcPropertySingleValue", "a", None, f.create_entity("IfcLabel", value), None)
            ps = f.create_entity("IfcPropertySet", ifcopenshell.guid.new(), None if schema == "IFC4" else _history(f), name, None, [prop])
            f.create_entity("IfcRelDefinesByProperties", ifcopenshell.guid.new(), ps.OwnerHistory, None, None, list(objs), ps)

        pset([w1], "Pset_X", "x1")
        pset([w1, w2], "Pset_Sh", "s")
        history = None if schema == "IFC4" else _history(f)
        ref = f.create_entity("IfcClassificationReference", Name="cls")
        f.create_entity("IfcRelAssociatesClassification", ifcopenshell.guid.new(), history, None, None, [w1, w2], ref)
        if not f.by_type("IfcRelDefinesByType"):
            args = {"GlobalId": ifcopenshell.guid.new(), "OwnerHistory": history, "Name": "WT", "PredefinedType": "STANDARD"}
            f.create_entity("IfcRelDefinesByType", ifcopenshell.guid.new(), history, None, None, [w1, w2], f.create_entity("IfcWallType", **args))
        if not f.by_type("IfcRelConnectsPathElements"):
            f.create_entity("IfcRelConnectsPathElements", ifcopenshell.guid.new(), history, None, None, None, w1, w2, [], [], "ATEND", "ATSTART")
        out[schema] = f.to_string()
    return out


def _history(f):
    return next(iter(f.by_type("IfcOwnerHistory")), None)


def rel_line(text: str, cls: str, about: str = W1, pset: str | None = None) -> re.Match:
    """about 요소가 낀 cls 관계의 줄(pset 을 주면 그 이름의 속성셋을 잇는 것)."""
    elem = re.search(rf"^#(\d+)=IFC\w+\('{re.escape(about)}'", text, re.M)[1]
    for m in re.finditer(rf"^#(\d+)={cls}\((.*)\);[ \t]*$", text, re.M):
        if not re.search(rf"#{elem}(?!\d)", m[2]):
            continue
        if pset is None or re.search(rf"^#{args_of(m[2])[5][1:]}=IFCPROPERTYSET\('[^']*',[^,]*,'{pset}'", text, re.M):
            return m
    raise AssertionError((cls, pset))


def change(text: str, m: re.Match, index: int, value: str) -> str:
    args = args_of(m[2])
    args[index] = value
    cls = m[0].split("=", 1)[1].split("(", 1)[0]
    return text[:m.start()] + f"#{m[1]}={cls}({','.join(args)});" + text[m.end():]


class Bench:
    def __init__(self, path: Path, text: str):
        self.path = path
        (path / "s.ifc").write_text(text, encoding="utf-8")
        self.env = dispatch.Env(path, "t")
        self.imported = dispatch.run(self.env, "ifc.import", {"source": "s.ifc", "path": "p.dobim", "guid": F.GUID})

    def run(self, name, args=None, env=None, **kw):
        env = env or self.env
        r = dispatch.run(env, name, args or {}, project="p.dobim", **kw)
        if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
            r = dispatch.run(env, name, args or {}, project="p.dobim", confirm=r["error"]["details"]["confirm_token"], **kw)
        assert r["ok"] or r["error"]["code"] not in ("INTERNAL", "ENGINE_TAINTED"), (name, args, r)
        return r

    def same_as_reopened(self):
        """살아 있는 세션의 해시·덤프가 다시 연 세션과 같다."""
        live = ok(self.run("model.hash"))
        dump = self.env.engine("p.dobim").ifc.semantic_dump()
        fresh = dispatch.Env(self.path, "u")
        try:
            again = ok(self.run("model.hash", env=fresh))
            assert {k: live[k] for k in ("state", "derived", "ifc")} == {k: again[k] for k in ("state", "derived", "ifc")}
            assert dump == fresh.engine("p.dobim").ifc.semantic_dump()
        finally:
            fresh.close()

    def exported(self, eid: str) -> dict:
        ok(self.run("ifc.export", {"path": "out.ifc"}))
        f = ifcopenshell.open(str(self.path / "out.ifc"))   # 개체를 읽는 동안 파일 객체를 붙들어 둔다
        e = f.by_guid(eid)
        material = ue.get_material(e, should_inherit=False)
        return {"psets": {n: v["a"] for n, v in ue.get_psets(e, should_inherit=False).items() if n in ("Pset_X", "Pset_Sh")},
                "class": [r.RelatingClassification.Name for r in e.HasAssociations if r.is_a("IfcRelAssociatesClassification")],
                "type": getattr(ue.get_type(e), "Name", None) is not None,
                "material": getattr(material, "Name", None)}


def bad_guid(text: str, mode: str) -> str:
    """재료 지정 관계의 GlobalId 를 바꾼다."""
    value = {"$": "$", "enum": ".T.", "number": "1.5", "entity": "#" + re.search(r"^#(\d+)=IFCCARTESIANPOINT\(", text, re.M)[1],
             "duplicate": f"'{W2}'"}[mode]
    for wall in (W1,):
        text = change(text, rel_line(text, "IFCRELASSOCIATESMATERIAL", wall), 0, value)
    return text


@pytest.mark.parametrize("schema", ["IFC4", "IFC2X3"])
@pytest.mark.parametrize("mode", ["$", "enum", "number", "entity", "duplicate"])
@pytest.mark.parametrize("name", ["다른 재료", None], ids=["set", "remove"])
def test_깨진_재료_관계에서_재료를_바꿔도_다른_지정은_남는다(tmp_path, clean, schema, mode, name):
    """고치기 전에는 GlobalId 가 글이 아니면 material.set 이 속성 관계까지 떼어 가져온 속성이 사라졌다."""
    w = Bench(tmp_path, bad_guid(clean[schema], mode))
    if not w.imported["ok"]:
        assert w.imported["error"]["code"] == "IMPORT_INVALID", w.imported
        return
    before = w.exported(W1)
    assert before["psets"] == {"Pset_X": "x1", "Pset_Sh": "s"} and before["class"] == ["cls"], before
    if name is None and before["material"] is None:   # 뗄 것이 있게 먼저 붙인다
        ok(w.run("material.set", {"id": W1, "name": "임시"}))
        before = w.exported(W1)
    ok(w.run("pset.set", {"id": W1, "pset": "Note", "prop": "memo", "value": "m"}))
    ok(w.run("material.set", {"id": W1, "name": name}))
    for step in ("편집 뒤", "history.undo", "history.redo"):
        if step != "편집 뒤":
            ok(w.run(step))
        got = w.exported(W1)
        want = name if step != "history.undo" else before["material"]   # IFC2X3 은 스키마 올리기가 깨진 관계를 버린다(이전과 같다)
        assert got == dict(before, material=want), (step, got)
        psets = ok(w.run("element.get", {"id": W1}))["psets"]
        assert psets["Pset_X"] == {"a": "x1"} and psets["Pset_Sh"] == {"a": "s"} and psets["Note"] == {"memo": "m"}, (step, psets)
        w.same_as_reopened()


@pytest.mark.parametrize("mode", ["$", "enum", "entity"])
def test_깨진_재료_관계의_요소를_지우고_되돌려도_속성이_남는다(tmp_path, clean, mode):
    w = Bench(tmp_path, bad_guid(clean["IFC4"], mode))
    assert w.imported["ok"], w.imported
    before = w.exported(W1)
    ok(w.run("element.delete", {"id": W1}))
    w.same_as_reopened()
    ok(w.run("history.undo"))
    assert w.exported(W1)["psets"] == before["psets"]
    w.same_as_reopened()
    assert w.exported(W2)["psets"] == {"Pset_Sh": "s"}


# 관계 -> (클래스, 대상 자리들)
RELATIONS = {"속성": ("IFCRELDEFINESBYPROPERTIES", (4, 5)), "재료": ("IFCRELASSOCIATESMATERIAL", (4, 5)), "유형": ("IFCRELDEFINESBYTYPE", (4, 5)),
             "분류": ("IFCRELASSOCIATESCLASSIFICATION", (4, 5)), "담기": ("IFCRELCONTAINEDINSPATIALSTRUCTURE", (4, 5)),
             "조인": ("IFCRELCONNECTSPATHELEMENTS", (5, 6))}
STEPS = [("wall.set", {"id": W1, "name": "n"}), ("pset.set", {"id": W1, "pset": "Note", "prop": "memo", "value": "x"}),
         ("pset.set", {"id": W1, "pset": "Pset_X", "prop": "a", "value": "y"}), ("pset.delete", {"id": W1, "pset": "Pset_X", "prop": "a"}),
         ("material.set", {"id": W1, "name": "m"}), ("material.set", {"id": W1, "name": None}), ("level.set", {"id": LV, "elevation": 100}),
         ("element.copy", {"ids": [W1], "dx": 0, "dy": 15000}), ("element.delete", {"id": W2}), ("element.delete", {"id": D1}),
         ("element.delete", {"id": W1})]


def break_target(text: str, kind: str, slot: int, mode: str) -> str:
    cls, _ = RELATIONS[kind]
    m = rel_line(text, cls, pset="Pset_X" if kind == "속성" else None) if kind != "담기" else rel_line(text, cls)
    old = args_of(m[2])[slot]
    wrap = (lambda v: f"({v})") if old.startswith("(") else (lambda v: v)
    if mode == "wrong":
        return change(text, m, slot, wrap("#" + re.search(r"^#(\d+)=IFCCARTESIANPOINT\(", text, re.M)[1]))
    if mode == "self":
        return change(text, m, slot, wrap("#" + m[1]))
    if mode == "swapclass":   # 대상 개체의 클래스만 바뀐 파일(속성셋 자리가 IfcDirection)
        ref = re.search(r"#(\d+)", old)[1]
        return re.sub(rf"^#{ref}=\w+\(", f"#{ref}=IFCDIRECTION(", text, flags=re.M)
    return change(text, m, slot, {"$": "$", "missing": wrap("#999999"), "empty": "()"}[mode])


def exercise(w: Bench):
    """대표 변경 명령과 되돌리기·다시 실행. 내부 오류는 Bench.run 이 잡는다."""
    w.same_as_reopened()
    done = 0
    for n, (name, args) in enumerate(STEPS):
        r = w.run(name, args)
        done += bool(r["ok"] and any(r["affected"]["counts"].values()))
        if n in (3, 5):
            w.same_as_reopened()
    w.same_as_reopened()
    for k in range(done):
        ok(w.run("history.undo"))
        if k in (0, 2, done - 1):
            w.same_as_reopened()
    for _ in range(done):
        ok(w.run("history.redo"))
    w.same_as_reopened()
    if done:
        ok(w.run("history.undo"))
    ok(w.run("ifc.export", {"path": "end.ifc"}))


@pytest.mark.parametrize("schema", ["IFC4", "IFC2X3"])
@pytest.mark.parametrize("mode", ["wrong", "self", "swapclass"])
@pytest.mark.parametrize("kind", list(RELATIONS))
def test_대상의_종류가_틀린_관계의_파일(tmp_path, clean, kind, mode, schema):
    """고치기 전에는 속성셋 자리에 다른 개체가 있으면 pset.set·되돌리기가, 자기를 가리키는 조인은 model.hash 가 INTERNAL 이었다."""
    for slot in RELATIONS[kind][1]:
        d = tmp_path / str(slot)
        d.mkdir()
        w = Bench(d, break_target(clean[schema], kind, slot, mode))
        if not w.imported["ok"]:
            assert w.imported["error"]["code"] == "IMPORT_INVALID", w.imported
            continue
        exercise(w)
        w.env.close()


@pytest.mark.parametrize("mode", ["$", "missing", "empty"])
@pytest.mark.parametrize("kind", list(RELATIONS))
def test_대상이_빈_관계의_파일(tmp_path, clean, kind, mode):
    for slot in RELATIONS[kind][1]:
        d = tmp_path / str(slot)
        d.mkdir()
        text = clean["IFC4"]
        old = args_of(rel_line(text, RELATIONS[kind][0], pset="Pset_X" if kind == "속성" else None)[2])[slot]
        if mode == "empty" and not old.startswith("("):
            continue
        w = Bench(d, break_target(text, kind, slot, mode))
        if not w.imported["ok"]:
            assert w.imported["error"]["code"] == "IMPORT_INVALID", w.imported
            continue
        exercise(w)
        w.env.close()


@pytest.mark.parametrize("schema", ["IFC4", "IFC2X3"])
def test_조인_관계의_설명에_다른_형의_값이_있어도_지우기를_되돌린다(tmp_path, clean, schema):
    """고치기 전에는 되돌리기가 스냅숏의 값을 다시 쓰다 INTERNAL 이었다."""
    text = clean[schema]
    w = Bench(tmp_path, change(text, rel_line(text, "IFCRELCONNECTSPATHELEMENTS"), 3, "IFCLABEL('x')"))
    if not w.imported["ok"]:
        assert w.imported["error"]["code"] == "IMPORT_INVALID", w.imported
        return
    for wall in (W1, W2):
        ok(w.run("element.delete", {"id": wall}))
        ok(w.run("history.undo"))
        w.same_as_reopened()
        ok(w.run("history.redo"))
        ok(w.run("history.undo"))
        w.same_as_reopened()
    dry = w.run("element.delete", {"id": W1}, dry_run=True)
    assert dry["ok"], dry
    w.same_as_reopened()


@pytest.mark.parametrize("value", ["1.5", ".T.", "entity"])
@pytest.mark.parametrize("name,args", [("pset.delete", {"id": W1, "pset": "Pset_X", "prop": "a"}), ("element.delete", {"id": W1})], ids=["pset", "element"])
def test_깨진_속성_관계의_속성셋을_지우고_되돌린다(tmp_path, clean, name, args, value):
    """고치기 전에는 GlobalId 가 글이 아닌 속성 관계의 속성셋을 비우면 INTERNAL 이었다."""
    text = clean["IFC4"]
    if value == "entity":
        value = "#" + re.search(r"^#(\d+)=IFCCARTESIANPOINT\(", text, re.M)[1]
    w = Bench(tmp_path, change(text, rel_line(text, "IFCRELDEFINESBYPROPERTIES", pset="Pset_X"), 0, value))
    assert w.imported["ok"], w.imported
    ok(w.run(name, args))
    w.same_as_reopened()
    ok(w.run("history.undo"))
    assert w.exported(W1)["psets"] == {"Pset_X": "x1", "Pset_Sh": "s"}
    w.same_as_reopened()


# ---------------------------------------------------------------- 고친 관계를 가져오기 경고로 알린다
NOTE = re.compile(r"^IfcRel\w+ 관계 (\d+)건: ")
BLOCKED = "속성셋 관계가 깨져 DoBIM_Intent 를 읽을 수 없어 외래로 둔다"
CLASSES = {"속성": "IfcRelDefinesByProperties", "재료": "IfcRelAssociatesMaterial", "유형": "IfcRelDefinesByType",
           "분류": "IfcRelAssociatesClassification", "담기": "IfcRelContainedInSpatialStructure", "조인": "IfcRelConnectsPathElements"}


def point(text: str) -> str:
    return "#" + re.search(r"^#(\d+)=IFCCARTESIANPOINT\(", text, re.M)[1]


def imported_warnings(tmp_path, text: str) -> tuple:
    w = Bench(tmp_path, text)
    assert w.imported["ok"], w.imported
    return w, w.imported["result"]["warnings"], w.imported["result"]["warnings_total"]


def notes_of(warnings: list, cls: str) -> list:
    return [x for x in warnings if x.startswith(cls + " 관계 ")]


def test_온전한_파일은_관계_경고가_없고_다시_열어도_같다(tmp_path, clean):
    for schema in ("IFC4", "IFC2X3"):
        d = tmp_path / schema
        d.mkdir()
        w, warnings, _ = imported_warnings(d, clean[schema])
        assert not [x for x in warnings if NOTE.match(x) or BLOCKED in x], warnings
        w.same_as_reopened()
        w.env.close()


@pytest.mark.parametrize("kind", list(RELATIONS))
def test_대상의_종류가_틀려_뺀_관계를_경고한다(tmp_path, clean, kind):
    for slot in RELATIONS[kind][1]:
        d = tmp_path / str(slot)
        d.mkdir()
        text = clean["IFC4"]
        line = rel_line(text, RELATIONS[kind][0], pset="Pset_X" if kind == "속성" else None)
        ids = [x.strip("()") for x in args_of(line[2])[slot].split(",")]
        w, warnings, total = imported_warnings(d, break_target(text, kind, slot, "wrong"))
        got = notes_of(warnings, CLASSES[kind])
        assert len(got) == 1 and got[0].startswith(f"{CLASSES[kind]} 관계 1건: 대상의 종류가 틀려 관계를 뺐다"), warnings
        assert total == len(warnings)
        assert (W1 in got[0]) or (W2 in got[0]) or "걸린 객체" in got[0], (ids, got)
        w.same_as_reopened()
        w.env.close()


@pytest.mark.parametrize("kind", ["속성", "재료", "분류", "담기"])
def test_대상_일부를_뺀_관계를_경고한다(tmp_path, clean, kind):
    text = clean["IFC4"]
    m = rel_line(text, RELATIONS[kind][0], pset="Pset_X" if kind == "속성" else None)
    old = args_of(m[2])[4]
    w, warnings, _ = imported_warnings(tmp_path, change(text, m, 4, old[:-1] + "," + point(text) + ")"))
    got = notes_of(warnings, CLASSES[kind])
    assert len(got) == 1 and "관계 1건: 종류가 틀린 대상을 관계에서 뺐다" in got[0] and W1 in got[0], warnings


def test_관계_경고는_건수를_모두_세고_요소_id_는_몇_개만_적는다(tmp_path, clean):
    text = clean["IFC4"]
    bad = point(text)
    extra = "".join(f"#{900000 + n}=IFCRELASSOCIATESMATERIAL('{ifcopenshell.guid.new()}',$,$,$,({bad}),{bad});\n" for n in range(40))
    head, tail = text.rsplit("ENDSEC;", 1)
    walls = f"#{900100}=IFCRELASSOCIATESCLASSIFICATION('{ifcopenshell.guid.new()}',$,$,$,({rel_ids(text, (W1, W2))}),{bad});\n"
    _, warnings, total = imported_warnings(tmp_path, head + extra + walls + "ENDSEC;" + tail)
    material = notes_of(warnings, "IfcRelAssociatesMaterial")
    assert len(material) == 1 and "관계 40건" in material[0] and "걸린 객체를 가릴 수 없다" in material[0], warnings
    classification = notes_of(warnings, "IfcRelAssociatesClassification")
    assert len(classification) == 1 and "걸린 객체 2개" in classification[0] and W1 in classification[0] and W2 in classification[0], warnings
    assert total == len(warnings) and all(len(x) <= 240 for x in warnings)


def rel_ids(text: str, guids: tuple) -> str:
    return ",".join("#" + re.search(rf"^#(\d+)=IFC\w+\('{re.escape(g)}'", text, re.M)[1] for g in guids)


@pytest.mark.parametrize("value", ["entity", ".T.", "1.5"])
@pytest.mark.parametrize("cls", ["IFCRELVOIDSELEMENT", "IFCRELFILLSELEMENT"])
def test_개구부_관계의_GlobalId_가_글이_아니어도_지우고_되돌린다(tmp_path, clean, cls, value):
    """고치기 전에는 벽·문 element.delete 가 INTERNAL 이었다."""
    text = clean["IFC4"]
    m = next(re.finditer(rf"^#(\d+)={cls}\((.*)\);[ \t]*$", text, re.M))
    w, warnings, _ = imported_warnings(tmp_path, change(text, m, 0, point(text) if value == "entity" else value))
    name = {"IFCRELVOIDSELEMENT": "IfcRelVoidsElement", "IFCRELFILLSELEMENT": "IfcRelFillsElement"}[cls]
    assert [x for x in notes_of(warnings, name) if "GlobalId 가 글이 아니라" in x], warnings
    for eid in (D1, W1):
        ok(w.run("element.delete", {"id": eid}))
        w.same_as_reopened()
        ok(w.run("history.undo"))
        w.same_as_reopened()

@pytest.mark.parametrize("target", ["IFCCARTESIANPOINT", "IFCDIRECTION", "IFCPOLYLINE", "IFCLOCALPLACEMENT"])
def test_의도_속성_관계가_깨진_요소의_경고는_이전처럼_난다(tmp_path, clean, target):
    """관계를 먼저 빼면 "속성셋 관계가 깨져" 경고가 사라지고 그 요소가 말없이 외래가 되었다."""
    text = clean["IFC4"]
    m = rel_line(text, "IFCRELDEFINESBYPROPERTIES", pset="DoBIM_Intent")
    w, warnings, total = imported_warnings(tmp_path, change(text, m, 5, "#" + re.search(rf"^#(\d+)={target}\(", text, re.M)[1]))
    assert f"{W1}: {BLOCKED}" in warnings, warnings
    assert notes_of(warnings, "IfcRelDefinesByProperties")[0].endswith(f"(걸린 객체 1개: {W1})"), warnings
    assert total == len(warnings)
    assert ok(w.run("element.get", {"id": W1}))["origin"] == "foreign"
    w.same_as_reopened()