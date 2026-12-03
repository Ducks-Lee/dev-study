"""예제 데이터(인프라 계층). PostgreSQL 저장소와 메모리 저장소가 함께 쓴다.

예전에는 pg_repo.py 에 있어서, 메모리 저장소만 쓰려 해도 PostgreSQL 드라이버(psycopg)를 불러와야 했다(10단계 2회차 교차검토).
"""

# 4단계 SqliteRepository 와 같다. 저장소의 reset() 이 새로 넣는다.
INITIAL_BOOKS = [
    ("데이터 중심 애플리케이션 설계", "마틴 클레프만", "9791158391140", 2),
    ("HTTP 완벽 가이드", "데이빗 고울리 외", "9788966261208", 1),
    ("클린 아키텍처", "로버트 C. 마틴", "9788966262472", 1),
    ("오브젝트", "조영호", "9791158391409", 3),
]
# 이름, 등급, 이메일, 역할. example.com 은 예시용 도메인이다. 비밀번호는 여기 두지 않는다(reset 의 password_hashes)
INITIAL_MEMBERS = [("김민준", "regular", "minjun@example.com", "member"),
                   ("이서연", "premium", "seoyeon@example.com", "member"),
                   ("관리자", "regular", "admin@example.com", "admin")]

