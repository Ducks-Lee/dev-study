"""15단계: DB 백업(pg_dump)과 다른 DB 로 복원(pg_restore). 인프라 계층(Docker 안의 PostgreSQL 명령).

    python -m deploy.backup dump                    state/backups/ 에 백업 파일을 만든다
    python -m deploy.backup restore <파일> [DB 이름]  다른 DB(기본 library_restore)로 복원하고 표마다 행 수를 맞춰 본다

- 백업은 DB 컨테이너 안에서 pg_dump -Fc(압축된 사용자 지정 형식)로 파일에 쓰고 docker compose cp 로 꺼낸다.
  화면 출력을 PowerShell 의 > 로 받으면 글자 인코딩을 바꿔 써서 바이너리 백업이 깨진다
- 복원은 지금 DB 를 덮어쓰지 않고 다른 이름의 DB 에 한다. 복원이 되는지 확인하는 연습이 목적이다(실제 장애 때도 먼저 옆에 복원해 본다)
- 백업 파일에는 회원 이메일, 비밀번호 해시, 세션이 들어 있다. state/ 는 git 에 넣지 않는다. 실제 운영이면 암호화해 다른 곳에 보관한다
"""

import sys
import time
from datetime import datetime
from pathlib import Path

from .ops import STATE_DIR, DockerOps

BACKUP_DIR = STATE_DIR / "backups"
USER = "books"


def _exec(ops: DockerOps, env: dict, *cmd: str, timeout: float = 1800):
    return ops.compose(env, "exec", "-T", "db", *cmd, timeout=timeout)


def dump(ops: DockerOps, env: dict, db: str = "library") -> tuple[Path, float, int]:
    """(파일, 걸린 초, 바이트). 걸린 초는 pg_dump 와 꺼내기를 합친 것이다."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"{db}-{datetime.now():%Y%m%d-%H%M%S}.dump"
    started = time.perf_counter()
    _exec(ops, env, "pg_dump", "-U", USER, "-d", db, "-Fc", "-f", "/tmp/backup.dump")
    ops.compose(env, "cp", "db:/tmp/backup.dump", str(target))
    _exec(ops, env, "rm", "-f", "/tmp/backup.dump")
    return target, time.perf_counter() - started, target.stat().st_size


def restore(ops: DockerOps, env: dict, path: Path, db: str = "library_restore", jobs: int = 2) -> float:
    """path 를 db 로 복원한다(있으면 지우고 새로 만든다). 걸린 초(파일 넣기 포함)."""
    if db == "library":
        raise ValueError("복원 연습은 지금 DB(library)를 덮어쓰지 않는다. 다른 이름을 준다")
    started = time.perf_counter()
    ops.compose(env, "cp", str(path), "db:/tmp/restore.dump")
    _exec(ops, env, "dropdb", "-U", USER, "--if-exists", db)
    _exec(ops, env, "createdb", "-U", USER, db)
    # --no-owner: 만든 사람(소유자) 정보를 옮기지 않는다. -j: 표와 인덱스를 나눠 동시에 넣는다
    _exec(ops, env, "pg_restore", "-U", USER, "-d", db, "--no-owner", "-j", str(jobs), "/tmp/restore.dump")
    _exec(ops, env, "rm", "-f", "/tmp/restore.dump")
    return time.perf_counter() - started


def psql(ops: DockerOps, env: dict, db: str, sql: str) -> str:
    return _exec(ops, env, "psql", "-U", USER, "-d", db, "-At", "-v", "ON_ERROR_STOP=1", "-c", sql).stdout.strip()


def table_counts(ops: DockerOps, env: dict, db: str) -> dict[str, int]:
    """표마다 행 수와 마이그레이션 번호. 원본과 복원본을 비교하는 데 쓴다."""
    tables = psql(ops, env, db, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1").splitlines()
    counts = {t: int(psql(ops, env, db, f'SELECT count(*) FROM "{t}"')) for t in tables}
    return counts


def db_size(ops: DockerOps, env: dict, db: str) -> int:
    return int(psql(ops, env, db, "SELECT pg_database_size(current_database())"))


def main() -> None:
    ops = DockerOps()
    env = ops.env_for(ops.load_state())
    if len(sys.argv) >= 2 and sys.argv[1] == "dump":
        path, seconds, size = dump(ops, env)
        print(f"백업: {path} ({size:,}바이트, {seconds:.2f}초)")
    elif len(sys.argv) >= 3 and sys.argv[1] == "restore":
        db = sys.argv[3] if len(sys.argv) >= 4 else "library_restore"
        seconds = restore(ops, env, Path(sys.argv[2]), db)
        same = table_counts(ops, env, "library") == table_counts(ops, env, db)
        print(f"복원: {db} ({seconds:.2f}초). 표마다 행 수가 지금 DB 와 {'같다' if same else '다르다(백업 뒤에 바뀐 행이 있다)'}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
