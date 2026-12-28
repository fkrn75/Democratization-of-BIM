# SPDX-License-Identifier: MPL-2.0
"""깨진 IFC 가리기(W2 백아홉 번째 PR, baseline.md 168절): 가져오기 전에 파일의 참조를 한 번 훑는다.

세 가지를 낸다.
- **분해 고리**(loop): 요소끼리의 집합·중첩이 고리를 이루는 파일. 형상 커널이 끝나지 않는 것이 있다(끝까지 가는 고리도 있어 확인으로 가린다).
- **참조 순환**(cycle): 속성이 가리키는 참조가 고리를 이루는 파일(자기를 가리키는 배치·곡선·값 등).
- **결함**(defects): 스키마가 정한 종류가 아닌 것을 가리키는 참조, 값이 있어야 할 자리의 빈 값, 최소 개수보다 적은 목록, 집합에 두 번 든 객체, 글이 아닌 GlobalId.

순환·결함이 있어도 코어가 읽지 않는 자리면 문제없이 받아들여진다. 반대로 읽는 자리면 RecursionError 나 ifcopenshell 의 접근 위반·스택 넘침·
0 나누기(프로세스가 죽어 잡을 수 없다)로 끝난다. 속성 이름만으로는 둘을 가를 수 없으므로, 순환·결함이 있는 파일은 **따로 띄운 프로세스에서**
가져오기·검증·해시·내보내기를 먼저 해 보고(proof) 끝까지 가는 파일만 받는다. 받은 파일의 결과는 훑기가 없을 때와 같다.
순환도 결함도 없는 파일은 이 훑기 말고는 더 드는 것이 없다.

확인 자식은 부모와 같은 인자로 가져오므로, 부모는 확인을 통과한 자식의 프로젝트 파일을 그대로 쓰고 같은 파일을 다시 가져오지 않는다(handover,
W2 백열한 번째 PR). 확인 범위(가져오기·검증·해시·내보내기)는 그대로다. 자식이 남긴 파일·원본의 해시가 맞지 않으면 부모가 이전처럼 직접 가져온다.
참조가 도는 파일은 따라가는 코드가 재귀 한계에 닿으면 결과가 호출 깊이에 달릴 수 있다: 자식의 가져오기에서 RecursionError 가 한 번도 나지 않았을
때만 넘겨받는다(W2 백열세 번째 PR, baseline.md 172절).

참조 그래프에서 제품·타입 객체를 가리키는 올바른 참조는 의미 해시(ifc_model.make_norm)가 GlobalId 로 접으므로 담지 않고, 스키마상 서로 되돌아올
수 없는 클래스 사이의 참조(돌출 -> 프로파일 등)도 담지 않는다(큰 파일의 메모리). 종류가 어긋난 참조가 하나라도 있으면 그 가정이 깨지므로
모든 참조를 담아 다시 본다.
"""
from __future__ import annotations

import contextlib
import faulthandler
import gc
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import ifcopenshell
import ifcopenshell.ifcopenshell_wrapper as W

from dobim_core import proofguard
from dobim_core.errors import DobimError
from dobim_core.ifc_refs import ANGLE_MAX, RefClass as _Class

SHOWN = 6   # 결함·순환 설명에 싣는 항목 수
PROOF_ENV = "DOBIM_IMPORT_PROOF"   # 확인용 자식 프로세스 표시: 자식은 다시 자식을 띄우지 않는다
PROOF_MIN_S = 180                  # 자식이 이 시간(초)과 파일 크기 비례분 중 큰 쪽을 넘기면 끝나지 않는 파일로 본다
PROOF_BYTES_PER_S = 20_000
CHILD_ARG = "--import-proof"       # 동결본 진입점(s7-packaging/freeze)이 확인 자식을 가르는 첫 인자. PROOF_ENV 가 있을 때만 듣는 내부 신호다
LIMIT_ENV = "DOBIM_IMPORT_PROOF_LIMIT"   # 확인 자식이 스스로 끝나는 시각(초): 부모가 먼저 끝나도 남아 돌지 않는다
ORPHAN_GRACE_S = 60.0              # 부모의 제한보다 이만큼 늦게 스스로 끝난다
PROOF_MEMORY_MIN = 4 << 30         # 확인 자식의 메모리(커밋) 상한: 최소값과 원본 크기 비례분 중 큰 값
PROOF_MEMORY_PER_BYTE = 100
STALE_PROOF_S = 86_400.0           # 부모가 죽어 남은 확인 폴더를 지우는 나이
FRESH_STACK = 16 << 20              # on_fresh_stack 스레드의 스택 크기(주 스레드보다 작지 않게)
STARTED = "started"                # 자식이 확인을 시작했다는 표시 파일: 없으면 파일 탓이 아니다
ARGS = "args.json"                 # 부모 -> 자식: 가져오기 인자(있으면 자식이 결과를 넘겨 준다)
RESULT = "result.json"             # 자식 -> 부모: 가져오기 응답과 원본·프로젝트 파일의 해시
HANDED = "r.dobim"                 # 자식이 가져온 직후의 프로젝트 파일 사본(확인 단계가 건드리기 전)

@dataclass
class Scan:
    loop: str | None = None                         # 요소 분해 고리 설명(없으면 None)
    cycle: str | None = None                        # 참조 순환 경로 설명(없으면 None)
    defects: list[str] = field(default_factory=list)   # 결함 설명(앞 SHOWN 개)
    count: int = 0                                   # 결함 개수
    handover: dict | None = None                     # 확인 자식의 결과를 넘겨받을 곳(가져오기 커맨드만, proof 참고)

    @property
    def suspect(self) -> bool:
        return bool(self.loop or self.cycle or self.count)

    def why(self) -> str:
        parts = []
        if self.loop:
            parts.append(f"요소 분해가 고리다({self.loop})")
        if self.cycle:
            parts.append(f"참조가 순환한다({self.cycle})")
        if self.count:
            parts.append(f"참조 결함 {self.count}개({'; '.join(self.defects[:3])})")
        return ", ".join(parts)

    def bad(self, text: str) -> None:
        self.count += 1
        if len(self.defects) < SHOWN:
            self.defects.append(text)


def _cyclic_pairs(classes: dict) -> set:
    """(가리키는 클래스, 가리켜지는 클래스) 중 스키마상 고리가 될 수 있는 쌍: 파일에 있는 클래스들의 속성 형 그래프에서 같은 강연결 성분."""
    edges = {c: set() for c in classes}
    for c, info in classes.items():
        for _i, _n, _o, names, _low, _u in info.attrs:
            edges[c].update(d for d, di in classes.items() if not di.folded and names & di.chain)
    reach = {}
    for c in classes:
        seen: set = set()
        stack = list(edges[c])
        while stack:
            d = stack.pop()
            if d not in seen:
                seen.add(d)
                stack.extend(edges[d])
        reach[c] = seen
    return {(c, d) for c in classes for d in edges[c] if c in reach[d]}


def _walk(f, classes: dict, keep: set | None, out: Scan) -> tuple[dict, bool]:
    """참조를 훑어 결함을 out 에 적고 (번호 -> 가리키는 번호 목록, 종류가 어긋난 참조가 있었는가)를 낸다. keep=None 이면 모든 참조를 담는다."""
    graph: dict[int, list] = {}
    wrong = False
    entity = ifcopenshell.entity_instance
    by_name = {info.name: (c, info) for c, info in classes.items()}   # x.is_a() 가 내는 이름 그대로 찾는다
    for c, info in classes.items():
        attrs, rooted = info.attrs, info.rooted
        if not attrs and not rooted:
            continue
        # 객체 번호(inst.id()·x.id())는 SWIG 호출이라 5만 요소에서 수백만 번이면 몇 초다. 결함을 적거나 참조를 담을 때만 묻는다
        for inst in f.by_type(c, include_subtypes=False):
            get = inst.get_argument
            if rooted and not isinstance(get(0), str):
                out.bad(f"#{inst.id()} {info.name}.GlobalId 가 글이 아니다")
            for i, name, optional, names, low, unique in attrs:
                v = get(i)
                if v is None:
                    if not optional:
                        out.bad(f"#{inst.id()} {info.name}.{name} 이 비어 있다")
                    continue
                if type(v) is tuple:
                    if len(v) < low:
                        out.bad(f"#{inst.id()} {info.name}.{name} 목록이 {low}개보다 적다")
                    if unique and len(v) > 1 and len({x.id() if type(x) is entity and x.id() else k for k, x in enumerate(v, 1 << 62)}) < len(v):
                        out.bad(f"#{inst.id()} {info.name}.{name} 에 같은 객체가 두 번 있다")
                    if not names and v and type(v[0]) is not tuple and entity not in map(type, v):   # 좌표처럼 값만 든 목록
                        continue
                    items = v
                    if v and type(v[0]) is tuple:   # 목록의 목록(곡면 조절점 등)
                        items = [z for y in v for z in (y if type(y) is tuple else (y,))]
                elif not names and type(v) is not entity:
                    continue
                else:
                    items = (v,)
                for x in items:
                    if not isinstance(x, entity):
                        if names:
                            out.bad(f"#{inst.id()} {info.name}.{name} 이 객체 참조가 아니다")
                            wrong = True
                        continue
                    t = x.is_a()
                    tc, ti = by_name.get(t, (None, None))
                    if ti is None or names.isdisjoint(ti.chain):
                        n = x.id()
                        if not n:   # 번호 없는 값 래퍼(IfcLabel 등)
                            continue
                        me = inst.id()
                        out.bad(f"#{me} {info.name}.{name} 이 {t} (#{n})를 가리킨다")
                        wrong = True
                        graph.setdefault(me, []).append(n)   # 잘못 든 참조는 무엇이 따라갈지 알 수 없어 제품·타입이어도 담는다
                    elif not ti.folded and (keep is None or (c, tc) in keep):
                        n = x.id()
                        if n:
                            graph.setdefault(inst.id(), []).append(n)
    return graph, wrong


def _bad_angles(f, out: Scan) -> None:
    """한 바퀴를 크게 넘는 회전 돌출 각은 형상 커널이 끝나지 않는다(1e200). 결함으로 세어 확인 프로세스를 거치게 한다(끝까지 가면 받는다)."""
    for x in f.by_type("IfcRevolvedAreaSolid"):
        a = x.get_argument(x.get_argument_index("Angle"))
        if isinstance(a, float) and not abs(a) <= ANGLE_MAX:
            out.bad(f"#{x.id()} {x.is_a()}.Angle 이 범위를 벗어났다")


def _find_cycle(graph: dict) -> list | None:
    """반복(재귀 아닌) 깊이 우선 탐색. 고리가 있으면 그 번호들을 낸다."""
    done: set = set()
    on: dict = {}
    for root in graph:
        if root in done:
            continue
        stack = [iter(graph[root])]
        path = [root]
        on[root] = 0
        while stack:
            for m in stack[-1]:
                if m in on:
                    return path[on[m]:]
                if m not in done and m in graph:
                    on[m] = len(path)
                    path.append(m)
                    stack.append(iter(graph[m]))
                    break
            else:
                stack.pop()
                n = path.pop()
                del on[n]
                done.add(n)
    return None


def _refuse(why: str, ex: BaseException | None = None):
    raise DobimError("IMPORT_INVALID", f"IFC 를 읽을 수 없다: {why}", path="/source", hint="파일이 깨졌다: 만든 도구에서 다시 내보내세요") from ex


def gate(f, source: bytes, handover: dict | None = None) -> Scan:
    """연 파일 f 를 훑는다. 분해 고리·순환·결함이 있는 파일은 원본 바이트(source)로 하는 자식 프로세스 확인에 실패하면 거절한다."""
    s = scan(f)
    if s.suspect and not os.environ.get(PROOF_ENV):
        s.handover = handover
        proof(source, s)
    return s


def _child_command(folder: str) -> list[str]:
    if getattr(sys, "frozen", False):   # 동결본의 sys.executable 은 dobim.exe·dobim-mcp.exe 라 -m 이 없다: 두 진입점이 CHILD_ARG 를 듣는다
        return [sys.executable, CHILD_ARG, folder]
    return [sys.executable, "-m", "dobim_core.ifc_integrity", folder]


def _cannot_start(how: str, s: Scan, ex: BaseException | None = None):
    """확인 자식이 시작도 못 했다(실행 파일이 없음, 진입점이 인자를 거절함 등). 파일이 깨졌다고 말하지 않고, 확인 없이 받지도 않는다
    (결함이 죽이는 것이면 이 프로세스가 함께 죽는다)."""
    raise DobimError("IO_ERROR", f"IFC 를 확인할 프로세스를 띄우지 못해 가져오지 않았다({how}). 이 파일은 확인이 필요하다: {s.why()}",
                     path="/source", hint="DoBIM 설치가 온전한지, 보안 프로그램이 새 프로세스를 막지 않는지 확인하세요") from ex


def proof(source: bytes, s: Scan) -> None:
    """원본을 임시 폴더에 쓰고 새 프로세스에서 가져오기·검증·해시·내보내기를 해 본다. 죽거나(0 이 아닌 종료)·시간을 넘기면 결함을 이유로 거절한다.
    s.handover = {"args": 가져오기 인자, "source": 원본 바이트를 내는 함수(바뀌었으면 None)}: 자식은 source 대신 그 원본을 가져오고, 통과하면
    가져온 프로젝트 파일 바이트("project")와 응답("result")을 여기에 담는다(온전할 때만)."""
    handover = s.handover
    if handover is not None:
        original = handover["source"]()   # 가져오기 앞 단계(GlobalId 되돌리기)가 바꾸기 전의 바이트: 자식이 같은 단계를 거친다
        if original is None:   # 그 사이 파일이 바뀌었다: 확인만 하고 넘겨받지 않는다
            handover = None
        else:
            source = original
    env = dict(os.environ, **{PROOF_ENV: "1", "PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "PYTHONIOENCODING": "utf-8"})
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # 같은 실행 파일을 따로 도는 프로세스로 띄운다
    limit = max(PROOF_MIN_S, len(source) / PROOF_BYTES_PER_S)
    env[LIMIT_ENV] = str(limit + ORPHAN_GRACE_S)
    memory = max(PROOF_MEMORY_MIN, len(source) * PROOF_MEMORY_PER_BYTE)
    _sweep_stale()
    with tempfile.TemporaryDirectory(prefix="dobim-proof-", ignore_cleanup_errors=True) as d, proofguard.Guard(memory) as guard:
        env.update(guard.env())
        (Path(d) / "s.ifc").write_bytes(source)
        if handover is not None:
            (Path(d) / ARGS).write_text(json.dumps(handover["args"]), encoding="utf-8")
        started = Path(d) / STARTED
        try:
            r = subprocess.run(_child_command(d), env=env, stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=limit)
        except subprocess.TimeoutExpired as ex:
            if not started.exists():
                _cannot_start("시간 안에 시작하지 않음", s, ex)
            _refuse(f"처리가 끝나지 않는다. {s.why()}", ex)
        except OSError as ex:
            _cannot_start(type(ex).__name__, s, ex)
        if guard.over_memory():   # 상한에 걸린 뒤 0 으로 끝났어도 받지 않는다: 이 프로세스에는 그 상한이 없다
            _refuse(f"처리에 메모리가 너무 많이 든다({memory >> 30}GiB 초과). {s.why()}")
        code = f"종료 {r.returncode & 0xffffffff:#x}"
        if not started.exists():
            _cannot_start(code, s)
        if handover is not None and not r.returncode:
            _collect(Path(d), source, handover, bool(s.cycle or s.loop))
    if r.returncode:
        _refuse(f"처리할 수 없다({code}). {s.why()}")


def _collect(folder: Path, source: bytes, handover: dict, cyclic: bool = False) -> None:
    """자식이 남긴 프로젝트 파일과 응답을 확인해 handover 에 담는다. 없거나(자식의 가져오기가 거절됨) 덜 쓰였거나 다른 원본의 것이면 아무것도 담지
    않는다(부모가 직접 가져온다). cyclic(참조가 도는 파일)이면 자식의 가져오기에서 재귀 한계에 닿지 않았다는 기록이 있어야 담는다."""
    try:
        meta = json.loads((folder / RESULT).read_text(encoding="utf-8"))
        project = (folder / HANDED).read_bytes()
        if meta["source_sha256"] != hashlib.sha256(source).hexdigest() or meta["project_sha256"] != hashlib.sha256(project).hexdigest():
            return
        if cyclic and meta.get("recursed") is not False:
            return
        handover["result"], handover["project"] = dict(meta["result"]), project
    except (OSError, ValueError, KeyError, TypeError):
        return


def _sweep_stale() -> None:
    """부모가 강제로 끝나 지우지 못한 확인 폴더를 다음 확인 때 지운다(하루 지난 것만: 지금 도는 확인은 건드리지 않는다)."""
    old = time.time() - STALE_PROOF_S
    for d in Path(tempfile.gettempdir()).glob("dobim-proof-*"):
        try:
            if d.is_dir() and d.stat().st_mtime < old:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


# 깨진 값을 만났을 때 코어·ifcopenshell 이 내는 예외. 이 밖의 것(메모리 부족·입출력 등)은 파일 탓으로 돌리지 않는다
_BROKEN = (AttributeError, TypeError, ValueError, KeyError, IndexError, ArithmeticError, RecursionError, RuntimeError, SystemError)


def on_fresh_stack(fn, *args):
    """fn 을 새 스레드에서 돌린다: 재귀 깊이를 0 에서 센다. 스키마 올리기·내리기(ifcopenshell 의 Migrator)는 참조를 따라 재귀하고 실패한 개체를 건너뛰므로,
    깨진 참조(고리·아주 긴 사슬)를 만나면 결과가 부른 쪽의 호출 깊이에 달렸다. 여기를 거치면 같은 파일은 어디서 불러도 같은 결과다(W2 백열두 번째 PR).
    fn 의 예외는 그대로 낸다."""
    box: dict = {}

    def run():
        try:
            box["value"] = fn(*args)
        except BaseException as ex:   # 부른 쪽에서 다시 낸다
            box["error"] = ex

    before = threading.stack_size()
    threading.stack_size(FRESH_STACK)
    try:
        t = threading.Thread(target=run, name="dobim-fresh-stack")
        t.start()
    finally:
        threading.stack_size(before)
    t.join()
    if "error" in box:
        raise box.pop("error")
    return box["value"]


@contextlib.contextmanager
def refusing(scanned):
    """gate 앞의 단계(스키마 올리기·내리기, GlobalId 되돌리기)용: 블록이 _BROKEN 예외로 끝났는데 파일에 **확인된 결함**이 있으면
    IMPORT_INVALID 로 바꾼다. 결함이 없는 파일의 예외는 코어의 버그이므로 그대로 낸다(덮지 않는다). scanned = 훑기 결과(Scan)를 내는 함수."""
    try:
        yield
    except DobimError:
        raise
    except _BROKEN as ex:
        s = scanned()
        if not s.suspect:
            raise
        _refuse(f"{s.why()} ({type(ex).__name__})", ex)

def _decomposition(f) -> dict:
    """요소 전체 -> 요소 부분(집합·중첩). 고리가 있으면 상위를 따라 올라가는 코드가 끝나지 않는다. 공간 구조(대지·건물·층)의 고리는
    코어가 따라가지 않아 담지 않는다."""
    graph: dict[int, list] = {}
    element = lambda x: isinstance(x, ifcopenshell.entity_instance) and bool(x.id()) and x.is_a("IfcElement")
    for cls in ("IfcRelAggregates", "IfcRelNests"):
        for r in f.by_type(cls):
            a, b = r.RelatingObject, r.RelatedObjects
            if element(a) and type(b) is tuple:
                graph.setdefault(a.id(), []).extend(x.id() for x in b if element(x))
    return graph


def scan(f) -> Scan:
    """파일 f 의 참조를 훑는다. 읽기만 하고 새 엔티티를 만들지 않는다(엔티티 생성 순번이 해시에 새는 것을 막는다)."""
    schema = W.schema_by_name(f.schema_identifier)
    classes = {t.upper(): _Class(schema, t) for t in sorted(f.types())}   # 정렬: 거절 문구의 결함 순서가 실행마다 같게
    out = Scan()
    collecting = gc.isenabled()
    gc.disable()   # 잠깐 만드는 튜플·래퍼가 많아 순환 수집기가 돌면 시간만 든다
    try:
        graph, wrong = _walk(f, classes, _cyclic_pairs(classes), out)
        if wrong:
            out = Scan()
            graph, _ = _walk(f, classes, None, out)
        _bad_angles(f, out)
    finally:
        if collecting:
            gc.enable()
    out.cycle = _describe(f, _find_cycle(graph))
    out.loop = _describe(f, _find_cycle(_decomposition(f)))
    return out


def _describe(f, cyc: list | None) -> str | None:
    if not cyc:
        return None
    shown = " -> ".join(f"#{n} {f.by_id(n).is_a()}" for n in cyc[:SHOWN])
    return shown + (f" -> ... ({len(cyc)}개)" if len(cyc) > SHOWN else f" -> #{cyc[0]}")


def _watchdog() -> None:
    """LIMIT_ENV 초 뒤에 이 프로세스를 끝낸다. 부모(CLI·MCP 서버)가 강제로 끝나면 제한 시간을 재는 쪽이 없어 자식이 형상 커널 안에서
    끝없이 돌 수 있다. faulthandler 의 감시 스레드는 인터프리터 잠금을 기다리지 않아 C++ 안에서 멈춰 있어도 끝낸다."""
    try:
        faulthandler.dump_traceback_later(float(os.environ[LIMIT_ENV]), exit=True)
    except (KeyError, ValueError, OSError, RuntimeError, AttributeError):   # 표시가 없거나 표준 오류가 없는 실행 형태
        pass


def _watch_recursion() -> tuple[list, object]:
    """지금부터 RecursionError 가 나는지 지켜본다: ([났는가], 끝내는 함수). 잡아서 삼킨 것도 센다(sys.monitoring 의 RAISE 사건은 파이썬 프레임에서
    예외가 날 때마다, C 코드가 낸 것도 부른 프레임에서 온다). 지켜볼 수 없으면 처음부터 "났다"로 둔다(넘겨받지 않는 쪽)."""
    hit = [False]
    mon = getattr(sys, "monitoring", None)
    tid = next((i for i in (3, 4) if mon is not None and mon.get_tool(i) is None), None)
    if tid is None:
        hit[0] = True
        return hit, lambda: None

    def on_raise(code, offset, ex):
        if isinstance(ex, RecursionError):
            hit[0] = True

    mon.use_tool_id(tid, "dobim-proof")
    mon.register_callback(tid, mon.events.RAISE, on_raise)
    mon.set_events(tid, mon.events.RAISE)

    def stop():
        mon.set_events(tid, 0)
        mon.register_callback(tid, mon.events.RAISE, None)
        mon.free_tool_id(tid)

    return hit, stop


def _proof_main(folder: str) -> int:
    """자식 프로세스: folder/s.ifc 를 가져와 검증·해시·내보내기까지 한다. 내부 오류가 있으면 1, 정상 거절(구조화 오류)은 0(부모가 같은 거절을 낸다)."""
    from dobim_core import dispatch
    proofguard.enter()
    _watchdog()
    (Path(folder) / STARTED).touch()
    args, actor = {}, "proof"
    handing = (Path(folder) / ARGS).exists()
    if handing:   # 부모가 결과를 넘겨 쓴다: 부모와 같은 인자·작성자로 가져온다
        args = json.loads((Path(folder) / ARGS).read_text(encoding="utf-8"))
        actor = args.pop("actor")
    env = dispatch.Env(Path(folder), actor)
    try:
        recursed, stop = _watch_recursion() if handing else ([True], lambda: None)
        try:
            r = dispatch.run(env, "ifc.import", {**args, "source": "s.ifc", "path": "p.dobim"})
        finally:
            stop()
        if not r["ok"]:
            return int(r["error"]["code"] == "INTERNAL")
        env.close()
        if handing:
            _leave_result(Path(folder), r["result"], recursed[0])
        env = dispatch.Env(Path(folder), "proof")   # 새로 연 상태에서 본다
        for name, args in (("model.validate", {}), ("model.hash", {}), ("ifc.export", {"path": "out.ifc"})):
            r = dispatch.run(env, name, args, project="p.dobim")
            if not r["ok"] and r["error"]["code"] == "INTERNAL":
                return 1
        return 0
    finally:
        env.close()


def _leave_result(folder: Path, result: dict, recursed: bool) -> None:
    """가져온 직후의 프로젝트 파일 사본과 응답을 남긴다. 남기지 못하면 부모가 직접 가져온다(확인 결과에는 영향 없다)."""
    try:
        shutil.copyfile(folder / "p.dobim", folder / HANDED)
        meta = {"result": result, "recursed": recursed, "source_sha256": hashlib.sha256((folder / "s.ifc").read_bytes()).hexdigest(),
                "project_sha256": hashlib.sha256((folder / HANDED).read_bytes()).hexdigest()}
        (folder / RESULT).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        pass


if __name__ == "__main__":
    sys.exit(_proof_main(sys.argv[1]))
