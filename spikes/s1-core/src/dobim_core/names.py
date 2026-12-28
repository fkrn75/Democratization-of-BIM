# SPDX-License-Identifier: MPL-2.0
"""IFC 에서 읽은 이름의 정렬(W2 백열세 번째 PR). 표준 라이브러리만 쓴다: 명령 레지스트리를 읽을 때 ifcopenshell 을 끌어오지 않는다."""


def name_key(x):
    """IFC 에서 읽은 이름(속성셋·속성)의 정렬 열쇠(W2 백열세 번째 PR, baseline.md 172절). 글은 이전과 같은 순서이고, 결함 파일의 빈 이름(None)·글이 아닌 값은
    그 뒤에 온다: 그대로 정렬하면 빈 값과 글을 견줄 수 없어 INTERNAL 이었다."""
    return (0, x) if isinstance(x, str) else (1, repr(x))


def by_name(items):
    """(이름, 값) 쌍을 이름 열쇠(name_key)로 정렬한다. dict.items() 를 sorted 하던 자리에 쓴다."""
    return sorted(items, key=lambda kv: name_key(kv[0]))
