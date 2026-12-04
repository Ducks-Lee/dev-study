// 실험 5. 3단계에서 확인하지 못한 것: npm 저장소에서 받은 패키지에 allowScripts가 이름으로 적용되는가.
// 설치 스크립트가 있는 실제 패키지 prisma@7.10.1(preinstall)과 @prisma/engines@7.10.1(postinstall)로 확인한다.
// 운영체제 임시 폴더에 빈 프로젝트를 만들어 설치하고 끝나면 지운다. npm 저장소에서 패키지를 내려받는다(인터넷 필요).
// 출력: 마지막 줄에 JSON 한 줄.
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const npm = process.platform === "win32" ? "npm.cmd" : "npm";
const env = { ...process.env, CHECKPOINT_DISABLE: "1", PRISMA_HIDE_UPDATE_MESSAGE: "1" };
const cases = [
  { label: "기본값", allowScripts: undefined, flags: [] },
  { label: "allowScripts에 두 이름을 false로", allowScripts: { prisma: false, "@prisma/engines": false }, flags: [] },
  { label: "두 이름을 true로 + --strict-allow-scripts", allowScripts: { prisma: true, "@prisma/engines": true }, flags: ["--strict-allow-scripts"] },
  { label: "prisma만 true로 + --strict-allow-scripts", allowScripts: { prisma: true }, flags: ["--strict-allow-scripts"] },
];

const out = [];
for (const c of cases) {
  const dir = mkdtempSync(join(tmpdir(), "nn-s06-scripts-"));
  try {
    const pkg = { name: "s06-scripts", private: true, ...(c.allowScripts ? { allowScripts: c.allowScripts } : {}) };
    writeFileSync(join(dir, "package.json"), JSON.stringify(pkg, null, 2));
    // --foreground-scripts: 설치 스크립트를 실행하면 "> 패키지@버전 단계" 줄을 출력하게 한다. 그 줄로 실행 여부를 센다.
    // shell: npm.cmd는 셸을 거쳐야 실행된다. 인자는 이 파일에 적은 고정 값뿐이다.
    const r = spawnSync(npm, ["install", "prisma@7.10.1", "--no-audit", "--no-fund", "--foreground-scripts", ...c.flags], { cwd: dir, env, encoding: "utf8", timeout: 300_000, shell: process.platform === "win32" });
    const text = (r.stdout + r.stderr).replace(/\r/g, "");
    const ran = [...text.matchAll(/^> (\S+@\S+) (preinstall|install|postinstall)$/gm)].map((m) => `${m[1]} ${m[2]}`);
    const engineFile = existsSync(join(dir, "node_modules", "@prisma", "engines", process.platform === "win32" ? "schema-engine-windows.exe" : "schema-engine"))
      || existsSync(join(dir, "node_modules", "@prisma", "engines", "schema-engine-debian-openssl-3.0.x"));
    const row = {
      label: c.label,
      status: r.status,
      ran,
      warned: /install scripts not yet covered by allowScripts/.test(text),
      errorLine: text.split("\n").find((l) => /npm error/.test(l)) ?? null,
      engineFileAfterInstall: engineFile,
    };
    // 스크립트를 막은 경우: 처음 Prisma CLI를 쓸 때 무슨 일이 일어나는가.
    if (c.label.startsWith("allowScripts에 두 이름을 false")) {
      writeFileSync(join(dir, "schema.prisma"), 'datasource db {\n  provider = "postgresql"\n}\nmodel Book {\n  id Int @id\n}\n');
      // 접속 주소가 설정에 없으면 Prisma 7.10.1의 migrate diff는 아무것도 출력하지 않고 종료 코드 0으로 끝났다. 그래서 접속하지 않는 가짜 주소를 적는다.
      writeFileSync(join(dir, "prisma.config.ts"), 'import { defineConfig } from "prisma/config";\nexport default defineConfig({ schema: "schema.prisma", datasource: { url: "postgresql://x:y@127.0.0.1:1/unused" } });\n');
      const cli = spawnSync(process.execPath, [join(dir, "node_modules", "prisma", "build", "index.js"), "migrate", "diff", "--from-empty", "--to-schema", "schema.prisma", "--script"], { cwd: dir, env, encoding: "utf8", timeout: 300_000 });
      row.firstCli = {
        status: cli.status,
        printedCreateTable: /CREATE TABLE "Book"/.test(cli.stdout),
        engineFileAfterCli: existsSync(join(dir, "node_modules", "@prisma", "engines", process.platform === "win32" ? "schema-engine-windows.exe" : "schema-engine-debian-openssl-3.0.x")),
      };
    }
    out.push(row);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}
console.log(JSON.stringify(out));
