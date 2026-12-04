// 실험과 시험에서 세 저장소를 같은 방법으로 만들기 위한 묶음. 각 저장소는 자기만의 연결 묶음(기록하는 pg.Pool)을 받는다.
import type pg from "pg";
import { recordingPool, type SqlLog } from "./db.ts";
import type { LibraryRepo } from "./domain.ts";
import { DrizzleRepo } from "./repo-drizzle.ts";
import { PgRepo } from "./repo-pg.ts";
import { PrismaRepo } from "./repo-prisma.ts";

export const REPO_NAMES = ["pg", "drizzle", "prisma"] as const;
export type RepoName = (typeof REPO_NAMES)[number];

export function makeRepo(name: RepoName, poolOpts: pg.PoolConfig = {}): { repo: LibraryRepo; log: SqlLog; pool: pg.Pool } {
  const { pool, log } = recordingPool(poolOpts);
  const repo = name === "pg" ? new PgRepo(pool) : name === "drizzle" ? new DrizzleRepo(pool) : new PrismaRepo(pool);
  return { repo, log, pool };
}
