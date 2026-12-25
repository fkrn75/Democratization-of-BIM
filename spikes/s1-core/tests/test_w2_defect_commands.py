# SPDX-License-Identifier: MPL-2.0
"""W2 백열 번째 PR(baseline.md 169절): 결함이 있거나 값이 이상한 채 받아들여진 IFC 로도 다른 명령이 내부 오류·프로세스 죽음·멈춤으로 끝나지 않는다.

합성 좌표만 쓴다. 깨진 파일은 저작 모델을 내보낸 글의 한 인수를 바꿔 만든다(test_w2_import_robust 와 같은 방식)."""
import os
import subprocess
import sys
import time

import ifcopenshell
import pytest

from dobim_core import drawing as D, fixture as F, foreign as FG, ifc_integrity as II, ifc_model as M
from dobim_core.errors import DobimError
from dobim_core.family import restore as FR
from dobim_core.ifc_refs import Soundness
from test_w2_import_robust import WALL, S, clean, edit, first, ok  # noqa: F401  (clean 은 픽스처)

NAME_EDIT = ("wall.set", {"id": WALL, "name": "b"})


def imported(tmp_path, text: str):
    """가져와 새 작업대를 돌려준다(받는 파일이어야 한다)."""
    w = S.Bench(tmp_path)
    (w.ws / "s.ifc").write_text(text, encoding="utf-8")
    ok(w.run("ifc.import", {"source": "s.ifc", "path": "p.dobim"}, project=None))
    return w


def run(w, name, args):
    """명령 하나. 파괴 명령은 확인 토큰으로 다시 부른다. 내부 오류는 실패다."""
    r = w.run(name, args, project="p.dobim")
    if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
        r = w.run(name, args, project="p.dobim", confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"] or r["error"]["code"] != "INTERNAL", (name, r)
    return r


def elevation_view(w):
    """레벨이 필요 없는 뷰(외래만 있는 파일에는 저작 레벨이 없다)."""
    return ok(run(w, "view.create", {"name": "e1", "type": "elevation", "dir": "N"}))["id"]

def foreign_text(text: str) -> str:
    """의도 속성셋의 이름을 바꿔 모든 요소가 외래가 되게 한다."""
    return text.replace("DoBIM_Intent", "DoBIM_Other")


def test_broken_unit_assignment_omits_foreign_with_reason(tmp_path, clean):
    """단위 지정의 목록이 빈 파일: 도면 명령이 내부 오류 없이 외래 요소를 빼고 이유를 알린다(고치기 전에는 INTERNAL)."""
    w = imported(tmp_path, edit(foreign_text(clean), first(clean, "IFCUNITASSIGNMENT"), 0, "$"))
    vid = elevation_view(w)
    for name, args in (("view.linework", {"id": vid}), ("view.scene", {"id": vid}), ("view.export", {"id": vid, "path": "a.svg"})):
        r = run(w, name, args)
        assert r["ok"], r
        assert any("단위 지정이 깨져" in x for x in r.get("warnings", [])), (name, r.get("warnings"))


def test_normal_foreign_file_has_no_new_warning(tmp_path, clean):
    w = imported(tmp_path, foreign_text(clean))
    r = run(w, "view.linework", {"id": elevation_view(w)})
    assert r["ok"] and not any("크기가 비정상" in x or "단위 지정" in x for x in r.get("warnings", [])), r


def test_huge_dimension_is_omitted_with_reason(tmp_path, clean):
    """돌출 깊이가 1.E9 인 외래 벽: 가림 색인을 만들다 메모리를 다 쓰지 않고 그 요소만 빼고 알린다."""
    text = foreign_text(clean)
    w = imported(tmp_path, edit(text, first(clean, "IFCEXTRUDEDAREASOLID"), 3, "1.E9"))
    r = run(w, "view.linework", {"id": elevation_view(w)})
    assert r["ok"], r
    assert any("크기가 비정상" in x for x in r.get("warnings", [])), r.get("warnings")


@pytest.mark.parametrize("size,over", [(50_000.0, False), (1_500_000.0, False), (6.0e6, True), (1.0e9, True), (float("inf"), True)])
def test_oversize_limit(size, over):
    verts = ((0.0, 0.0, 0.0), (size, 0.0, 0.0), (size, size, 0.0))
    assert D._f_oversize(verts, ((0, 1, 2),), (0.0, 0.0, 0.0, size, size, 0.0)) is over


def test_property_relation_without_definition_survives_edits(tmp_path, clean):
    """프로젝트의 속성 관계에 정의가 빈 파일: 프로젝트 속성셋을 쓰는 편집이 내부 오류 없이 된다(고치기 전에는 API 가 빈 정의의 Name 을 읽어 INTERNAL)."""
    project = first(clean, "IFCPROJECT")
    line = f"#999999=IFCRELDEFINESBYPROPERTIES('0000000000000000000pr1',$,$,$,(#{project}),$);\n"
    w = imported(tmp_path, clean.replace("ENDSEC;\nEND-ISO", line + "ENDSEC;\nEND-ISO"))
    level = ok(run(w, "element.query", {"kind": "level"}))["items"][0]["id"]
    vid = ok(run(w, "view.create", {"name": "p1", "type": "plan", "level": level}))["id"]
    assert run(w, "annot.tag.all", {"view": vid, "kinds": ["wall"]})["ok"]
    for name, args in (("wall.set", {"id": WALL, "height": 2900}), ("model.validate", {}), ("model.hash", {}), ("ifc.export", {"path": "out.ifc"})):
        r = run(w, name, args)
        assert r["ok"], (name, r)

def broken_mapped_item(text: str) -> str:
    return edit(text, first(text, "IFCMAPPEDITEM"), 0, "#" + first(text, "IFCCARTESIANPOINT"))


def test_rules_check_skips_geometry_of_broken_references(tmp_path, clean):
    """매핑 항목이 점을 가리키는 파일: 형상 커널에 넘기면 프로세스가 죽을 수 있어 그 요소의 형상은 계산하지 않고 결과에 적는다."""
    text = broken_mapped_item(clean)
    w = S.Bench(tmp_path)
    (w.ws / "b.ifc").write_text(text, encoding="utf-8")
    f = ifcopenshell.file.from_string(text)
    sound = Soundness(f)
    assert sum(not sound.element(e) for e in f.by_type("IfcElement")) >= 1
    r = ok(w.run("rules.check", {"path": "b.ifc", "rules": ["KR-CODE-17"], "detail": True}, project=None))
    assert "형상 참조나 치수가 깨진 객체" in r["items"][0]["note"], r["items"][0]


def test_sound_file_is_all_sound(tmp_path, clean):
    f = ifcopenshell.file.from_string(clean)
    sound = Soundness(f)
    assert all(sound.element(e) for e in f.by_type("IfcElement"))


@pytest.mark.parametrize("text,claims", [('{"kind":"wall"}', False), ('{"kind":"solid"}', True), ('{"kind":"\\u0073olid"}', True), ('{"kind":"finst"}', True)])
def test_may_claim_never_misses_an_override(text, claims):
    """읽기를 건너뛰는 판정은 종류를 바꾸는 값을 놓치지 않는다."""
    assert FR.may_claim(text, FG._CLAIMABLE) is claims
    assert claims or FR.claimed_kind(text) not in FG._CLAIMABLE


@pytest.mark.parametrize("angle,flagged", [(6.283185307179586, False), (360.0, False), (1.0e200, True), (1.0e308, True)])
def test_revolve_angle_out_of_range_goes_to_proof(angle, flagged):
    """한 바퀴를 크게 넘는 회전 각은 결함으로 세어 확인 프로세스를 거친다(그대로 형상을 계산하면 가져오기가 끝나지 않는다)."""
    f = ifcopenshell.file(schema="IFC4")
    f.create_entity("IfcRevolvedAreaSolid", Angle=angle)
    assert any("Angle" in d for d in II.scan(f).defects) is flagged


def test_validate_message_set_order_is_steady():
    """typeof 규칙 위반 문구의 집합 순서가 해시 씨앗에 따라 달라도 응답 문장은 같다."""
    a = "x in {'b', 'a', 'c'} and {'z'}"
    b = "x in {'c', 'b', 'a'} and {'z'}"
    assert M._steady(a) == M._steady(b) == "x in {'a', 'b', 'c'} and {'z'}"


@pytest.mark.parametrize("radius,sound", [(500.0, True), (1.0e7, True), (1.0e12, False)])
def test_absurd_radius_is_not_passed_to_kernel(radius, sound):
    """반지름이 말이 안 되게 큰 원 단면은 커널의 분할이 끝나지 않는다: 형상 계산에 넘기지 않는다."""
    f = ifcopenshell.file(schema="IFC4")
    assert Soundness(f).ok(f.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=radius)) is sound


def test_orphaned_proof_child_ends_itself():
    """부모가 먼저 끝난 확인 자식은 제한 시간이 지나면 스스로 끝난다(인터프리터 잠금을 쥔 C 반복 중에도)."""
    code = "import itertools\nfrom dobim_core import ifc_integrity as II\nII._watchdog()\nsum(itertools.repeat(1, 10**13))"
    env = dict(os.environ, **{II.LIMIT_ENV: "2", "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, timeout=60)
    assert r.returncode != 0


_CHILD = """import itertools, os, sys
from pathlib import Path
from dobim_core import ifc_integrity as II, proofguard
proofguard.enter()
II._watchdog()
(Path(sys.argv[1]) / II.STARTED).touch()
"""


def proof_env() -> dict:
    return dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))


def process_ended(pid: int, seconds: float) -> bool:
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
    if not h:
        return True
    try:
        return k.WaitForSingleObject(h, int(seconds * 1000)) == 0
    finally:
        k.CloseHandle(h)


@pytest.mark.skipif(sys.platform != "win32", reason="작업 개체는 Windows")
def test_killed_parent_takes_the_proof_child_with_it(tmp_path):
    """가져오기 도중 부모를 강제로 끝내면, 인터프리터 잠금을 쥔 채 도는 확인 자식도 몇 초 안에 사라진다."""
    mark = tmp_path / "child.pid"
    child = _CHILD + f"Path({str(mark)!r}).write_text(str(os.getpid()))\nsum(itertools.repeat(1, 10**13))\n"
    parent = ("import sys\nfrom dobim_core import ifc_integrity as II\n"
              f"II._child_command = lambda folder: [sys.executable, '-c', {child!r}, folder]\n"
              "II.proof(b'x', II.Scan(defects=['d']))\n")
    p = subprocess.Popen([sys.executable, "-c", parent], env=proof_env())
    try:
        end = time.time() + 60
        while not (mark.exists() and mark.read_text()):
            assert p.poll() is None and time.time() < end, "확인 자식이 뜨지 않았다"
            time.sleep(0.05)
        pid = int(mark.read_text())
        assert not process_ended(pid, 0.5)
    finally:
        p.kill()
        p.wait()
    assert process_ended(pid, 10)


@pytest.mark.skipif(sys.platform != "win32", reason="작업 개체는 Windows")
def test_proof_child_over_memory_limit_is_refused(monkeypatch):
    """상한을 넘는 할당은 실패하고, 자식이 그것을 삼키고 0 으로 끝나도 거절한다."""
    child = _CHILD + "try:\n    big = bytearray(2 << 30)\nexcept MemoryError:\n    sys.exit(0)\nsys.exit(0)\n"
    monkeypatch.setattr(II, "PROOF_MEMORY_MIN", 1 << 30)
    monkeypatch.setattr(II, "_child_command", lambda folder: [sys.executable, "-c", child, folder])
    with pytest.raises(DobimError) as e:
        II.proof(b"x", II.Scan(defects=["d"]))
    assert e.value.code == "IMPORT_INVALID" and "메모리" in e.value.message, e.value.message


def test_defects_are_listed_in_class_name_order():
    """거절 문구의 결함 순서는 클래스 이름 순이다(ifcopenshell 의 types() 순서는 실행마다 달랐다)."""
    f = ifcopenshell.file(schema="IFC4")
    for cls in ("IfcWall", "IfcDoor", "IfcSlab", "IfcBeam", "IfcColumn", "IfcRoof"):
        f.create_entity(cls)
    got = [d.split()[1].split(".")[0] for d in II.scan(f).defects]
    assert got == sorted(got) and len(got) >= 6, got


def test_length_unit_is_read_once_per_file(monkeypatch):
    """길이 단위는 파일마다 한 번만 읽는다(외래 요소마다 읽으면 첫 도면이 느려진다)."""
    import types

    import ifcopenshell.util.unit as uu
    from dobim_core import foreign_geom as FG

    calls = []
    monkeypatch.setattr(uu, "calculate_unit_scale", lambda f: calls.append(f) or 0.001)
    model = types.SimpleNamespace(f=object())
    assert [FG._unit_mm(model) for _ in range(3)] == [1.0, 1.0, 1.0] and len(calls) == 1
    model.f = object()   # 파일이 바뀌면 다시 읽는다
    assert FG._unit_mm(model) == 1.0 and len(calls) == 2

