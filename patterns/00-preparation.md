# 0. 준비: 인터페이스와 조합

디자인 패턴 대부분은 두 가지 생각 위에 있다. 하나는 "구현 대신 약속에 의존한다"이고, 다른 하나는 "물려받기보다 안에 넣어 쓴다"이다.

이 단원에서는 주문 완료 알림을 보내는 작은 예제로 두 가지를 직접 확인한다. 예제 코드는 `code/p00_preparation` 폴더에 있다.

예제는 실제로 이메일이나 문자를 보내지 않는다. 보낼 내용을 문자열로 돌려주기만 한다. 구조를 보는 것이 목적이기 때문이다.

## 이 단원을 마치면 답할 수 있어야 하는 질문

- 인터페이스(약속)를 먼저 정하면 무엇이 좋아지는가?
- 상속과 조합은 무엇이 다르고, 왜 조합을 더 자주 권하는가?
- 개방-폐쇄 원칙과 의존성 역전 원칙은 무슨 뜻인가?

## 한 줄 답

> (학습을 마친 뒤 내 말로 쓴다.)

## 1단계: if 문으로 짠 코드

파일: `step1_if_chain.py`

```python
def notify_order_done(method, to, order_id):
    message = f"주문 {order_id}번이 완료되었습니다."
    if method == "email":
        return f"[이메일 -> {to}] {message}"
    elif method == "sms":
        return f"[문자 -> {to}] {message}"
    else:
        raise ValueError(f"모르는 알림 방식: {method}")
```

방식이 두 개일 때는 이 코드로 충분하다. 문제는 방식이 늘어날 때다.

**직접 해 볼 것**: 카카오톡 알림을 추가해 본다. 어느 줄을 고쳐야 하는지 적는다. 기존 함수를 직접 고치는 대신 복사본(예: `step1_practice.py`)을 만들어 고치면 원래 예제와 테스트가 그대로 남는다.

## 2단계: 인터페이스(약속)를 먼저 정한다

파일: `step2_interface.py`

```python
from abc import ABC, abstractmethod

class Notifier(ABC):
    @abstractmethod
    def send(self, to: str, message: str) -> str: ...

class EmailNotifier(Notifier):
    def send(self, to, message):
        return f"[이메일 -> {to}] {message}"

def notify_order_done(notifier: Notifier, to, order_id):
    return notifier.send(to, f"주문 {order_id}번이 완료되었습니다.")
```

`Notifier`는 "알림을 보내는 클래스라면 `send()`가 반드시 있어야 한다"는 약속이다. Python에는 Java의 `interface` 문법이 없어서 추상 클래스(`ABC`)로 이 약속을 적는다.

- `@abstractmethod`가 붙은 메서드를 만들지 않은 클래스는 객체를 만들 수 없다. 메서드를 빠뜨리면 객체를 만드는 순간 오류가 난다.
- 다만 추상 클래스가 확인하는 것은 메서드 이름이 있는지뿐이다. 받는 값의 개수나 모양까지는 보지 않는다. 예를 들어 `def send(self)`처럼 만들어도 객체는 만들어지고, 호출할 때에야 오류가 난다.
- `notify_order_done()`은 이메일인지 문자인지 모른다. `send()`가 있다는 약속만 믿는다.
- 카카오톡을 추가할 때는 `KakaoNotifier` 클래스를 새로 만들기만 한다. `notify_order_done()`은 고치지 않는다.

### 개방-폐쇄 원칙

"기능을 늘리는 데는 열려 있고, 기존 코드를 고치는 데는 닫혀 있어야 한다"는 원칙이다.

1단계 코드는 방식을 추가할 때마다 기존 함수를 고쳐야 했다. 2단계 코드에서는 알림을 보내는 함수를 고치지 않고 새 클래스만 추가하면 된다.

다만 고칠 곳이 완전히 사라지지는 않는다. 새 방식을 실제로 쓰려면 "어떤 알림 객체를 넘길지 고르는 코드"는 어딘가에서 고쳐야 한다. 이 원칙은 고칠 곳을 한곳으로 모으는 것이지, 없애는 것이 아니다.

### 의존성 역전 원칙

"구체적인 클래스(`EmailNotifier`) 대신 추상(`Notifier`)에 의존하라"는 원칙이다.

2단계의 `notify_order_done()`은 `Notifier`만 안다. 그래서 어떤 알림 클래스가 새로 생겨도 영향을 받지 않는다.

"역전"이라는 말은 화살표 방향에서 나왔다. 1단계에서는 주문 쪽 코드가 이메일과 문자 처리 코드를 직접 알았다. 2단계에서는 주문 쪽 코드와 이메일 클래스가 둘 다 `Notifier`라는 약속을 바라본다. 구현(이메일 클래스)이 쓰는 쪽이 정한 약속을 따르게 된 것이다.

### 원칙을 언제 적용하는가

두 원칙 모두 "항상 지켜야 하는 규칙"이 아니다. 클래스와 파일이 늘어나는 비용이 있다.

- 방식이 앞으로도 두 개뿐이라면 1단계의 `if` 문이 더 읽기 쉽다.
- 방식이 자주 늘어나거나, 테스트에서 가짜 객체로 바꿔 끼워야 할 때 원칙을 적용할 가치가 생긴다.

이 판단을 패턴마다 연습하는 것이 이 학습의 목표다.

### 참고: Python의 덕 타이핑

Python은 사실 약속을 적지 않아도 `send()`만 있으면 그냥 동작한다. "오리처럼 걷고 오리처럼 울면 오리로 본다"는 뜻에서 덕 타이핑이라고 부른다.

그래도 약속을 적는 이유는 두 가지다. 하나는 빠뜨린 메서드를 일찍 알 수 있다는 것이고, 다른 하나는 코드를 읽는 사람이 "무엇을 만들어야 하는지" 바로 알 수 있다는 것이다. 상속 없이 약속만 적고 싶으면 `typing.Protocol`을 쓴다.

## 3단계: 상속과 조합 비교

파일: `step3_composition.py`

주문 처리 클래스에 알림 기능을 붙이는 방법은 두 가지다.

**상속**: 부모 클래스(`OrderService`)가 주문 완료 흐름을 정하고, 자식 클래스가 알림 방식(`send()`)만 채운다. 부모는 추상 클래스라서 `send()`를 채우지 않은 자식은 객체를 만들 수 없다.

```python
class EmailOrderService(OrderService):
    def send(self, to, message): ...

class SmsOrderService(OrderService):
    def send(self, to, message): ...
```

**조합**: 주문 처리 클래스 안에 알림 객체를 넣어 쓴다.

```python
class ComposedOrderService:
    def __init__(self, notifier: Notifier):
        self.notifier = notifier

    def complete(self, to, order_id):
        return self.notifier.send(to, f"주문 {order_id}번이 완료되었습니다.")
```

| 비교 | 상속 | 조합 |
|---|---|---|
| 알림 방식이 3개일 때 클래스 수 | 주문 처리 클래스 3개 | 주문 처리 클래스 1개와 알림 클래스 3개 |
| 결제 방식(2개)까지 나눌 때 | 3 x 2 = 6개로 늘어난다 | 알림 3개와 결제 2개를 따로 만들어 넣는다 |
| 실행 중에 방식 바꾸기 | 객체를 새로 만들어야 한다 | `notifier`만 바꿔 넣으면 된다 |
| 테스트용 가짜 알림 | `send()`를 가짜로 바꾼 자식 클래스를 하나 더 만들어야 한다 | 가짜 알림 객체를 만들어 바로 넣으면 된다 |

"상속보다 조합"은 상속을 쓰지 말라는 뜻이 아니다. "A는 B의 한 종류다"가 자연스러우면 상속이 맞다. "A가 B를 가지고 쓴다"에 가까우면 조합이 맞다.

## 테스트

`code/p00_preparation` 폴더에서 실행한다. 다른 폴더(예: `patterns`)에서 실행하면 테스트를 찾지 못해 0개가 실행된다.

```
python -m unittest -v
```

결과: 테스트 5개 통과.

참고로 3단계의 상속 구조(부모가 흐름을 정하고 자식이 일부 단계만 채우는 구조)는 2번째 패턴인 템플릿 메서드와 같은 모양이다.

`test_preparation.py`의 `FakeNotifier`를 보면 조합의 장점을 확인할 수 있다. 실제 알림 대신 보낸 내용을 기록만 하는 가짜 객체를 넣어서, 주문 처리가 알림을 올바르게 부르는지 검사한다.

## 직접 해 볼 것

1. 1단계 코드에 카카오톡 알림을 추가하고, 고친 줄 수를 적는다.
2. 2단계 코드에서 `send()`를 만들지 않은 클래스를 하나 만들고, 객체를 만들 때 어떤 오류가 나는지 적는다.
3. 3단계 상속 방식에 "결제 방식(카드, 계좌이체)"을 더하면 클래스가 몇 개 필요한지 직접 짜 보고 센다.
4. `FakeNotifier`를 흉내 내어, 보낸 횟수를 세는 가짜 알림을 만들고 테스트를 하나 추가한다.

## 얻는 것과 포기하는 것

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| if 문 | | | | |
| 인터페이스와 클래스 | | | | |
| 조합 | | | | |

(위 "직접 해 볼 것"을 마친 뒤 채운다.)

## 다음 단원과의 연결

3단계의 조합 예제(`ComposedOrderService`에 알림 객체를 넣어 쓰는 구조)는 다음 단원의 전략 패턴과 같은 모양이다. "방식(전략)을 약속으로 정하고, 쓰는 쪽에 바꿔 끼운다"는 생각을 기억해 둔다. 3단계의 상속 예제는 2번째 단원의 템플릿 메서드에 가깝다.

다음 단원: [1. 전략 (Strategy)](01-strategy.md)

## 아직 모르는 것

- (해결하면 지우고 위 칸에 반영한다.)

## 참고 자료

- Python 공식 문서, `abc` 모듈: https://docs.python.org/ko/3/library/abc.html
- Python 공식 문서, `typing.Protocol`: https://docs.python.org/ko/3/library/typing.html#typing.Protocol
- Python 공식 문서, `unittest`: https://docs.python.org/ko/3/library/unittest.html
