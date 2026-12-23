# SPDX-License-Identifier: MPL-2.0
"""합격 기준 4: 레지스트리의 모든 커맨드가 CLI 와 MCP 에서 같은 결과를 내는가 (패리티 C).

방법: 같은 기준 프로젝트(fixture.SCRIPT)의 복사본 두 개에 각 커맨드의 examples 를 한쪽은 CLI 서브프로세스로,
다른 쪽은 공식 SDK 클라이언트로 stdio MCP 서버에 실행한다. 결과 봉투(시각·토큰 제외)와 실행 뒤 모델 해시를 비교한다.
추가로 오류 사례(스키마·없는 대상·리비전 충돌·경로 거부·확인 토큰)도 양쪽에서 비교한다.

나눠 돌리기(W2 백세 번째 PR): `parity.py <출력> --shard i/n` 은 커맨드(이름순)와 오류 사례를 n 조각 중 i 번째(1부터)만 돈다.
예시마다 기준 프로젝트의 새 복사본에서 준비(PRE)부터 다시 하므로 조각끼리 이어 쓰는 상태가 없다. 큰 배치는 1번 조각만, 음성 대조·
위험 등급·commands.search 는 조각마다 돈다. `parity.py --merge <출력> <조각 json...>` 은 빠짐·중복 없이 덮는지 확인하고 합친다.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit  # noqa: E402
from dobim_core import fixture as F, registry  # noqa: E402
from dobim_core.errors import exit_code_of  # noqa: E402
from dobim_core.engine import Engine  # noqa: E402

SRC = str(HERE.parent / "src")
# 예시 실행 전에 필요한 준비 (양쪽에 같은 경로로 실행한다)
_EXP = ("ifc.export", {"path": "export-example.ifc"}, True)   # True = 파괴적 커맨드의 확인 토큰 2단계
_V1 = ("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200})   # S3: 뷰가 있어야 하는 예시의 준비
_A1 = ("annot.dim.create", {"id": F.A1, "view": F.V1, "a": f"wall:{F.W1}#trim.start", "b": f"wall:{F.W1}#trim.end"})   # S5: 주석이 있어야 하는 예시의 준비
_TG1 = ("annot.tag.create", {"id": F.TG1, "view": F.V1, "target": F.W1, "fields": ["name"]})   # 태그가 있어야 하는 예시의 준비(W2 스물여섯 번째 PR)
_CLB = ("clash.export", {"path": "clash-before.json", "a": {"categories": ["walls"]}, "overwrite": True}, True)   # 간섭 비교 예시의 준비: 기준 JSON 을 먼저 내보낸다(W2 스물여덟 번째 PR)
# family.set 예시는 이미 놓인 인스턴스를 고친다: 같은 id 로 family.place 예시(첫 번째)를 먼저 실행한다
_FAMILY_PRE = ("family.place", {"id": "0" * 21 + "1", "family": "door.single", "values": {"swing": "R"}, "host": F.W3, "offset": 1500})
_FTY1 = ("family.register", {"id": "0" * 21 + "2", "family": "door.single", "type_values": {"width": 1100.0}, "name": "D1100"})   # 유형 이름 바꾸기·삭제·카탈로그 내보내기 예시의 준비(W2 마흔아홉 번째 PR): 문 유형 하나
_V2 = ("view.create", {"id": F.V2, "name": "B-B 단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]})   # 높이 치수 자동 배치 예시의 준비(단면 뷰)
_S1 = ("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200})
_ST1 = ("stair.create", {"id": F.ST1, "level": F.LV1, "run": [1000, 1000, 5000, 1000], "width": 1200, "height": 3000, "risers": 18})
_W4 = ("wall.create", {"id": "1" + "0" * 20 + "4", "level": F.LV1, "axis": [0, 4000, 0, 0], "thickness": 200, "height": 3000})   # 기준 프로젝트의 열린 변을 닫아 방 하나를 만든다(space.from_walls 예시의 준비)
_SS3 = ("spacesep.create", {"id": F.SS1, "level": F.LV1, "pts": [[3000, 0], [3000, 2000], [3000, 4000]]})   # spacesep.set 예시의 준비(W2 여든한 번째 PR): 열린 변은 그대로 둔 채 레벨 위 분리선 하나. W2 여든여덟 번째 PR 에서 점 일부 편집(빼기·끼우기) 예시가 통하도록 점 셋으로 늘렸다
_RB1 = ("space.from_walls", {"level": F.LV1, "all": True})   # space.rebound 예시의 준비(W2 일흔네 번째 PR): _W4 로 닫은 벽에서 방 하나를 만든다(출처 표식이 있는 공간)
_EL1 = ("elevator.create", {"id": F.EL1, "level": F.LV1, "shaft": [4000, 500, 5800, 2300], "rise": 6000})
_S2 = ("slab.create", {"id": F.S1, "level": F.LV2, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200})   # 샤프트가 지나는 슬래브(elevator.cut_slabs 예시의 준비)
_RF1 = ("roof.create", {"id": F.RF1, "level": F.LV2, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "form": "gable", "pitch": 30, "overhang": 600})   # 경사 지붕 예시의 준비
_RL1 = ("railing.create", {"id": F.RL1, "level": F.LV1, "path": [[0, 0], [3000, 0]], "height": 1100})
_SP1 = ("space.create", {"id": F.SP1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "name": "사무실", "category": "사무실"})
_SH1 = ("sheet.define", {"id": F.SH1, "name": "A-101 1층 평면", "views": [F.V1], "paper": "A3", "project_name": "예시 프로젝트", "sheet_number": "A-101", "date": "2026-01-01"})
_CW1 = ("curtain.create", {"id": F.CW1, "level": F.LV1, "axis": [0, -2000, 6000, -2000], "height": 3000, "u_grid": {"rule": "spacing", "value": 1500}, "v_grid": {"rule": "count", "value": 2}})   # 커튼월 예시의 준비(W2 네 번째 PR, ARC-22)
_CWR = ("curtain.create", {"id": F.CW1, "level": F.LV1, "axis": [3000, -500, 3000, 4500], "height": 7000, "u_grid": {"rule": "spacing", "value": 1000}, "v_grid": {"rule": "spacing", "value": 1500}})   # 상단 붙이기 예시의 준비(W2 열 번째 PR)
_OP1 = ("opening.wall", {"id": F.OP1, "host": F.W2, "offset": 2800, "sill": 900, "width": 800, "height": 1200})   # 독립 개구 예시의 준비(W2 세 번째 PR, ARC-34)
_LA1 = ("area.define", {"id": F.LA1, "name": "발코니", "rule": "119-1-3-나", "level": F.LV1, "boundary": [[0, 4000], [6000, 4000], [6000, 5500], [0, 5500]], "contact_length": 6000})   # 법정 면적 객체 예시의 준비(ARC-36)
_MD1 = ("material.define", {"name": "Concrete"})   # 재료 외관 예시의 준비(W2 다섯 번째 PR, DATA-05)
_WT1 = ("walltype.create", {"id": F.WT1, "name": "외벽 RC", "layers": [{"material": "치장벽돌", "thickness": 90}, {"material": "철근콘크리트", "thickness": 200}],
                            "core": [1, 2], "function": "exterior"})   # 벽 유형 예시의 준비(W2 일곱 번째 PR, ARC-11)
_WT2 = ("walltype.create", {"id": F.WT2, "name": "칸막이 100", "thickness": 100})
_SW1 = ("stackwall.create", {"id": F.SW1, "level": F.LV1, "axis": [0, -3000, 6000, -3000], "height": 3000, "line": "finish_ext",
                             "segments": [{"type": F.WT1, "height": 1000}, {"type": F.WT2}]})   # 스택 벽 예시의 준비(W2 일곱 번째 PR, ARC-09)
_RFF = ("roof.create", {"id": F.RF1, "level": F.LV2, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "form": "flat", "thickness": 200})   # 평지붕 파라펫·배수 예시의 준비(W2 스물두 번째 PR)
_RFP = ("roof.parapet.set", {"id": F.RF1, "height": 900, "thickness": 200})
_RT1 = ("rooftype.create", {"id": F.RT1, "name": "처마 복합", "layers": [{"material": "방수", "thickness": 10}, {"material": "단열재", "thickness": 190}]})   # 지붕 유형 예시의 준비(W2 여덟 번째 PR)
_RLT1 = ("railtype.create", {"id": F.RLT1, "name": "발루스터 기본", "rails": [{"z": 150}], "baluster": {"spacing": 110, "w": 20, "bottom": 150}})   # 난간 유형 예시의 준비(W2 열세 번째 PR)
_BT1 = ("beamtype.create", {"id": F.BT1, "name": "G1 기본", "shape": "rect", "width": 400, "depth": 700})   # 보 유형·보 예시의 준비(W2 열다섯 번째 PR)
_BM1 = ("beam.create", {"id": F.BM1, "level": F.LV2, "type": F.BT1, "start": [0, 4000], "end": [6000, 4000]})
_BS1 = ("beamsys.create", {"id": F.BS1, "level": F.LV2, "type": F.BT1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "spacing": 1000})   # 보 시스템 예시의 준비(W2 스물네 번째 PR)
_BR1 = ("brace.create", {"id": F.BR1, "level": F.LV1, "type": F.BT1, "start": [0, 0, 0], "end": [3000, 0, 3000]})   # 가새 예시의 준비(W2 스물네 번째 PR)
_TR1 = ("truss.create", {"id": F.TR1, "level": F.LV2, "type": F.BT1, "start": [0, 0, 0], "end": [12000, 0, 0], "height": 2000, "pattern": "pratt", "panels": 4})   # 트러스 예시의 준비(W2 스물다섯 번째 PR)
_COL1 = ("family.place", {"id": F.COL1, "family": "column.section", "type_values": {"section": "round"}, "level": F.LV1, "position": [3000, 2000]})   # 독립 기초 예시의 준비: 호스트 기둥(W2 스물아홉 번째 PR)
_FT1 = ("fndtype.create", {"id": F.FT1, "name": "독립 2000", "form": "isolated", "width": 2000, "length": 2000, "thickness": 600})
_FD1 = ("foundation.isolated.create", {"id": F.FD1, "host": F.COL1, "width": 2000, "length": 2000, "thickness": 600})
_FD2 = ("foundation.strip.create", {"id": F.FD2, "host": F.W1, "width": 900, "thickness": 400})
_WSW1 = ("wall.sweep.create", {"id": F.WSW1, "host": F.W1, "face": "interior", "depth": 20, "height": 120, "use": "skirting"})   # 벽 스윕·리빌 예시의 준비(W2 서른한 번째 PR)
_WRV1 = ("wall.reveal.create", {"id": F.WRV1, "host": F.W1, "face": "exterior", "depth": 15, "height": 25, "z": 1000})
_WTS = ("walltype.sweep.set", {"type": F.WT1, "name": "걸레받이", "mode": "sweep", "face": "interior", "depth": 15, "height": 100, "use": "skirting"})
_RP1 = ("refplane.create", {"id": F.RP1, "name": "기준 A", "line": [-1000, -500, 8000, -500]})   # 참조 평면·작업 평면 예시의 준비(W2 서른두 번째 PR): 솔리드 SO1(y -900~-100)이 닿는 평면
_RP1H = ("refplane.host", {"plane": F.RP1, "ids": [F.SO1]})
_MLN1 = ("modelline.create", {"id": F.ML1, "level": F.LV1, "shape": "polyline", "pts": [[500, 500], [2500, 500], [2500, 1500]], "weight": "medium", "linetype": "dashed"})   # 모델 선·모델 문자 예시의 준비(W2 서른세 번째 PR, ARC-45)
_MTX1 = ("modeltext.create", {"id": F.MT1, "level": F.LV1, "text": "기계실", "at": [1500, 1500], "height": 300, "depth": 30, "align": "center", "material": "스테인리스"})
_SLP1 = ("slab.slope.set", {"id": F.S1, "tail": [500, 2000], "head": [5500, 2000], "slope_pct": 5})   # 경사 바닥 예시의 준비(W2 서른네 번째 PR, ARC-16): 슬래브 S1 위 경사 화살표
_PAD1 = ("pad.create", {"id": F.PD1, "level": F.LV1, "boundary": [[1000, 500], [5000, 500], [5000, 3500], [1000, 3500]], "top_offset": -300, "thickness": 300})   # 건물 패드 예시의 준비(W2 서른다섯 번째 PR, ARC-42)
_PP1 = ("param.define", {"pset": "Pset_ProjectCommon", "name": "Zone", "type": "text", "kinds": ["door", "wall"]})   # 프로젝트 매개변수 예시의 준비(DATA-03)
_SI1 = ("site.create", {"id": F.SI1, "boundary": [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]], "name": "대지"})
_SO1 = ("solid.create", {"id": F.SO1, "level": F.LV1, "category": "buttress", "form": "prism", "polygon": [[0, -900], [600, -900], [600, -100], [0, -100]], "z0": 0, "z1": 2400})   # 일반 솔리드 예시의 준비(18단계)
_SB1 = ("solid.boolean", {"id": F.SO1, "shape": {"form": "prism", "polygon": [[200, -1000], [400, -1000], [400, 0], [200, 0]], "z0": 1000, "z1": 1400}})   # 불리언 떼기 예시의 준비(W2 여섯 번째 PR)
_LB1 = ("solid.create", {"id": F.SO1, "level": F.LV1, "category": "beam", "form": "member", "start": [1000, 0, 2400], "end": [2000, 0, 2400], "section": {"shape": "rect", "width": 200, "depth": 300}})   # 벽 잘라내기 예시의 준비(23단계): W1 문 위 인방
_GR1 = ("grid.create", {"id": "g" + "0" * 21, "name": "G0", "line": [-1000, -2000, -1000, 6000]})   # 통심선 예시의 준비(19단계)
# 2D 작도 예시의 준비(27단계): 가로선 DR1, 그것을 가로지르는 세로선 DR2(자르기 경계), 그 연장 끝의 세로선 DR3(연장 경계)
_DR1 = ("draft.create", {"id": F.DR1, "view": F.V1, "shape": "line", "pts": [[0, -1500], [6000, -1500]]})
_DR2 = ("draft.create", {"id": F.DR2, "view": F.V1, "shape": "line", "pts": [[4000, -2000], [4000, -1000]]})
_DR3 = ("draft.create", {"id": F.DR3, "view": F.V1, "shape": "line", "pts": [[8000, -2000], [8000, -1000]]})
_DRL = ("draft.layer.set", {"name": "A-DRAFT"})
_RV1 = ("revision.create", {"id": F.RV1, "date": "2026-02-01", "desc": "1층 평면 문 위치 변경"})   # 리비전 예시의 준비(W1 1-B 3차)
_KN1 = ("keynote.set", {"key": "03.30.00", "text": "현장타설 콘크리트"})                           # 키노트 예시의 준비(W1 1-B 3차)
_VT1 = ("view.template.create", {"id": F.VT1, "name": "평면 1:100 기본", "scale": 100})            # 뷰 템플릿 예시의 준비(W1 1-C)
_VF1 = ("view.filter.set", {"id": F.V1, "name": "두꺼운 벽", "cats": ["wall"], "rules": [{"field": "thickness", "op": "ge", "value": "200"}], "color": "#0050c0"})
_W5 = ("wall.create", {"id": "1" + "0" * 20 + "5", "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000})   # T 조인 예시의 준비(W1 1-F 3차): W1 중간에 닿는 줄기 벽
_CL1 = ("ceiling.create", {"id": F.SO1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "height": 2400})   # 천장 고치기 예시의 준비(W1 1-F 3차)
_MG1 = ("mgroup.create", {"id": F.MG1, "ids": [F.W1, F.W2], "name": "세대 A"})   # 모델 그룹 예시의 준비(W2 열한 번째 PR, ARC-46)
_AS1 = ("assembly.create", {"id": F.AS1, "ids": [F.W1, F.D1], "name": "현관 벽체", "type": "벽체 유닛"})   # 조립품 예시의 준비(W2 열한 번째 PR, COL-11)
_CWM = ("curtain.merge", {"id": F.CW1, "keys": ["P0:0", "P1500:1500"]})   # 칸 나누기 예시의 준비(W2 열한 번째 PR)
_VX1 = ("view.duplicate", {"id": F.V1, "mode": "dependent", "crop": [-1000, -1000, 3500, 5000], "new_id": F.VX1})   # 종속 뷰 예시의 준비(W2 서른 번째 PR)
_ML1 = ("view.matchline.create", {"view": F.V1, "p1": [3000, -1000], "p2": [3000, 5000], "label": "M1"})   # 맞춤선 지우기 예시의 준비(W2 서른 번째 PR)
_BORG1 = ("browser.org.create", {"id": F.BO1, "name": "분야별", "group_by": ["discipline", "kind"]})   # 브라우저 조직 예시의 준비(W2 서른여섯 번째 PR, VIEW-18)
_DL1 = ("annot.dim.create", {"id": F.DL1, "view": F.V1, "a": f"wall:{F.W1}#axis", "b": f"wall:{F.W3}#axis"})   # 치수 잠금 예시의 준비(W2 서른일곱 번째 PR, ANN-05): 평행한 두 벽 축선 사이 4000
_GL2 = ("grid.create", {"id": "g" + "0" * 20 + "2", "name": "G2", "line": [2000, -2000, 2000, 6000]})   # 균등 예시의 준비: 통심선 G0(x=-1000)·G2(x=2000)·벽 W2 축선(x=6000)
_DC1 = ("annot.dim.chain", {"id": F.DC1, "view": F.V1, "refs": ["grid:" + "g" + "0" * 21 + "#line", "grid:" + "g" + "0" * 20 + "2#line", f"wall:{F.W2}#axis"]})
_GP1 = ("gparam.create", {"name": "FloorH", "type": "length", "value": 3000})   # 글로벌 매개변수 예시의 준비(W2 서른여덟 번째 PR, DATA-04): 길이 글로벌 하나
_GB1 = ("gparam.bind", {"name": "FloorH", "id": F.W1, "property": "height"})   # 연결 해제·목록·동기화 예시의 준비: 벽 W1 높이를 FloorH 에 연결
_KS1 = ("schedule.key.create", {"name": "실 마감", "category": "rooms", "key_field": "마감 키", "columns": [{"name": "바닥", "pset": "Pset_SpaceCoveringRequirements", "prop": "FloorCovering", "type": "text"}, {"name": "벽", "pset": "Pset_SpaceCoveringRequirements", "prop": "WallCovering", "type": "text"}], "rows": [{"key": "A", "values": {"바닥": "타일", "벽": "도장"}}]})   # 키 일람표 예시의 준비(W2 서른아홉 번째 PR, DOC-11): 실 마감 키 A 하나
_KA1 = ("schedule.key.assign", {"name": "실 마감", "ids": [F.SP1], "key": "A"})   # 키 행 고치기·목록·맞추기 예시의 준비: 실 SP1 에 키 A 지정
_DCT1 = ("dcomp.type.create", {"name": "벽돌", "items": [{"shape": "polyline", "pts": [[0, 0], [215, 0], [215, 65], [0, 65]], "closed": True},
                                                       {"shape": "line", "pts": [[0, 32.5], [215, 32.5]], "linetype": "dashed"}], "pitch": 225})   # 상세 구성요소 예시의 준비(W2 마흔 번째 PR, ANN-14): 유형 둘과 배치 하나
_DCT2 = ("dcomp.type.create", {"name": "기호", "items": [{"shape": "circle", "pts": [[0, 0]], "r": 50}]})
_DCP1 = ("dcomp.place", {"id": F.DR1, "type": "기호", "view": F.V1, "at": [0, 0]})
_VS1 = ("view.style.set", {"id": F.V1, "style": "shaded"})   # 뷰 시각 스타일 예시의 준비(W2 마흔두 번째 PR, VIS-04): 설정한 뷰의 view.style.get 과 view.export 결과를 본다
_UN1 = ("units.set", {"measure": "length", "unit": "ft", "decimals": 2, "symbol": True})   # 프로젝트 단위 예시의 준비(W2 마흔한 번째 PR, DATA-07): 설정한 뒤의 units.get 과 일람표 단위 결과를 본다
_DF1 = ("annot.dim.format.set", {"id": F.DL1, "unit": "ft-in", "denom": 8})   # 치수 형식 덮어쓰기 예시의 준비(W2 마흔네 번째 PR): 치수 DL1 이 피트-인치 1/8" 를 쓴 뒤의 annot.dim.format.get 을 본다
_CRD1 = ("coords.set", {"east": 210000000.0, "north": 450000000.0, "elevation": 35000.0, "north_angle": 12.5, "crs": "EPSG:5186"})   # 공유 좌표 예시의 준비(W2 마흔다섯 번째 PR, COL-06): 설정한 뒤의 coords.get 과 coords.transform 결과를 본다
_LL1 = ("coords.set", {"latitude": 37.5665, "longitude": 126.978})   # 프로젝트 위치 예시의 준비(W2 쉰 번째 PR): 위도·경도를 정한 뒤의 coords.get 을 본다(공유 좌표 _CRD1 위에 더한다)
_PH1 = ("phase.add", {"name": "철거"})   # 위상 예시의 준비(W2 예순 번째 PR, VIEW-22): 위상 하나를 더한 뒤의 phase.delete·phase.rename·phase.list 와 뷰 위상 설정 예시를 본다
_PH2 = ("phase.set", {"ids": [F.W2], "demolished": "철거"})   # 철거 위상이 정해진 요소 하나(phase.status 가 철거로 판정하는 요소)
_PH3 = ("phase.set", {"ids": [F.W3], "demolished": "철거"})   # 철거 위상이 정해진 호스트 벽 W3(그 벽의 문 D2 는 위상 속성이 없어 호스트의 철거 판정을 따른다: W2 예순일곱 번째 PR)
_PH5 = ("phase.set", {"ids": [F.W3], "created": "철거", "demolished": "철거"})   # 같은 위상(철거)에서 짓고 헐린 임시 벽 W3(schedule.compare by=phases 의 임시 상태 항목: W2 일흔두 번째 PR)
_PHF1 = ("phase.filter.set", {"name": "검토용", "shows": {"existing": "override", "new": "show", "demolished": "override", "temporary": "hide"}})   # 사용자 위상 필터 하나(뷰·phase.list·phase.status 예시의 준비: W2 일흔두 번째 PR)
_PHG1 = ("phase.graphic.set", {"status": "existing", "color": "#3366aa", "proj_weight": 0.25})   # 기존 상태의 위상 그래픽을 고친 프로젝트(phase.list 의 graphics 키)
_DO1 = ("dopt.set.add", {"name": "로비 배치", "options": ["A안", "B안"]})   # 디자인 옵션 예시의 준비(W2 예순두 번째 PR, VIEW-23): 옵션 세트 하나(A안·B안)
_DO2 = ("dopt.assign", {"ids": [F.W1], "set": "로비 배치", "option": "B안"})   # B안에 속한 요소 하나(벽 W1 과 호스트된 문 D1)
_DO3 = ("dopt.assign", {"ids": [F.W3], "set": "로비 배치", "option": "B안", "hosted": False})   # B안에 속한 호스트 벽 W3 하나(문 D2 는 소속이 없어 호스트의 B안 소속을 따른다: W2 예순일곱 번째 PR)
_PH4 = ("phase.set", {"ids": [F.D2], "demolished": "철거"})   # 호스트 벽 W3 와 같은 철거 위상을 자기 속성으로 가진 문 D2(phase.follow_host 가 그 속성을 지워 호스트 따르기로 바꾼다: W2 일흔 번째 PR)
_DO4 = ("dopt.assign", {"ids": [F.D2], "set": "로비 배치", "option": "B안", "hosted": False})   # 호스트 벽 W3 와 같은 B안 소속을 자기 속성으로 가진 문 D2
_CAD2 = ("cad.copy_to_view", {"id": F.CL1, "view": F.VX1})   # 겹치는 직접 링크 정리 예시의 준비(W2 예순 번째 PR): 종속 뷰 VX1 에 부모(V1)의 링크 CL1 과 같은 직접 링크를 둔다
_GG1 = ("guidegrid.create", {"id": F.GG1, "name": "A3 격자 10", "spacing": 10})   # 안내 격자 예시의 준비(W2 마흔세 번째 PR, DOC-03): 격자 하나와 그것을 지정한 시트
_GA1 = ("guidegrid.assign", {"grid": "A3 격자 10", "sheets": [F.SH1]})
_SH2 = ("sheet.define", {"id": F.SH2, "name": "A-102 1층 평면 2", "views": [F.V1], "paper": "A3", "project_name": "예시 프로젝트", "sheet_number": "A-102", "date": "2026-01-01", "viewports": [{"view": F.V1, "at": [100, 60]}]})
_GA2 = ("guidegrid.assign", {"grid": "A3 격자 10", "sheets": [F.SH1, F.SH2]})
_CAD1 = ("cad.link", {"id": F.CL1, "view": F.V1, "path": "cad-example.dxf"})   # CAD 링크 예시의 준비(W2 마흔일곱 번째 PR, IO-11): 작업 폴더의 예시 DXF(직접 만든 최소 도면)를 평면 뷰에 링크
_DRAFT_PRE = {"draft.create": [_V1], "draft.set": [_V1, _DR1], "draft.move": [_V1, _DR1], "draft.copy": [_V1, _DR1], "draft.rotate": [_V1, _DR1],
              "draft.mirror": [_V1, _DR1], "draft.delete": [_V1, _DR1], "draft.offset": [_V1, _DR1], "draft.trim": [_V1, _DR1, _DR2],
              "draft.extend": [_V1, _DR1, _DR3], "draft.group": [_V1, _DR1], "draft.list": [_V1, _DR1], "draft.layer.delete": [_DRL],
              "draft.layer.list": [_V1, _DR1, _DRL]}
PRE = {**_DRAFT_PRE, "history.redo": [("history.undo", {})], "ifc.restore": [_EXP, _EXP], "ifc.snapshots": [_EXP, _EXP],
       "rules.check": [_EXP],   # 한국 규칙 검사(④): 기준 프로젝트를 내보낸 IFC 를 검사한다
       "view.set": [_V1], "view.delete": [_V1], "view.list": [_V1], "view.linework": [_V1], "view.export": [_V1], "view.affected": [_V1],
       "view.scene": [_V1], "view.pick": [_V1], "geom.snap": [_V1],   # GUI 조회(B1): 뷰가 있어야 한다
       "annot.dim.create": [_V1], "annot.dim.chain": [_V1], "annot.tag.create": [_V1], "annot.tag.all": [_V1], "annot.rebind": [_V1, _A1], "annot.delete": [_V1, _A1],
       "annot.list": [_V1, _A1], "annot.check": [_V1, _A1], "annot.tag.set": [_V1, _TG1], "annot.tag.arrange": [_V1, _TG1], "annot.tag.sheet_check": [_V1, _TG1, _SH1], "clash.compare": [_CLB],
       "family.set": [_FAMILY_PRE], "family.set_type": [_FAMILY_PRE], "family.type.rename": [_FTY1], "family.type.delete": [_FTY1], "family.type.duplicate": [_FTY1], "family.type.set": [_FTY1], "family.catalog.export": [_FTY1], "family.type.list": [_FTY1], "join.tee": [_W5], "ceiling.set": [_CL1], "annot.dim.heights": [_V2], "slab.set": [_S1], "slab.move": [_S1], "slab.delete": [_S1], "slab.layers": [_S1],
       "stair.set": [_ST1], "stair.move": [_ST1], "stair.delete": [_ST1],
       "railing.set": [_RL1], "railing.move": [_RL1], "railing.delete": [_RL1], "railing.from_stair": [_ST1], "railing.from_slab": [_S1],
       "roof.set": [_RF1], "roof.move": [_RF1], "roof.delete": [_RF1],
       "elevator.set": [_EL1], "elevator.move": [_EL1], "elevator.delete": [_EL1], "elevator.cut_slabs": [_EL1, _S2],
       "space.set": [_SP1], "space.move": [_SP1], "space.delete": [_SP1], "space.from_walls": [_W4], "space.rebound": [_W4, _RB1], "spacesep.set": [_SS3],
       "site.set": [_SI1], "site.delete": [_SI1],
       "sheet.export": [_V1], "sheet.define": [_V1], "sheet.delete": [_V1, _SH1], "sheet.list": [_V1, _SH1], "sheet.render": [_V1, _SH1], "sheet.render_set": [_V1, _SH1],
       "view.image": [_V1], "sheet.image": [_V1, _SH1, _GG1, _GA1], "drawing.check": [_V1, _SH1],
       "solid.set": [_SO1], "solid.move": [_SO1], "solid.delete": [_SO1],
       "solid.boolean": [_SO1], "solid.boolean.remove": [_SO1, _SB1],   # 솔리드 불리언(W2 여섯 번째 PR)
       "grid.set": [_GR1], "grid.move": [_GR1], "grid.delete": [_GR1],
       "wall.attach_top": [_RF1], "wall.cut_by": [_LB1],
       "revision.set": [_RV1], "revision.issue": [_RV1], "revision.delete": [_RV1], "revision.schedule": [_V1, _SH1, _RV1],
       "keynote.delete": [_KN1], "keynote.assign": [_KN1], "keynote.legend": [_V1, _KN1],
       "view.vg.set": [_V1], "view.vg.get": [_V1], "view.filter.set": [_V1], "view.filter.delete": [_V1, _VF1],
       "view.template.set": [_VT1], "view.template.delete": [_VT1], "view.template.apply": [_V1, _VT1],
       "view.callout": [_V1], "sheet.viewport.set": [_V1, _SH1, _GG1, _GA1], "view.refs": [_V1, _SH1],
       "view.areas": [("view.area_plan", {"id": F.VA1, "name": "1F 바닥면적", "level": F.LV1, "scheme": "gross"})],
       "param.delete": [_PP1], "param.list": [_PP1],
       "material.delete": [_MD1], "material.list": [_MD1], "material.appearance": [_MD1],
       "walltype.set": [_WT1], "walltype.duplicate": [_WT1], "walltype.delete": [_WT1, ("wall.type.set", {"ids": [F.W1], "type": F.WT1})],
       "walltype.list": [_WT1], "wall.type.set": [_WT1], "wall.location": [_WT1, ("wall.type.set", {"ids": [F.W1], "type": F.WT1})],
       "stackwall.create": [_WT1, _WT2], "stackwall.set": [_WT1, _WT2, _SW1],
       "rooftype.set": [_RT1], "rooftype.duplicate": [_RT1], "rooftype.delete": [_RF1, _RT1, ("roof.type.set", {"ids": [F.RF1], "type": F.RT1})],
       "railtype.set": [_RLT1], "railtype.duplicate": [_RLT1], "railtype.delete": [_RL1, _RLT1, ("railing.type.set", {"ids": [F.RL1], "type": F.RLT1})],
       "railtype.list": [_RLT1], "railing.type.set": [_RL1, _RLT1],   # W2 열세 번째 PR
       "beamtype.set": [_BT1], "beamtype.duplicate": [_BT1], "beamtype.delete": [_BT1, _BM1], "beamtype.list": [_BT1], "beam.create": [_BT1],
       "beam.set": [_BT1, _BM1], "beam.move": [_BT1, _BM1], "beam.type.set": [_BT1, _BM1], "beam.grid": [_BT1], "beam.list": [_BT1, _BM1],   # W2 열다섯 번째 PR
       "beamsys.create": [_BT1], "beamsys.set": [_BT1, _BS1], "beamsys.move": [_BT1, _BS1], "beamsys.ungroup": [_BT1, _BS1], "beamsys.list": [_BT1, _BS1],
       "brace.create": [_BT1], "brace.set": [_BT1, _BR1],   # W2 스물네 번째 PR
       "truss.create": [_BT1], "truss.set": [_BT1, _TR1], "truss.move": [_BT1, _TR1], "truss.list": [_BT1, _TR1], "truss.ungroup": [_BT1, _TR1],   # W2 스물다섯 번째 PR
       "fndtype.set": [_FT1], "fndtype.delete": [_FT1], "fndtype.list": [_FT1], "foundation.isolated.create": [_COL1],   # W2 스물아홉 번째 PR
       "foundation.set": [_COL1, _FD1, _FD2], "foundation.move": [_COL1, _FD1], "foundation.list": [_COL1, _FD1, _FD2],
       "wall.sweep.set": [_WSW1], "wall.sweep.delete": [_WSW1], "wall.sweep.list": [_WSW1, _WRV1], "wall.reveal.set": [_WRV1], "wall.reveal.delete": [_WRV1],   # W2 서른한 번째 PR
       "walltype.sweep.set": [_WT1], "walltype.sweep.delete": [_WT1, _WTS],
       "refplane.set": [_RP1], "refplane.move": [_RP1], "refplane.delete": [_RP1], "refplane.list": [_RP1], "refplane.align": [_RP1], "refplane.host": [_RP1, _SO1], "refplane.unhost": [_SO1, _RP1, _RP1H],   # W2 서른두 번째 PR
       "workplane.set": [_V1, _RP1], "workplane.get": [_V1],
       "modelline.set": [_MLN1], "modelline.move": [_MLN1], "modelline.delete": [_MLN1], "modelline.list": [_MLN1],   # W2 서른세 번째 PR
       "modeltext.set": [_MTX1], "modeltext.move": [_MTX1], "modeltext.delete": [_MTX1], "modeltext.list": [_MTX1],
       "slab.slope.set": [_S1], "slab.slope.edge": [_S1], "slab.slope.clear": [_S1, _SLP1],   # W2 서른네 번째 PR
       "pad.set": [_PAD1], "pad.move": [_PAD1], "pad.delete": [_PAD1], "pad.list": [_PAD1],   # W2 서른다섯 번째 PR
       "rooftype.list": [_RT1], "roof.type.set": [_RF1, _RT1], "roof.layers": [_RF1], "roof.eaves.set": [_RF1], "roof.eaves": [_RF1],   # W2 여덟 번째 PR
       "roof.parapet.set": [_RFF], "roof.parapet": [_RFF, _RFP], "roof.drainage.set": [_RFF],   # W2 스물두 번째 PR: 평지붕 파라펫·배수
       "area.delete": [_LA1], "area.list": [_LA1], "area.legal": [_W4, _SI1, _LA1], "area.export": [_W4, _SI1, _LA1],
       "opening.vertical": [_S1, _RF1], "opening.delete": [_OP1], "opening.face": [_RF1], "opening.set": [_OP1],   # W2 열네 번째 PR: 지붕 원 개구·면 개구·고치기
       "opening.move": [_S1, ("opening.vertical", {"id": F.OP1, "host": F.S1, "boundary": [[1000, 1000], [2000, 1000], [2000, 2000], [1000, 2000]]})],
       **{c: [_CW1] for c in ("curtain.set", "curtain.grid", "curtain.mullion.set", "curtain.panel.set", "curtain.type.set", "curtain.move", "curtain.parts",
                                "curtain.detach", "curtain.material.set")},   # 커튼월 상단 떼기·커튼월별 재료(W2 열 번째 PR)
       "curtain.attach": [_RF1, _CWR],   # 지붕 아래를 지나는 커튼월(W2 열 번째 PR)
       "curtain.merge": [_CW1], "curtain.unmerge": [_CW1, _CWM],   # 칸 합치기(W2 열한 번째 PR)
       **{c: [_MG1] for c in ("mgroup.place", "mgroup.move", "mgroup.rotate", "mgroup.mirror", "mgroup.sync", "mgroup.exclude", "mgroup.add",
                                "mgroup.ungroup", "mgroup.list")},   # 모델 그룹(W2 열한 번째 PR)
       "assembly.set": [_AS1], "assembly.list": [_AS1],   # 조립품(W2 열한 번째 PR)
       "view.duplicate": [_V1, _A1, _CAD1],   # 뷰 복제·종속 뷰·맞춤선(W2 서른 번째 PR, VIEW-19): 원본 뷰와 상세 복제가 복사할 주석, CAD 링크(W2 쉰세 번째 PR: with_links 예시가 복사할 링크)
       "view.dependent.detach": [_V1, _A1, _CAD1, _VX1], "view.matchline.create": [_V1], "view.matchline.delete": [_V1, _ML1],
       "view.classify": [_V1], "browser.org.set": [_BORG1], "browser.org.delete": [_BORG1], "browser.org.use": [_BORG1], "browser.org.list": [_V1, _BORG1],
       "view.tree": [_V1, _BORG1], "sheet.tree": [_V1, _SH1],   # 뷰 분류·브라우저 조직·뷰 트리(W2 서른여섯 번째 PR, VIEW-18)
       "annot.dim.lock": [_V1, _DL1], "annot.dim.unlock": [_V1, _DL1, ("annot.dim.lock", {"id": F.DL1})], "annot.dim.eq.set": [_V1, _GR1, _GL2, _DC1],   # 치수 잠금·균등(W2 서른일곱 번째 PR, ANN-05)
       "constraint.list": [_V1, _DL1, ("annot.dim.lock", {"id": F.DL1})],
       "gparam.set": [_GP1], "gparam.delete": [_GP1], "gparam.bind": [_GP1], "gparam.unbind": [_GP1, _GB1], "gparam.list": [_GP1, _GB1], "gparam.sync": [_GP1, _GB1],   # 글로벌 매개변수(W2 서른여덟 번째 PR, DATA-04)
       "schedule.key.delete": [_KS1], "schedule.key.row.add": [_KS1], "schedule.key.row.set": [_KS1, _SP1, _KA1], "schedule.key.row.delete": [_KS1], "schedule.key.assign": [_SP1, _KS1],
       "schedule.key.sync": [_SP1, _KS1, _KA1], "schedule.key.list": [_SP1, _KS1, _KA1],   # 키 일람표(W2 서른아홉 번째 PR, DOC-11)
       "dcomp.type.set": [_DCT1], "dcomp.type.delete": [_DCT2], "dcomp.type.list": [_DCT1], "dcomp.type.from_draft": [_V1, _DR1],
       "dcomp.place": [_V1, _DCT1, _DCT2], "dcomp.repeat": [_V1, _DCT1, _DCT2], "dcomp.set": [_V1, _DCT1, _DCT2, _DCP1], "dcomp.list": [_V1, _DCT1, _DCT2, _DCP1],
       "dcomp.explode": [_V1, _DCT1, _DCT2, _DCP1],   # 상세 구성요소·반복 상세(W2 마흔 번째 PR, ANN-14)
       "units.get": [_UN1], "schedule.table": [_UN1, _V1, _DO1, _DO2, _PH1, _PH2], "schedule.takeoff": [_UN1, _V1, _DO1, _DO2, _PH1, _PH2],   # 프로젝트 단위·정밀도(W2 마흔한 번째 PR, DATA-07). 옵션·뷰 기준 인자 예시(W2 예순다섯 번째 PR)가 통하도록 뷰와 옵션 세트도 준비한다. 위상 인자 예시(W2 예순여섯 번째 PR)가 통하도록 위상 철거와 철거 벽도 준비한다
       "view.style.set": [_V1], "view.style.get": [_V1, _VS1],   # 뷰 시각 스타일(W2 마흔두 번째 PR, VIS-04)
       "guidegrid.set": [_GG1], "guidegrid.delete": [_V1, _SH1, _GG1, _GA1], "guidegrid.list": [_V1, _SH1, _GG1, _GA1], "guidegrid.assign": [_V1, _SH1, _GG1],
       "guidegrid.unassign": [_V1, _SH1, _GG1, _GA1], "sheet.viewport.align": [_V1, _SH1, _SH2, _GG1, _GA2],   # 시트 안내 격자·뷰포트 맞춤(W2 마흔세 번째 PR, DOC-03)
       "annot.dim.format.set": [_V1, _DL1], "annot.dim.format.get": [_V1, _DL1, _DF1],   # 치수 형식 덮어쓰기·피트-인치 분수(W2 마흔네 번째 PR, DATA-07 후속)
       "coords.get": [_CRD1, _LL1], "coords.transform": [_CRD1],   # 공유 좌표·기준점(W2 마흔다섯 번째 PR, COL-06)
       "cad.link": [_V1], "cad.reload": [_V1, _CAD1], "cad.set": [_V1, _CAD1], "cad.unlink": [_V1, _CAD1], "cad.list": [_V1, _CAD1, _VX1], "cad.explode": [_V1, _CAD1],   # DXF 가져오기·링크 CAD(W2 마흔일곱 번째 PR, IO-11)
       "phase.delete": [_PH1], "phase.move": [_PH1], "phase.rename": [_PH1], "phase.list": [_V1, _PH1, _PH2, _PHF1, _PHG1], "phase.set": [_PH1, _PH3], "phase.work.set": [_PH1], "phase.status": [_V1, _PH1, _PH2, _PH3, _PHF1, ("view.phase.set", {"id": F.V1, "phase": "철거", "filter": "검토용"})], "view.phase.set": [_V1, _PH1, _VT1, _PHF1],   # 위상 기초(W2 예순 번째 PR, VIEW-22). 사용자 위상 필터·그래픽(W2 일흔두 번째 PR): 필터가 있어야 phase.list 의 사용자 필터 키·phase.status 의 필터·view.phase.set 의 사용자 필터 예시가 통한다
       "phase.filter.set": [_PHF1],   # 사용자 필터 "검토용" 하나가 있어야 고치기·이름 바꾸기·지우기 예시가 통한다(예시마다 새 프로젝트에서 돈다)
       "dopt.list": [_DO1, _DO2], "dopt.status": [_V1, _DO1, _DO2, _DO3], "dopt.set.rename": [_DO1], "dopt.set.delete": [_DO1], "dopt.add": [_DO1], "dopt.rename": [_DO1], "dopt.main": [_DO1],
       "dopt.delete": [_DO1], "dopt.assign": [_DO1], "dopt.unassign": [_DO1, _DO2, _DO3], "view.dopt.set": [_V1, _DO1],   # 디자인 옵션 기초(W2 예순두 번째 PR, VIEW-23)
       "phase.follow_host": [_PH1, _PH3, _PH4, _DO1, _DO3, _DO4],   # 위상·옵션 일괄 호스트 따르기(W2 일흔 번째 PR): 호스트 벽 W3 와 그 문 D2 가 같은 위상(철거)·옵션(B안)을 자기 속성으로 가진다
       "dopt.work.set": [_DO1],   # 작업 옵션(W2 예순세 번째 PR): 세트 하나(A안·B안)가 있어야 set·option 예시가 통한다
       "dopt.copy": [_DO1, _DO2],   # 옵션 간 복사(W2 예순네 번째 PR): 세트 하나와 B안에 속한 벽 W1(호스트된 문 D1 포함)이 있어야 B안 -> A안 예시가 통한다
       "schedule.compare": [_DO1, _DO2, _PH1, _PH2, _PH5],   #옵션별 일람표·물량 비교(W2 예순다섯 번째 PR): 세트 하나와 B안에 속한 벽이 있어야 옵션마다 다른 숫자가 나온다. 위상별 비교(W2 예순여섯 번째 PR): 위상 철거와 철거 벽
       "clash.check": [_DO1, _DO2], "model.check": [_V1, _DO1, _DO2],   # 옵션을 아는 간섭 검사·모델 검사(W2 예순여섯 번째 PR): 세트 하나와 B안에 속한 벽이 있어야 옵션 인자 예시가 통한다. 뷰 기준 인자 예시(W2 여든일곱 번째 PR)가 통하도록 뷰도 준비한다
       "schedule.rows": [_V1, _DO1, _DO2, _PH1, _PH2], "schedule.summary": [_V1, _DO1, _DO2, _PH1, _PH2], "schedule.categories": [_V1, _DO1, _DO2, _PH1, _PH2],   # 일람표·수량의 옵션·뷰 기준 인자(같은 PR): 옵션 예시가 통하도록 세트와 뷰를 준비한다
       "cad.copy_to_view": [_V1, _V2, _CAD1],
       "cad.dedupe": [_V1, _CAD1, _VX1, _CAD2]}   # CAD 링크 배치·뷰 사이 복사(W2 쉰세 번째 PR): 복사할 링크와 복사해 둘 단면 뷰; 겹치는 직접 링크 정리(W2 예순 번째 PR)
ERROR_CASES = [
    ("없는 커맨드", "no.such.command", {}, {}),
    ("스키마 오류(타입)", "wall.move", {"id": F.W1, "dx": "abc"}, {}),
    ("스키마 오류(필수 누락)", "wall.create", {"level": F.LV1}, {}),
    ("스키마 오류(추가 필드)", "wall.move", {"id": F.W1, "dz": 1}, {}),
    ("대상 없음", "wall.move", {"id": "9" * 22, "dx": 1}, {}),
    ("제약 위반", "door.place", {"host": F.W2, "offset": 9_000_000, "width": 900}, {}),
    ("리비전 충돌", "wall.move", {"id": F.W1, "dx": 1}, {"expected_rev": 1}),
    ("경로 거부", "ifc.export", {"path": "../escape.ifc"}, {}),
    ("확인 토큰 없음", "ifc.export", {"path": "x.ifc"}, {}),
    ("확인 토큰 위조", "ifc.export", {"path": "x.ifc"}, {"confirm": "9999999999.deadbeefdeadbeefdeadbeef"}),
    ("내보내기 확장자 거부", "ifc.export", {"path": "x.txt"}, {}),
    ("내보내기 .dobim 거부", "ifc.export", {"path": "ex.dobim"}, {}),
    ("내보내기 -wal 거부", "ifc.export", {"path": "ex.dobim-wal"}, {}),
    # NaN·inf 는 표준 JSON 에 없다: 공식 SDK 클라이언트가 null 로 바꿔 보내므로 양쪽에 같은 입력(null)을 줄 수 없다.
    # 그래서 null 이 속성 삭제가 아니라 스키마 오류인지(N7)를 여기서 비교하고, SDK 로 NaN/inf 를 실제로 보내 속성이 남는지는
    # tests/test_review3.py 가 확인한다. 삭제는 별도 커맨드 pset.delete 이며 모든 커맨드의 예시로 양쪽에서 실행된다.
    ("속성값 null(삭제 표기 아님)", "pset.set", {"id": F.W1, "pset": "Pset_Z", "prop": "P", "value": None}, {}),
    ("속성값 null, 이미 있는 속성", "pset.set", {"id": F.D1, "pset": "Pset_DoorCommon", "prop": "FireRating", "value": None}, {}),
    ("속성 이름 id 거부(쓰기)", "pset.set", {"id": F.W1, "pset": "Pset_Z", "prop": "id", "value": 1}, {}),
    ("속성 이름 id 거부(삭제)", "pset.delete", {"id": F.W1, "pset": "Pset_Z", "prop": "id"}, {}),
    ("속성 삭제(있는 속성)", "pset.delete", {"id": F.D1, "pset": "Pset_DoorCommon", "prop": "FireRating"}, {}),
    ("속성 삭제(없는 속성)", "pset.delete", {"id": F.W1, "pset": "Pset_Z", "prop": "P"}, {}),
    ("속성 삭제(예약 속성셋)", "pset.delete", {"id": F.W1, "pset": "DoBIM_Intent", "prop": "Intent"}, {}),
    ("wall.set 숫자 필드 명시적 null", "wall.set", {"id": F.W1, "thickness": None, "height": 3100}, {}),
    ("door.set 숫자 필드 명시적 null", "door.set", {"id": F.D1, "width": 1000, "offset": None}, {}),
    ("wall.set 이름 명시적 null", "wall.set", {"id": F.W1, "name": None, "thickness": 250}, {}),
    ("목록 limit 최대", "element.query", {"limit": 1000}, {}),
    ("목록 이어받기 커서", "element.query", {"limit": 2, "cursor": "IjIwMDAwMDAwMDAwMDAwMDAwMDAwMDEi"}, {}),
    ("잘못된 커서", "schedule.rows", {"kind": "door", "cursor": "###"}, {}),
    ("commands.search 쪽 나누기", "commands.search", {"limit": 3}, {}),
    ("history.list 쪽 나누기", "history.list", {"limit": 3}, {}),
    ("위조 커서(음수)", "schedule.rows", {"kind": "door", "cursor": "LTE="}, {}),
    ("위조 커서(타입 불일치)", "relation.list", {"id": F.LV1, "cursor": "ImFiYyI="}, {}),
    ("위조 커서(history.list 에 문자열)", "history.list", {"cursor": "ImFiYyI="}, {}),
    ("끝을 지난 키셋 커서", "schedule.rows", {"kind": "door", "cursor": "WyJ6enp6IiwgInp6enoiLCAiOTk5OTk5OTk5OTk5OTk5OTk5OTk5OSJd"}, {}),
    ("history.affected 현재 리비전", "history.affected", {}, {}),
    ("history.affected 없는 리비전", "history.affected", {"rev": 9999}, {}),
    ("속성값 int64 초과", "pset.set", {"id": F.W1, "pset": "Pset_Z", "prop": "P", "value": 2**63}, {}),
    ("속성값 NUL", "pset.set", {"id": F.W1, "pset": "Pset_Z", "prop": "P", "value": "a\x00b"}, {}),
    ("dry-run", "wall.move", {"id": F.W1, "dx": 700}, {"dry_run": True}),
    ("되돌릴 것 없음", "history.redo", {}, {}),
    ("주석: 없는 뷰", "annot.dim.create", {"view": "9" * 22, "a": f"wall:{F.W1}#axis.start", "b": f"wall:{F.W1}#axis.end"}, {}),
    ("주석: 없는 역할", "annot.dim.create", {"view": F.V1, "a": f"wall:{F.W1}#axis.mid", "b": f"wall:{F.W1}#axis.end"}, {}),
    ("주석: 참조 문법 오류", "annot.dim.create", {"view": F.V1, "a": "wall:short#axis", "b": f"wall:{F.W1}#axis.end"}, {}),
    ("주석: 주석이 아닌 요소 삭제", "annot.delete", {"id": F.W1}, {}),
    ("벽 분할: 문을 가로지름", "wall.split", {"id": F.W1, "at": 1500}, {}),
    ("벽 분할: 끝 조각이 너무 짧음", "wall.split", {"id": F.W1, "at": 5999.5}, {}),
    ("병합 상대 파일 없음", "merge.preview", {"other": "no-such.dobim"}, {}),
    ("병합 상대 경로 거부", "merge.apply", {"other": "../escape.dobim"}, {}),
    ("병합 해결 키 잘못(무시됨)", "merge.apply", {"other": "other.dobim", "resolve": [{"key": "SAME_FIELD:x", "take": "ours"}]}, {}),
    ("병합 상대 리비전 고정 불일치", "merge.apply", {"other": "other.dobim", "other_rev": 1}, {}),
    ("병합 dry-run", "merge.apply", {"other": "other.dobim"}, {"dry_run": True}),
]


def norm(env: dict) -> dict:
    """시각·토큰처럼 호출마다 달라지는 값만 가린다."""
    env = json.loads(json.dumps(env))
    d = env.get("error", {}).get("details", {})
    if "confirm_token" in d:
        d["confirm_token"] = "<token>"
    return env


# 빈 stdout 재시도 기록: 재시도가 일어나면 원인 진단(종료코드·stderr·소요시간)을 남겨 결과 JSON 에 싣는다.
CLI_RETRIES: list[dict] = []


def run_cli(cmd, env, cwd, timeout, label) -> subprocess.CompletedProcess:
    """CLI 하위 프로세스를 실행한다. stdout 이 완전히 비면(봉투를 내기 전에 프로세스가 죽은 경우) 1회만 재시도하되,
    첫 시도의 종료코드·stderr·소요시간을 CLI_RETRIES 에 기록하고 stderr 로도 알린다(진짜 버그를 숨기지 않기 위해).
    봉투가 있거나 JSON 이 깨진 경우는 재시도하지 않는다."""
    t0 = time.monotonic()
    p = subprocess.run(cmd, capture_output=True, env=env, stdin=subprocess.DEVNULL, cwd=cwd, timeout=timeout)
    if p.stdout.strip():
        return p
    rec = {"label": label, "returncode": p.returncode, "seconds": round(time.monotonic() - t0, 2),
           "stderr_tail": p.stderr.decode("utf-8", "replace")[-600:]}
    p = subprocess.run(cmd, capture_output=True, env=env, stdin=subprocess.DEVNULL, cwd=cwd, timeout=timeout)
    rec["retry_returncode"] = p.returncode
    rec["retry_stdout_empty"] = not p.stdout.strip()
    CLI_RETRIES.append(rec)
    print(f"[parity] CLI 빈 출력 재시도: {json.dumps(rec, ensure_ascii=False)}", file=sys.stderr)
    return p


class CliSide:
    def __init__(self, ws: Path):
        self.ws = ws
        self.env = {**os.environ, "PYTHONPATH": SRC, "PYTHONUTF8": "1"}

    def call(self, name, args, project=None, expected_rev=None, dry_run=False, confirm=None) -> tuple[dict, int]:
        cmd = [sys.executable, "-m", "dobim_core", "--workspace", str(self.ws), "--actor", "cli", "run", name,
               "--json", json.dumps(args)]
        if project:
            cmd += ["-p", project]
        if expected_rev is not None:
            cmd += ["--expected-rev", str(expected_rev)]
        if dry_run:
            cmd.append("--dry-run")
        if confirm:
            cmd += ["--confirm", confirm]
        p = run_cli(cmd, self.env, self.ws, 120, name)
        out = p.stdout.decode("utf-8")
        try:
            env = json.loads(out)
        except ValueError:
            raise SystemExit(f"CLI stdout 이 JSON 이 아니다 ({name}): {out[:200]!r} / 종료코드 {p.returncode} / stderr {p.stderr.decode('utf-8', 'replace')[-600:]}")
        if len(out.strip().splitlines()) != 1:
            raise SystemExit(f"CLI stdout 이 한 줄 JSON 이 아니다 ({name})")
        return env, p.returncode


class McpSide:
    def __init__(self, ws: Path):
        from mcp import Client, StdioServerParameters
        self.ws = ws
        self.params = StdioServerParameters(
            command=sys.executable, args=["-m", "dobim_core", "--workspace", str(ws), "--actor", "cli", "mcp", "serve"],
            env={**os.environ, "PYTHONPATH": SRC, "PYTHONUTF8": "1"})
        self._Client = Client
        self.client = None

    async def __aenter__(self):
        self.cm = self._Client(self.params)
        self.client = await self.cm.__aenter__()
        return self

    async def __aexit__(self, *a):
        await self.cm.__aexit__(*a)

    async def call_batch(self, commands, project) -> tuple[dict, bool]:
        r = await self.client.call_tool("dobim_execute", {"commands": commands, "project": project})
        assert r.structured_content == json.loads(r.content[0].text), "text 와 structuredContent 가 다르다"
        return r.structured_content, bool(r.is_error)

    async def call(self, name, args, project=None, expected_rev=None, dry_run=False, confirm=None) -> tuple[dict, bool]:
        cmd = registry.load().get(name)
        risk = cmd.risk if cmd else "write"
        a = {"command": name, "args": args}
        if project:
            a["project"] = project
        if risk == "read":
            tool = "dobim_query"
        elif risk == "write":
            tool = "dobim_execute"
            if expected_rev is not None:
                a["expected_rev"] = expected_rev
            if dry_run:
                a["dry_run"] = True
        else:
            tool = "dobim_execute_destructive"
            if confirm:
                a["confirm"] = confirm
        # 위험 등급과 도구가 맞지 않는 사례(read 커맨드에 dry_run 등)는 CLI 와 같은 결과가 나도록 execute 로 보낸다
        if cmd is None or (risk == "read" and (expected_rev is not None or dry_run)):
            tool = "dobim_execute"
            a.pop("project", None) if cmd is None else None
            if expected_rev is not None:
                a["expected_rev"] = expected_rev
            if dry_run:
                a["dry_run"] = True
        r = await self.client.call_tool(tool, a)
        env = r.structured_content
        text_env = json.loads(r.content[0].text)
        assert env == text_env, "text 와 structuredContent 가 다르다"
        return env, bool(r.is_error)


def _two_step(call, name, args, project, **kw):
    """파괴적 커맨드: 1회차는 확인 토큰을 받고 2회차에 실행."""
    first = call(name, args, project=project, **kw)
    return first


def shard_plan(names: list, errors: int, shard: tuple | None) -> tuple[list, list, bool]:
    """조각이 맡는 (커맨드 이름, 오류 사례 번호, 큰 배치 여부). shard = (i, n), i 는 1부터. None 이면 전부."""
    names = sorted(names)
    if shard is None:
        return names, list(range(errors)), True
    i, n = shard
    if not 1 <= i <= n:
        raise ValueError(f"조각 번호는 1~{n} 이다: {i}")
    return names[i - 1::n], list(range(errors))[i - 1::n], i == 1


def merge_shards(outs: list, names: list, errors: int) -> dict:
    """조각 결과(run_parity 가 돌려준 것)를 한 번에 돈 것과 같은 꼴로 합친다. 빠짐·중복·조각별 실패는 mismatches 에 적고 pass 를 끈다."""
    names = sorted(names)
    problems: list = []
    outs = sorted(outs, key=lambda o: int(o["shard"].split("/")[0]))
    want = len(outs) and int(outs[0]["shard"].split("/")[1])
    if [o["shard"] for o in outs] != [f"{i}/{want}" for i in range(1, want + 1)]:
        problems.append(f"조각이 빠졌거나 겹친다: {[o['shard'] for o in outs]}")
    got = sorted(c for o in outs for c in o["assigned_commands"])
    if got != names:
        problems.append(f"커맨드를 빠짐·중복 없이 덮지 않는다: 빠짐 {sorted(set(names) - set(got))[:5]}, 겹침 {sorted({c for c in got if got.count(c) > 1})[:5]}")
    if sorted(k for o in outs for k in o["assigned_error_cases"]) != list(range(errors)):
        problems.append("오류 사례를 빠짐·중복 없이 덮지 않는다")
    if sum(1 for o in outs if o["big_batch"]) != 1:
        problems.append("큰 배치를 정확히 한 조각이 돌지 않았다")
    for o in outs:
        for key in ("negative_control_detects_divergence", "describe_parity_all_commands", "search_parity", "risk_gating_enforced", "pass"):
            if o[key] is not True:
                problems.append(f"조각 {o['shard']}: {key} = {o[key]}")
        for key in ("commands_in_registry", "mcp_tools", "fixture_hashes"):
            if o[key] != outs[0][key]:
                problems.append(f"조각 {o['shard']}: {key} 가 다른 조각과 다르다")
    order = {f"ex-{n.replace('.', '_')}": k for k, n in enumerate(names)}

    def place(rec):
        head, _, num = rec["label"].rpartition("-")
        if rec["label"].startswith("ex-"):
            return 0, order.get(head, len(order)), int(num)
        return (1, int(num), 0) if rec["label"].startswith("err-") else (2, 0, 0)

    results = sorted((r for o in outs for r in o["results"]), key=place)
    executed = {r["command"] for r in results if r["label"].startswith("ex-")}
    first = outs[0] if outs else {}
    mismatches = [m for o in outs for m in o["mismatches"]] + problems
    out = {"negative_control_detects_divergence": all(o["negative_control_detects_divergence"] for o in outs),
           "commands_in_registry": len(names), "commands_executed_with_examples": len(executed),
           "coverage_percent": round(100 * len(executed) / len(names), 1),
           "example_runs": sum(1 for r in results if r["label"].startswith("ex-")),
           "error_case_runs": sum(1 for r in results if r["label"].startswith("err-")),
           "mcp_tools": first.get("mcp_tools", []), "describe_parity_all_commands": all(o["describe_parity_all_commands"] for o in outs),
           "search_parity": all(o["search_parity"] for o in outs), "risk_gating_enforced": all(o["risk_gating_enforced"] for o in outs),
           "mismatches": mismatches, "cli_empty_output_retries": [r for o in outs for r in o["cli_empty_output_retries"]],
           "parity_C_percent": 0.0, "results": results, "fixture_hashes": first.get("fixture_hashes")}
    good = sum(1 for r in results if r["same_envelope"] and r["exit_code_matches_envelope"] and r["state_hash_equal"])
    out["parity_C_percent"] = round(100 * good / len(results), 1) if results else 0.0
    out["pass"] = bool(outs) and not mismatches and out["coverage_percent"] == 100.0
    return out


async def run_parity(work: Path | None = None, shard: tuple | None = None) -> dict:
    work = Path(work or tempfile.mkdtemp(prefix="dobim-parity-"))
    wa, wb = work / "cli", work / "mcp"
    for w in (wa, wb):
        shutil.rmtree(w, ignore_errors=True)
        w.mkdir(parents=True)
    base = work / "fixture.dobim"
    base.unlink(missing_ok=True)
    s = kit.Session(base)
    for name, args in F.SCRIPT:
        assert s.run(name, args)["ok"]
    base_hashes = s.eng.hashes()
    s.eng.ifc.write(str(work / "import-example.ifc"))   # ifc.import 예시의 입력(기준 프로젝트를 내보낸 IFC): 양쪽 작업 폴더에 같은 파일을 둔다
    s.close()
    # ifc.import 의 IFC4X3_ADD2 예시 입력(W2 쉰아홉 번째 PR): 같은 IFC 를 ifcopenshell 이전기로 IFC4X3_ADD2 로 올린 것. 양쪽 작업 폴더에 같은 파일을 둔다
    import contextlib
    import io as _io

    import ifcopenshell
    import ifcopenshell.util.schema as _US
    f4 = ifcopenshell.open(str(work / "import-example.ifc"))
    f43 = ifcopenshell.file(schema="IFC4X3_ADD2")
    mig = _US.Migrator()
    mig.preprocess(f4, f43)
    with contextlib.redirect_stdout(_io.StringIO()):
        for ent in f4:
            mig.migrate(ent, f43)
    f43.write(str(work / "import-example-x3.ifc"))
    # 병합 예시(S8)의 상대 프로젝트: 기준 프로젝트에서 갈라져 몇 가지 바꾼 복사본. 양쪽 작업 폴더에 같은 파일을 둔다(읽기 전용으로만 쓰인다)
    other_src = work / "other_src.dobim"
    other_src.unlink(missing_ok=True)
    shutil.copy(base, other_src)
    so = kit.Session(other_src, "other", create=False)
    for name, args in (("wall.set", {"id": F.W2, "name": "병합 예시 벽"}), ("pset.set", {"id": F.D2, "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI60"})):
        assert so.run(name, args)["ok"]
    so.close()
    for w in (wa, wb):
        shutil.copy(other_src, w / "other.dobim")
    for w in (wa, wb):
        shutil.copy(work / "import-example.ifc", w / "import-example.ifc")
        shutil.copy(work / "import-example-x3.ifc", w / "import-example-x3.ifc")
    from dobim_core import commands_cad
    for w in (wa, wb):   # cad.link 예시(W2 마흔일곱 번째 PR, IO-11)의 입력: 직접 만든 최소 DXF(층 WALL 의 선 하나). 양쪽 작업 폴더에 같은 바이트로 둔다
        (w / "cad-example.dxf").write_bytes(commands_cad.EXAMPLE_DXF.encode("utf-8"))
    # family.load_dir 예시(W1 1-F 5차)의 사용자 레시피 폴더: 같은 id 의 version 1·2 와 잘못된 파일 하나. 양쪽 작업 폴더에 같은 파일을 둔다
    from dobim_core.family import library
    for w in (wa, wb):
        uf = w / "user-families"
        uf.mkdir(exist_ok=True)
        for v in (1, 2):
            rec = dict(library.load("chair.basic"), id="user.stool", version=v, name=f"스툴 v{v}")
            (uf / f"stool-v{v}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        (uf / "broken.json").write_text("{not json", encoding="utf-8")
    cli = CliSide(wa)
    results, mismatches = [], []
    cmds = registry.load()
    mine, error_numbers, with_big = shard_plan(list(cmds), len(ERROR_CASES), shard)

    async with McpSide(wb) as mcp:
        tools = await mcp.client.list_tools()
        tool_names = sorted(t.name for t in tools.tools)

        async def both(name, args, label, use_pre=False, **kw):
            """같은 입력을 CLI 와 MCP 에 한 번씩 실행하고 비교한다."""
            needs = name in cmds and cmds[name].needs_project
            pa = pb = None
            if needs:
                pa, pb = f"{label}.dobim", f"{label}.dobim"
                shutil.copy(base, wa / pa)
                shutil.copy(base, wb / pb)
                for pre in (PRE.get(name, []) if use_pre else []):
                    pre_name, pre_args = pre[0], pre[1]
                    e1, _ = cli.call(pre_name, pre_args, project=pa)
                    e2, _ = await mcp.call(pre_name, pre_args, project=pb)
                    if len(pre) > 2:
                        e1, _ = cli.call(pre_name, pre_args, project=pa, confirm=e1["error"]["details"]["confirm_token"])
                        e2, _ = await mcp.call(pre_name, pre_args, project=pb, confirm=e2["error"]["details"]["confirm_token"])
                    assert norm(e1) == norm(e2) and e1["ok"], (pre_name, e1, e2)
            e1, code = cli.call(name, args, project=pa, **kw)
            e2, is_err = await mcp.call(name, args, project=pb, **kw)
            # 파괴적 커맨드는 1회차 응답의 토큰으로 2회차를 실행한다
            second = None
            if name in cmds and cmds[name].risk == "destructive" and not e1["ok"] and e1["error"]["code"] == "CONFIRM_REQUIRED" \
                    and kw.get("confirm") is None:
                t1 = e1["error"]["details"]["confirm_token"]
                t2 = e2["error"]["details"]["confirm_token"]
                f1, code2 = cli.call(name, args, project=pa, confirm=t1)
                f2, is_err2 = await mcp.call(name, args, project=pb, confirm=t2)
                second = {"cli": norm(f1), "mcp": norm(f2), "cli_exit": code2, "mcp_is_error": is_err2,
                          "both_ok": f1["ok"] and f2["ok"]}
                if norm(f1) != norm(f2) or code2 != exit_code_of(f1) or is_err2 != (not f2["ok"]):
                    mismatches.append(f"{label}: 2회차 불일치")
            same = norm(e1) == norm(e2)
            code_ok = code == exit_code_of(e1) and is_err == (not e2["ok"])
            h1 = h2 = None
            if needs:
                x1, _ = cli.call("model.hash", {}, project=pa)
                x2, _ = await mcp.call("model.hash", {}, project=pb)
                h1, h2 = x1["result"], x2["result"]
            rec = {"label": label, "command": name, "same_envelope": same, "exit_code": code, "exit_code_matches_envelope": code_ok,
                   "ok": e1["ok"], "state_hash_equal": h1 == h2, "second_step": second}
            results.append(rec)
            if not (same and code_ok and h1 == h2):
                mismatches.append(f"{label}: 봉투 {same}, 종료코드 {code_ok}, 해시 {h1 == h2}\n  CLI={json.dumps(norm(e1), ensure_ascii=False)[:400]}\n  MCP={json.dumps(norm(e2), ensure_ascii=False)[:400]}")
            return e1, e2

        # 1) 모든 커맨드의 모든 예시
        executed = set()
        for name in mine:
            for i, ex in enumerate(cmds[name].examples):
                await both(name, ex, f"ex-{name.replace('.', '_')}-{i}", use_pre=True)
                executed.add(name)
        # 2) 스키마 설명 패리티: 모든 커맨드
        for name in mine:
            e1, _ = cli.call("commands.describe", {"name": name})
            e2, _ = await mcp.call("commands.describe", {"name": name})
            if norm(e1) != norm(e2):
                mismatches.append(f"describe {name} 불일치")
            for sec in (e1.get("result") or {}).get("split", {}).get("sections", []):   # 나눈 부분(큰 스키마)도 양쪽이 같아야 한다
                s1, _ = cli.call("commands.describe", {"name": name, "section": sec})
                s2, _ = await mcp.call("commands.describe", {"name": name, "section": sec})
                if norm(s1) != norm(s2) or not s1["ok"]:
                    mismatches.append(f"describe {name} {sec} 불일치")
        # commands.search 는 응답 상한(6,000B) 때문에 한 쪽에 일부만 돌려준다: 커맨드가 늘면 첫 쪽만으로는 레지스트리 전체와 비교할 수 없다.
        # 양쪽(CLI·MCP)을 쪽 번호표(next_cursor)로 끝까지 넘기며 모아서, 쪽마다 봉투가 같고 모은 이름이 레지스트리와 같은지 본다.
        pages, search_same = 0, True
        names1, names2 = [], []
        cur1 = cur2 = None
        while True:
            args1 = {"query": "", **({"cursor": cur1} if cur1 else {})}
            args2 = {"query": "", **({"cursor": cur2} if cur2 else {})}
            e1, _ = cli.call("commands.search", args1)
            e2, _ = await mcp.call("commands.search", args2)
            pages += 1
            search_same = search_same and norm(e1) == norm(e2) and e1["ok"] and e2["ok"]
            names1 += [i["name"] for i in e1["result"]["items"]]
            names2 += [i["name"] for i in e2["result"]["items"]]
            cur1, cur2 = e1["page"]["next_cursor"], e2["page"]["next_cursor"]
            if cur1 != cur2 or not cur1:
                search_same = search_same and cur1 == cur2
                break
            if pages > 100:
                search_same = False
                break
        search_same = search_same and sorted(names1) == sorted(cmds) and sorted(names2) == sorted(cmds) and len(names1) == len(set(names1))
        if not search_same:
            mismatches.append(f"commands.search 불일치(쪽 {pages}, 모은 이름 {len(names1)}/{len(cmds)})")
        # 3) 오류 사례
        for i in error_numbers:
            label, name, args, kw = ERROR_CASES[i]
            await both(name, args, f"err-{i}", **kw)
        # 3b) 큰 배치(응답 상한으로 affected·results 가 잘림): CLI script --atomic 과 MCP commands 가 같은 봉투여야 한다
        if with_big:
            big = [{"command": "wall.create", "args": {"id": "1" + f"{i + 100:021d}", "level": F.LV1, "axis": [0, 10000 + i * 10, 6000, 10000 + i * 10]}}
                   for i in range(300)]
            for w in (wa, wb):
                shutil.copy(base, w / "bigbatch.dobim")
            (wa / "_big.jsonl").write_text(chr(10).join(json.dumps(c) for c in big), encoding="utf-8")
            pr = run_cli([sys.executable, "-m", "dobim_core", "--workspace", str(wa), "--actor", "cli", "script", str(wa / "_big.jsonl"),
                          "-p", "bigbatch.dobim", "--atomic"], cli.env, wa, 300, "big-batch")
            e1 = json.loads(pr.stdout.decode("utf-8"))
            e2, _ = await mcp.call_batch(big, "bigbatch.dobim")
            h1, _ = cli.call("model.hash", {}, project="bigbatch.dobim")
            h2, _ = await mcp.call("model.hash", {}, project="bigbatch.dobim")
            big_ok = (norm(e1) == norm(e2) and e1["ok"] and e1["affected"]["truncated"] is True and e1["affected"]["counts"]["created"] == 300
                      and h1["result"] == h2["result"])
            if not big_ok:
                mismatches.append(f"큰 배치 불일치: 봉투 {norm(e1) == norm(e2)}, truncated {e1.get('affected', {}).get('truncated')}, 해시 {h1['result'] == h2['result']}")
            results.append({"label": "big-batch", "command": "batch(wall.create x300)", "same_envelope": norm(e1) == norm(e2), "exit_code": pr.returncode,
                            "exit_code_matches_envelope": pr.returncode == exit_code_of(e1), "ok": e1["ok"], "state_hash_equal": h1["result"] == h2["result"],
                            "second_step": None})
        # 4) 위험 등급 도구 불일치는 양쪽에서 거부되어야 한다
        r = await mcp.client.call_tool("dobim_query", {"command": "wall.move", "args": {"id": F.W1}, "project": "x"})
        risk_ok = r.is_error and r.structured_content["error"]["code"] == "RISK_MISMATCH"
        r = await mcp.client.call_tool("dobim_execute", {"command": "ifc.export", "args": {"path": "a.ifc"}, "project": "x"})
        risk_ok = risk_ok and r.is_error and r.structured_content["error"]["code"] == "RISK_MISMATCH"

    # 음성 대조: MCP 쪽 프로젝트만 몰래 바꾸면 하네스가 불일치를 잡아내야 한다(하네스 자체의 증명)
    async with McpSide(wb) as mcp2:
        shutil.copy(base, wa / "ctl.dobim")
        shutil.copy(base, wb / "ctl.dobim")
        await mcp2.call("wall.move", {"id": F.W1, "dx": 1}, project="ctl.dobim")
        x1, _ = cli.call("model.hash", {}, project="ctl.dobim")
        x2, _ = await mcp2.call("model.hash", {}, project="ctl.dobim")
        control_detected = x1["result"] != x2["result"]
        y1, _ = cli.call("project.info", {}, project="ctl.dobim")
        y2, _ = await mcp2.call("project.info", {}, project="ctl.dobim")
        control_detected = control_detected and norm(y1) != norm(y2)

    out = {"negative_control_detects_divergence": control_detected, "commands_in_registry": len(cmds), "commands_executed_with_examples": len(executed),
           "coverage_percent": round(100 * len(executed) / len(mine), 1),
           "example_runs": sum(1 for r in results if r["label"].startswith("ex-")),
           "error_case_runs": sum(1 for r in results if r["label"].startswith("err-")),
           "mcp_tools": tool_names, "describe_parity_all_commands": not any("describe" in m for m in mismatches),
           "search_parity": search_same, "risk_gating_enforced": bool(risk_ok),
           "mismatches": mismatches, "cli_empty_output_retries": CLI_RETRIES, "parity_C_percent": 0.0, "results": results, "fixture_hashes": base_hashes}
    good = sum(1 for r in results if r["same_envelope"] and r["exit_code_matches_envelope"] and r["state_hash_equal"])
    out["parity_C_percent"] = round(100 * good / len(results), 1)
    out["pass"] = control_detected and (not mismatches) and out["coverage_percent"] == 100.0 and bool(risk_ok) and len(tool_names) == 8
    if shard is not None:
        out.update(shard=f"{shard[0]}/{shard[1]}", assigned_commands=mine, assigned_error_cases=error_numbers, big_batch=with_big)
    return out


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["--merge"]:
        out_path = argv[1]
        outs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in argv[2:]]
        res = merge_shards(outs, list(registry.load()), len(ERROR_CASES))
    else:
        shard = None
        if "--shard" in argv:
            k = argv.index("--shard")
            shard = tuple(int(x) for x in argv[k + 1].split("/"))
            del argv[k:k + 2]
        out_path = argv[0] if argv else None
        res = asyncio.run(run_parity(shard=shard))
    text = json.dumps(res, ensure_ascii=False, indent=2)
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text(text, encoding="utf-8")
    hidden = ("results", "assigned_commands", "assigned_error_cases")
    print(text if not res["pass"] else json.dumps({k: v for k, v in res.items() if k not in hidden}, ensure_ascii=False, indent=2))
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
