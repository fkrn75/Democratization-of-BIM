# SPDX-License-Identifier: MPL-2.0
"""W2 백열한 번째 PR(baseline.md 170절): 결함이 있는 파일의 가져오기는 확인 자식이 만든 프로젝트를 확인해 그대로 쓴다. 결과는 직접 가져온 것과 같다.

합성 좌표만 쓴다."""
import hashlib
import json
import os

import ifcopenshell
import pytest

from dobim_core import ifc_integrity as II
from dobim_core.engine import Engine
from test_w2_defect_undo import imported, run
from test_w2_import_robust import clean  # noqa: F401  (픽스처)



def defective(text: str) -> str:
    """해 없는 결함 하나: 의도가 아닌 속성셋에 같은 속성을 두 번(없으면 첫 속성셋)."""
    f = ifcopenshell.file.from_string(text)
    for p in f.by_type("IfcPropertySet"):
        if p.HasProperties:
            p.HasProperties = list(p.HasProperties) + [p.HasProperties[0]]
            break
    return f.to_string()


@pytest.mark.parametrize("header", ["IFC4"])
def test_결함_파일의_가져오기는_부모가_다시_가져오지_않고_결과는_같다(tmp_path, clean, header, monkeypatch):
    text = defective(clean)
    direct = tmp_path / "direct"
    direct.mkdir()
    monkeypatch.setenv(II.PROOF_ENV, "1")   # 자식을 띄우지 않는 길(부모가 직접 가져온다)
    a = imported(direct, text)
    want = run(a, "model.hash")
    monkeypatch.delenv(II.PROOF_ENV)
    handed = tmp_path / "handed"
    handed.mkdir()
    monkeypatch.setattr(Engine, "create_imported", classmethod(lambda *x, **k: pytest.fail("부모가 다시 가져왔다")))
    b = imported(handed, text)
    assert {k: v for k, v in b.imported.items() if k != "path"} == {k: v for k, v in a.imported.items() if k != "path"}
    assert run(b, "model.hash") == want
    assert not list(b.ws.glob("*.tmp*"))


def test_넘겨받기는_원본과_파일의_해시가_맞을_때만(tmp_path):
    source, project = b"source", b"project-bytes"
    meta = {"result": {"rev": 0}, "source_sha256": hashlib.sha256(source).hexdigest(), "project_sha256": hashlib.sha256(project).hexdigest()}

    def collect(src, body):
        (tmp_path / II.RESULT).write_text(json.dumps(meta), encoding="utf-8")
        (tmp_path / II.HANDED).write_bytes(body)
        got: dict = {}
        II._collect(tmp_path, src, got)
        return got

    assert collect(source, project)["project"] == project
    assert collect(source, project[:-1]) == {}   # 덜 쓰인 파일
    assert collect(source + b"x", project) == {}   # 바뀐 원본
    os.unlink(tmp_path / II.RESULT)
    got: dict = {}
    II._collect(tmp_path, source, got)
    assert got == {}


def test_결함_파일을_이미_있는_경로로_가져오면_거절하고_덮지_않는다(tmp_path, clean):
    w = imported(tmp_path, defective(clean))
    before = (w.ws / "p.dobim").read_bytes()
    r = w.run("ifc.import", {"source": "s.ifc", "path": "p.dobim"}, project=None)
    assert not r["ok"] and r["error"]["code"] == "FILE_EXISTS"
    assert (w.ws / "p.dobim").read_bytes() == before
