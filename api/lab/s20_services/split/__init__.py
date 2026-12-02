"""20단계: 서비스 분리 실습. 도서 대여(rental), 결제(payment), 알림(notify) 세 서비스와 그 앞의 게이트웨이.

하나로 된 앱(layered/)은 19단계까지의 것을 그대로 두고, 나눈 모습은 이 폴더에 작게 새로 만들었다(20-services.md "예제 코드의 구성").
- kernel/   여러 서비스가 함께 쓰는 작은 부품. 업무 규칙은 넣지 않는다(마감 시각, 재시도 예산, 회로 차단기, 동시 호출 상한, 내부 토큰, 요청 번호)
- payment/  결제 서비스. 자기 DB(payment)만 읽고 쓴다. 가짜 결제 대행사(fake_pg.py)를 부른다
- rental/   도서 대여 서비스. 자기 DB(rental)만 읽고 쓴다. 결제는 결제 서비스 API 로만, 알림은 RabbitMQ 메시지로만 부탁한다
- notify/   알림 서비스. 메시지를 받아 자기 DB(notify)에 남긴다(실제 메일은 보내지 않는다)
의존 방향: 각 서비스의 app.py(표현) → service.py(응용) → domain.py(도메인). 저장소와 HTTP 클라이언트(인프라)는 ports.py 의 약속을 구현한다.
한 서비스가 다른 서비스의 파이썬 모듈을 불러오는 곳은 rental/payments_local.py 하나다(함수 호출과 HTTP 호출을 비교하는 실험 1 전용).
"""

import logging as _logging

# 라이브러리처럼 빈 처리기를 달아 둔다. 서버는 basicConfig 로 처리기를 붙이고, 시험은 경고를 화면에 흘리지 않는다
for _name in ("payment", "rental", "notify"):
    _logging.getLogger(_name).addHandler(_logging.NullHandler())
