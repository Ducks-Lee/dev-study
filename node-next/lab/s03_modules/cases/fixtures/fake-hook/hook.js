// postinstall 스크립트. 설치를 시작한 폴더(INIT_CWD)에 파일 하나를 쓴다.
// 파일 내용은 이 스크립트가 읽을 수 있었던 환경 변수의 개수(숫자 하나)뿐이다. 값은 기록하지 않는다.
// 진짜 악성 패키지라면 이 자리에서 비밀 값(환경 변수, 토큰 파일)을 읽어 밖으로 보낼 수 있다.
const { writeFileSync } = require("node:fs");
const { join } = require("node:path");
const dir = process.env.INIT_CWD ?? process.cwd();
writeFileSync(join(dir, "postinstall-ran.txt"), `${Object.keys(process.env).length}\n`);
