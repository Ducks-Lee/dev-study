"""15단계: DB 백업(pg_dump)과 다른 DB 로 복원(pg_restore). 인프라 계층(Docker 안의 PostgreSQL 명령).

    python -m deploy.backup dump                    state/backups/ 에 백업 파일과 검증 값 파일(.json)을 만든다
    python -m deploy.backup restore <파일> [DB 이름]  다른 DB(기본 library_restore)로 복원하고, 백업할 때 적은 행 수와 맞춰 본다.
                                                    맞지 않으면 종료 코드 1

- 백업은 DB 컨테이너 안에서 pg_dump -Fc(압축된 사용자 지정 형식)로 파일에 쓰고 docker compose cp 로 꺼낸다.
  화면 출력을 PowerShell 의 > 로 받으면 글자 인코딩을 바꿔 써서 바이너리 백업이 깨진다
- 실행마다 다른 이름을 쓴다(컨테이너 안 임시 파일, 꺼낸 파일, 복원용 임시 DB). 꺼낸 파일은 .part 로 받은 뒤 이름을 바꾼다
- 검증 값: 백업 직전과 직후에 업무 표의 행 수와 마이그레이션 번호를 읽는다. 둘이 같으면 그 사이에 쓰기가 없었으므로 백업 파일의 값과 같다.
  다르면(백업 중 쓰기) 검증 값이 없다고 적고, 복원 확인은 실패로 본다(2회차 교차검토 반영: 전에는 복원할 때의 "지금 DB" 와 비교해
  백업 뒤 정상적인 쓰기가 있으면 올바른 복원도 다르다고 나왔다)
- 복원은 지금 DB 를 덮어쓰지 않고, 임시 DB 에 복원해 확인한 뒤에만 대상 이름(library_restore)으로 바꾼다. 확인이 실패하면 임시 DB 를
  지우고 원래 있던 대상 DB 는 그대로 둔다
- 행 수 비교는 내용까지 같은지는 보지 않는다
- 백업 파일에는 회원 이메일, 비밀번호 해시, 세션이 들어 있다. state/ 는 git 에 넣지 않는다. 실제 운영이면 암호화해 다른 곳에 보관한다
"""

import json
import secrets
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .ops import STATE_DIR, DockerOps

BACKUP_DIR = STATE_DIR / "backups"
USER = "books"


@dataclass
class Dump:
    path: Path
    seconds: float
    size: int
    expected: dict | None   # {"counts": {표: 행 수}, "revision": 번호}. 백업 중 쓰기가 있었으면 None


@dataclass
class Restored:
    db: str
    seconds: float
    ok: bool
    detail: str


def _exec(ops: DockerOps, env: dict, *cmd: str, timeout: float = 1800, check: bool = True):
    return ops.compose(env, "exec", "-T", "db", *cmd, timeout=timeout, check=check)


def _run_id() -> str:
    return f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"


def psql(ops: DockerOps, env: dict, db: str, sql: str) -> str:
    return _exec(ops, env, "psql", "-U", USER, "-d", db, "-At", "-v", "ON_ERROR_STOP=1", "-c", sql).stdout.strip()


def table_counts(ops: DockerOps, env: dict, db: str) -> dict[str, int]:
    """public 스키마의 표마다 행 수(마이그레이션 번호 표 alembic_version 도 한 표로 센다)."""
    tables = psql(ops, env, db, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1").splitlines()
    return {t: int(psql(ops, env, db, f'SELECT count(*) FROM "{t}"')) for t in tables}


def revision(ops: DockerOps, env: dict, db: str) -> str:
    return psql(ops, env, db, "SELECT version_num FROM alembic_version")


def facts(ops: DockerOps, env: dict, db: str) -> dict:
    return {"counts": table_counts(ops, env, db), "revision": revision(ops, env, db)}


def db_size(ops: DockerOps, env: dict, db: str) -> int:
    return int(psql(ops, env, db, "SELECT pg_database_size(current_database())"))


def dump(ops: DockerOps, env: dict, db: str = "library") -> Dump:
    """백업 파일과 검증 값 파일을 만든다. 걸린 초는 pg_dump 와 꺼내기를 합친 것이다(검증 값 읽기는 뺀다)."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    run_id = _run_id()
    inside = f"/tmp/backup-{run_id}.dump"
    target = BACKUP_DIR / f"{db}-{run_id}.dump"
    part = target.with_suffix(".dump.part")
    before = facts(ops, env, db)
    started = time.perf_counter()
    try:
        _exec(ops, env, "pg_dump", "-U", USER, "-d", db, "-Fc", "-f", inside)
        ops.compose(env, "cp", f"db:{inside}", str(part))
    finally:
        _exec(ops, env, "rm", "-f", inside, check=False)
    seconds = time.perf_counter() - started
    part.replace(target)
    after = facts(ops, env, db)
    expected = before if before == after else None
    target.with_suffix(".json").write_text(json.dumps({"db": db, "expected": expected}, ensure_ascii=False, indent=1),
                                           encoding="utf-8")
    return Dump(target, seconds, target.stat().st_size, expected)


def expected_for(path: Path) -> dict | None:
    meta = path.with_suffix(".json")
    if not meta.exists():
        return None
    return json.loads(meta.read_text(encoding="utf-8")).get("expected")


def restore(ops: DockerOps, env: dict, path: Path, db: str = "library_restore", jobs: int = 2) -> Restored:
    """path 를 임시 DB 에 복원하고, 백업할 때 적은 행 수·마이그레이션 번호와 같으면 db 이름으로 바꾼다(있던 db 는 그때 지운다).
    걸린 초는 파일 넣기부터 복원까지(확인과 이름 바꾸기는 뺀다)."""
    if db == "library":
        raise ValueError("복원 연습은 지금 DB(library)를 덮어쓰지 않는다. 다른 이름을 준다")
    expected = expected_for(path)
    run_id = _run_id().replace("-", "_")
    temp = f"{db}_tmp_{run_id}"
    inside = f"/tmp/restore-{run_id}.dump"
    started = time.perf_counter()
    try:
        ops.compose(env, "cp", str(path), f"db:{inside}")
        _exec(ops, env, "createdb", "-U", USER, temp)
        # --no-owner: 만든 사람(소유자) 정보를 옮기지 않는다. -j: 표와 인덱스를 나눠 동시에 넣는다
        _exec(ops, env, "pg_restore", "-U", USER, "-d", temp, "--no-owner", "-j", str(jobs), inside)
        seconds = time.perf_counter() - started
        got = facts(ops, env, temp)
    except Exception as e:
        _exec(ops, env, "dropdb", "-U", USER, "--if-exists", temp, check=False)
        return Restored(db, time.perf_counter() - started, False, f"복원 실패({type(e).__name__}). 있던 {db} 는 그대로 둠")
    finally:
        _exec(ops, env, "rm", "-f", inside, check=False)
    if expected is None:
        ok, detail = False, "백업할 때의 검증 값이 없다(백업 중 쓰기가 있었거나 검증 값 파일이 없음)"
    elif got != expected:
        diff = {t: (expected["counts"].get(t), n) for t, n in got["counts"].items() if expected["counts"].get(t) != n}
        ok, detail = False, f"백업할 때와 다름: 번호 {expected['revision']}→{got['revision']}, 행 수 {diff}"
    else:
        ok, detail = True, f"표 {len(got['counts'])}개의 행 수와 마이그레이션 번호 {got['revision']} 가 백업할 때와 같다"
    if not ok:
        _exec(ops, env, "dropdb", "-U", USER, "--if-exists", temp, check=False)
        return Restored(db, seconds, False, detail + f". 있던 {db} 는 그대로 둠")
    _exec(ops, env, "dropdb", "-U", USER, "--if-exists", db)
    psql(ops, env, "postgres", f'ALTER DATABASE "{temp}" RENAME TO "{db}"')
    return Restored(db, seconds, True, detail)


def main() -> None:
    ops = DockerOps()
    env = ops.env_for(ops.load_state())
    if len(sys.argv) >= 2 and sys.argv[1] == "dump":
        d = dump(ops, env)
        note = "" if d.expected else " (백업 중 쓰기가 있어 검증 값을 적지 못함)"
        print(f"백업: {d.path} ({d.size:,}바이트, {d.seconds:.2f}초){note}")
    elif len(sys.argv) >= 3 and sys.argv[1] == "restore":
        db = sys.argv[3] if len(sys.argv) >= 4 else "library_restore"
        r = restore(ops, env, Path(sys.argv[2]), db)
        print(f"복원: {r.db} ({r.seconds:.2f}초). {r.detail}")
        sys.exit(0 if r.ok else 1)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
