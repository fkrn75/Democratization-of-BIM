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


# ---------------------------------------------------------------- 2. 판·지붕·천장 개구
def square(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def plate(s):
    """슬래브(4000x3000)에 개구를 내고 경계를 2000 으로 줄여 개구를 밖으로 낸다."""
    ok(s.run("slab.create", {"id": SL, "level": F.LV1, "boundary": square(0, 20000, 4000, 23000), "thickness": 200}))
    ok(s.run("opening.vertical", {"id": OA, "host": SL, "boundary": square(2500, 20500, 3500, 21500)}))
    ok(s.run("slab.set", {"id": SL, "boundary": square(0, 20000, 2000, 23000)}))


def test_넘친_넓이와_거리():
    host = square(0, 0, 1000, 1000)
    assert HF.plate_over(square(100, 100, 200, 200), host) == (0.0, 0.0)
    area, dist = HF.plate_over(square(900, 100, 1100, 300), host)
    assert area == pytest.approx(100 * 200) and dist == pytest.approx(100.0, abs=0.01)
    # 꼭짓점이 모두 안이고 변만 오목한 곳을 지나는 고리
    notch = [[0, 0], [1000, 0], [1000, 1000], [600, 1000], [600, 200], [400, 200], [400, 1000], [0, 1000]]
    area, dist = HF.plate_over(square(100, 500, 900, 600), notch)
    assert area == pytest.approx(200 * 100) and dist == pytest.approx(100.0, abs=0.01)


def test_밖의_개구를_안쪽으로_옮기면_받고_더_밖이면_거절한다(base):
    plate(base)
    main = "개구"
    bad(base.run("opening.move", {"ids": [OA], "dx": 100}), "/boundary", main)
    bad(base.run("opening.move", {"ids": [OA], "dy": -700}), "/boundary", main)     # 아래로 새로 넘친다
    ok(base.run("opening.move", {"ids": [OA], "dx": -200}))
    ok(base.run("opening.set", {"id": OA, "boundary": square(1500, 20500, 2600, 21500)}))   # 넓이·거리가 준다
    bad(base.run("opening.set", {"id": OA, "boundary": square(1500, 20500, 2700, 21500)}), "/boundary", "개구")
    bad(base.run("opening.set", {"id": OA, "boundary": square(1500, 20100, 2600, 22900)}), "/boundary", "개구")   # 거리는 같고 넓이가 는다
    ok(base.run("opening.set", {"id": OA, "boundary": square(500, 20500, 1500, 21500)}))    # 안으로
    bad(base.run("opening.set", {"id": OA, "boundary": square(1500, 20500, 2500, 21500)}), "/boundary", "개구")   # 다시 밖: 새 어긋남
    bad(base.run("opening.move", {"ids": [OA], "dx": 1000}), "/boundary", "개구")
    s = reopen(base)
    try:
        ok(s.run("history.undo", {}))
        ok(s.run("history.redo", {}))
    finally:
        s.close()


def test_어긋난_개구끼리는_서로를_막지_않고_겹침은_거절한다(base):
    ok(base.run("slab.create", {"id": SL, "level": F.LV1, "boundary": square(0, 20000, 4000, 23000), "thickness": 200}))
    ok(base.run("opening.vertical", {"id": OA, "host": SL, "boundary": square(2500, 20500, 3500, 21000)}))
    ok(base.run("opening.vertical", {"id": OB, "host": SL, "boundary": square(2500, 22000, 3500, 22500)}))
    ok(base.run("slab.set", {"id": SL, "boundary": square(0, 20000, 2000, 23000)}))
    ok(base.run("opening.move", {"ids": [OA], "dx": -300}))
    bad(base.run("opening.move", {"ids": [OA], "dy": 1500}), "/boundary")          # OB 와 겹친다
    ok(base.run("opening.move", {"ids": [OA, OB], "dx": -200}))
    ok(base.run("opening.set", {"id": OA, "boundary": square(200, 20500, 900, 21000)}))


def test_밖에_남은_개구와_새로_겹치게_하지_않는다(base):
    ok(base.run("solid.create", {"id": CE, "level": F.LV1, "category": "ceiling", "form": "plate", "polygon": square(0, 40000, 6000, 43000),
                                 "thickness": 20, "base": [0, 40000, 2720], "pitch": 0, "dir": 0}))
    ok(base.run("opening.vertical", {"id": OA, "host": CE, "boundary": square(3500, 40500, 4500, 41000)}))
    ok(base.run("opening.vertical", {"id": OB, "host": CE, "boundary": square(3500, 42000, 4500, 42500)}))
    ok(base.run("solid.set", {"id": CE, "polygon": square(0, 40000, 3000, 43000)}))
    bad(base.run("opening.move", {"ids": [OA], "dy": 1500}), "/boundary")
    ok(base.run("opening.move", {"ids": [OA], "dy": 700}))


def test_정상_판의_거절은_그대로다(base):
    ok(base.run("slab.create", {"id": SL, "level": F.LV1, "boundary": square(0, 20000, 4000, 23000), "thickness": 200}))
    ok(base.run("opening.vertical", {"id": OA, "host": SL, "boundary": square(500, 20500, 1500, 21500)}))
    r = bad(base.run("opening.move", {"ids": [OA], "dx": 3000}), "/boundary")
    assert r["error"]["message"] == "수직 개구가 슬래브에 맞지 않는다: 1번 구멍이 슬래브 경계 안쪽에 있지 않다"
    bad(base.run("opening.move", {"ids": [OA], "dx": -500}), "/boundary")          # 경계에 닿는 것도 거절


def test_지붕과_천장판(base):
    ok(base.run("roof.create", {"id": RF, "level": F.LV1, "boundary": square(0, 30000, 6000, 34000), "thickness": 200, "form": "gable", "pitch": 30}))
    ok(base.run("opening.vertical", {"id": OA, "host": RF, "boundary": square(4500, 30500, 5500, 31500)}))
    ok(base.run("opening.face", {"id": OB, "host": RF, "boundary": square(4500, 32500, 5500, 33200)}))
    ok(base.run("roof.set", {"id": RF, "boundary": square(0, 30000, 4000, 34000)}))
    bad(base.run("opening.move", {"ids": [OA], "dx": 100}), "/boundary")
    ok(base.run("opening.move", {"ids": [OA], "dx": -300}))
    bad(base.run("opening.move", {"ids": [OB], "dx": 100}), "/boundary")
    ok(base.run("opening.move", {"ids": [OB], "dx": -300}))
    ok(base.run("opening.move", {"ids": [OA], "dx": -3000}))
    ok(base.run("solid.create", {"id": CE, "level": F.LV1, "category": "ceiling", "form": "plate", "polygon": square(0, 40000, 3000, 43000),
                                 "thickness": 20, "base": [0, 40000, 2720], "pitch": 0, "dir": 0}))
    ok(base.run("opening.vertical", {"id": OC, "host": CE, "boundary": square(2000, 40500, 2800, 41000)}))
    ok(base.run("solid.set", {"id": CE, "polygon": square(0, 40000, 2400, 43000)}))
    bad(base.run("opening.move", {"ids": [OC], "dx": 50}), "/boundary")
    ok(base.run("opening.move", {"ids": [OC], "dx": -100}))
    assert ok(base.run("model.validate", {"express_rules": False}))["result"]["errors"] == 0


# ---------------------------------------------------------------- 3. 가져오기
RECT = {"shape": "rect", "offset": 2000, "sill": 1000, "width": 900, "height": 1500}
CIRC = {"shape": "circle", "offset": 4500, "sill": 1600, "width": 600, "height": 600}


def lowered(w, openings, base_offset=None, door=False):
    """벽(3000)에 개구부를 내고 상층 레벨을 1200 으로 내려 개구부를 벽 밖으로 낸다."""
    S.build_authored(w)
    ok(w.run("level.create", {"id": L2, "name": "U", "elevation": 3000}))
    ok(w.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 8000, 8000], "thickness": 200, "height": 3000}))
    ok(w.run("wall.set", {"id": WA, "openings": openings, **({} if base_offset is None else {"base_offset": base_offset})}))
    if door:
        ok(w.run("door.place", {"host": WA, "offset": 6500, "width": 900, "height": 1000}))
    ok(w.run("wall.set", {"id": WA, "top_level": L2}))
    ok(w.run("level.set", {"id": L2, "elevation": 1200}))


@pytest.mark.parametrize("case", ["rect", "circle_door", "base_offset"])
def test_벽_높이_밖_개구부_벽이_왕복_뒤에도_저작_벽이다(tmp_path, case):
    w = S.Bench(tmp_path)
    lowered(w, [RECT, CIRC] if case == "circle_door" else [RECT], base_offset=200 if case == "base_offset" else None, door=case == "circle_door")
    before = ok(w.run("element.get", {"id": WA}))["result"]
    h = w.hashes()
    w.export("a.ifc")
    r = ok(w.import_ifc("a.ifc", project="b.dobim"))
    assert any("저작 벽으로 되살렸다" in x and WA in x for x in r["result"]["warnings"]), r["result"]["warnings"]
    got = ok(w.run("element.get", {"id": WA}, project="b.dobim"))["result"]
    assert got["origin"] == "authored" and got["params"] == before["params"]
    assert {k: v for k, v in w.hashes("b.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
    assert any(WA in x for x in ok(w.run("model.validate", {"express_rules": False}, project="b.dobim"))["warnings"])


@pytest.mark.parametrize("edit", ["geometry", "horizontal", "overlap"])
def test_믿을_수_없는_값이면_이전처럼_외래다(tmp_path, edit):
    w = S.Bench(tmp_path)
    lowered(w, [RECT])
    out = w.export("a.ifc")
    f = ifcopenshell.open(str(out))
    props = [x for x in f.by_type("IfcPropertySingleValue") if isinstance(x.NominalValue.wrappedValue, str)
             and '"openings"' in x.NominalValue.wrappedValue and '"axis"' in x.NominalValue.wrappedValue]
    assert len(props) == 1
    text = props[0].NominalValue.wrappedValue
    if edit == "geometry":       # 의도의 값이 파일의 형상과 다르다
        new = text.replace('"sill":1000.0', '"sill":1100.0')
    elif edit == "horizontal":   # 가로로 밖: 우리 커맨드로는 만들 수 없다
        new = text.replace('"offset":2000.0', '"offset":9000.0')
    else:                        # 겹침
        new = text.replace('"openings":[', '"openings":[{"height":1500.0,"offset":2100.0,"shape":"rect","sill":1000.0,"width":900.0},')
    assert new != text, text
    props[0].NominalValue = f.create_entity(props[0].NominalValue.is_a(), new)
    f.write(str(out))
    r = ok(w.import_ifc("a.ifc", project="b.dobim"))
    assert not any("저작 벽으로 되살렸다" in x for x in r["result"]["warnings"])
    assert ok(w.run("element.get", {"id": WA}, project="b.dobim"))["result"]["origin"] == "foreign"


# ---------------------------------------------------------------- 4. 스윕·리빌
def wall_with_items(s):
    ok(s.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 8000, 8000], "thickness": 200, "height": 3000}))
    ok(s.run("wall.sweep.create", {"id": SW, "host": WA, "depth": 30, "height": 100, "z": 2500, "name": "몰딩"}))
    ok(s.run("wall.reveal.create", {"id": RV, "host": WA, "depth": 20, "height": 50, "z": -600, "anchor": "top"}))


def sweep_lines(r):
    return [w for w in r["warnings"] if "스윕" in w or "리빌" in w]


def test_벽을_낮추면_위에_남은_스윕을_알린다(base):
    wall_with_items(base)
    assert sweep_lines(ok(base.run("model.validate", {"express_rules": False}))) == []
    r = ok(base.run("wall.set", {"id": WA, "height": 2550}))
    assert sweep_lines(r) == [f"벽 {WA} 의 스윕 몰딩(레벨 기준 2500~2600mm)가 벽(레벨 기준 0~2550mm)의 위로 50.0mm 나간다: 벽을 높이거나 스윕의 z·높이를 고치세요"]
    assert sweep_lines(ok(base.run("model.validate", {"express_rules": False}))) == sweep_lines(r)
    assert sweep_lines(ok(base.run("wall.set", {"id": WA, "name": "이름"}))) == []          # 달라지지 않으면 다시 말하지 않는다
    r = ok(base.run("wall.set", {"id": WA, "height": 500}))
    assert len(sweep_lines(r)) == 2 and any("아래로 100.0mm" in w for w in sweep_lines(r))   # 윗면 기준 리빌은 아래로 남는다
    r = ok(base.run("wall.set", {"id": WA, "height": 3000}))
    assert sweep_lines(r) == [] and sweep_lines(ok(base.run("model.validate", {"express_rules": False}))) == []
    ok(base.run("history.undo", {}))
    assert len(sweep_lines(ok(base.run("model.validate", {"express_rules": False})))) == 2


def test_상층_레벨과_유형_항목과_묶음(base):
    ok(base.run("walltype.create", {"id": WT1, "name": "유형", "layers": [{"material": "콘크리트", "thickness": 200}]}))
    ok(base.run("walltype.sweep.set", {"type": WT1, "name": "두겁", "mode": "sweep", "face": "exterior", "depth": 40, "height": 100, "z": 2800}))
    ok(base.run("level.create", {"id": L2, "name": "U", "elevation": 3000}))
    ids = [N + f"e{i}" for i in range(5)]
    for i, w in enumerate(ids):
        ok(base.run("wall.create", {"id": w, "level": F.LV1, "axis": [0, 50000 + 1000 * i, 4000, 50000 + 1000 * i], "height": 3000}))
        ok(base.run("wall.type.set", {"ids": [w], "type": WT1}))
        ok(base.run("wall.set", {"id": w, "top_level": L2}))
    r = ok(base.run("level.set", {"id": L2, "elevation": 2000}))
    lines = sweep_lines(r)
    assert len(lines) == 1 and lines[0].startswith("벽 높이 밖에 남은 스윕·리빌 5개: ") and "외 2개" in lines[0], lines
    assert len(sweep_lines(ok(base.run("model.validate", {"express_rules": False})))) >= 1
    r = ok(base.run("walltype.sweep.delete", {"type": WT1, "name": "두겁"}))
    assert sweep_lines(r) == []


def test_밑면_아래와_윗면_위에_다는_것은_알리지_않는다(base):
    ok(base.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 8000, 8000], "thickness": 200, "height": 3000}))
    r = ok(base.run("wall.sweep.create", {"id": SW, "host": WA, "depth": 30, "height": 100, "z": 0, "anchor": "top"}))   # 두겁
    s = ok(base.run("wall.sweep.create", {"id": RV, "host": WA, "depth": 30, "height": 100, "z": -50}))                  # 밑면 아래 걸레받이
    assert sweep_lines(r) == [] and sweep_lines(s) == []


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
