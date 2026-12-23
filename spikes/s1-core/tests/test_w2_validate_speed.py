# SPDX-License-Identifier: MPL-2.0
"""model.validate 빠른 경로(W2 백세 번째 PR): 결과가 공식 검증기와 한 줄씩 같아야 한다.

일부러 깨뜨린 모델(필수 속성 비움·자료형·열거값·집합 크기·역관계 개수·GlobalId·선택형·WHERE 규칙, IFC2X3·IFC4·IFC4X3)을
STEP 글을 고쳐 만들고, 빠른 경로(validate_fast.run)와 예전 경로(validate_fast.full: 내보낼 사본 전체를 공식 검증기로)를 견준다.
"""
from __future__ import annotations

import contextlib
import io
import random
import re

import ifcopenshell
import ifcopenshell.util.schema as US
import pytest

import kit
from dobim_core import fixture as F, globalid as GI, validate_fast as VF
from dobim_core.ifc_model import IfcModel


# ---------------------------------------------------------------- 모델 만들기·깨뜨리기

def _split_args(body: str) -> list:
    """STEP 인자 글을 최상위 쉼표에서 나눈다(문자열 안의 괄호·쉼표는 건드리지 않는다)."""
    out, depth, cur, quote = [], 0, "", False
    for c in body:
        if quote:
            cur += c
            quote = c != "'"
            continue
        if c == "'":
            quote = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        cur += c
    out.append(cur)
    return out


LINE = re.compile(r"^#(\d+)=(\w+)\((.*)\);\s*$")


class Step:
    """IFC 글의 DATA 줄을 고치는 도구."""

    def __init__(self, text: str):
        self.lines = text.splitlines()
        self.at = {}   # id -> (줄 번호, 클래스, 인자)
        for n, ln in enumerate(self.lines):
            m = LINE.match(ln)
            if m:
                self.at[int(m[1])] = (n, m[2], _split_args(m[3]))

    def ids(self, cls: str) -> list:
        return [i for i, (_, c, _) in self.at.items() if c == cls.upper()]

    def set(self, i: int, k: int, value: str) -> None:
        n, cls, args = self.at[i]
        args = list(args)
        args[k] = value
        self.at[i] = (n, cls, args)
        self.lines[n] = f"#{i}={cls}({','.join(args)});"

    def add(self, cls: str, *args: str) -> int:
        i = max(self.at) + 1
        end = max(n for n, _, _ in self.at.values()) + 1
        self.lines.insert(end, f"#{i}={cls.upper()}({','.join(args)});")
        self.at[i] = (end, cls.upper(), list(args))
        return i

    def open(self):
        return ifcopenshell.file.from_string("\n".join(self.lines) + "\n")


@pytest.fixture(scope="module")
def base_text(tmp_path_factory) -> str:
    """기준 프로젝트의 IFC4 투영(사용자 id 의 GlobalId 가 섞여 있다)."""
    s = kit.Session(tmp_path_factory.mktemp("vs") / "base.dobim")
    for n, a in F.SCRIPT:
        assert s.run(n, a)["ok"], n
    s.eng.flush_ifc()
    text = s.eng.ifc.f.to_string()
    s.close()
    return text


def _valid_ids(text: str) -> str:
    """무효한 GlobalId 를 바꾼 글(사본 경로가 필요 없는 모델)."""
    c, _ = GI.encoded_copy(ifcopenshell.file.from_string(text))
    return c.to_string()


@pytest.fixture(scope="module")
def clean_text(base_text) -> str:
    return _valid_ids(base_text)


def _migrated(text: str, schema: str) -> str:
    src = ifcopenshell.file.from_string(text)
    dst = ifcopenshell.file(schema=schema)
    mig = US.Migrator()
    mig.preprocess(src, dst)
    with contextlib.redirect_stdout(io.StringIO()):
        for e in src:
            mig.migrate(e, dst)
    return dst.to_string()


def _user_ids(text: str) -> str:
    """벽·문의 GlobalId 첫 글자를 9 로(사용자 id: 내보낼 때 바뀐다)."""
    step = Step(text)
    for i in step.ids("IfcWall")[:1] + step.ids("IfcDoor")[:1]:
        step.set(i, 0, "'9" + step.at[i][2][0][2:])
    return "\n".join(step.lines) + "\n"


@pytest.fixture(scope="module")
def schema_texts(clean_text) -> dict:
    return {"IFC4": clean_text, "IFC4_user_ids": _user_ids(clean_text),
            "IFC4X3_ADD2": _migrated(clean_text, "IFC4X3_ADD2"), "IFC2X3": _migrated(clean_text, "IFC2X3")}


# ---------------------------------------------------------------- 비교

def _norm(text: str) -> str:
    return re.sub(r"0x[0-9A-Fa-f]+", "0x?", text)   # express 문장에 찍히는 객체 주소는 예전 경로끼리도 매번 다르다


def _lines(lg, f) -> list:
    def temp(m):   # 규칙이 계산 중에 만드는 임시 인스턴스의 번호는 프로세스에서 계속 늘어 호출마다 다르다(예전 경로끼리도)
        try:
            if f.by_id(int(m[1])).is_a() == m[2]:
                return m[0]
        except RuntimeError:
            pass
        return f"#tmp={m[2]}("

    return [(s["level"], re.sub(r"#(\d+)=(Ifc\w+)\(", temp, _norm(s["message"])), s.get("type"), s.get("attribute"), str(s.get("instance"))) for s in lg.statements]


def _outcome(fn, f, express):
    try:
        lg = fn(f, express)
        copy, _ = GI.encoded_copy(f)   # 문장에 대응표 엔티티가 나올 수 있다
        return "ok", _lines(lg, copy)
    except Exception as ex:
        return "raise", repr(ex)


def assert_same(text_or_file, express: bool):
    """빠른 경로와 예전 경로의 결과가 같다. (statements 또는 예외, 빠른 경로의 기록) 을 돌려준다."""
    f = text_or_file if not isinstance(text_or_file, str) else ifcopenshell.file.from_string(text_or_file)
    old = _outcome(VF.full, f, express)
    new = _outcome(VF.run, f, express)
    info = dict(VF.LAST)
    assert new == old
    return old, info


def _first(step: Step, *classes) -> int:
    for c in classes:
        if step.ids(c):
            return step.ids(c)[0]
    raise AssertionError(f"없다: {classes}")


# 깨뜨리는 방법: 이름 -> (Step) -> None. 모든 스키마에서 같은 위치의 속성을 쓴다(IfcRoot: GlobalId 0, Name 2)
def _b_required(s):      # 필수 속성 비움: 점의 좌표
    s.set(_first(s, "IfcCartesianPoint"), 0, "$")


def _b_type(s):          # 틀린 자료형: 이름 자리에 수
    s.set(_first(s, "IfcWall", "IfcWallStandardCase"), 2, "12.5")


def _b_enum(s):          # 틀린 열거값
    s.set(_first(s, "IfcSIUnit"), 3, ".NOSUCHUNIT.")


def _b_aggregate(s):     # 집합 크기 위반: 좌표 네 개
    s.set(_first(s, "IfcCartesianPoint"), 0, "(0.,0.,0.,0.)")


def _b_inverse(s):       # 역관계 개수 위반: 한 벽을 두 번 분해에 넣는다(Decomposes [0:1])
    wall = _first(s, "IfcWall", "IfcWallStandardCase")
    owner = s.at[_first(s, "IfcProject")][2][1]
    for n, parent in enumerate(s.ids("IfcBuildingStorey")[:1] + s.ids("IfcBuilding")[:1]):
        s.add("IfcRelAggregates", f"'0Kx000000000000000{n:04d}'", owner, "$", "$", f"#{parent}", f"(#{wall})")


def _b_dup_guid(s):      # 중복 GlobalId
    walls = s.ids("IfcWall") or s.ids("IfcWallStandardCase")
    s.set(walls[-1], 0, s.at[walls[-2]][2][0])


def _b_bad_guid_chars(s):   # 첫 글자는 유효하지만 글자가 무효한 GlobalId
    s.set(_first(s, "IfcWall", "IfcWallStandardCase"), 0, "'0!!!!!!!!!!!!!!!!!!!!!'")


def _b_null_guid(s):
    s.set(_first(s, "IfcDoor"), 0, "$")


def _b_select(s):        # 선택형 위반: 배치 자리에 점이 아닌 방향
    s.set(_first(s, "IfcLocalPlacement"), 1, f"#{_first(s, 'IfcDirection')}")


def _b_where_entity(s):  # WHERE 규칙: 축과 기준 방향이 나란하다(결과를 다시 쓰는 규칙)
    d = s.add("IfcDirection", "(0.,0.,1.)")
    for i in s.ids("IfcAxis2Placement3D")[:2]:
        s.set(i, 1, f"#{d}")
        s.set(i, 2, f"#{d}")


def _b_where_zero_dir(s):   # WHERE 규칙: 크기 0 인 방향
    s.set(_first(s, "IfcDirection"), 0, "(0.,0.,0.)")


def _b_where_type(s):    # 자료형 WHERE 규칙: 음수 길이(IfcPositiveLengthMeasure)
    s.set(_first(s, "IfcExtrudedAreaSolid"), 3, "-5.")


def _b_where_one(s):     # WHERE 규칙: 축만 있고 기준 방향이 없다
    d = s.add("IfcDirection", "(1.,0.,0.)")
    s.set(_first(s, "IfcAxis2Placement3D"), 1, f"#{d}")
    s.set(_first(s, "IfcAxis2Placement3D"), 2, "$")


def _b_global(s):        # 파일 규칙: IfcProject 가 둘
    s.add("IfcProject", "'0Kx0000000000000009999'", *s.at[_first(s, "IfcProject")][2][1:])


def _b_application(s):   # IfcApplication 유일성
    org = s.add("IfcOrganization", "$", "'o'", "$", "$", "$")
    for _ in range(2):
        s.add("IfcApplication", f"#{org}", "'1'", "'app'", "'app'")


def _b_nan(s):           # 끝없는 수
    s.set(_first(s, "IfcCartesianPoint"), 0, "(1.E999,0.)")


BREAKS = {n[3:]: fn for n, fn in sorted(globals().items()) if n.startswith("_b_")}


@pytest.mark.parametrize("express", [False, True])
@pytest.mark.parametrize("schema", ["IFC4", "IFC4_user_ids", "IFC4X3_ADD2", "IFC2X3"])
def test_문제없는_모델은_공식_검증기와_같고_빠른_길로_간다(schema_texts, schema, express):
    old, info = assert_same(schema_texts[schema], express)
    assert old[0] == "ok"
    if schema == "IFC2X3" and express:   # 이전기가 만든 IFC2X3 에는 express 위반이 있다
        assert info["mode"] == "subset" and info["suspects"] > 0, info
    else:
        assert info["suspects"] == 0 and info["mode"] in {"clean", "clean-remap"}, info   # IFC2X3 이전본의 IfcApplication 중복은 파일 검사다
    if schema == "IFC4_user_ids":
        assert info["mode"] == "clean-remap" and info["suspects"] == 0, info
    if schema == "IFC4":
        assert info["mode"] == "clean", info


@pytest.mark.parametrize("schema", ["IFC4", "IFC4_user_ids", "IFC4X3_ADD2", "IFC2X3"])
@pytest.mark.parametrize("kind", sorted(BREAKS))
def test_깨뜨린_모델의_결과가_한_줄씩_같다(schema_texts, kind, schema):
    step = Step(schema_texts[schema])
    BREAKS[kind](step)
    f = step.open()
    express = kind.startswith("where") or kind in ("global", "inverse", "required", "aggregate", "nan")
    old, info = assert_same(f, express)
    base, _ = assert_same(schema_texts[schema], express)
    assert old != base, "깨뜨린 것이 공식 검증기에 보이지 않는다(시험이 아무것도 재지 않는다)"
    if kind != "application":   # IfcApplication 유일성은 파일 검사라 의심 엔티티 없이 공식 함수가 말한다
        assert info["mode"] not in ("clean", "clean-remap"), info


def test_길이가_틀린_GlobalId_는_사본을_만들지_않고도_예전_경로와_같다(clean_text):
    """내보내기가 바꾸는 값이라 검증 오류가 아니다."""
    step = Step(clean_text)
    step.set(_first(step, "IfcDoor"), 0, "'abc'")
    old, info = assert_same(step.open(), True)
    assert old == ("ok", []) and info["mode"] == "clean-remap", info


@pytest.mark.parametrize("kind", ["required", "type", "enum", "select", "where_entity", "where_type", "inverse", "dup_guid"])
def test_빠른_길은_문제_있는_엔티티를_실제로_검사한다(clean_text, kind):
    """의심으로 넘긴 것이 전체보다 훨씬 적고(건너뛴 것이 있다), 문장은 빠른 길을 껐을 때와 같다."""
    step = Step(clean_text)
    BREAKS[kind](step)
    f = step.open()
    old, info = assert_same(f, True)
    assert info["mode"] == "subset" and 0 < info["suspects"] < len(list(f)) // 2, info
    assert old[0] == "raise" or old[1]


def test_무작위로_깨뜨린_모델도_같다(clean_text):
    user = _user_ids(clean_text)
    """속성 하나를 아무 값(빈 값·파생 표시·글·수·빈 집합·다른 엔티티 참조)으로 바꾼 모델 60 개(씨앗 고정)."""
    rng = random.Random(202612)
    seen = set()
    for n in range(60):
        step = Step(clean_text if n % 3 else user)
        ids = sorted(step.at)
        for _ in range(rng.choice((1, 1, 2, 4))):
            i = rng.choice(ids)
            args = step.at[i][2]
            step.set(i, rng.randrange(len(args)), rng.choice(("$", "*", "'x'", "1.5", "7", "()", ".T.", f"#{rng.choice(ids)}", f"(#{rng.choice(ids)})")))
        try:
            f = step.open()
        except Exception:
            continue
        old, info = assert_same(f, n % 4 == 0)
        seen.add((info["mode"], old[0]))
    assert any(m in ("subset", "subset-copy") for m, _ in seen), seen


def test_예전_경로와_같은_응답_예외와_표본(clean_text, monkeypatch):
    """IfcModel.validate 의 응답(개수·문장 8개·검증기 예외 문장)이 빠른 길을 끄고 켠 것과 같다."""
    step = Step(clean_text)
    for i in step.ids("IfcCartesianPoint")[:12]:
        step.set(i, 0, "$")
    holder = type("H", (), {})()
    holder.f = step.open()
    on = IfcModel.validate(holder, express=False)
    monkeypatch.setattr(VF, "ENABLED", False)
    off = IfcModel.validate(holder, express=False)
    assert on == off and on["errors"] >= 12 and len(on["samples"]) == 8
    assert VF.LAST["mode"] == "full"

    def boom(*a, **k):
        raise RuntimeError("검증기 고장")

    monkeypatch.setattr(ifcopenshell.validate, "validate", boom)
    off = IfcModel.validate(holder, express=False)
    monkeypatch.setattr(VF, "ENABLED", True)
    on = IfcModel.validate(holder, express=False)
    assert on == off and on["errors"] == 1 and "검증기 예외" in on["samples"][0]


def test_설치본이_다르면_예전_길로_간다(clean_text, monkeypatch):
    assert VF.trusted(), "고정한 설치본의 해시가 다르다"
    monkeypatch.setattr(VF, "_trusted", False)
    VF.run(ifcopenshell.file.from_string(clean_text), False)
    assert VF.LAST["mode"] == "full"


def test_빠른_길의_예외는_예전_길로_넘긴다(clean_text, monkeypatch):
    f = ifcopenshell.file.from_string(clean_text)
    W = ifcopenshell.ifcopenshell_wrapper
    feature = W.get_feature("use_attribute_value_derived")
    monkeypatch.setattr(VF, "_Scan", None)
    assert VF.run(f, False).statements == []
    assert VF.LAST["mode"] == "full" and "fallback" in VF.LAST
    assert W.get_feature("use_attribute_value_derived") == feature


def test_역참조_수는_역관계_목록보다_작지_않다():
    """상한 검사를 건너뛰는 근거: 전체 역참조 수는 겹친 참조까지 세므로 어느 역관계 목록도 그보다 길 수 없다."""
    f = ifcopenshell.file(schema="IFC4")
    p = f.createIfcCartesianPoint((0.0, 0.0))
    line = f.createIfcPolyline((p, p))
    f.create_entity("IfcPresentationLayerAssignment", Name="a", AssignedItems=(line, line))
    assert len(line.LayerAssignment) <= f.get_total_inverses(line)
    assert f.get_total_inverses(p) == 2
