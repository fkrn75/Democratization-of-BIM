# SPDX-License-Identifier: MPL-2.0
"""W2 백아홉 번째 PR(baseline.md 168절): 깨진 IFC 가져오기는 INTERNAL 로 끝나거나 프로세스를 죽이지 않는다.

합성 좌표만 쓴다. 깨진 파일은 저작 모델을 내보낸 글의 한 인수를 바꿔 만든다."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import ifcopenshell
import ifcopenshell.ifcopenshell_wrapper as W
import pytest

from dobim_core import fixture as F, ifc_integrity as II, validate_fast as VF
from dobim_core.engine import Engine
from dobim_core.foreign import plan_import

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

WALL = "2" + "0" * 19 + "w1"


def ok(r):
    assert r["ok"], r
    return r["result"]


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    w = S.Bench(tmp_path_factory.mktemp("robust"))
    S.build_authored(w)
    ok(w.run("wall.create", {"id": WALL, "level": F.LV1, "axis": [0, 8000, 9000, 8000], "thickness": 200, "height": 3000}))
    ok(w.run("opening.wall", {"host": WALL, "offset": 1000, "sill": 900, "width": 800, "height": 1200}))
    ok(w.run("family.place", {"id": "2" + "0" * 19 + "w2", "family": "window.framed", "type_values": {"width": 1200, "height": 1200}, "host": WALL, "offset": 5000, "elevation": 800}))
    return w.export("a.ifc").read_text(encoding="utf-8")


def args_of(body: str) -> list[str]:
    """STEP 인수 목록을 최상위 쉼표에서 자른다."""
    out, depth, quoted, cur = [], 0, False, ""
    for ch in body:
        if ch == "'":
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
        if ch == "," and not depth and not quoted:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def first(text: str, cls: str, nth: int = 0) -> str:
    return re.findall(rf"^#(\d+)={cls}\(", text, re.M)[nth]


def edit(text: str, num: str, index: int, value: str) -> str:
    """#num 의 index 번째 인수를 value 로 바꾼다."""
    m = re.search(rf"^#{num}=(\w+)\((.*)\);\s*$", text, re.M)
    args = args_of(m[2])
    args[index] = value
    return text[:m.start()] + f"#{num}={m[1]}({','.join(args)});" + text[m.end():]


def load(tmp_path, text: str):
    """가져와 본 결과와 작업대. 받으면 새로 연 프로젝트에서 검증·해시·내보내기까지 INTERNAL 없이 끝나야 한다."""
    w = S.Bench(tmp_path)
    (w.ws / "s.ifc").write_text(text, encoding="utf-8")
    r = w.run("ifc.import", {"source": "s.ifc", "path": "p.dobim"}, project=None)
    if not r["ok"]:
        assert r["error"]["code"] != "INTERNAL", r
        assert not (w.ws / "p.dobim").exists()
        return r, w
    for name, args in (("model.validate", {}), ("model.hash", {}), ("element.query", {}), ("ifc.export", {"path": "out.ifc"})):
        x = w.run(name, args, project="p.dobim")
        assert x["ok"] or x["error"]["code"] != "INTERNAL", (name, x)
    return r, w


NULLS = [("IFCRELVOIDSELEMENT", 5), ("IFCRELVOIDSELEMENT", 4), ("IFCRELFILLSELEMENT", 4), ("IFCRELFILLSELEMENT", 5),
         ("IFCRELCONTAINEDINSPATIALSTRUCTURE", 4), ("IFCRELCONTAINEDINSPATIALSTRUCTURE", 5), ("IFCRELAGGREGATES", 4), ("IFCRELAGGREGATES", 5),
         ("IFCRELDEFINESBYTYPE", 5), ("IFCRELDEFINESBYTYPE", 4), ("IFCRELDEFINESBYPROPERTIES", 5), ("IFCRELDEFINESBYPROPERTIES", 4),
         ("IFCUNITASSIGNMENT", 0), ("IFCPROPERTYSET", 4), ("IFCPROPERTYSET", 0), ("IFCWALL", 0)]


@pytest.mark.parametrize("cls,index", NULLS)
def test_empty_required_reference(tmp_path, clean, cls, index):
    """필수 참조가 빈 파일: 받거나 거절하되 내부 오류가 없다."""
    load(tmp_path, edit(clean, first(clean, cls), index, "$"))


def test_opening_with_empty_target_keeps_every_product(tmp_path, clean):
    """뚫기 관계의 개구부가 빈 파일(지휘자가 확인한 재현형): 받으면 모든 제품이 요소 행에 남고 깨진 벽은 저작으로 들어오지 않는다."""
    num = first(clean, "IFCRELVOIDSELEMENT")
    host = args_of(re.search(rf"^#{num}=\w+\((.*)\);", clean, re.M)[1])[4]
    gid = args_of(re.search(rf"^{host}=\w+\((.*)\);", clean, re.M)[1])[0].strip("'")
    r, w = load(tmp_path, edit(clean, num, 5, "$"))
    if r["ok"]:
        rows = {e["id"]: e for e in ok(w.run("element.query", {"limit": 1000}, project="p.dobim"))["items"]}
        assert gid not in rows or rows[gid].get("origin") != "authored", rows.get(gid)


def test_fill_with_empty_opening_detaches_only_that_door(tmp_path, clean):
    """채우기 관계의 개구부가 빈 파일: 받되 그 문만 이유를 달고 분리한다(저작으로 들어오지 않는다). 예전에는 INTERNAL."""
    num = first(clean, "IFCRELFILLSELEMENT")
    r, w = load(tmp_path, edit(clean, num, 4, "$"))
    res = ok(r)
    assert res["elements"]["detached"] >= 1, res
    assert any("개구부" in why for d in res["detached"] for why in d["reasons"]), res["detached"]


SELF = [("IFCDIRECTION", 0, "(#{n},0.,0.)"), ("IFCCARTESIANPOINT", 0, "(#{n},0.,0.)"), ("IFCMATERIAL", 0, "#{n}"),
        ("IFCSHAPEREPRESENTATION", 1, "#{n}"), ("IFCEXTRUDEDAREASOLID", 3, "#{n}"), ("IFCWALL", 6, "#{n}")]


@pytest.mark.parametrize("cls,index,value", SELF)
def test_self_reference_is_refused(tmp_path, clean, cls, index, value):
    """자기를 가리키는 값: 예전에는 RecursionError 이거나 프로세스가 죽었다. 값을 읽는 자리면 거절, 아니면 그대로 받는다."""
    num = first(clean, cls)
    load(tmp_path, edit(clean, num, index, value.format(n=num)))


def looped(clean: str) -> str:
    """벽 두 개가 서로를 분해 부분으로 갖는 파일."""
    a, b = first(clean, "IFCWALL", 0), first(clean, "IFCWALL", 1)
    text = clean.replace("ENDSEC;\nEND-ISO", f"#900001=IFCRELAGGREGATES('0000000000000000000001',$,$,$,#{a},(#{b}));\n"
                         f"#900002=IFCRELAGGREGATES('0000000000000000000002',$,$,$,#{b},(#{a}));\nENDSEC;\nEND-ISO")
    assert "#900002=" in text
    return text


def test_element_decomposition_loop_goes_through_the_proof(tmp_path, clean, monkeypatch):
    """분해 고리는 끝나지 않는 것도 끝까지 가는 것도 있어 확인 프로세스가 가린다(끝까지 가는 파일은 main 처럼 받는다)."""
    seen, real = [], II.proof
    monkeypatch.setattr(II, "proof", lambda source, s: (seen.append(s.loop), real(source, s))[1])
    r, _ = load(tmp_path, looped(clean))
    ok(r)
    assert seen and seen[0], seen


def test_proof_that_never_ends_is_refused(tmp_path, clean, monkeypatch):
    """확인이 시작하고 끝나지 않으면 고리를 이유로 거절한다."""
    monkeypatch.setattr(II, "PROOF_MIN_S", 20)
    monkeypatch.setattr(II, "_child_command", lambda folder: [sys.executable, "-c", "import sys,time,pathlib; pathlib.Path(sys.argv[1],'started').touch(); time.sleep(600)", folder])
    r, _ = load(tmp_path, looped(clean))
    assert not r["ok"] and r["error"]["code"] == "IMPORT_INVALID" and "끝나지 않는다" in r["error"]["message"] and "분해" in r["error"]["message"], r


def test_wrong_value_in_number_is_refused(tmp_path, clean):
    r, _ = load(tmp_path, edit(clean, first(clean, "IFCSITE"), 9, f"#{first(clean, 'IFCDIRECTION')}"))
    assert not r["ok"] and r["error"]["code"] == "IMPORT_INVALID", r
    assert "참조 결함" in r["error"]["message"], r


def test_harmless_defect_gives_the_same_result(tmp_path, clean):
    """코어가 읽지 않는 자리의 순환(개구부 Tag 가 자기를 가리킨다)은 확인을 거쳐 그대로 받는다: 요소 분류가 멀쩡한 파일과 같다."""
    num = first(clean, "IFCOPENINGELEMENT")
    good, _ = load(tmp_path / "a", clean)
    r, _ = load(tmp_path / "b", edit(clean, num, 7, f"#{num}"))
    assert ok(r)["elements"] == ok(good)["elements"]


def test_sound_file_needs_no_proof(tmp_path, clean, monkeypatch):
    """순환도 결함도 없는 파일은 자식 프로세스를 띄우지 않는다."""
    monkeypatch.setattr(II, "proof", lambda *a: pytest.fail("proof"))
    s = II.scan(ifcopenshell.file.from_string(clean))
    assert not s.suspect, s.why()
    ok(load(tmp_path, clean)[0])


def test_official_validator_failure_restores_global_feature(monkeypatch):
    """공식 검증기가 예외를 내도 전역 설정이 남지 않는다(남으면 그 프로세스의 뒤 해시가 모두 터진다)."""
    before = W.get_feature("use_attribute_value_derived")

    def boom(*a, **k):
        W.set_feature("use_attribute_value_derived", True)
        raise TypeError("x")

    monkeypatch.setattr(VF.V, "validate", boom)
    with pytest.raises(TypeError):
        VF.full(ifcopenshell.file(schema="IFC4"), False)
    assert W.get_feature("use_attribute_value_derived") == before


def test_import_hands_over_source_and_rows(tmp_path, clean):
    """원본 바이트를 목록으로 넘기면 적은 뒤 바이트·계획의 행을 놓고(가져오기의 최대 메모리), 프로젝트는 바이트를 그대로 넘긴 것과 같다."""
    data = clean.encode("utf-8")
    kept, handed = plan_import(data), plan_import(data)
    box = [data]
    a = Engine.create_imported(tmp_path / "a.dobim", data, kept, "t", guid=F.GUID)
    b = Engine.create_imported(tmp_path / "b.dobim", box, handed, "t", guid=F.GUID)
    try:
        assert kept.rows and not handed.rows and not handed.rels and not box
        assert a.hashes() == b.hashes()
    finally:
        a.close()
        b.close()


@pytest.mark.parametrize("value", ["(1.,2.)", "direction"])
def test_opening_name_that_is_not_text_is_still_accepted(tmp_path, clean, value):
    """개구부의 이름 자리에 글이 아닌 값이 든 파일은 이름표만 없는 것이라 그대로 받는다(이름을 읽는 곳이 견딘다)."""
    if value == "direction":
        value = "#" + first(clean, "IFCDIRECTION")
    bad = clean
    for n in re.findall(r"^#(\d+)=IFCOPENINGELEMENT\(", clean, re.M):
        bad = edit(bad, n, 2, value)
    assert bad != clean
    r, _ = load(tmp_path, bad)
    ok(r)


FREEZE = ROOT.parent / "s7-packaging" / "freeze"


def as_frozen(monkeypatch, entry: str) -> list:
    """동결본 흉내: sys.frozen 을 켜고, 확인 자식의 실행 파일(dobim.exe·dobim-mcp.exe) 자리에 그 진입점 스크립트를 둔다. 부른 명령을 돌려준다."""
    calls, real = [], subprocess.run

    def run(cmd, **kw):
        calls.append(cmd[1:])
        return real([sys.executable, str(FREEZE / entry), *cmd[1:]], **kw)

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(II.subprocess, "run", run)
    return calls


@pytest.mark.parametrize("entry", ["entry_dobim.py", "entry_mcp.py"])
def test_frozen_entry_runs_the_proof_child(tmp_path, clean, monkeypatch, entry):
    """배포본에는 -m 이 없다: 두 진입점이 확인 자식을 돌려 무해한 결함 파일은 받고 죽이는 파일은 거절한다."""
    calls = as_frozen(monkeypatch, entry)
    num = first(clean, "IFCOPENINGELEMENT")
    r, _ = load(tmp_path / "harmless", edit(clean, num, 7, f"#{num}"))
    ok(r)
    r, _ = load(tmp_path / "bad", edit(clean, first(clean, "IFCSITE"), 9, f"#{first(clean, 'IFCDIRECTION')}"))
    assert not r["ok"] and r["error"]["code"] == "IMPORT_INVALID" and "처리할 수 없다" in r["error"]["message"], r
    assert len(calls) == 2 and all(c[0] == II.CHILD_ARG for c in calls), calls


@pytest.mark.parametrize("command", [["-c", "import sys; sys.exit(2)"], None])
def test_proof_that_cannot_start_does_not_blame_the_file(tmp_path, clean, monkeypatch, command):
    """자식이 시작도 못 하면(진입점이 인자를 거절함·실행 파일이 없음) 파일이 깨졌다고 말하지 않고, 확인 없이 받지도 않는다."""
    exe = [sys.executable, *command] if command else [str(tmp_path / "none.exe")]
    monkeypatch.setattr(II, "_child_command", lambda folder: exe)
    num = first(clean, "IFCOPENINGELEMENT")
    r, _ = load(tmp_path, edit(clean, num, 7, f"#{num}"))
    assert not r["ok"] and r["error"]["code"] == "IO_ERROR", r
    assert "띄우지 못해" in r["error"]["message"] and "깨졌" not in r["error"]["message"] + r["error"]["hint"], r


def test_entry_without_the_internal_signal_is_the_ordinary_cli(tmp_path):
    """표시 환경 변수가 없으면 진입점의 그 인자는 그냥 모르는 인자다(공개 인자가 아니다)."""
    env = {k: v for k, v in os.environ.items() if k != II.PROOF_ENV}
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    p = subprocess.run([sys.executable, str(FREEZE / "entry_dobim.py"), II.CHILD_ARG, str(tmp_path)], env=env, capture_output=True, timeout=120)
    assert p.returncode == 2 and not (tmp_path / II.STARTED).exists(), p


def test_packaging_spec_carries_the_module():
    spec = (FREEZE / "dobim.spec").read_text(encoding="utf-8")
    assert 'hidden += collect_submodules("dobim_core")' in spec
    assert Path(II.__file__).parent.name == "dobim_core"


def revit_like(clean: str, value: str) -> str:
    """Revit 이 쓰는 모양의 객체를 더한다: 안쪽 경계가 빈 곡면, 요소가 빈 공간 경계(기본·1단계·2단계). value = 그 두 자리의 값."""
    f = ifcopenshell.file.from_string(clean)
    space = f.create_entity("IfcSpace", GlobalId="0000000000000000000009", CompositionType="ELEMENT")
    f.create_entity("IfcRelAggregates", GlobalId="000000000000000000000A", RelatingObject=f.by_type("IfcBuildingStorey")[0], RelatedObjects=[space])
    text = f.to_string()
    top = max(int(n) for n in re.findall(r"^#(\d+)=", text, re.M))
    sp, a = space.id(), top + 1
    more = [f"#{a}=IFCCARTESIANPOINT((0.,0.,0.));", f"#{a+1}=IFCAXIS2PLACEMENT3D(#{a},$,$);", f"#{a+2}=IFCPLANE(#{a+1});",
            f"#{a+3}=IFCCARTESIANPOINT((0.,0.));", f"#{a+4}=IFCCARTESIANPOINT((1000.,0.));", f"#{a+5}=IFCCARTESIANPOINT((0.,1000.));",
            f"#{a+6}=IFCPOLYLINE((#{a+3},#{a+4},#{a+5},#{a+3}));", f"#{a+7}=IFCCURVEBOUNDEDPLANE(#{a+2},#{a+6},{value});",
            f"#{a+8}=IFCCONNECTIONSURFACEGEOMETRY(#{a+7},$);",
            f"#{a+9}=IFCRELSPACEBOUNDARY('000000000000000000000B',$,$,$,#{sp},{value},#{a+8},.PHYSICAL.,.EXTERNAL.);",
            f"#{a+10}=IFCRELSPACEBOUNDARY1STLEVEL('000000000000000000000C',$,$,$,#{sp},{value},#{a+8},.VIRTUAL.,.INTERNAL.,$);",
            f"#{a+11}=IFCRELSPACEBOUNDARY2NDLEVEL('000000000000000000000D',$,$,$,#{sp},{value},#{a+8},.PHYSICAL.,.INTERNAL.,$,$);"]
    return text.replace("ENDSEC;\nEND-ISO", "\n".join(more) + "\nENDSEC;\nEND-ISO")


def test_values_revit_leaves_empty_need_no_proof(tmp_path, clean, monkeypatch):
    monkeypatch.setattr(II, "proof", lambda *a: pytest.fail("proof"))
    text = revit_like(clean, "$")
    assert "IFCRELSPACEBOUNDARY2NDLEVEL" in text
    s = II.scan(ifcopenshell.file.from_string(text))
    assert not s.suspect, s.why()
    r, _ = load(tmp_path, text)
    ok(r)


def test_wrong_values_in_those_slots_are_still_defects(clean):
    text = revit_like(clean, f"#{first(clean, 'IFCDIRECTION')}")
    s = II.scan(ifcopenshell.file.from_string(text))
    assert s.count >= 4, s.why()


def test_validate_messages_have_no_memory_address(tmp_path, clean, monkeypatch):
    """검증 문구의 메모리 주소는 실행마다 달라 같은 파일의 응답이 달라진다."""
    r, w = load(tmp_path, clean)
    ok(r)

    class Log:
        statements = [{"level": "error", "message": "x in <indeterminate_type object at 0x000001A2B3C4D5E0> y"}]

    monkeypatch.setattr(VF, "run", lambda *a, **k: Log)
    res = ok(w.run("model.validate", {}, project="p.dobim"))
    assert "<indeterminate_type>" in json.dumps(res) and "0x0000" not in json.dumps(res), res
