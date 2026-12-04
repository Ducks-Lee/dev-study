// 실제 PostgreSQL(nn-lab, 127.0.0.1:5590의 library_test)에 붙는 시험. node-next/lab에서 docker compose up -d --wait 뒤에 돌린다.
import assert from "node:assert/strict";
import { before, test } from "node:test";
import pg from "pg";
import { ensureTestDb, resetDb, seedRentals, TEST_URL } from "../src/db.ts";
import { barrier, sleep, type RentMode } from "../src/domain.ts";
import { PrismaRepo } from "../src/repo-prisma.ts";
import { makeRepo, REPO_NAMES, type RepoName } from "../src/repos.ts";

before(async () => {
  try {
    await ensureTestDb();
  } catch (e) {
    throw new Error(`PostgreSQL에 접속하지 못했다. node-next/lab에서 "docker compose up -d --wait"를 먼저 실행한다. (${(e as Error).message})`);
  }
});

async function sql(text: string) {
  const c = new pg.Client({ connectionString: TEST_URL });
  await c.connect();
  try {
    return await c.query(text);
  } finally {
    await c.end();
  }
}
async function state() {
  const stock = (await sql("SELECT stock FROM books WHERE id = 1")).rows[0].stock as number;
  const rentals = Number((await sql("SELECT count(*) FROM rentals WHERE book_id = 1")).rows[0].count);
  return { stock, rentals };
}

async function race(name: RepoName, mode: RentMode, requests: number, stock: number, afterRead?: () => Promise<void>) {
  await resetDb([{ title: "인기 신간", stock }]);
  const { repo } = makeRepo(name, { max: 10 });
  try {
    const rs = await Promise.all(Array.from({ length: requests }, (_, i) => repo.rent(1, `M${String(i).padStart(4, "0")}`, mode, afterRead ?? (() => sleep(5)))));
    return { rented: rs.filter((r) => r.kind === "rented").length, ...(await state()) };
  } finally {
    await repo.close();
  }
}

for (const name of REPO_NAMES) {
  for (const mode of ["for_update", "conditional"] as const) {
    test(`${name} ${mode}: 남은 3권에 동시 요청 10개면 정확히 3건만 빌리고 남은 권수는 0`, async () => {
      for (let i = 0; i < 3; i++) assert.deepEqual(await race(name, mode, 10, 3), { rented: 3, stock: 0, rentals: 3 });
    });
  }
  test(`${name} nolock: 두 요청이 모두 읽은 뒤 쓰게 순서를 고정하면 둘 다 빌린다(대여 2건, 남은 권수 0: 한쪽 갱신이 덮어써짐)`, async () => {
    // 장벽: 두 요청이 모두 남은 권수를 읽을 때까지 쓰기를 막는다. 읽기가 잠그지 않으므로 둘 다 1을 읽는다.
    assert.deepEqual(await race(name, "nolock", 2, 1, barrier(2)), { rented: 2, stock: 0, rentals: 2 });
  });
  for (const mode of ["nolock", "for_update", "conditional"] as const) {
    test(`${name} ${mode}: 남은 권수를 줄인 뒤 대여 기록 쓰기가 실패하면 둘 다 되돌아간다(남은 권수 1, 대여 0건)`, async () => {
      await resetDb([{ title: "인기 신간", stock: 1 }]);
      // 회원 번호 'FAIL'이면 INSERT가 실패하게 검사 제약조건을 건다. 실제 대여 경로(repo.rent) 안에서 실패를 일으키려는 것이다.
      await sql("ALTER TABLE rentals ADD CONSTRAINT rentals_fail_for_test CHECK (member_id <> 'FAIL')");
      const { repo, log } = makeRepo(name);
      try {
        await assert.rejects(repo.rent(1, "FAIL", mode));
      } finally {
        await repo.close();
      }
      assert.deepEqual(await state(), { stock: 1, rentals: 0 });
      assert.match(log.at(-1)!.text, /^rollback$/i);
    });
  }
  test(`${name}: 없는 책은 not_found, 남은 권수 0은 out_of_stock (세 묶는 법 모두)`, async () => {
    await resetDb([{ title: "다 나간 책", stock: 0 }]);
    const { repo } = makeRepo(name);
    try {
      for (const mode of ["nolock", "for_update", "conditional"] as const) {
        assert.equal((await repo.rent(99, "M0001", mode)).kind, "not_found", mode);
        assert.equal((await repo.rent(1, "M0001", mode)).kind, "out_of_stock", mode);
      }
    } finally {
      await repo.close();
    }
  });
  test(`${name}: 대여 20건 목록을 하나씩 읽으면 SQL 21문장, 한 번에 읽으면 ${name === "prisma" ? "2" : "1"}문장`, async () => {
    await resetDb([{ title: "가", stock: 5 }, { title: "나", stock: 5 }]);
    await seedRentals(20, 2);
    const { repo, log } = makeRepo(name);
    try {
      log.length = 0;
      const a = await repo.rentalsOneByOne();
      const oneCount = log.length;
      log.length = 0;
      const b = await repo.rentalsJoined();
      assert.equal(oneCount, 21);
      assert.equal(log.length, name === "prisma" ? 2 : 1);
      assert.deepEqual(a, b);
      assert.equal(a.length, 20);
    } finally {
      await repo.close();
    }
  });
}

test("prisma: findUnique를 Promise.all로 한꺼번에 부르면 IN 한 문장으로 묶여 2문장", async () => {
  await resetDb([{ title: "가", stock: 5 }, { title: "나", stock: 5 }]);
  await seedRentals(20, 2);
  const { repo, log } = makeRepo("prisma");
  try {
    log.length = 0;
    const rows = await (repo as PrismaRepo).rentalsFindUniqueAll();
    assert.equal(rows.length, 20);
    assert.equal(log.length, 2);
    assert.match(log[1]!.text, / IN \(/);
  } finally {
    await repo.close();
  }
});

test("실수 재현(pg): 트랜잭션 안에서 pool.query로 넣은 대여 기록은 ROLLBACK 뒤에도 남는다. 이렇게 짜면 안 된다는 것을 보이는 시험", async () => {
  await resetDb([{ title: "인기 신간", stock: 1 }]);
  const { pool } = makeRepo("pg");
  const client = await pool.connect();
  try {
    await client.query("BEGIN");
    await client.query("UPDATE books SET stock = stock - 1 WHERE id = 1");
    await pool.query("INSERT INTO rentals (book_id, member_id) VALUES (1, 'M0001')");
    await client.query("ROLLBACK");
  } finally {
    client.release();
    await pool.end();
  }
  assert.deepEqual(await state(), { stock: 1, rentals: 1 });
});
