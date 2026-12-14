# SPDX-License-Identifier: MPL-2.0
"""패리티 시험과 예시가 공유하는 고정 id 와 기준 프로젝트 스크립트.

예시(examples)는 이 id 를 참조한다. 시험 하네스는 이 스크립트로 같은 프로젝트를 만든 뒤
예시를 CLI·MCP 양쪽에 실행하고 결과를 비교한다.
"""


def _id(prefix: str, n: int) -> str:
    return prefix + f"{n:021d}"


LV1, LV2 = _id("3", 1), _id("3", 2)
W1, W2, W3 = _id("1", 1), _id("1", 2), _id("1", 3)
D1, D2 = _id("2", 1), _id("2", 2)
SH1 = _id("9", 1)   # 시트 정의 예시용 고정 id (SCRIPT 에는 넣지 않는다)
RV1 = _id("9", 2)   # 리비전 예시용 고정 id(W1 1-B 3차, SCRIPT 에는 넣지 않는다)
LA1 = _id("9", 8)   # 법정 면적 객체 예시용 고정 id(W1 연장 ARC-36, SCRIPT 에는 넣지 않는다)
VT1 = _id("9", 3)   # 뷰 템플릿 예시용 고정 id(W1 1-C, SCRIPT 에는 넣지 않는다)
VC1 = _id("9", 4)   # 콜아웃 뷰 예시용 고정 id(W1 1-C 2차, SCRIPT 에는 넣지 않는다)
VR1, VA1, VL1 = _id("9", 5), _id("9", 6), _id("9", 7)   # 반사 천장 평면·면적 평면·범례 뷰 예시용 고정 id(W1 1-C 3차, SCRIPT 에는 넣지 않는다)
VD1 = _id("9", 9)   # 제도 뷰 예시용 고정 id(W1 연장 VIEW-07, SCRIPT 에는 넣지 않는다)
OP1 = _id("9", 21)   # 독립 개구 예시용 고정 id(W2 세 번째 PR ARC-34, SCRIPT 에는 넣지 않는다)
CW1 = _id("9", 22)   # 커튼월 예시용 고정 id(W2 네 번째 PR ARC-22, SCRIPT 에는 넣지 않는다)
WT1, WT2, SW1 = _id("9", 23), _id("9", 24), _id("9", 25)   # 벽 유형·스택 벽 예시용 고정 id(W2 일곱 번째 PR ARC-11·ARC-09, SCRIPT 에는 넣지 않는다)
RT1 = _id("9", 27)   # 지붕 유형 예시용 고정 id(W2 여덟 번째 PR, SCRIPT 에는 넣지 않는다)
RLT1 = _id("9", 35)   # 난간 유형 예시용 고정 id(W2 열세 번째 PR ARC-31, SCRIPT 에는 넣지 않는다)
BT1, BM1 = _id("9", 36), _id("9", 37)   # 보 유형·구조 보 예시용 고정 id(W2 열다섯 번째 PR STR-02, SCRIPT 에는 넣지 않는다)
BS1, BR1 = _id("9", 52), _id("9", 53)   # 보 시스템·가새 예시용 고정 id(W2 스물네 번째 PR STR-02 후속, SCRIPT 에는 넣지 않는다)
MG1, AS1 = _id("9", 31), _id("9", 32)   # 모델 그룹 배치·조립품 예시용 고정 id(W2 열한 번째 PR ARC-46·COL-11, SCRIPT 에는 넣지 않는다)
SP1 = _id("8", 1)   # 공간 예시용 고정 id (SCRIPT 에는 넣지 않는다)
SI1 = _id("a", 1)   # 대지 예시용 고정 id (SCRIPT 에는 넣지 않는다)
ST1 = _id("7", 1)   # 계단 예시용 고정 id (SCRIPT 에는 넣지 않는다)
RL1 = _id("c", 1)   # 난간 예시용 고정 id (SCRIPT 에는 넣지 않는다)
EL1 = _id("d", 1)   # 승강기 예시용 고정 id (SCRIPT 에는 넣지 않는다)
RF1 = _id("e", 1)   # 경사 지붕 예시용 고정 id (SCRIPT 에는 넣지 않는다)
SO1 = _id("f", 1)   # 일반 솔리드 예시용 고정 id (SCRIPT 에는 넣지 않는다)
S1 = _id("6", 1)   # 슬래브 예시용 고정 id (SCRIPT 에는 넣지 않는다)
A1 = _id("5", 1)   # 주석 예시용 고정 id (S5)
TG1 = _id("5", 2)   # 태그 예시용 고정 id(W2 스물여섯 번째 PR, SCRIPT 에는 넣지 않는다)
V2 = _id("4", 2)   # 단면 뷰 예시용 고정 id(높이 치수 자동 배치 예시)
DR1, DR2, DR3 = _id("b", 1), _id("b", 2), _id("b", 3)   # 2D 작도 예시용 고정 id(27단계, SCRIPT 에는 넣지 않는다)
V1 = _id("4", 1)   # 뷰 예시용 고정 id (SCRIPT 에는 넣지 않는다: 기존 기준 해시를 바꾸지 않으려고)
TR1 = _id("9", 57)   # 트러스 예시용 고정 id(W2 스물다섯 번째 PR STR-08, SCRIPT 에는 넣지 않는다)
FT1, FD1, FD2, COL1 = _id("9", 70), _id("9", 71), _id("9", 72), _id("9", 73)   # 기초 유형·독립 기초·줄 기초·호스트 기둥 예시용 고정 id(W2 스물아홉 번째 PR STR-05, SCRIPT 에는 넣지 않는다)
VX1 = _id("9", 80)   # 뷰 복제·종속 뷰 예시용 고정 id(W2 서른 번째 PR VIEW-19, SCRIPT 에는 넣지 않는다)
WSW1, WRV1 = _id("9", 74), _id("9", 75)   # 벽 스윕·리빌 예시용 고정 id(W2 서른한 번째 PR ARC-10, SCRIPT 에는 넣지 않는다)
RP1, RP2 = _id("9", 76), _id("9", 77)   # 참조 평면 예시용 고정 id(W2 서른두 번째 PR ARC-39, SCRIPT 에는 넣지 않는다)
ML1, MT1 = _id("9", 78), _id("9", 79)   # 모델 선·모델 문자 예시용 고정 id(W2 서른세 번째 PR ARC-45, SCRIPT 에는 넣지 않는다)
PD1 = _id("6", 9)   # 건물 패드 예시용 고정 id(W2 서른다섯 번째 PR ARC-42, SCRIPT 에는 넣지 않는다)
BO1, BO2 = _id("9", 81), _id("9", 82)   # 브라우저 조직 예시용 고정 id(W2 서른여섯 번째 PR VIEW-18, SCRIPT 에는 넣지 않는다)
DL1, DC1 = _id("5", 3), _id("5", 4)   # 치수 잠금 예시용 치수 id·균등 예시용 연속 치수 묶음 첫 칸 id(W2 서른일곱 번째 PR ANN-05, SCRIPT 에는 넣지 않는다)
GG1, SH2 = _id("9", 83), _id("9", 84)   # 안내 격자·둘째 시트 예시용 고정 id(W2 마흔세 번째 PR DOC-03, SCRIPT 에는 넣지 않는다)
CL1 = _id("9", 85)   # CAD 링크 예시용 고정 id(W2 마흔일곱 번째 PR IO-11, SCRIPT 에는 넣지 않는다)
SS1 = _id("9", 86)   # 실 분리선 예시용 고정 id(W2 여든한 번째 PR, SCRIPT 에는 넣지 않는다)
GUID = "5d0b1a50-0000-4a00-8000-0d0b1a5000f1"

SCRIPT: list[tuple[str, dict]] = [
    ("level.create", {"id": LV1, "name": "1F", "elevation": 0}),
    ("level.create", {"id": LV2, "name": "2F", "elevation": 3300}),
    ("wall.create", {"id": W1, "level": LV1, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}),
    ("wall.create", {"id": W2, "level": LV1, "axis": [6000, 0, 6000, 4000], "thickness": 200, "height": 3000}),
    ("wall.create", {"id": W3, "level": LV1, "axis": [6000, 4000, 0, 4000], "thickness": 200, "height": 3000}),
    ("join.set", {"a": W1, "b": W2}),
    ("door.place", {"id": D1, "host": W1, "offset": 1500, "width": 900, "height": 2100}),
    ("door.place", {"id": D2, "host": W3, "offset": 3000, "width": 1000, "height": 2100}),
    ("pset.set", {"id": D1, "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI30"}),
    ("material.set", {"id": W1, "name": "Concrete"}),
]
