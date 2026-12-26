"""CAD 링크 읽기 캐시(baseline.md 170절): 같은 크기로 바로 덮어써도 옛 내용을 내지 않고, 오래전에 쓴 파일은 다시 읽지 않는다."""
import os
from pathlib import Path

import pytest

from dobim_core import cadio


def dxf(x: int) -> bytes:
    return ("0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nWALL\n10\n0\n20\n0\n11\n%d\n21\n0\n0\nENDSEC\n0\nEOF\n" % x).encode()


@pytest.fixture(autouse=True)
def clean():
    cadio.drop_cache()
    yield
    cadio.drop_cache()


def same_stamp(path: Path, data: bytes) -> None:
    """수정 시각과 크기를 그대로 둔 채 내용만 바꾼다(같은 시각 눈금 안의 덮어쓰기와 같은 상황)."""
    st = path.stat()
    assert len(data) == st.st_size
    path.write_bytes(data)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def test_방금_쓴_파일은_같은_크기_같은_시각으로_덮어써도_새_내용(tmp_path):
    p = tmp_path / "a.dxf"
    p.write_bytes(dxf(6000))
    a = cadio.load(p)
    same_stamp(p, dxf(7000))
    b = cadio.load(p)
    assert a is not b and b is cadio.load(p)   # 내용이 같으면 같은 객체


def test_방금_쓴_파일도_내용이_같으면_다시_해석하지_않는다(tmp_path):
    p = tmp_path / "a.dxf"
    p.write_bytes(dxf(6000))
    a = cadio.load(p)
    same_stamp(p, dxf(6000))
    assert cadio.load(p) is a


def test_오래전에_쓴_파일은_파일을_다시_읽지_않는다(tmp_path, monkeypatch):
    p = tmp_path / "a.dxf"
    p.write_bytes(dxf(6000))
    old = p.stat().st_mtime_ns - 3600 * 1_000_000_000
    os.utime(p, ns=(old, old))
    a = cadio.load(p)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("다시 읽었다"))
    assert cadio.load(p) is a


def test_눈금이_지난_뒤_확인한_항목은_그_뒤로_읽지_않는다(tmp_path, monkeypatch):
    p = tmp_path / "a.dxf"
    p.write_bytes(dxf(6000))
    a = cadio.load(p)
    now = cadio.time.time_ns()
    monkeypatch.setattr(cadio.time, "time_ns", lambda: now + 10 * cadio.RACY_NS)
    assert cadio.load(p) is a   # 이번 한 번은 내용을 견준다
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("다시 읽었다"))
    assert cadio.load(p) is a
