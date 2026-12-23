# SPDX-License-Identifier: MPL-2.0
"""W2 백일곱 번째 PR(baseline.md 166절): 검증 빠른 길의 누락, 어긋난 판·지붕·천장 개구의 편집, 벽 밖 개구부 벽의 가져오기, 벽 밖에 남은 스윕·리빌.

합성 좌표만 쓴다."""
import sys
from pathlib import Path

import ifcopenshell
import pytest

import kit
import test_w2_validate_speed as T
from dobim_core import fixture as F, hostfit as HF, validate_fast as VF

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

N = "2" + "0" * 19
WA, SL, RF, CE, OA, OB, OC, L2, SW, RV, WT1 = (N + x for x in ("d1", "d2", "d3", "d4", "d5", "d6", "d7", "d8", "d9", "da", "db"))


def ok(r):
    assert r["ok"], r
    return r


def bad(r, path, part=None):
    assert not r["ok"] and r["error"]["code"] == "CONSTRAINT" and r["error"]["path"] == path, r
    if part is not None:
        assert part in r["error"]["message"], r
    return r


def reopen(s):
    path = s.path
    s.close()
    return kit.Session(path, create=False)


# ---------------------------------------------------------------- 1. 검증 빠른 길
@pytest.fixture(scope="module")
def texts(tmp_path_factory) -> dict:
    s = kit.Session(tmp_path_factory.mktemp("mg") / "base.dobim")
    for n, a in F.SCRIPT:
        assert s.run(n, a)["ok"], n
    s.eng.flush_ifc()
    raw = s.eng.ifc.f.to_string()
    s.close()
    clean = T._valid_ids(raw)
    return {"IFC4": clean, "IFC4_user_ids": T._user_ids(clean), "IFC4_raw": raw,
            "IFC4X3_ADD2": T._migrated(clean, "IFC4X3_ADD2"), "IFC2X3": T._migrated(clean, "IFC2X3")}


SCHEMAS = ["IFC4", "IFC4_user_ids", "IFC4_raw", "IFC4X3_ADD2", "IFC2X3"]


@pytest.mark.parametrize("express", [False, True])
@pytest.mark.parametrize("schema", SCHEMAS)
def test_파서가_멈추는_값이_있는_파일은_예전_길과_같다(texts, schema, express):
    """1.E999 를 만나면 파서는 뒤를 버리고 참조를 모두 비우는데 역참조 색인은 남는다. 빠른 길이 색인을 믿으면 오류가 빠진다."""
    step = T.Step(texts[schema])
    step.set(step.ids("IfcDirection")[-1], 0, "(1.E999,0.,0.)")
    old, info = T.assert_same(step.open(), express)
    assert info == {"mode": "full", "reason": "unlinked"}
    if schema == "IFC4_user_ids":   # 사본 길: 색인에만 남은 역참조는 사본에 없다
        assert old[0] == "raise" or any("VoidsElements" in str(x) for x in old[1])


@pytest.mark.parametrize("value", ["1.E999", "-1.E999", "1.E-999", "1.#INF", "1..2", "@", "#99999999999999999999"])
def test_멈추게_하는_토큰마다_같다(texts, value):
    step = T.Step(texts["IFC4_user_ids"])
    step.set(step.ids("IfcDirection")[-1], 0, f"({value},0.,0.)")
    T.assert_same(step.open(), False)


@pytest.mark.parametrize("value", ["nan", "inf", ".NOSUCH.", "#999999", "99999999999999999999", "5.E-324", "1.E308"])
def test_멈추지_않는_이상한_값은_같다(texts, value):
    step = T.Step(texts["IFC4_user_ids"])
    step.set(step.ids("IfcCartesianPoint")[-1], 0, f"({value},0.)")
    T.assert_same(step.open(), False)


def _redefine(step, i, line: str) -> None:
    """같은 번호의 줄을 뒤에 한 번 더 쓴다(파서는 덮어쓰고 앞 줄의 역참조 색인을 남긴다)."""
    n = step.at[i][0]
    step.lines.insert(n + 1, line)


@pytest.mark.parametrize("express", [False, True])
def test_같은_번호를_두_번_쓴_글의_남은_역참조(texts, express):
    """개구 관계를 다른 개구로 다시 쓰면 앞 개구에는 색인만 남는다: 내보내기 사본에서는 VoidsElements 가 비므로 예전 길을 쓴다."""
    step = T.Step(texts["IFC4_user_ids"])
    a, b = step.ids("IfcRelVoidsElement")[:2]
    args = list(step.at[a][2])
    step.set(a, 5, step.at[b][2][5])   # 앞 줄(남는 것)은 다른 개구를, 뒤 줄(버려지는 것)은 원래 개구를 가리킨다
    _redefine(step, a, f"#{a}=IFCRELVOIDSELEMENT({','.join(args)});")
    old, info = T.assert_same(step.open(), express)
    assert info.get("mode") == "full"
    assert old[0] == "raise" or any("VoidsElements" in str(x) for x in old[1])


def test_같은_줄을_그대로_두_번_쓴_글은_결과가_같다(texts):
    step = T.Step(texts["IFC4_user_ids"])
    a = step.ids("IfcRelVoidsElement")[0]
    _redefine(step, a, f"#{a}=IFCRELVOIDSELEMENT({','.join(step.at[a][2])});")
    T.assert_same(step.open(), False)


@pytest.mark.parametrize("schema", ["IFC4", "IFC4_user_ids"])
def test_정상_모델은_빠른_길_그대로다(texts, schema):
    for express in (False, True):
        _, info = T.assert_same(texts[schema], express)
        assert info["mode"] == ("clean" if schema == "IFC4" else "clean-remap") and info["suspects"] == 0, info


def test_무한대가_든_외래_파일은_가져오지_않는다(tmp_path, texts):
    """제품이 파일을 여는 길(ifcopenshell.open)은 파서가 멈추는 파일을 거절하므로 검증 대상이 되지 않는다."""
    step = T.Step(texts["IFC4"])
    step.set(step.ids("IfcCartesianPoint")[0], 0, "(1.E999,0.)")
    w = S.Bench(tmp_path)
    (tmp_path / "inf.ifc").write_text("\n".join(step.lines) + "\n", encoding="utf-8")
    r = w.import_ifc("inf.ifc")
    assert not r["ok"] and r["error"]["code"] == "IMPORT_INVALID", r


# ---------------------------------------------------------------- 1-2. 가져온 프로젝트의 색인 확인
@pytest.mark.parametrize("broken", [False, True])
def test_번호를_두_번_쓴_원본은_가져온_프로젝트도_예전_길을_쓴다(tmp_path, texts, broken):
    step = T.Step(texts["IFC4"])
    if broken:
        a, b = step.ids("IfcRelVoidsElement")[:2]
        args = list(step.at[a][2])
        step.set(a, 5, step.at[b][2][5])
        _redefine(step, a, f"#{a}=IFCRELVOIDSELEMENT({','.join(args)});")
    w = S.Bench(tmp_path)
    (tmp_path / "s.ifc").write_text("\n".join(step.lines) + "\n", encoding="utf-8")
    ok(w.import_ifc("s.ifc"))
    for express in (False, True):
        r = ok(w.run("model.validate", {"express_rules": express}))
        assert (VF.LAST.get("reason") == "stale-inverse") is broken, VF.LAST
