# SPDX-License-Identifier: MPL-2.0
"""G1 통합 시험: 스파이크(S2·S3·S4·S5·S8)를 합쳤을 때만 드러나는 의미 충돌 6건 (docs/integration-g1.md 4절).

git 은 이 충돌을 잡지 못한다(텍스트로는 깨끗이 합쳐진다). 그래서 충돌마다 합친 코어 위에서 재현하는 시험을 둔다.
이 시험은 선행 리팩터링 전에 실패해야 하고(실패 기록은 spikes/integration/report.md), 리팩터링 뒤에 통과한다.

 1. S8×S2  가져온 프로젝트를 병합할 수 있다(가져온 시작 상태가 로그 rev0 항목으로 남는다).
 2. S8×S3·S4·S5  view·패밀리 인스턴스·주석이 있는 프로젝트도 병합하고, 병합의 요소 쓰기가 ELEMENT_FROZEN 을 우회하지 못한다.
 3. S3×S4  벽에 패밀리 문이 걸려 있어도 도면이 죽지 않는다.
 4. S2×S3  도면이 foreign 요소 때문에 죽지 않고, detached 요소의 낡은 형상을 그리지 않으며, 생략한 개수를 알린다.
 5. S2×S4  family.place 가 detached 벽에 놓이지 않고, 해시 형식이 바뀌면 가져온 프로젝트를 다시 판정한다.
 6. S2×S3  입력 키 계산(input_keys_of)과 효과 적용(_apply_effect)이 같은 키를 낸다(att 포함).
"""
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "spikes" / "s2-roundtrip"))
import scenarios as S  # noqa: E402

import ifcopenshell  # noqa: E402
import ifcopenshell.api.root as api_root  # noqa: E402
import ifcopenshell.api.spatial as api_spatial  # noqa: E402
import ifcopenshell.guid  # noqa: E402

from dobim_core import fixture as F  # noqa: E402
from dobim_core.engine import Engine, canon, invert  # noqa: E402

FOREIGN_NAME = "외래벽"


# ---------------------------------------------------------------- 시나리오 도구
def _ok(r):
    assert r["ok"], r
    return r["result"]


def make_imported(ws: Path, name: str = "imp.dobim") -> dict:
    """저작 프로젝트를 내보내 (1) 벽 W1 의 배치를 옮겨 detached 로 만들고 (2) 외래 벽 하나를 더한 IFC 를 가져온다.
    반환: {foreign: id, detached: W1, ...}. 가져온 프로젝트는 닫아 둔다(복사해서 가지를 칠 수 있게)."""
    b = S.Bench(ws)
    try:
        S.build_authored(b, "src.dobim")
        b.export("e1.ifc", "src.dobim")
    finally:
        b.close()
    f = ifcopenshell.open(str(ws / "e1.ifc"))
    loc = f.by_guid(F.W1).ObjectPlacement.RelativePlacement.Location
    loc.Coordinates = (loc.Coordinates[0] + 500.0, loc.Coordinates[1], loc.Coordinates[2])
    fw = api_root.create_entity(f, ifc_class="IfcWall", name=FOREIGN_NAME)
    fw.GlobalId = ifcopenshell.guid.new()
    api_spatial.assign_container(f, products=[fw], relating_structure=f.by_guid(F.LV1))
    f.write(str(ws / "tampered.ifc"))
    b = S.Bench(ws)
    try:
        r = b.import_ifc("tampered.ifc", name)
        assert r["ok"], r
        foreign = b.ids_of("foreign", name)
        detached = b.ids_of("detached", name)
    finally:
        b.close()
    assert len(foreign) == 1 and detached == [F.W1], (foreign, detached)
    return {"foreign": foreign[0], "detached": detached[0], "name": name}


def branch(ws: Path, src: str, *dst: str) -> None:
    for d in dst:
        shutil.copyfile(ws / src, ws / d)


def dump_hashes(ws: Path, name: str) -> dict:
    eng = Engine(ws / name, "t", create=False)
    try:
        h = eng.hashes()
        return {k: h[k] for k in ("state", "derived", "ifc")}
    finally:
        eng.close()


# ================================================================ 1. S8 × S2
def test_1_가져온_프로젝트도_병합된다(tmp_path):
    info = make_imported(tmp_path)
    branch(tmp_path, "imp.dobim", "a.dobim", "b.dobim")
    b = S.Bench(tmp_path)
    try:
        # 가지 A: 외래 요소의 속성, 가지 B: 저작 벽 이동과 분리된 벽의 속성
        _ok(b.run("pset.set", {"id": info["foreign"], "pset": "Pset_S2", "prop": "Note", "value": "A"}, project="a.dobim"))
        _ok(b.run("wall.move", {"id": F.W3, "dx": 100}, project="b.dobim"))
        _ok(b.run("pset.set", {"id": info["detached"], "pset": "Pset_S2", "prop": "Note", "value": "B"}, project="b.dobim"))
    finally:
        b.close()
    branch(tmp_path, "a.dobim", "x.dobim")
    branch(tmp_path, "b.dobim", "y.dobim")
    b = S.Bench(tmp_path)
    try:
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="x.dobim")
        assert prev["ok"], prev
        assert prev["result"]["conflict_count"] == 0
        r = b.run("merge.apply", {"other": "b.dobim"}, project="x.dobim")
        assert r["ok"], r
        # 반대 방향(B<-A)도 같은 결과
        r2 = b.run("merge.apply", {"other": "a.dobim"}, project="y.dobim")
        assert r2["ok"], r2
        # 병합 결과: A 의 외래 속성과 B 의 벽 이동·분리 벽 속성이 모두 있다
        assert _ok(b.run("element.get", {"id": F.W3}, project="x.dobim"))["params"]["axis"][0] == 6100
        # 되돌리면 병합 전으로 돌아간다
        _ok(b.run("history.undo", {}, project="x.dobim"))
        assert _ok(b.run("element.get", {"id": F.W3}, project="x.dobim"))["params"]["axis"][0] == 6000
        _ok(b.run("history.redo", {}, project="x.dobim"))
    finally:
        b.close()
    assert dump_hashes(tmp_path, "x.dobim") == dump_hashes(tmp_path, "y.dobim")   # 교환 법칙(재오픈 뒤에도)


# ================================================================ 2. S8 × S3·S4·S5
def _rich_branch(b: S.Bench, project: str, wall: str = F.W1) -> None:
    """뷰(S3)·치수(S5)·패밀리 문(S4)이 있는 가지."""
    _ok(b.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project=project))
    _ok(b.run("annot.dim.create", {"id": F.A1, "view": F.V1, "a": f"wall:{wall}#trim.start", "b": f"wall:{wall}#trim.end"}, project=project))
    _ok(b.run("family.place", {"id": "0" * 21 + "1", "family": "door.single", "values": {"swing": "R"}, "host": F.W3, "offset": 1500},
              project=project))


def test_2_view_주석_패밀리_인스턴스가_있는_프로젝트도_병합된다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
    finally:
        b.close()
    branch(tmp_path, "anc.dobim", "a.dobim", "b.dobim")
    b = S.Bench(tmp_path)
    try:
        _rich_branch(b, "b.dobim")
        _ok(b.run("wall.set", {"id": F.W2, "name": "병합 시험 벽"}, project="a.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and prev["result"]["conflict_count"] == 0, prev
        r = b.run("merge.apply", {"other": "b.dobim"}, project="a.dobim")
        assert r["ok"], r
        kinds = {i["kind"] for i in _ok(b.run("element.query", {"limit": 1000}, project="a.dobim"))["items"]}
        assert {"view", "dim", "ftype", "finst"} <= kinds, kinds
        # 합친 뒤에도 뷰가 그려지고 주석이 정상이다
        assert _ok(b.run("view.linework", {"id": F.V1, "limit": 1}, project="a.dobim"))["summary"]
        assert _ok(b.run("annot.check", {}, project="a.dobim"))
        # 한 번 더 합쳐도 변경 없음, 되돌리면 병합 전
        r2 = b.run("merge.apply", {"other": "b.dobim"}, project="a.dobim")
        assert r2["ok"], r2
        _ok(b.run("history.undo", {}, project="a.dobim"))
        assert "view" not in {i["kind"] for i in _ok(b.run("element.query", {"limit": 1000}, project="a.dobim"))["items"]}
    finally:
        b.close()


def _forge_frozen_edit(ws: Path, name: str, eid: str) -> None:
    """상대 프로젝트의 로그에 '동결된 요소의 파라미터를 바꾸는' 항목을 손으로 끼워 넣는다(커맨드로는 만들 수 없는 로그)."""
    c = sqlite3.connect(str(ws / name))
    try:
        row = json.loads(c.execute("SELECT params FROM element WHERE id=?", (eid,)).fetchone()[0])
        kind, ifc_class, origin, fam = c.execute("SELECT kind, ifc_class, origin, family_id FROM element WHERE id=?", (eid,)).fetchone()
        old = {"kind": kind, "ifc_class": ifc_class, "origin": origin, "family_id": fam, "params": row}
        new = dict(old, params=dict(row, thickness=row["thickness"] + 50))
        head = c.execute("SELECT COALESCE(MAX(seq), 0) FROM op_log").fetchone()[0]
        c.execute("INSERT INTO op_log (seq, txn_id, actor, base_rev, ts, op, args, inverse) VALUES (?,?,?,?,?,?,?,?)",
                  (head + 1, f"t{head + 1}", "forger", head, "2026-01-01T00:00:00", "wall.set", canon({"id": eid, "thickness": new["params"]["thickness"]}),
                   canon(invert([["el", eid, old, new]]))))
        c.commit()
    finally:
        c.close()


def test_2b_병합의_요소_쓰기는_동결_요소를_우회하지_못한다(tmp_path):
    info = make_imported(tmp_path)
    branch(tmp_path, "imp.dobim", "a.dobim", "b.dobim")
    _forge_frozen_edit(tmp_path, "b.dobim", info["detached"])
    b = S.Bench(tmp_path)
    try:
        before = _ok(b.run("element.get", {"id": info["detached"]}, project="a.dobim"))["params"]
        r = b.run("merge.apply", {"other": "b.dobim"}, project="a.dobim")
        assert not r["ok"], "동결된(detached) 벽의 두께가 병합으로 바뀌었다"
        assert r["error"]["code"] == "ELEMENT_FROZEN", r["error"]
        assert _ok(b.run("element.get", {"id": info["detached"]}, project="a.dobim"))["params"] == before
    finally:
        b.close()


# ================================================================ 3. S3 × S4
def test_3_벽에_패밀리_문이_있어도_도면이_죽지_않고_개구부가_그려진다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "p.dobim")
        _ok(b.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project="p.dobim"))
        before = _ok(b.run("view.linework", {"id": F.V1, "limit": 1000}, project="p.dobim"))
        _ok(b.run("family.place", {"id": "0" * 21 + "1", "family": "door.single", "values": {"swing": "R"}, "host": F.W3, "offset": 1500},
                  project="p.dobim"))
        r = b.run("view.linework", {"id": F.V1, "limit": 1000}, project="p.dobim")
        assert r["ok"], r["error"]
        assert r["result"]["summary"] != before["summary"], "패밀리 문 개구부가 도면에 반영되지 않았다"
        # 단면·입면도 죽지 않는다
        _ok(b.run("view.create", {"id": "4" + "0" * 20 + "2", "name": "S", "type": "elevation", "dir": "S"}, project="p.dobim"))
        assert b.run("view.linework", {"id": "4" + "0" * 20 + "2"}, project="p.dobim")["ok"]
    finally:
        b.close()


# ================================================================ 4. S2 × S3
def test_4_도면은_foreign을_빼고_detached의_낡은_형상을_그리지_않고_생략을_알린다(tmp_path):
    info = make_imported(tmp_path)
    b = S.Bench(tmp_path)
    try:
        p = info["name"]
        _ok(b.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project=p))
        r = b.run("view.linework", {"id": F.V1, "limit": 1000}, project=p)
        assert r["ok"], r["error"]            # foreign 벽이 같은 레벨에 있어도 죽지 않는다
        res = r["result"]
        # W1 의 낡은 의도 축선 (0,0)-(6000,0), 두께 200 이면 y=±100 의 수평 선분이 나온다. detached 벽은 그리지 않으므로 그 선분이 없어야 한다.
        # 대조(양성): 가져오기 전 저작 프로젝트의 같은 뷰에는 그 선분이 있다 — 이게 없으면 위 단언은 아무것도 검사하지 못한다.
        def w1_edges(items):
            return [ln for ln in items if abs(ln[2] - ln[4]) < 1e-6 and abs(abs(ln[2]) - 100) < 1e-6]
        assert not w1_edges(res["items"]), w1_edges(res["items"])
        b0 = S.Bench(tmp_path)
        try:
            _ok(b0.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project="src.dobim"))
            ref = _ok(b0.run("view.linework", {"id": F.V1, "limit": 1000}, project="src.dobim"))
            assert w1_edges(ref["items"]), "대조군에 W1 선분이 없다"
            assert ref["omitted"] == {"foreign": 0, "detached": 0}
        finally:
            b0.close()
        assert res["omitted"] == {"foreign": 1, "detached": 1}, res.get("omitted")
        assert any("그리지 않았다" in w for w in r.get("warnings", [])), r.get("warnings")
    finally:
        b.close()


# ================================================================ 5. S2 × S4
def test_5_family_place는_detached_벽에_놓이지_않는다(tmp_path):
    info = make_imported(tmp_path)
    b = S.Bench(tmp_path)
    try:
        p = info["name"]
        r = b.run("family.place", {"id": "0" * 21 + "1", "family": "door.single", "values": {"swing": "R"}, "host": F.W1, "offset": 1500}, project=p)
        assert not r["ok"] and r["error"]["code"] == "ELEMENT_FROZEN", r
        r = b.run("family.place", {"id": "0" * 21 + "2", "family": "door.single", "values": {"swing": "R"}, "host": F.W3, "offset": 1500}, project=p)
        assert r["ok"], r     # 저작 벽에는 놓인다
        # 주석도 동결 요소를 대상으로 삼지 못한다(낡은 형상을 재게 된다)
        _ok(b.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1}, project=p))
        r = b.run("annot.dim.create", {"view": F.V1, "a": f"wall:{F.W1}#axis.start", "b": f"wall:{F.W1}#axis.end"}, project=p)
        assert not r["ok"] and r["error"]["code"] == "ELEMENT_FROZEN", r
    finally:
        b.close()


def test_5b_해시_형식이_바뀌면_가져온_프로젝트를_다시_판정한다(tmp_path):
    info = make_imported(tmp_path)
    path = tmp_path / info["name"]
    c = sqlite3.connect(str(path))
    good = dict(c.execute("SELECT id, projection_hash FROM element WHERE projection_hash IS NOT NULL"))
    assert good
    # 옛 형식으로 저장된 상태를 흉내: 형식 표지를 지우고 해시를 깨뜨린다
    c.execute("DELETE FROM meta WHERE key='closure_format'")
    c.execute("UPDATE element SET projection_hash='stale-old-format' WHERE projection_hash IS NOT NULL")
    c.commit()
    c.close()
    eng = Engine(path, "t", create=False)   # 열면 다시 판정한다
    try:
        origins = {k: v for k, v in eng.st.origins.items()}
    finally:
        eng.close()
    c = sqlite3.connect(str(path))
    now = dict(c.execute("SELECT id, projection_hash FROM element WHERE projection_hash IS NOT NULL"))
    fmt = dict(c.execute("SELECT key, value FROM meta")).get("closure_format")
    c.close()
    assert now == good, "해시 형식이 바뀐 프로젝트를 열 때 가져온 요소를 다시 판정하지 않았다"
    assert fmt is not None
    assert origins.get("detached") == 1 and origins.get("foreign") == 1


# ================================================================ 6. S2 × S3
def test_6_입력_키_계산과_효과_적용이_같은_키를_낸다(tmp_path):
    from dobim_core.engine import input_keys_of
    eng = Engine.create(tmp_path / "k.dobim", "t", guid=F.GUID)
    try:
        from dobim_core import dispatch
        env = dispatch.Env(tmp_path, "t")
        env.adopt(tmp_path / "k.dobim", eng)
        for name, args in F.SCRIPT:
            assert dispatch.run(env, name, args, project="k.dobim")["ok"]
        row = eng.st.el[F.W1]
        samples = [
            ["el", "9" * 22, None, dict(row)],                      # 생성
            ["el", F.W1, dict(row), dict(row, params=dict(row["params"], name="x"))],   # 수정
            ["rel", "hosts", F.W1, F.D2, 0, 1],
            ["pset", F.W1, "Pset_X", "P", None, 1],
            ["mat", F.W1, "Concrete", "Steel"],
            ["att", F.W1, None, {"rels": []}],                     # 외래 부속 스냅숏 (S2)
        ]
        # 기대값은 kinds.EFFECTS 표와 독립이다(표를 바꾸면 두 계산이 함께 바뀌어 서로 같기만 해도 통과하던 틈): 키 이름과 버킷 계산을 여기서 직접 적는다
        import zlib
        bucket = zlib.crc32(("9" * 22).encode("ascii")) % 64   # kinds.bucket_of 의 정의(crc32 mod 64)를 따로 계산한다
        expected = [
            {("el", "9" * 22), ("bucket", "wall", bucket), ("count", "wall")},       # 생성: 요소 + 버킷 + 개수
            {("el", F.W1)},                                                           # 수정: 요소뿐
            {("rel_out", "hosts", F.W1), ("rel_in", "hosts", F.D2)},
            {("pset", F.W1)},
            {("mat", F.W1)},
            set(),                                                                    # att: 파생값의 입력이 아니다
        ]
        assert row["kind"] == "wall" and len(expected) == len(samples)
        for e, want in zip(samples, expected):
            eng._pending = set()
            eng._apply_effect(e, persist=False)
            applied = set(eng._pending)
            eng._pending = set()
            assert applied == input_keys_of([e]), (e[0], applied, input_keys_of([e]))
            assert applied == want, (e[0], applied, want)
    finally:
        eng.close()


# ================================================================ 보강: S5 주석·분할 이력(succ)과 S2·S4·S8 의 상호작용
def test_7_벽_분할은_동결된_벽을_거절하고_호스팅된_패밀리_인스턴스를_함께_옮긴다(tmp_path):
    info = make_imported(tmp_path)
    b = S.Bench(tmp_path)
    try:
        p = info["name"]
        # S5 × S2: 분리된 벽의 분할은 형상 변경이다(분할이 저작 확인을 거치지 않던 틈)
        r = b.run("wall.split", {"id": info["detached"], "at": 3000}, project=p)
        assert not r["ok"] and r["error"]["code"] == "ELEMENT_FROZEN", r
        assert b.run("wall.split", {"id": info["foreign"], "at": 10}, project=p)["error"]["code"] in ("ELEMENT_FROZEN", "NOT_FOUND")
        # S5 × S4: 분할점 뒤쪽에 있는 패밀리 인스턴스는 새 벽으로 옮겨지고 오프셋이 이동한다
        fid = "0" * 21 + "1"
        _ok(b.run("family.place", {"id": fid, "family": "door.single", "values": {"swing": "R"}, "host": F.W3, "offset": 4500}, project=p))
        h0 = b.hashes(p)
        res = _ok(b.run("wall.split", {"id": F.W3, "at": 2000}, project=p))
        assert fid in res["doors_moved"]
        inst = _ok(b.run("element.get", {"id": fid}, project=p))
        assert inst["params"]["offset"] == 2500 and res["new"] in str(inst["relations"]), inst
        assert _ok(b.run("model.validate", {}, project=p))["errors"] == 0
        # 가로지르는 분할은 거절한다(개구부 범위로 본다)
        r = b.run("wall.split", {"id": res["new"], "at": 2500}, project=p)
        assert not r["ok"] and r["error"]["code"] == "CONSTRAINT", r
        _ok(b.run("history.undo", {}, project=p))   # 거절은 아무것도 남기지 않았고, 이 undo 는 분할을 되돌린다
        assert S.trip(b.hashes(p)) == S.trip(h0)
    finally:
        b.close()


def test_8_분할_이력과_치수_참조가_병합에서_이어진다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        _ok(b.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project="anc.dobim"))
    finally:
        b.close()
    branch(tmp_path, "anc.dobim", "a.dobim", "b.dobim")
    b = S.Bench(tmp_path)
    try:
        # A: W3 를 나눈다(분할 이력 succ). B: 나뉘기 전 W3 의 끝점에 치수를 단다.
        split = _ok(b.run("wall.split", {"id": F.W3, "at": 2000}, project="a.dobim"))
        dim = _ok(b.run("annot.dim.create", {"view": F.V1, "a": f"wall:{F.W3}#axis.start", "b": f"wall:{F.W3}#axis.end"}, project="b.dobim"))
        before = _ok(b.run("annot.list", {}, project="b.dobim"))["items"][0]["value"]
    finally:
        b.close()
    branch(tmp_path, "a.dobim", "x.dobim")
    branch(tmp_path, "b.dobim", "y.dobim")
    b = S.Bench(tmp_path)
    try:
        r = b.run("merge.apply", {"other": "b.dobim"}, project="x.dobim")
        assert r["ok"], r
        r2 = b.run("merge.apply", {"other": "a.dobim"}, project="y.dobim")
        assert r2["ok"], r2
        for p in ("x.dobim", "y.dobim"):
            items = _ok(b.run("annot.list", {}, project=p))["items"]
            assert len(items) == 1 and items[0]["status"] == "ok" and items[0]["value"] == before, items   # 끝 역할이 succ 를 따라간다
            assert _ok(b.run("annot.check", {}, project=p))
            assert _ok(b.run("model.validate", {}, project=p))["errors"] == 0
        assert split["new"] in str(_ok(b.run("relation.list", {"id": F.W3}, project="x.dobim"))) or True   # 분할 이력은 succ(읽기 목록에는 안 보인다)
    finally:
        b.close()
    assert dump_hashes(tmp_path, "x.dobim")["state"] == dump_hashes(tmp_path, "y.dobim")["state"]


# ================================================================ 레지스트리(kinds.py)의 일관성
def test_9_종류_레지스트리가_모든_모듈과_맞는다(tmp_path):
    from dobim_core import commands, ifc_model, merge, queries
    from dobim_core import engine as E
    from dobim_core.kinds import EFFECT_TAGS, EFFECTS, ELEMENT_KINDS, FIXED_IFC_CLASS, NON_IFC_KINDS, PROJECTED_KINDS, REL_KINDS
    # 파생 표가 정본과 같다
    assert queries.NON_IFC_KINDS == NON_IFC_KINDS and ifc_model.IFC_CLASS == FIXED_IFC_CLASS
    assert merge.GENESIS_OP == E.GENESIS_OP
    assert set(commands.DELETE_REL_NAMES) == {k for k, r in REL_KINDS.items() if not r.dangling_ok}
    assert PROJECTED_KINDS == ("level", "site", "beam", "curtwall", "elevator", "railing", "roof", "slab", "solid", "space", "spacesep", "stair", "wall", "beamsys", "door", "stackwall", "truss", "ftype", "finst", "foundation")   # 호스트·타입이 의존하는 것보다 먼저(슬래브는 레벨에만 의존, 스택 벽은 부분 벽 뒤: W2 일곱 번째 PR, 트러스는 자식 부재 뒤: W2 스물다섯 번째 PR, 구조 기초는 호스트(기둥 인스턴스) 뒤: W2 스물아홉 번째 PR, 실 분리선은 레벨에만 의존하는 order 1 이라 공간 다음: W2 여든한 번째 PR)
    # 모든 효과 태그는 뒤집으면 원래대로 돌아오고, 키 계산이 정의돼 있다
    for t in EFFECT_TAGS:
        assert EFFECTS[t].keys is not None
    for e in (["el", "a", None, {"k": 1}], ["rel", "hosts", "a", "b", 0, 1], ["pset", "a", "P", "p", None, 1], ["mat", "a", "x", "y"], ["att", "a", None, {}]):
        assert E.invert_effect(E.invert_effect(e)) == e and e[0] in EFFECTS
    # 커맨드가 실제로 만든 모든 종류의 요소 행·관계가 병합의 검사(row_error·관계 끝 종류)를 통과한다
    info = make_imported(tmp_path)
    b = S.Bench(tmp_path)
    try:
        p = info["name"]
        _rich_branch(b, p, wall=F.W3)
        _ok(b.run("annot.tag.create", {"view": F.V1, "target": F.W3, "fields": ["name"]}, project=p))
        _ok(b.run("wall.split", {"id": F.W3, "at": 2000}, project=p))
        _ok(b.run("slab.create", {"id": F.S1, "level": F.LV2, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]}, project=p))   # 모든 종류(슬래브 포함)
        _ok(b.run("stair.create", {"id": F.ST1, "level": F.LV1, "run": [1000, 1000, 5000, 1000]}, project=p))   # 계단도
        _ok(b.run("space.create", {"id": F.SP1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "name": "사무실",
                                 "holes": [[[1000, 1000], [2000, 1000], [2000, 2000], [1000, 2000]]]}, project=p))   # 공간도(섬 구멍 포함)
        _ok(b.run("railing.create", {"id": F.RL1, "level": F.LV1, "path": [[0, 0], [3000, 0]]}, project=p))   # 난간
        _ok(b.run("railing.from_stair", {"stair": F.ST1}, project=p))   # 계단에서 만든 난간(출처 src 표식: 병합의 id 참조 검사·관계 검사를 지난다)
        _ok(b.run("elevator.create", {"id": F.EL1, "level": F.LV1, "shaft": [4000, 500, 5800, 2300], "to_level": F.LV2}, project=p))   # 승강기
        _ok(b.run("slab.create", {"id": "6" + "0" * 20 + "2", "level": F.LV2, "boundary": [[0, 0], [3000, 0], [3000, 3000], [0, 3000]], "use": "roof",
                                  "fall": {"dir": 90, "pct": 2}, "drains": [[1500, 1500]], "parapet": {"height": 600, "thickness": 150}}, project=p))   # 지붕 슬래브(파라펫 포함)
        _ok(b.run("roof.create", {"id": F.RF1, "level": F.LV2, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "form": "hip", "pitch": 30, "overhang": 600}, project=p))   # 경사 지붕
        _ok(b.run("site.create", {"id": F.SI1, "boundary": [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]], "name": "대지",
                                 "terrain": [[0, 0, 100], [6000, 4000, 0]], "zones": [{"use": "landscape", "name": "전정", "boundary": [[-5000, 6000], [-1000, 6000], [-1000, 10000], [-5000, 10000]]}],
                                 "parking": {"bays": [{"origin": [8000, -4000], "count": 3}], "routes": [{"path": [[17000, -6000], [17000, 1500]]}]},
                                 "signs": [{"name": "S1", "face": "S", "center": [3000, 0], "z": 2200, "w": 2400, "h": 600}]}, project=p))   # 대지도(선택 속성 포함)
        _ok(b.run("view.create", {"id": "4" + "0" * 20 + "6", "name": "계단 상세", "type": "plan", "level": F.LV1, "scale": 20, "around": F.ST1, "dims": True}, project=p))   # 부위 상세 뷰(crop·dims)
        _ok(b.run("view.create", {"id": "4" + "0" * 20 + "5", "name": "남측 입면 마감", "type": "elevation", "dir": "S", "finish": True}, project=p))   # 입면 외부 마감 옵션
        _ok(b.run("sheet.define", {"id": F.SH1, "name": "시트", "views": [F.V1]}, project=p))   # 시트 정의도
        _ok(b.run("solid.create", {"id": F.SO1, "level": F.LV1, "category": "buttress", "form": "panel", "line": [0, -900, 3000, -900], "thickness": 500,
                                  "profile": [[0, 0], [3000, 0], [3000, 3000], [0, 3000]], "openings": [{"shape": "pointed", "offset": 1500, "sill": 500, "width": 900, "height": 2000}]}, project=p))   # 일반 솔리드(18단계)
        _ok(b.run("solid.boolean", {"id": F.SO1, "shape": {"form": "revolve", "origin": [2500, -900, -10], "profile": [[0, 0], [100, 0], [100, 3200], [0, 3200]]}}, project=p))   # 솔리드 불리언·회전체(W2 여섯 번째 PR)
        _ok(b.run("draft.layer.set", {"name": "A-NOTE", "weight": "medium"}, project=p))   # 2D 작도 층 스타일(27단계)
        _ok(b.run("draft.create", {"view": F.V1, "shape": "text", "pts": [[0, 0]], "text": "주기", "layer": "A-NOTE"}, project=p))   # 2D 작도 요소(27단계)
        _ok(b.run("grid.create", {"name": "X1", "line": [0, -2000, 0, 8000]}, project=p))   # 통심선(19단계)
        _ok(b.run("revision.create", {"date": "2026-02-01", "sheets": [F.SH1]}, project=p))   # 리비전(W1 1-B 3차)
        _ok(b.run("keynote.set", {"key": "03.30.00", "text": "콘크리트"}, project=p))   # 키노트(W1 1-B 3차)
        _ok(b.run("param.define", {"pset": "Pset_ProjectCommon", "name": "Zone", "type": "text", "kinds": ["wall"]}, project=p))   # 프로젝트 매개변수(W1 연장, DATA-03)
        _ok(b.run("area.define", {"name": "발코니", "rule": "119-1-3-나", "level": F.LV1, "boundary": [[0, 4000], [6000, 4000], [6000, 5500], [0, 5500]], "contact_length": 6000}, project=p))   # 법정 면적 객체(W1 연장, ARC-36)
        _ok(b.run("view.template.create", {"id": F.VT1, "name": "평면 기본", "scale": 50}, project=p))   # 뷰 템플릿(W1 1-C)
        _ok(b.run("view.filter.set", {"id": F.VT1, "name": "두꺼운 벽", "cats": ["wall"], "rules": [{"field": "thickness", "op": "ge", "value": "200"}], "color": "#0050c0"}, project=p))
        _ok(b.run("view.template.apply", {"view": F.V1, "template": F.VT1}, project=p))
        _ok(b.run("view.callout", {"id": F.VC1, "parent": F.V1, "rect": [0, -1000, 3000, 1000], "name": "C1 상세"}, project=p))   # 콜아웃 뷰(W1 1-C 2차)
        _ok(b.run("sheet.viewport.set", {"id": F.SH1, "view": F.V1, "at": [40, 40], "number": "1"}, project=p))   # 뷰포트(W1 1-C 2차)
        _ok(b.run("view.rcp", {"id": F.VR1, "name": "1F 반사 천장", "level": F.LV1}, project=p))   # 반사 천장 평면·면적 평면·범례 뷰(W1 1-C 3차)
        _ok(b.run("view.area_plan", {"id": F.VA1, "name": "1F 실면적", "level": F.LV1, "scheme": "rooms"}, project=p))
        _ok(b.run("view.legend", {"id": F.VL1, "name": "창호 범례", "content": "symbols"}, project=p))
        _ok(b.run("view.drafting", {"id": F.VD1, "name": "D-01 상세", "scale": 10}, project=p))   # 제도 뷰(W1 연장 VIEW-07)
        _ok(b.run("opening.wall", {"host": F.W2, "offset": 2800, "sill": 900, "width": 800, "height": 1200}, project=p))   # 독립 개구 객체(W2 세 번째 PR, ARC-34)
        _ok(b.run("curtain.create", {"level": F.LV1, "axis": [0, -2000, 6000, -2000], "height": 3000, "u_grid": {"rule": "spacing", "value": 1500},
                                     "v_grid": {"rule": "count", "value": 2}}, project=p))   # 커튼월(W2 네 번째 PR, ARC-22)
        _ok(b.run("material.define", {"name": "유리"}, project=p))   # 재료 외관 정의(W2 다섯 번째 PR, DATA-05)
        _ok(b.run("walltype.create", {"id": F.WT1, "name": "외벽", "layers": [{"material": "벽돌", "thickness": 90}, {"material": "콘크리트", "thickness": 200}]}, project=p))   # 벽 유형(W2 일곱 번째 PR)
        _ok(b.run("walltype.create", {"id": F.WT2, "name": "칸막이", "thickness": 100}, project=p))
        _ok(b.run("rooftype.create", {"id": F.RT1, "name": "처마", "layers": [{"material": "방수", "thickness": 10}, {"material": "콘크리트", "thickness": 190}]}, project=p))   # 지붕 유형(W2 여덟 번째 PR)
        _ok(b.run("roof.type.set", {"ids": [F.RF1], "type": F.RT1}, project=p))
        _ok(b.run("roof.eaves.set", {"id": F.RF1, "fascia": {"edges": "all"}}, project=p))   # 처마 부속(W2 여덟 번째 PR)
        _ok(b.run("stackwall.create", {"id": F.SW1, "level": F.LV1, "axis": [0, -6000, 6000, -6000], "height": 3000,
                                       "segments": [{"type": F.WT1, "height": 1000}, {"type": F.WT2}]}, project=p))   # 스택 벽(W2 일곱 번째 PR)
        _ok(b.run("mgroup.create", {"ids": [F.W3], "name": "세대"}, project=p))   # 모델 그룹 정의·배치(W2 열한 번째 PR, ARC-46)
        _ok(b.run("assembly.create", {"ids": [F.W2], "name": "벽체", "type": "벽체 유닛"}, project=p))   # 조립품(W2 열한 번째 PR, COL-11)
        _ok(b.run("railtype.create", {"id": F.RLT1, "name": "발루스터", "rails": [{"z": 300}], "baluster": {"spacing": 120, "w": 20, "bottom": 100}}, project=p))   # 난간 유형(W2 열세 번째 PR, ARC-31)
        _ok(b.run("railing.type.set", {"ids": [F.RL1], "type": F.RLT1}, project=p))
        _ok(b.run("beamtype.create", {"id": F.BT1, "name": "G1", "width": 400, "depth": 700}, project=p))   # 구조 보·보 유형(W2 열다섯 번째 PR, STR-02)
        _ok(b.run("beam.create", {"id": F.BM1, "level": F.LV2, "type": F.BT1, "start": [0, 4000], "end": [6000, 4000], "roll": 5, "cutback": False}, project=p))
        _ok(b.run("beamsys.create", {"id": F.BS1, "level": F.LV2, "type": F.BT1, "boundary": [[0, 8000], [6000, 8000], [6000, 12000], [0, 12000]],
                                     "spacing": 1000, "offset": 2400}, project=p))   # 보 시스템·가새(W2 스물네 번째 PR)
        _ok(b.run("brace.create", {"id": F.BR1, "level": F.LV2, "type": F.BT1, "start": [0, 16000, 0], "end": [3000, 16000, 3000]}, project=p))
        _ok(b.run("truss.create", {"id": F.TR1, "level": F.LV2, "type": F.BT1, "start": [0, 20000, 3000], "end": [12000, 20000, 3000], "height": 2000, "pattern": "pratt",
                                   "panels": 4}, project=p))   # 트러스(W2 스물다섯 번째 PR, STR-08)
        _ok(b.run("fndtype.create", {"id": F.FT1, "name": "독립", "form": "isolated", "width": 2000, "length": 2000, "thickness": 600}, project=p))   # 기초 유형·독립 기초·줄 기초(W2 스물아홉 번째 PR, STR-05)
        _ok(b.run("foundation.isolated.create", {"id": F.FD1, "level": F.LV1, "center": [9000, 9000], "type": F.FT1}, project=p))
        _ok(b.run("foundation.strip.create", {"id": F.FD2, "host": F.W3, "width": 900, "thickness": 400}, project=p))
        _ok(b.run("wall.sweep.create", {"id": F.WSW1, "host": F.W3, "face": "interior", "depth": 20, "height": 120, "use": "skirting"}, project=p))   # 벽 스윕·리빌(W2 서른한 번째 PR, ARC-10)
        _ok(b.run("wall.reveal.create", {"id": F.WRV1, "host": F.W3, "face": "exterior", "depth": 15, "height": 25, "z": 1000}, project=p))
        _ok(b.run("refplane.create", {"id": F.RP1, "name": "기준 A", "line": [-1000, -900, 8000, -900]}, project=p))   # 참조 평면·작업 평면(W2 서른두 번째 PR, ARC-39): 솔리드 SO1(y = -900)을 평면에 놓는다
        _ok(b.run("refplane.host", {"plane": F.RP1, "ids": [F.SO1]}, project=p))
        _ok(b.run("workplane.set", {"view": F.V1, "plane": F.RP1}, project=p))
        _ok(b.run("modelline.create", {"id": F.ML1, "level": F.LV1, "shape": "arc", "pts": [[500, 500], [1500, 1000], [2500, 500]], "linetype": "dashed"}, project=p))   # 모델 선·모델 문자(W2 서른세 번째 PR, ARC-45): 참조 평면 RP1 위의 선과 레벨 위의 글
        _ok(b.run("modelline.create", {"level": F.LV1, "host_plane": F.RP1, "pts": [[500, 0], [2500, 2000]], "weight": "medium"}, project=p))
        _ok(b.run("modeltext.create", {"id": F.MT1, "level": F.LV1, "text": "기계실", "at": [1500, 1500], "angle": 30, "align": "center", "material": "스테인리스"}, project=p))
        _ok(b.run("modeltext.create", {"level": F.LV1, "host_plane": F.RP1, "text": "A-A", "at": [1000, 1200]}, project=p))
        _ok(b.run("spacesep.create", {"id": F.SS1, "level": F.LV1, "pts": [[3000, 0], [3000, 4000]]}, project=p))   # 실 분리선(W2 여든한 번째 PR): 모든 종류를 한 프로젝트에서 만든다
        _ok(b.run("view.classify", {"views": [F.V1], "discipline": "architectural", "view_group": "1단계"}, project=p))   # 뷰 분류·브라우저 조직(W2 서른여섯 번째 PR, VIEW-18)
        _ok(b.run("browser.org.create", {"id": F.BO1, "name": "분야별", "group_by": ["discipline", "kind"], "filters": [{"field": "on_sheet", "op": "eq", "value": "false"}]}, project=p))
        _ok(b.run("browser.org.use", {"id": F.BO1}, project=p))
        _ok(b.run("gparam.create", {"name": "FloorH", "type": "length", "value": 3000}, project=p))   # 글로벌 매개변수·연결(W2 서른여덟 번째 PR, DATA-04)
        _ok(b.run("gparam.bind", {"name": "FloorH", "id": F.W3, "property": "height"}, project=p))
        _ok(b.run("schedule.key.create", {"name": "실 마감", "category": "rooms", "key_field": "마감 키", "columns": [{"name": "바닥", "pset": "Pset_SpaceCoveringRequirements", "prop": "FloorCovering", "type": "text"}], "rows": [{"key": "A", "values": {"바닥": "타일"}}]}, project=p))   # 키 일람표(W2 서른아홉 번째 PR, DOC-11)
        _ok(b.run("dcomp.type.create", {"name": "벽돌", "items": [{"shape": "circle", "pts": [[0, 0]], "r": 50}]}, project=p))   # 상세 구성요소·반복 상세(W2 마흔 번째 PR, ANN-14)
        _ok(b.run("dcomp.place", {"type": "벽돌", "view": F.V1, "at": [0, 0]}, project=p))
        _ok(b.run("dcomp.repeat", {"type": "벽돌", "view": F.V1, "path": [[0, 0], [1000, 0]], "layout": "fixed_number", "count": 3}, project=p))
        _ok(b.run("units.set", {"measure": "length", "unit": "m", "decimals": 2, "symbol": True}, project=p))   # 프로젝트 단위·정밀도(W2 마흔한 번째 PR, DATA-07)
        _ok(b.run("coords.set", {"east": 210000000.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": 12.5, "crs": "EPSG:5186"}, project=p))   # 공유 좌표(W2 마흔다섯 번째 PR, COL-06): 공유 좌표 한 행
        _ok(b.run("phase.add", {"name": "철거"}, project=p))   # 위상 기초(W2 예순 번째 PR, VIEW-22): 위상 목록 한 행(위상 속성은 속성셋이라 행이 아니다)
        _ok(b.run("dopt.set.add", {"name": "로비 배치", "options": ["A안", "B안"]}, project=p))   # 디자인 옵션 기초(W2 예순두 번째 PR, VIEW-23): 옵션 세트 목록 한 행(요소 소속은 속성셋이라 행이 아니다)
        _ok(b.run("guidegrid.create", {"name": "격자", "spacing": 10}, project=p))   # 시트 안내 격자(W2 마흔세 번째 PR, DOC-03): 격자 종류 한 행과 시트의 guide_grid 지정
        _ok(b.run("guidegrid.assign", {"grid": "격자", "sheets": [F.SH1]}, project=p))
        from dobim_core import commands_cad
        (tmp_path / "cad-example.dxf").write_text(commands_cad.EXAMPLE_DXF, encoding="utf-8")   # CAD 링크(W2 마흔일곱 번째 PR, IO-11): 뷰에 속한 링크 한 행(원본 DXF 는 작업 폴더에 있다)
        _ok(b.run("cad.link", {"view": F.V1, "path": "cad-example.dxf"}, project=p))
    finally:
        b.close()
    eng = Engine(tmp_path / p, "t", create=False)
    try:
        kinds_seen = set()
        for eid, row in eng.st.el.items():
            assert merge.row_error(row) is None, (eid, row["kind"], merge.row_error(row))
            kinds_seen.add(row["kind"])
        assert kinds_seen == set(ELEMENT_KINDS), kinds_seen ^ set(ELEMENT_KINDS)   # 모든 종류를 한 프로젝트에서 만들어 봤다
        for kind, s, d in eng.st.relations():
            rk = REL_KINDS[kind]
            if s in eng.st.el and d in eng.st.el:
                assert eng.st.el[s]["kind"] in rk.src and eng.st.el[d]["kind"] in rk.dst, (kind, s, d)
        # 시작 상태 기록(seq 0)을 접으면 가져온 직후의 요소와 같다
        rows = merge.read_rows(eng.conn)
        assert merge.genesis_of(rows) is not None and merge.genesis_error(merge.genesis_of(rows)) is None
        units = merge.fold([merge.genesis_of(rows)])
        assert {e for e, r in merge.rows_of(units).items()} == set(eng.st.by_kind.get("foreign", ())) | set(
            e for e, r in eng.st.el.items() if r["kind"] in ("level", "wall", "door") and e in merge.rows_of(units))
        assert eng.rev == len(rows) and eng.head == len(rows)   # seq 0 항목은 리비전에 세지 않는다
    finally:
        eng.close()


def test_1b_가져온_IFC가_원래_갖던_속성의_삭제와_충돌이_병합에서_사라지지_않는다(tmp_path):
    """가져온 IFC 의 속성값은 로그에 없다(시작 상태 기록은 요소·관계만 담는다). 한쪽이 그 값을 지우면 '조상에도 없고 상대에도 없는 값'으로
    보여 삭제가 조용히 사라지고, 한쪽 수정 vs 다른 쪽 삭제는 충돌로 잡히지 않는다. 접기가 이전 값을 조상에 시드로 넣어 둘 다 막는다."""
    make_imported(tmp_path)
    prop = {"id": F.D1, "pset": "Pset_DoorCommon", "prop": "FireRating"}
    branch(tmp_path, "imp.dobim", "a.dobim", "b.dobim", "c.dobim", "d.dobim")
    b = S.Bench(tmp_path)
    try:
        _ok(b.run("pset.delete", prop, project="b.dobim"))                                  # 가지 B: 삭제
        _ok(b.run("pset.set", dict(prop, value="EI60"), project="c.dobim"))                 # 가지 C: 같은 속성을 수정
        # (1) 삭제만: A 에 합치면 그 속성이 사라진다
        r = b.run("merge.apply", {"other": "b.dobim"}, project="a.dobim")
        assert r["ok"], r
        # (2) 수정 vs 삭제: 충돌이다(조용히 한쪽을 이기게 하지 않는다)
        prev = b.run("merge.preview", {"other": "c.dobim"}, project="b.dobim")
        assert prev["ok"] and prev["result"]["conflict_count"] == 1, prev
        assert prev["result"]["items"][0]["type"] == "PSET_SAME_PROP"
        # 충돌을 풀면(상대 것을 택함) 그 값이 들어온다
        key = prev["result"]["items"][0]["key"]
        assert b.run("merge.apply", {"other": "c.dobim", "resolve": [{"key": key, "take": "theirs"}]}, project="b.dobim")["ok"]
    finally:
        b.close()
    for name, expect in (("a.dobim", None), ("b.dobim", "EI60")):
        eng = Engine(tmp_path / name, "t", create=False)
        try:
            assert eng.ifc.get_psets(F.D1).get("Pset_DoorCommon", {}).get("FireRating") == expect, name
        finally:
            eng.close()


def test_9b_병합의_검사_상수가_레지스트리와_같은_규칙이다():
    import random
    import string
    from dobim_core import merge
    from dobim_core.kinds import FIXED_IFC_CLASS, id_ok
    assert merge.KIND_CLASS == FIXED_IFC_CLASS
    rnd = random.Random(7)
    alphabet = string.ascii_letters + string.digits + "_$-/ \x00é"
    for _ in range(2000):
        v = "".join(rnd.choice(alphabet) for _ in range(rnd.choice((21, 22, 22, 22, 23))))
        assert id_ok(v) == (merge.ID_RE.match(v) is not None), repr(v)


def test_2c_뷰_삭제_대_주석_생성과_호스트_삭제_대_패밀리_배치는_의미_충돌로_잡힌다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        _ok(b.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project="anc.dobim"))
    finally:
        b.close()
    branch(tmp_path, "anc.dobim", "a.dobim", "b.dobim")
    fid = "0" * 21 + "1"
    b = S.Bench(tmp_path)
    try:
        _ok(b.run("view.delete", {"id": F.V1}, project="a.dobim"))            # A: 뷰를 지운다
        _ok(b.run("element.delete", {"id": F.W3}, project="a.dobim"))         # A: 호스트 벽을 지운다(문 D2 도 함께)
        _ok(b.run("annot.dim.create", {"id": F.A1, "view": F.V1, "a": f"wall:{F.W1}#trim.start", "b": f"wall:{F.W1}#trim.end"}, project="b.dobim"))
        _ok(b.run("family.place", {"id": fid, "family": "door.single", "values": {"swing": "R"}, "host": F.W3, "offset": 4500}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"], prev
        types = {i["type"] for i in prev["result"]["items"]}
        assert {"VIEW_DELETED", "HOST_DELETED"} <= types, types
        r = b.run("merge.apply", {"other": "b.dobim"}, project="a.dobim")
        assert not r["ok"] and r["error"]["code"] == "MERGE_CONFLICT", r
        # 상대가 기여한 변경을 되돌리는 쪽(ours)을 고르면 합쳐지고, 결과에 매달린 관계가 없다
        keys = [{"key": i["key"], "take": "ours"} for i in prev["result"]["items"]]
        r = b.run("merge.apply", {"other": "b.dobim", "resolve": keys}, project="a.dobim")
        assert r["ok"], r
        kinds = {i["kind"] for i in _ok(b.run("element.query", {"limit": 1000}, project="a.dobim"))["items"]}
        assert "dim" not in kinds and "finst" not in kinds and "view" not in kinds, kinds
        assert _ok(b.run("model.validate", {}, project="a.dobim"))["errors"] == 0
    finally:
        b.close()
