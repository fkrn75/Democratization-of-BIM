# SPDX-License-Identifier: MPL-2.0
"""확인 자식 프로세스의 수명과 메모리 상한(표준 라이브러리만).

Windows: 부모가 이름 있는 작업 개체(Job Object, KILL_ON_JOB_CLOSE + 프로세스 커밋 상한)를 만들고, 자식이 시작하면서 스스로 들어간다.
부모가 어떻게 끝나든(정상·예외·강제 종료) 커널이 핸들을 닫아 자식을 끝낸다. 자식의 인터프리터가 네이티브 코드에 잠겨 있어도 상관없다.
venv 의 python.exe 처럼 자식이 진짜 실행 파일을 한 번 더 띄워도, 들어가는 쪽이 그 진짜 프로세스라 빠지지 않는다.
그 밖의 운영체제: 자식이 부모 종료 신호(Linux PDEATHSIG)와 주소 공간 상한(RLIMIT_AS)을 스스로 건다."""
from __future__ import annotations

import ctypes
import os
import sys
import uuid

JOB_ENV = "DOBIM_IMPORT_PROOF_JOB"       # 자식이 들어갈 작업 개체 이름
MEMORY_ENV = "DOBIM_IMPORT_PROOF_MEMORY"  # 자식의 메모리 상한(바이트)
ORPHANED = 75                            # 들어갈 작업 개체가 없다(부모가 이미 끝났다)

_KILL_ON_CLOSE, _PROCESS_MEMORY = 0x2000, 0x100
_EXTENDED_LIMIT, _COMPLETION_PORT = 9, 7
_MSG_PROCESS_MEMORY, _MSG_JOB_MEMORY = 9, 10
_ASSIGN = 0x0001


class _Basic(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32)]


class _Extended(ctypes.Structure):
    _fields_ = [("Basic", _Basic), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _Port(ctypes.Structure):
    _fields_ = [("CompletionKey", ctypes.c_void_p), ("CompletionPort", ctypes.c_void_p)]


def _kernel():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    h = ctypes.c_void_p
    for name, res, args in (("CreateJobObjectW", h, [ctypes.c_void_p, ctypes.c_wchar_p]), ("OpenJobObjectW", h, [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]),
                            ("SetInformationJobObject", ctypes.c_int, [h, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]),
                            ("AssignProcessToJobObject", ctypes.c_int, [h, h]), ("GetCurrentProcess", h, []), ("CloseHandle", ctypes.c_int, [h]),
                            ("CreateIoCompletionPort", h, [h, h, ctypes.c_size_t, ctypes.c_uint32]),
                            ("GetQueuedCompletionStatus", ctypes.c_int, [h, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_size_t),
                                                                         ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32])):
        f = getattr(k, name)
        f.restype, f.argtypes = res, args
    return k


class Guard:
    """부모 쪽. with 블록 안에서 env() 를 자식에게 넘긴다. 블록을 나가면 남은 자식을 끝낸다. 작업 개체를 만들 수 없는 환경에서는 조용히
    아무것도 걸지 않는다(부모의 시간 제한과 자식의 자기 종료 시계는 남는다)."""

    def __init__(self, memory: int):
        self.memory, self.name, self.job, self.port = int(memory), None, None, None

    def __enter__(self):
        if sys.platform != "win32":
            return self
        k = self.k = _kernel()
        name = "Local\\dobim-proof-" + uuid.uuid4().hex
        job = k.CreateJobObjectW(None, name)
        if not job:
            return self
        info = _Extended()
        info.Basic.LimitFlags = _KILL_ON_CLOSE | _PROCESS_MEMORY
        info.ProcessMemoryLimit = self.memory
        if not k.SetInformationJobObject(job, _EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info)):
            k.CloseHandle(job)
            return self
        port = k.CreateIoCompletionPort(ctypes.c_void_p(-1), None, 0, 1)
        if port:
            link = _Port(None, port)
            k.SetInformationJobObject(job, _COMPLETION_PORT, ctypes.byref(link), ctypes.sizeof(link))
        self.name, self.job, self.port = name, job, port
        return self

    def env(self) -> dict:
        return {MEMORY_ENV: str(self.memory), **({JOB_ENV: self.name} if self.name else {})}

    def over_memory(self) -> bool:
        """자식이 메모리 상한에 걸린 적이 있는가(자식이 그 실패를 삼키고 0 으로 끝났어도 안다)."""
        if not self.port:
            return False
        code, key, extra = ctypes.c_uint32(), ctypes.c_size_t(), ctypes.c_void_p()
        hit = False
        while self.k.GetQueuedCompletionStatus(self.port, ctypes.byref(code), ctypes.byref(key), ctypes.byref(extra), 0):
            hit = hit or code.value in (_MSG_PROCESS_MEMORY, _MSG_JOB_MEMORY)
        return hit

    def __exit__(self, *exc):
        for h in (self.job, self.port):
            if h:
                self.k.CloseHandle(h)
        self.job = self.port = None
        return False


def enter() -> None:
    """자식 쪽: 부모의 작업 개체에 들어간다. 일을 시작하기 전에 부른다."""
    try:
        memory = int(os.environ.get(MEMORY_ENV, ""))
    except ValueError:
        return
    if sys.platform == "win32":
        name = os.environ.get(JOB_ENV)
        if not name:
            return
        k = _kernel()
        job = k.OpenJobObjectW(_ASSIGN, 0, name)
        if not job:
            os._exit(ORPHANED)
        # 들어가지 못해도(작업 개체 중첩을 막는 환경 등) 확인은 이어 간다. 그때는 메모리 상한과 부모 종료 때의 즉시 종료가 없고,
        # 부른 쪽이 이어서 거는 자기 종료 시계(ifc_integrity._watchdog: 부모 제한 + 60초)만 남는다
        k.AssignProcessToJobObject(job, k.GetCurrentProcess())
        k.CloseHandle(job)   # 핸들을 쥐고 있으면 부모가 끝나도 작업 개체가 닫히지 않는다
        return
    import resource
    import signal
    try:
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        ctypes.CDLL(None).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG
    except (OSError, ValueError, AttributeError):
        pass
