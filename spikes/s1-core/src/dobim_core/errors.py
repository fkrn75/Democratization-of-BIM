# SPDX-License-Identifier: MPL-2.0
"""구조화된 오류와 CLI 종료 코드 (architecture.md 15.3, 15.5)."""
from __future__ import annotations

# 오류 코드 → 종료 코드. 표에 없는 코드를 쓰면 생성 시점에 실패한다.
EXIT_CODES: dict[str, int] = {
    "CONSTRAINT": 1,
    "DIM_CONSTRAINT": 1,    # 치수 구속(잠금·균등)을 어기는 편집이라 거절했다(W2 서른일곱 번째 PR): details.reason 이 이유(violated·overconstrained·follower_blocked 등), 아무것도 바꾸지 않았다
    "GPARAM_CYCLE": 1,      # 글로벌 매개변수의 식이 순환한다(W2 서른여덟 번째 PR, DATA-04): details.cycle 이 순환 고리, 아무것도 바꾸지 않았다
    "GPARAM_EXPR": 1,       # 글로벌 매개변수의 식 오류(문법·없는 이름·허용하지 않는 함수·0 으로 나눔 등): details.expr_code 가 식 평가기의 오류 코드
    "GPARAM_TYPE": 1,       # 글로벌 매개변수의 값·식 결과가 형식에 맞지 않는다(길이·각도·수·정수·문자·참거짓)
    "GPARAM_BOUND": 1,      # 글로벌 매개변수에 연결된 요소 매개변수를 직접 바꾸려 했다(또 이미 연결됐다): details.global·element·property
    "GPARAM_IN_USE": 1,     # 다른 글로벌 매개변수의 식이 부르거나 요소가 연결한 글로벌 매개변수를 지우려 했다
    "KEYSCHED_BOUND": 1,   # 키 일람표가 정하는 요소 속성을 직접 바꾸려 했다(W2 서른아홉 번째 PR, DOC-11): details.schedule·key·element·property, 아무것도 바꾸지 않았다
    "KEYSCHED_IN_USE": 1,  # 키를 지정한 요소가 있는 키 행·키 일람표를 지우려 했다(release: true 로 지정을 풀고 지운다)
    "PHASE_ORDER": 1,      # 철거 위상이 생성 위상보다 앞이다(W2 예순 번째 PR, VIEW-22): details.element·created·demolished, 아무것도 바꾸지 않았다
    "PHASE_UNKNOWN": 1,    # 위상 목록에 없는 위상 이름을 요소·뷰·기준에 쓰려 했다: details.phase·phases
    "PHASE_IN_USE": 1,     # 요소·뷰·새 요소 기준이 쓰는 위상(또는 표시 없는 요소가 쓰는 첫 위상)을 지우려 했다: details.created·demolished·views
    "PHASE_FILTER_UNKNOWN": 1,   # 프로젝트에 없는 위상 필터 이름을 뷰·템플릿에 쓰거나 지우려 했다(W2 일흔두 번째 PR): details.filter·filters(쓸 수 있는 이름)
    "PHASE_FILTER_IN_USE": 1,    # 뷰·뷰 템플릿이 쓰는 사용자 위상 필터를 지우려 했다(거부, 아무것도 바뀌지 않는다): details.views·templates·sample
    "DOPT_UNKNOWN": 1,     # 옵션 세트 목록에 없는 세트·옵션 이름을 요소·뷰에 쓰려 했다(W2 예순두 번째 PR, VIEW-23): details.set·option·sets·options
    "DOPT_IN_USE": 1,      # 요소·뷰·뷰 템플릿이 쓰는 옵션·세트를 지우려 했다: details.elements·views·templates·sample
    "MERGE_CONFLICT": 1,    # 병합 충돌이 남아 합치지 않았다(S8): merge.preview 의 충돌 키로 명시적으로 해결해야 한다
    "FAMILY_INVALID": 1,    # 패밀리 레시피·값이 검증을 통과하지 못했다(S4). details.issues 에 경로·이유·힌트가 있다
    "NOTHING_TO_UNDO": 1,
    "NOTHING_TO_REDO": 1,
    "FILE_EXISTS": 1,
    "FILE_LOCKED": 1,       # 다른 프로그램이 파일을 열고 있다(공유 위반·잠금 위반): 닫고 다시 시도하면 된다
    "DISK_FULL": 1,         # 디스크 공간·할당량이 모자라 쓰지 못했다: 공간을 확보하고 다시 시도하면 된다
    "IO_ERROR": 1,          # 그 밖의 파일 입출력 실패(읽기 전용, 장치 오류 등). 메시지에 운영체제 오류 번호가 있다
    "NO_PROJECT": 2,
    "USAGE": 2,
    "UNSUPPORTED": 2,
    "UNSUPPORTED_SCHEMA": 2,  # 가져오기는 IFC4 만 받는다(IFC2x3·IFC4X3 은 범위 밖, S2)
    "IMPORT_INVALID": 1,      # 읽을 수 없거나 가져올 수 없는 IFC(손상·GlobalId 중복·형식 위반)
    "ELEMENT_FROZEN": 1,      # 외래(foreign)·분리됨(detached) 요소의 형상·배치·삭제는 거절한다(ADR-0005). 속성 편집만 허용
    "UNKNOWN_COMMAND": 2,
    "SCHEMA_INVALID": 2,
    "REV_CONFLICT": 4,
    "LOCKED": 4,
    "NOT_FOUND": 5,
    "PATH_DENIED": 6,
    "CONFIRM_REQUIRED": 6,
    "CONFIRM_INVALID": 6,
    "RISK_MISMATCH": 6,
    "JOB_TIMEOUT": 7,
    "REPLAY_DIVERGED": 70,
    "ENGINE_TAINTED": 70,   # IFC 투영 복원에 실패해 로그에서 다시 만들지도 못한 상태: 쓰기·조회를 거부한다
    "INTERNAL": 70,
}

RETRYABLE = {"REV_CONFLICT", "LOCKED", "FILE_LOCKED"}


MAX_ERROR_TEXT = 400


def _clip(s: str | None) -> str | None:
    return s if s is None or len(s) <= MAX_ERROR_TEXT else s[:MAX_ERROR_TEXT - 1] + "…"


class DobimError(Exception):
    """커맨드 실패. 봉투의 error 필드로 그대로 직렬화된다."""

    def __init__(self, code: str, message: str, *, path: str | None = None,
                 hint: str | None = None, details: dict | None = None):
        super().__init__(message)
        if code not in EXIT_CODES:
            raise ValueError(f"등록되지 않은 오류 코드: {code}")
        self.code = code
        self.message = message
        self.path = path
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict:
        # 입력(커맨드 이름 등)이 메시지에 섞여도 오류 봉투가 상한 없이 커지지 않게 문자열은 길이를 제한한다
        return {
            "code": self.code,
            "message": _clip(self.message),
            "path": _clip(self.path),
            "retryable": self.code in RETRYABLE,
            "hint": _clip(self.hint),
            "details": self.details,
        }


def exit_code_of(envelope: dict) -> int:
    """봉투에서 CLI 종료 코드를 구한다. 검사 위반은 성공 봉투 + 종료 코드 3이다."""
    if envelope.get("ok"):
        result = envelope.get("result")
        return 3 if isinstance(result, dict) and result.get("violations") else 0
    return EXIT_CODES.get(envelope["error"]["code"], 70)


def internal_error(ex: BaseException) -> "DobimError":
    """예상하지 못한 예외를 INTERNAL 오류로 바꾼다. 트레이스백은 stderr 에만 남기고(표준 출력은 결과 JSON 전용),
    봉투 메시지에는 예외 종류만 넣는다: 예외 문장에 파일 경로·내부 값이 섞일 수 있다."""
    import sys
    import traceback
    traceback.print_exception(type(ex), ex, ex.__traceback__, file=sys.stderr)
    return DobimError("INTERNAL", f"내부 오류({type(ex).__name__}). 서버의 stderr 에 트레이스백이 있다")
