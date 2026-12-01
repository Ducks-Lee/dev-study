"""구조 B(계층 구조): 표현(api, main, ../problems.py), 응용(services, auth_service, payment_service), 도메인(domain, ports, payments),
인프라(pg_repo, memory_repo, passwords, jwt_codec, payment_gateway, logging_setup). 요청 문맥(request_context)은 표현, 응용, 인프라가 함께 쓴다.

12단계: "library" 로거에 아무 일도 하지 않는 처리기(NullHandler)를 단다. 로그 설정이 없을 때 파이썬이 WARNING 이상을
화면에 그냥 찍는 기본 동작(lastResort)을 막아, 시험 출력에 로그가 쏟아지지 않게 한다. 서버는 --log-config log_config.json 으로
진짜 처리기를 단다. 그 옵션을 빼면 이 서비스의 로그는 어디에도 남지 않는다(문서 12 "로그 설정을 빠뜨리면").
"""
import logging

logging.getLogger("library").addHandler(logging.NullHandler())
