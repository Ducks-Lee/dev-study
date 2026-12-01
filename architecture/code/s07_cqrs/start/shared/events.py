"""여러 모듈이 함께 쓰는 이벤트 전달 도구(이벤트 버스, Event Bus). 어느 모듈도 모른다.

같은 프로그램 안에서 함수를 바로 부르는 단순한 방식이다.
- publish()는 구독한 함수를 등록한 순서대로 하나씩 부르고, 모두 끝나야 돌아온다.
- 구독한 함수 하나가 오류를 내면 그 오류가 publish()를 부른 쪽으로 올라가고, 뒤에 등록된 함수는 불리지 않는다.
- 메시지를 저장하지 않으므로 프로그램이 꺼지면 전달하지 못한 이벤트는 사라진다.
이 한계를 넘는 방법(메시지 큐, 이벤트를 DB에 함께 저장하기)은 API 학습 14단원과 22단원에서 다룬다.
"""

from collections import defaultdict
from typing import Callable


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[type, list[Callable]] = defaultdict(list)

    def subscribe(self, event_type: type, handler: Callable) -> None:
        self._handlers[event_type].append(handler)

    def publish(self, event: object) -> None:
        # 목록을 복사해서 돈다. 처리 도중 구독이 바뀌어도 이번 전달은 영향을 받지 않는다.
        for handler in list(self._handlers[type(event)]):
            handler(event)
