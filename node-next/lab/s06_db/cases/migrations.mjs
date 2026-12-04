// 실험 4. Prisma Migrate와 drizzle-kit이 만드는 마이그레이션 파일의 모양과, 기록하는 표.
// 이 폴더 안의 .mig-tmp/에서 돌리고 끝나면 지운다(node_modules를 찾으려면 이 폴더 아래여야 한다).
// DB는 실험 전용 nn_mig_prisma, nn_mig_drizzle을 새로 만들고 끝나면 지운다.
// 출력: 마지막 줄에 JSON 한 줄.
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import pg from "pg";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate as drizzleMigrate } from "drizzle-orm/node-postgres/migrator";

const here = join(import.meta.dirname, "..");
const tmp = join(here, ".mig-tmp");
const BASE = process.env.NN_PG_BASE ?? "postgresql://nn:study@127.0.0.1:5590";
// .cmd 파일을 거치지 않고 CLI의 JavaScript 파일을 node로 바로 실행한다(셸을 쓰지 않으려고).
const CLI = { prisma: join(here, "node_modules", "prisma", "build", "index.js"), "drizzle-kit": join(here, "node_modules", "drizzle-kit", "bin.cjs") };
const env = { ...process.env, CHECKPOINT_DISABLE: "1", PRISMA_HIDE_UPDATE_MESSAGE: "1" };

async function admin(sql) {
  const c = new pg.Client({ connectionString: `${BASE}/library` });
  await c.connect();
  try {
    return await c.query(sql);
  } finally {
    await c.end();
  }
}
async function onDb(db, sql) {
  const c = new pg.Client({ connectionString: `${BASE}/${db}` });
  await c.connect();
  try {
    return await c.query(sql);
  } finally {
    await c.end();
  }
}
function run(cwd, cli, args, extraEnv = {}) {
  const r = spawnSync(process.execPath, [CLI[cli], ...args], { cwd, env: { ...env, ...extraEnv }, encoding: "utf8", timeout: 180_000 });
  if (r.error) throw new Error(`${cli} ${args.join(" ")} 실행 실패: ${r.error.message}`);
  return { status: r.status, out: (r.stdout + r.stderr).replace(/\r/g, "") };
}
function listFiles(dir) {
  const out = [];
  const walk = (d) => {
    for (const n of readdirSync(d).sort()) {
      const p = join(d, n);
      if (statSync(p).isDirectory()) walk(p);
      else out.push(relative(dir, p).replace(/\\/g, "/"));
    }
  };
  walk(dir);
  return out;
}
// Prisma 폴더 이름 앞의 시각은 실행마다 바뀌므로 모양만 남긴다. drizzle-kit은 --name을 주면 그 이름을 쓴다.
const shape = (f) => f.replace(/^\d{14}_/, "<시각>_");
const tables = async (db) =>
  (await onDb(db, "SELECT table_schema || '.' || table_name AS t FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema') ORDER BY 1")).rows.map((r) => r.t);
const columns = async (db) =>
  (await onDb(db, "SELECT table_name || '.' || column_name || ' ' || data_type || CASE WHEN is_nullable = 'NO' THEN ' not null' ELSE '' END AS c FROM information_schema.columns WHERE table_schema = 'public' ORDER BY table_name, ordinal_position")).rows.map((r) => r.c);

rmSync(tmp, { recursive: true, force: true });
mkdirSync(tmp);
const out = {};
try {
  for (const db of ["nn_mig_prisma", "nn_mig_drizzle"]) {
    await admin(`DROP DATABASE IF EXISTS ${db} WITH (FORCE)`);
    await admin(`CREATE DATABASE ${db}`);
  }

  // ---- Prisma ----
  const pdir = join(tmp, "prisma-app");
  mkdirSync(join(pdir, "prisma"), { recursive: true });
  const schema0 = readFileSync(join(here, "prisma", "schema.prisma"), "utf8").replace('output   = "../generated/prisma"', 'output   = "../generated"');
  writeFileSync(join(pdir, "prisma", "schema.prisma"), schema0);
  writeFileSync(
    join(pdir, "prisma.config.ts"),
    `import { defineConfig } from "prisma/config";\nexport default defineConfig({ schema: "prisma/schema.prisma", migrations: { path: "prisma/migrations" }, datasource: { url: process.env.DATABASE_URL! } });\n`,
  );
  const purl = { DATABASE_URL: `${BASE}/nn_mig_prisma` };
  const p1 = run(pdir, "prisma", ["migrate", "dev", "--name", "init"], purl);
  await onDb("nn_mig_prisma", "INSERT INTO books (title, stock) VALUES ('이미 있는 책', 1)");
  writeFileSync(join(pdir, "prisma", "schema.prisma"), schema0.replace("  stock   Int\n", "  stock   Int\n  author  String\n"));
  const p2 = run(pdir, "prisma", ["migrate", "dev", "--name", "add_author", "--create-only"], purl);
  const pfiles = listFiles(join(pdir, "prisma", "migrations"));
  const p2sql = pfiles.filter((f) => f.includes("add_author")).map((f) => readFileSync(join(pdir, "prisma", "migrations", f), "utf8"));
  const p3 = run(pdir, "prisma", ["migrate", "deploy"], purl);
  out.prisma = {
    initStatus: p1.status,
    addStatus: p2.status,
    addWarning: p2.out.split("\n").filter((l) => /warning|Warnings|required column|not possible/i.test(l)).slice(0, 4),
    files: pfiles.map(shape),
    initSql: readFileSync(join(pdir, "prisma", "migrations", pfiles.find((f) => f.includes("_init/migration.sql"))), "utf8").trim(),
    addSql: p2sql.join("").trim(),
    deployStatus: p3.status,
    deployError: p3.out.split("\n").filter((l) => /error|Error|ERROR|P30/.test(l)).slice(0, 4),
    tables: await tables("nn_mig_prisma"),
    applied: (await onDb("nn_mig_prisma", "SELECT migration_name, finished_at IS NOT NULL AS finished, rolled_back_at IS NOT NULL AS rolled_back FROM _prisma_migrations ORDER BY started_at")).rows.map((r) => `${shape(r.migration_name)} 끝남=${r.finished} 되돌림=${r.rolled_back}`),
    columns: await columns("nn_mig_prisma"),
  };

  // ---- drizzle-kit ----
  const ddir = join(tmp, "drizzle-app");
  mkdirSync(ddir, { recursive: true });
  const dschema0 = readFileSync(join(here, "src", "drizzle-schema.ts"), "utf8");
  writeFileSync(join(ddir, "schema.ts"), dschema0);
  writeFileSync(
    join(ddir, "drizzle.config.ts"),
    `import { defineConfig } from "drizzle-kit";\nexport default defineConfig({ dialect: "postgresql", schema: "./schema.ts", out: "./drizzle", dbCredentials: { url: process.env.DATABASE_URL! } });\n`,
  );
  const durl = { DATABASE_URL: `${BASE}/nn_mig_drizzle` };
  const d1 = run(ddir, "drizzle-kit", ["generate", "--name", "init"], durl);
  const d1m = run(ddir, "drizzle-kit", ["migrate"], durl);
  await onDb("nn_mig_drizzle", "INSERT INTO books (title, stock) VALUES ('이미 있는 책', 1)");
  writeFileSync(join(ddir, "schema.ts"), dschema0.replace('  stock: integer("stock").notNull(),\n', '  stock: integer("stock").notNull(),\n  author: text("author").notNull(),\n'));
  const d2 = run(ddir, "drizzle-kit", ["generate", "--name", "add_author"], durl);
  const dfiles = listFiles(join(ddir, "drizzle"));
  const d2m = run(ddir, "drizzle-kit", ["migrate"], durl);
  // 같은 마이그레이션을 drizzle-orm의 migrate 함수로 코드에서 적용하면 오류가 어떻게 나오는가.
  let codeMigrateError = null;
  {
    const pool = new pg.Pool({ connectionString: `${BASE}/nn_mig_drizzle`, max: 1 });
    try {
      await drizzleMigrate(drizzle(pool), { migrationsFolder: join(ddir, "drizzle") });
    } catch (e) {
      codeMigrateError = `${String(e.message).split("\n")[0].slice(0, 80)} / 원인: ${e.cause ? String(e.cause.message) : "없음"}`;
    } finally {
      await pool.end();
    }
  }
  out.drizzle = {
    codeMigrateError,
    initStatus: d1.status,
    initMigrateStatus: d1m.status,
    addStatus: d2.status,
    addOutput: d2.out.split("\n").filter((l) => l.trim() && !/^\s*$/.test(l)).slice(-3),
    files: dfiles.map(shape),
    initSql: readFileSync(join(ddir, "drizzle", dfiles.find((f) => f.startsWith("0000_") && f.endsWith(".sql"))), "utf8").trim(),
    addSql: readFileSync(join(ddir, "drizzle", dfiles.find((f) => f.startsWith("0001_") && f.endsWith(".sql"))), "utf8").trim(),
    migrateStatus: d2m.status,
    migrateError: d2m.out.split("\n").filter((l) => /error|column|null|23502/i.test(l)).slice(0, 6),
    migrateTail: d2m.out.split("\n").filter((l) => l.trim()).slice(-4),
    tables: await tables("nn_mig_drizzle"),
    applied: (await onDb("nn_mig_drizzle", "SELECT id, hash IS NOT NULL AS has_hash FROM drizzle.__drizzle_migrations ORDER BY id")).rows.length,
    columns: await columns("nn_mig_drizzle"),
  };
} finally {
  if (!process.env.S06_KEEP_MIG) rmSync(tmp, { recursive: true, force: true });
  if (!process.env.S06_KEEP_MIG) for (const db of ["nn_mig_prisma", "nn_mig_drizzle"]) await admin(`DROP DATABASE IF EXISTS ${db} WITH (FORCE)`).catch(() => {});
}
console.log(JSON.stringify(out));
