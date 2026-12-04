# 3. 모듈과 패키지 관리

1부(TypeScript와 Node.js 기본기)의 세 번째 단계다. 코드를 파일로 나눌 때 쓰는 두 가지 모듈 방식(ESM과 CommonJS)과, 외부 패키지의 버전을 고정하고 안전하게 들이는 방법을 실험으로 확인한다.

## 이 단계가 답하는 질문

- Q4. 내 코드가 쓰는 패키지의 버전을 어떻게 고정하고, 모듈 방식(ESM과 CommonJS)은 무엇을 고르는가?

## 한 줄 답 (직접 쓰기)

> *(아래 실험과 해석을 읽은 뒤, 질문에 대한 답을 내 말로 한두 문장 쓴다. 다 쓴 뒤 맨 아래 "참고 답"과 비교한다.)*

## 예제 서비스에 들어온 요구사항

- 요구사항: 도서 대여 서비스가 외부 패키지를 쓰기 시작한다. 4단계부터 웹 프레임워크, 5단계에서 입력 검증 도구, 6단계에서 DB 도구가 들어온다. 오늘 내 컴퓨터에서 실행한 코드가 다음 달 배포 서버에서도 같은 패키지 버전으로 실행되어야 한다.
- 지금 코드에서 불편한 점: 1단계와 2단계는 `import`만 썼고 외부 패키지는 TypeScript 하나뿐이었다. 오래된 Node.js 예제와 패키지는 `require`를 쓴다. 둘을 섞으면 어디서 깨지는지 모른다. 그리고 `npm install`이 언제 버전을 바꾸고 언제 그대로 두는지도 모른다.

## 이미 배운 곳

- [API 13단계](../api/13-security.md)는 pip-audit으로 Python 의존 패키지의 알려진 취약점을 점검했다. 이 단계는 같은 일을 `npm audit`으로 하고, 설치할 때 실행되는 스크립트라는 npm 쪽 위험을 더 본다.
- [API 15단계](../api/15-deploy.md)는 의존 패키지까지 버전을 모두 적은 lock 파일로 이미지를 만들었다("오늘 만든 이미지와 한 달 뒤 만든 이미지가 같은 패키지를 쓴다"). npm에서는 잠금 파일과 `npm ci`가 같은 일을 한다. Node.js 서버의 이미지는 이 저장소 13단계(Docker 배포)에서 만든다.
- Java의 빌드 도구(Gradle)는 [Java와 Spring 학습 1단계](../java-spring/01-setup.md)에서 처음 썼다. Gradle로 외부 라이브러리를 들이는 일은 [Java와 Spring 학습](../java-spring/README.md) 9단계(빌드와 시험)에서 다룰 예정이다. 이 문서의 Java 비교는 문서 근거로만 한다.

## 개념 정리

### 모듈 방식 두 가지

Node.js에는 파일을 나누고 이어 붙이는 방식이 두 가지 있다.

| | CommonJS | ESM(ECMAScript 모듈) |
|---|---|---|
| 가져오기 | `const x = require("./a")` | `import { x } from "./a.js"` |
| 내보내기 | `module.exports = { x }` | `export const x = ...` |
| 언제 읽나 | `require`를 실행하는 그 줄에서 바로 읽는다 | 실행하기 전에 가져올 파일을 모두 찾아 연결한다 |
| 맨 위에서 `await` | 못 쓴다 | 쓸 수 있다 |
| 출신 | Node.js가 처음부터 쓰던 방식 | JavaScript 표준. 브라우저도 같은 문법을 쓴다 |

파일 하나가 어느 방식인지는 이렇게 정해진다(문서: Node.js "Packages", 실험 1-3).

- 확장자가 `.mjs`면 ESM, `.cjs`면 CommonJS다.
- 확장자가 `.js`면 가장 가까운 `package.json`의 `"type"`을 본다. `"module"`이면 ESM, `"commonjs"`면 CommonJS다.
- `"type"`이 없으면 먼저 CommonJS로 읽어 보고, ESM에만 있는 문법 때문에 실패하면 ESM으로 다시 읽는다. 이때 경고가 나온다. `import` 문, `export` 문, `import.meta`, 맨 위 `await` 중 하나만 있어도 ESM으로 다시 읽었다(직접 확인, 파일마다 하나씩 넣어 따로 실행).

이 저장소의 실습(`lab/s01_typescript`부터)은 모두 `package.json`에 `"type": "module"`을 적고 ESM을 쓴다.

### 버전 범위와 잠금 파일

`package.json`의 `dependencies`에는 버전 하나가 아니라 "이 범위면 받아들인다"를 적는다. 버전은 주 버전, 부 버전, 수정 버전의 세 자리다(예: 2.1.3). 범위 적는 법은 npm이 쓰는 semver 라이브러리 규칙을 따른다(문서: node-semver, 실험 2-1).

| 적는 법 | 뜻 | `ms` 패키지에서 드는 버전 |
|---|---|---|
| `2.0.0` | 딱 이 버전 | 2.0.0 |
| `^2.0.0` (캐럿) | 첫 번째로 0이 아닌 자리는 고정, 나머지는 올라가도 됨 | 2.0.0부터 2.1.3까지 5개 |
| `~2.0.0` (물결표) | 가운데 자리까지 고정, 마지막 자리만 올라가도 됨 | 2.0.0 하나 |
| `^0.2.3` | 0.x는 가운데 자리까지 고정된다(첫 번째로 0이 아닌 자리가 가운데라서) | 0.2.3 이상 0.3.0 미만 |
| `^0.0.3` | 세 자리가 모두 고정된다(첫 번째로 0이 아닌 자리가 마지막이라서). 0.0.4는 받지 않는다 | 0.0.3 하나 |
| `*` | 아무 정식 버전 | 정식 버전 19개 전부 |

`npm install 패키지`로 새 패키지를 들이면 npm은 `package.json`에 캐럿 범위로 적는다(npm 설정 `save-prefix`의 기본값이 `^`, 직접 확인).

범위만 있으면 설치하는 날마다 다른 버전이 깔릴 수 있다. 그래서 npm은 실제로 깐 버전을 `package-lock.json`(잠금 파일)에 모두 적는다. 내가 직접 쓴 패키지뿐 아니라, 그 패키지가 쓰는 패키지까지 버전이 들어가고, 저장소에서 받은 패키지는 내려받은 파일의 해시(`integrity`)도 들어간다. 잠금 파일은 저장소에 함께 커밋한다(문서: npm "package-lock.json"). 같은 역할을 하는 `npm-shrinkwrap.json`도 있지만 이 저장소에서는 쓰지 않는다.

잠금 파일이 같아도 디스크에 실제로 깔리는 패키지는 운영체제, CPU 종류, `--omit` 옵션에 따라 다를 수 있다(실험 2-3의 `typescript`).

### `npm install`과 `npm ci`

| | `npm install` | `npm ci` |
|---|---|---|
| 잠금 파일이 없으면 | 범위에서 버전을 골라 잠금 파일을 만든다. `latest` 태그가 범위 안이면 그 버전을, 아니면 범위에서 가장 높은 버전을 고른다(npm 11.19.1에 들어 있는 `npm-pick-manifest` 코드로 확인) | 실패한다 |
| 잠금 파일이 `package.json`과 어긋나면 | 잠금 파일을 고쳐 쓴다 | 실패한다. 잠금 파일은 건드리지 않는다 |
| 이미 있는 `node_modules` | 필요한 것만 바꾼다 | 통째로 지우고 잠금 파일대로 다시 깐다 |
| 쓰는 곳 | 내 컴퓨터에서 패키지를 더하거나 올릴 때 | 시험 자동화, 배포 이미지 만들기, 처음 받은 저장소 설치 |

(문서: npm "npm ci", 실험 2-2)

### 설치할 때 실행되는 스크립트

npm 패키지는 `package.json`의 `scripts`에 `preinstall`, `install`, `postinstall`을 적어 둘 수 있다. 원래는 C++로 된 부분을 내 컴퓨터에 맞게 컴파일하는 데 쓴다. 그런데 이 스크립트는 설치하는 사람의 권한으로 실행되므로, 패키지가 나쁜 마음을 먹으면 내 컴퓨터의 환경 변수나 토큰 파일을 읽어 밖으로 보낼 수 있다(실험 3-2, 추측: 실제 공격 방법은 아래 "실제 사례").

## 비교한 방식

모든 코드는 `lab/s03_modules/`에 있다.

- 규칙: `src/ranges.ts`. 범위에 어떤 버전이 드는지, 그중 가장 높은 버전은 무엇인지, 잠금 파일 버전이 범위를 만족하는지 계산한다. npm 저장소에 묻지 않으므로 인터넷 없이 시험할 수 있다. npm이 실제로 고르는 버전은 `latest` 태그를 먼저 보므로, 이 계산과 다를 수 있다.
- 모듈 실험 파일: `cases/interop/`, `cases/type-field/`, `cases/cache/`, `cases/cycle/`. 일부러 `.js`, `.mjs`, `.cjs`를 섞었다. 폴더마다 `package.json`을 두어 `"type"`을 따로 정한다.
- 설치 스크립트 실험용 가짜 패키지: `cases/fixtures/fake-hook/`. `postinstall`이 설치한 폴더에 글자 파일 하나만 쓴다. 다른 일은 하지 않는다.
- 실험 실행: `experiment.mjs`. 실험 2와 3은 운영체제 임시 폴더에 작은 프로젝트를 만들어 실제로 `npm install`, `npm ci`, `npm audit`을 돌리고 끝나면 지운다.
- 시험: `test/ranges.test.ts`(범위 계산 6개), `test/modules.test.ts`(모듈 실험 파일을 실제로 실행해 종료 코드와 오류 문구를 확인 6개). 둘 다 인터넷을 쓰지 않는다. 범위 시험은 semver 계산만 확인하고 `npm install`을 부르지 않는다. npm이 실제로 어떻게 설치하는지는 실험 스크립트가 확인한다.

### 방식 A: ESM에서 CommonJS 가져오기

```js
// books-static.cjs: 내보내는 이름이 코드에 그대로 보인다
module.exports = { findBook, LIMIT };

// books-dynamic.cjs: 내보내는 객체를 함수가 실행 중에 만든다
module.exports = build();

// ESM 쪽
import { findBook, LIMIT } from "./books-static.cjs";   // 이름으로 가져오기
import { findBook } from "./books-dynamic.cjs";          // 같은 방법, 다른 모듈
import books from "./books-dynamic.cjs";                 // 통째로(기본값) 가져오기
```

### 방식 B: CommonJS에서 ESM 가져오기

```js
const rules = require("./rules.mjs");       // 맨 위에서 기다리지 않는 ESM
const rules2 = require("./rules-tla.mjs");  // 맨 위에서 await를 쓰는 ESM
import("./rules-tla.mjs").then(...);        // require 대신 import()
```

### 버전 고정: 범위만 적기, 잠금 파일, 정확한 버전

- 범위만 적기: `"ms": "^2.0.0"`이고 잠금 파일이 없다.
- 잠금 파일: 같은 범위에 `package-lock.json`을 함께 커밋한다.
- 정확한 버전: `"ms": "2.0.0"`처럼 `package.json`에도 버전 하나만 적는다. 이 저장소의 실습 `package.json`은 이 방식이다. 학습 자료의 실험 결과를 나중에 다시 재도 같은 버전으로 재기 위해서다.

### Java와 Spring에서는

- Maven: `pom.xml`에 보통 정확한 버전을 적는다. 범위(`[1.0,2.0)`)도 적을 수 있다. 같은 라이브러리의 버전이 여럿 요구되면 의존 나무에서 내 프로젝트에 가장 가까운 쪽 버전 하나를 고른다(문서: Maven "Introduction to the Dependency Mechanism"). 잠금 파일은 기본으로 없다(추측: 위 문서에 잠금 파일 이야기가 없고, 정확한 버전을 적는 관행이 그 자리를 대신한다).
- Gradle: 같은 라이브러리의 버전이 여럿 요구되면 기본으로 가장 높은 버전 하나를 고른다. `1.+` 같은 동적 버전을 쓸 수 있고, 같은 결과를 다시 얻으려면 잠금(dependency locking)을 따로 켠다(문서: Gradle "Declaring Versions and Ranges", "Dependency Constraints and Conflict Resolution").
- 가장 큰 차이: Java는 한 프로그램 안에 같은 라이브러리를 한 버전만 둔다. npm은 버전 범위가 겹치지 않으면 같은 패키지를 두 벌 깐다(실험 2-3).

## 실험 전 내 예상 (직접 쓰기)

아래 실험 결과를 보기 전에 예상을 적는다. 틀려도 된다. 틀린 곳이 이 단계에서 배울 곳이다.

| 실험 | 내 예상 | 맞았나 |
|---|---|---|
| 1-1. ESM에서 CommonJS 모듈의 이름을 `import { findBook }`으로 가져오면 늘 되는가? | | |
| 1-2. CommonJS에서 ESM을 `require`할 수 있는가? 맨 위에서 `await`를 쓰는 ESM이면? | | |
| 1-3. `"type"`을 `"module"`, `"commonjs"`, 안 적음으로 바꾸면 `import` 문법 `.js`와 `require` 문법 `.js`는 각각 실행되는가? | | |
| 1-4. 두 파일이 같은 모듈을 가져오면 그 모듈은 몇 번 실행되는가? | | |
| 1-5. 두 모듈이 서로를 가져오면(순환 참조) 먼저 실행된 쪽은 상대의 값을 볼 수 있는가? | | |
| 2-2. `package.json`을 `"^2.0.0"`으로 넓히고 `npm install`하면 최신 2.1.3이 깔리는가? 범위를 `"^2.1.0"`으로 올리고 `npm ci`하면? | | |
| 2-3. `debug@2.6.9`(ms 2.0.0을 원함)와 `ms@^2.1.0`을 함께 쓰면 ms는 몇 벌 깔리는가? | | |
| 3-1. 정확한 버전 `1.2.5`로 적은 패키지에 취약점이 있을 때 `npm audit fix`가 고쳐 주는가? `^1.2.5`면? | | |
| 3-2. 설치 스크립트가 있는 패키지를 `npm install`하면 그 스크립트가 실행되는가? 막으려면? | | |
| 4. npm workspaces에서 한 패키지를 고치면, 그 패키지를 쓰는 다른 패키지는 다시 설치해야 바뀐 코드를 보는가? | | |

## 실험

- 환경: Node.js v24.22.1, npm 11.19.1, TypeScript 7.0.2, Windows 11. 실험 2와 3은 npm 공식 저장소(registry.npmjs.org)에 접속한다.
- 실행한 명령(PowerShell):

```
cd node-next/lab/s03_modules
npm.cmd ci
npm.cmd test                 # tsc로 타입 검사를 한 뒤 시험 12개 실행
npm.cmd run experiment       # 결과는 results.txt
```

- 실험 스크립트는 결과가 기준을 벗어나거나 명령이 예상과 다르게 끝나면 `results.txt`를 쓰지 않고 실패로 끝난다. 이때 이전 `results.txt`가 그대로 남으므로, 맨 위의 실행 시각과 스크립트의 종료 코드를 함께 본다.
- 실패해야 하는 경우는 종료 코드 1과 기대한 오류 문구를 함께 확인한다. 설치 스크립트 실험은 종료 코드, 오류 코드, 경고, 스크립트 실행 여부를 모두 맞춰 본다.
- 실험 2와 3의 수치(버전 목록, 취약점 개수)는 npm 저장소의 그날 상태를 따른다. 새 버전이나 새 취약점 공지가 나오면 결과가 달라질 수 있다.

### 실험 1. ESM과 CommonJS (`cases/interop/`, `cases/type-field/`, `cases/cache/`, `cases/cycle/`)

| 실험 | 경우 | 결과 |
|---|---|---|
| 1-1 | ESM이 CommonJS를 이름으로 가져옴(이름이 코드에 보임) | 실행됨 |
| 1-1 | ESM이 CommonJS를 이름으로 가져옴(실행 중에 만든 객체) | 실패: `SyntaxError: Named export 'findBook' not found` |
| 1-1 | ESM이 같은 CommonJS를 기본값으로 가져옴 | 실행됨 |
| 1-2 | CommonJS가 ESM을 `require` | 실행됨 |
| 1-2 | CommonJS가 맨 위에서 기다리는 ESM을 `require` | 실패: `ERR_REQUIRE_ASYNC_MODULE` |
| 1-2 | CommonJS가 맨 위에서 기다리는 ESM을 `import()` | 실행됨 |
| 1-3 | `"type"` 없음 + `import` 문법 `.js` | 실행됨. 경고 `MODULE_TYPELESS_PACKAGE_JSON`(ESM으로 다시 읽음) |
| 1-3 | `"type"` 없음 + `require` 문법 `.js` | 실행됨 |
| 1-3 | `"type": "module"` + `import` 문법 `.js` | 실행됨 |
| 1-3 | `"type": "module"` + `require` 문법 `.js` | 실패: `ReferenceError: require is not defined in ES module scope` |
| 1-3 | `"type": "commonjs"` + `import` 문법 `.js` | 실패: `SyntaxError: Cannot use import statement outside a module`(ESM을 불러오지 못했다는 경고와 함께) |
| 1-3 | `"type": "commonjs"` + `require` 문법 `.js` | 실행됨 |

1-4. 모듈 캐시(`cache/main.mjs`, `cache/main.cjs`)

| 확인한 것 | ESM | CommonJS |
|---|---|---|
| 세 번 가져온 뒤 모듈이 실행된 횟수 | 1번 | 1번(두 번 `require`) |
| 한 파일이 넣은 책이 다른 파일에서 보이는가 | 보인다(1권) | 같은 객체다(`a === b`가 `true`) |
| 다시 실행하게 하는 방법 | 주소 뒤에 `?copy=2`를 붙이면 다른 모듈로 보고 다시 실행(2번째 실행, 책 0권) | `require.cache`에서 지우면 다시 실행(2번째 실행, 값 0) |

1-5. 순환 참조(`cycle/`)

- CommonJS: `member.cjs`가 `rental.cjs`를 가져오고, `rental.cjs`가 다시 `member.cjs`를 가져온다. `rental.cjs`가 본 `member`는 빈 객체였다(`MAX`는 `undefined`, 이름 목록 `[]`). Node.js는 "순환 참조 안에서 없는 속성을 읽었다"는 경고를 냈다. 모두 끝난 뒤 `main.cjs`에서 읽은 `member.MAX`는 3이었지만, `rental.cjs`가 함수 안에서 나중에 다시 읽은 `member.MAX`는 여전히 `undefined`였다.
- ESM: `rental.mjs`가 맨 위에서 `MAX`를 읽자 `ReferenceError: Cannot access 'MAX' before initialization`이 났다. 같은 파일의 함수 안에서 나중에 부른 `limitText()`는 `"최대 3권"`을 돌려줬다.

### 실험 2-1. 버전 범위 (`src/ranges.ts`, 실제 `ms` 버전 목록)

`npm view ms versions`로 받은 버전은 32개였다. 이 가운데 13개는 미리 보기 버전(예: `3.0.0-beta.2`, `4.0.0-nightly...`)이고, 정식 버전 중 가장 높은 것은 2.1.3이다. `latest` 태그도 2.1.3이라서, 이 패키지에서는 npm이 고를 버전과 표의 "가장 높은 버전"이 같다.

| 범위 | 드는 버전 수 | 그중 가장 높은 버전 |
|---|---|---|
| `2.0.0` | 1 | 2.0.0 |
| `^2.0.0` | 5 | 2.1.3 |
| `~2.0.0` | 1 | 2.0.0 |
| `~2.1.0` | 4 | 2.1.3 |
| `2.x` | 5 | 2.1.3 |
| `*` | 19 | 2.1.3 |
| `>=3.0.0-0` | 10 | 3.0.0-canary.202508261828 |

- `*`에도 미리 보기 버전은 들지 않았다. 미리 보기 버전은 범위에 `-0`처럼 미리 보기 표시를 적어야 든다. 또 범위에 적은 미리 보기 표시는 같은 세 자리 버전(이 예에서는 3.0.0)의 미리 보기만 열어 준다(문서: node-semver의 미리 보기 버전 규칙). 그래서 `4.0.0-nightly`는 10개에 들지 않았다.

### 실험 2-2. 잠금 파일과 `npm install`, `npm ci`

임시 폴더의 `lock-demo` 프로젝트에서 차례로 했다.

| 순서 | 한 일 | 결과 |
|---|---|---|
| a | `"ms": "2.0.0"`으로 `npm install` | 잠금 파일 2.0.0 |
| b | 범위를 `"^2.0.0"`으로 넓히고 `npm install` | 잠금 파일과 설치된 것 모두 2.0.0 그대로. 2.1.3이 있어도 올리지 않았다 |
| c | `node_modules/ms/index.js`에 한 줄을 손으로 더하고 `npm install` | "up to date". 고친 줄이 남았다 |
| c | 이어서 `npm ci` | 고친 줄이 사라졌다 |
| d | 범위를 `"^2.1.0"`으로 올리고 `npm ci` | 종료 코드 1, `EUSAGE`. "lock file's ms@2.0.0 does not satisfy ms@2.1.3". 잠금 파일은 바뀌지 않았다 |
| e | 같은 상태에서 `npm install` | 잠금 파일을 2.1.3으로 고쳐 썼다 |

### 실험 2-3. `dependencies`와 `devDependencies`, 중첩 설치, 크기

`dependencies`에 `debug@2.6.9`와 `ms@^2.1.0`, `devDependencies`에 `typescript@7.0.2`와 `@types/node@24.19.4`를 적은 프로젝트다.

| 설치 | 패키지 수 | `node_modules` 크기 |
|---|---|---|
| `npm install`(전부) | 7개 | 32,875KiB |
| `npm ci --omit=dev`(`devDependencies`로 적은 것을 뺌) | 3개(맨 위 `debug`, `ms`와 `debug` 안의 `ms`) | 64KiB |

- 크기는 `node_modules` 안 파일 크기의 합을 1,024로 나눈 값(KiB)이다. 디스크에서 실제로 차지하는 공간이나 Docker 이미지 크기와는 다르다.
- `--omit=dev`는 `devDependencies`로 분류한 패키지를 디스크에 깔지 않는 옵션이다. 실행에 무엇이 필요한지를 npm이 판단하지는 않는다. 실행에 필요한 패키지를 `devDependencies`에 잘못 적으면 배포한 서버에서 빠진다(추측).

- ms는 두 벌 깔렸다. 맨 위 `node_modules/ms`는 2.1.3, `node_modules/debug/node_modules/ms`는 2.0.0이다. `debug@2.6.9`는 `ms` 2.0.0을 정확히 원하고, 내 프로젝트는 2.1 이상을 원해서 두 범위가 겹치지 않는다.
- `typescript` 7.0.2는 실행 파일을 운영체제와 CPU 종류별 패키지로 나눠 두었다. 잠금 파일에는 이런 패키지 20개가 모두 적혔고, 이 컴퓨터(Windows, x64)에는 `@typescript/typescript-win32-x64` 하나만 깔렸다(27,700KiB). 전체 크기의 대부분이 이 한 패키지다.

### 실험 3-1. `npm audit` (`minimist` 1.2.5)

`minimist` 1.2.5는 알려진 취약점이 있는 옛 버전이다. 실행하지는 않고 설치만 했다.

| `package.json` | 처음 `npm audit` | `npm audit fix` 뒤 | `npm audit fix --force` 뒤 |
|---|---|---|---|
| `"1.2.5"`(정확한 버전) | 1개, critical. "Prototype Pollution in minimist"(GHSA-xvch-5gv4-984h), 영향 범위 `>=1.0.0 <1.2.6` | 종료 코드 1. 그대로 1.2.5, 남은 취약점 1개 | 1.2.8로 올리고 `package.json`을 `"^1.2.8"`로 고쳐 씀, 0개 |
| `"^1.2.5"`(캐럿) | 같음 | 종료 코드 0. 잠금 파일의 버전을 1.2.8로 올림, `package.json`은 그대로, 0개 | 하지 않음 |

### 실험 3-2. 설치 스크립트 (`cases/fixtures/fake-hook/`)

가짜 패키지를 `npm pack`으로 묶은 뒤, 임시 프로젝트에서 `file:` 경로로 설치했다.

| 설치 방법 | 종료 코드 | 스크립트 실행 | 경고 |
|---|---|---|---|
| 기본값(`npm install`) | 0 | 됨 | "1 package has install scripts not yet covered by allowScripts" |
| `npm install --ignore-scripts` | 0 | 안 됨 | 없음 |
| `npm install --strict-allow-scripts` | 1(`ESTRICTALLOWSCRIPTS`) | 안 됨 | 오류로 바뀜 |
| `package.json`에 `"allowScripts": { "fake-hook": false }` | 0 | 됨 | 같은 경고 |

- 가짜 패키지의 스크립트는 실행될 때 환경 변수 114개를 읽을 수 있었다(`results.txt`, `npm run experiment`로 실행해서 npm이 더한 변수도 포함). 스크립트는 개수만 기록하고 값은 기록하지 않는다. 비밀 값이 환경 변수에 있으면 같은 방법으로 읽힌다.
- 이 결론은 npm 11.19.1에서, 로컬 묶음 파일(`file:`)로 설치한 패키지의 `postinstall`에 한정된다. 실험 스크립트는 이 컴퓨터의 npm 설정을 그대로 물려받는다.
- 마지막 줄은 문서와 다르다. 아래 해석에 적는다.

### 실험 4. npm workspaces

한 저장소에 `packages/domain`(`@nn/domain`)과 `packages/api`(`@nn/api`, `@nn/domain`을 씀)를 두고, 맨 위 `package.json`에 `"workspaces": ["packages/*"]`를 적었다.

- `npm install` 한 번으로 둘 다 설치됐다. `node_modules/@nn/domain`은 `packages/domain`을 가리키는 링크였다(링크가 가리키는 실제 폴더까지 확인).
- 잠금 파일은 맨 위에 하나만 생겼다.
- `packages/domain/index.js`의 값을 3에서 5로 고치고 `api`를 새 프로세스로 다시 실행하자, 다시 설치하지 않아도 5를 읽었다. 이미 실행 중인 프로그램이 바뀐 코드를 읽는다는 뜻은 아니다(실험 1-4처럼 모듈은 한 번만 실행된다).

## 결과 해석

### 실험 1: ESM과 CommonJS는 한쪽 방향이 더 쉽다

- ESM에서 CommonJS는 "통째로(기본값)" 가져오면 그 모듈의 `module.exports`를 받는다. 물론 그 CommonJS 모듈이 오류 없이 실행될 때 이야기다. 이름으로 가져오기는 Node.js가 CommonJS 코드를 실행하지 않고 읽어서 내보내는 이름을 짐작할 수 있을 때만 된다(문서: Node.js "ECMAScript modules", CommonJS 네임스페이스). `module.exports = build()`처럼 실행해 봐야 아는 모양이면 짐작하지 못한다. 짐작하는 도구(`cjs-module-lexer`)가 놓치는 모양은 이것 말고도 있을 수 있다.
- CommonJS에서 ESM은 Node.js 24.22.1에서 `require`로 불러졌고, 실험 기능이라는 경고도 나오지 않았다(직접 확인). 단, 그 ESM이나 그 ESM이 가져오는 모듈 중 하나라도 맨 위에서 `await`를 쓰면 `ERR_REQUIRE_ASYNC_MODULE`이 난다. 이때는 `import()`를 쓴다(문서: Node.js "Modules: CommonJS modules"의 `require()`로 ESM 불러오기). 이 기능의 상태는 Node.js 버전마다 문서가 다르게 적는다. Node.js 22 문서는 실험 기능이라고 적는다. 몇 버전부터 실험 기능 표시가 빠졌는지는 확인하지 못했다.
- `"type"`이 없을 때 문법을 보고 다시 읽는 것은 편의 기능이다. 다시 읽느라 시간이 더 든다는 경고가 나왔다. `"type"`을 적어 두는 편이 낫다(직접 확인, 경고 문구).

### 실험 1-4, 1-5: 모듈은 "한 번 실행되는 전역 상태"다

- 같은 프로세스에서 같은 주소로 가져오는 한, 모듈은 처음 한 번만 실행되고 그 뒤로는 모두 같은 객체를 나눠 쓴다. 그래서 모듈 맨 위에 만든 배열, DB 연결 묶음, 설정 객체는 보통 앱 전체에서 하나다. 다만 주소가 달라지면(실험의 `?copy=2`) 두 번째 복사본이 생긴다. Spring이 기본으로 객체를 하나만 만들어 나눠 쓰는 것과 결과가 비슷하다(추측: 같은 효과를 얻는 장치가 다르다. Spring은 컨테이너가, Node.js는 모듈 캐시가 한다).
- 시험에서 모듈을 새로 실행해야 할 때 CommonJS는 `require.cache`를 지우면 되지만, ESM은 지울 방법이 없어서 주소를 바꾸는 우회를 썼다. 이 차이 때문에 시험 도구가 모듈을 가짜로 바꾸는 방법이 달라진다. 7단계(Vitest)에서 다시 본다(추측).
- 순환 참조는 두 방식 모두 "먼저 실행된 쪽이 아직 덜 만든 값"을 보게 한다. CommonJS는 빈 객체를 주고 경고만 냈다. ESM은 오류를 냈다. ESM 쪽이 실수를 더 빨리 드러낸다.
- 나중에 읽으면 괜찮은지는 두 방식이 다르다. ESM은 함수 안에서 나중에 읽자 값이 있었다. CommonJS는 이 예제처럼 상대가 `module.exports`를 새 객체로 바꾸면, 먼저 받아 둔 빈 객체가 끝까지 남는다. 모두 실행된 뒤 함수 안에서 다시 읽어도 `MAX`는 `undefined`였다(직접 확인).
- 계층을 나눌 때(9단계) 서로를 가져오는 모듈이 생기면 설계를 의심한다(추측).

### 실험 2-2: 잠금 파일이 있으면 범위는 "올릴 수 있는 한계"일 뿐이다

- 잠금 파일이 범위를 만족하면 `npm install`은 버전을 올리지 않았다. 범위는 "어디까지 올려도 되는가"이고, 실제 버전은 잠금 파일이 정한다. 버전을 올리는 일은 `npm update`나 `npm install 패키지@버전`처럼 따로 한다(추측: 이 두 명령은 이 단계에서 실행해 보지 않았다).
- `npm ci`는 잠금 파일과 `package.json`이 어긋나면 고치지 않고 멈췄다. 배포할 때 "누군가 `package.json`만 고치고 잠금 파일을 커밋하지 않은" 실수를 잡아 준다. 손으로 고친 `node_modules`도 되돌렸다. 그래서 배포 이미지와 시험 자동화에서는 `npm ci`를 쓴다.

### 실험 2-3: npm은 같은 패키지를 여러 벌 깔 수 있다

- Java 빌드 도구는 같은 라이브러리를 한 버전으로 맞추느라 고르는 규칙(가장 가까운 것, 가장 높은 것)을 쓴다(문서). npm은 범위가 겹치지 않으면 두 벌을 깔아 둘 다 만족시켰다(직접 확인). 그 대신 같은 패키지의 두 버전이 함께 있어서 크기가 커지고, 두 벌이 서로 다른 상태를 가질 수 있다(추측). 다른 패키지와 같은 버전을 함께 써야 한다고 적는 피어 의존성(`peerDependencies`)은 두 벌로 풀리지 않고 설치가 실패할 수 있다(추측: 이 단계에서 실험하지 않았다).
- `--omit=dev`로 `devDependencies`를 빼자 32,875KiB가 64KiB가 됐다. 배포 이미지에는 `dependencies`만 넣는다. 그러려면 실행에 필요한 패키지를 `dependencies`에 빠짐없이 적어야 한다. 13단계(Docker 배포)에서 이미지 크기로 다시 잰다.

### 실험 3-1: 정확한 버전은 보안 수정도 막는다

- 정확한 버전으로 적으면 `npm audit fix`는 아무것도 고치지 못하고 종료 코드 1로 끝났다. `package.json`의 범위를 벗어나는 수정은 기본으로 하지 않기 때문이다(추측: 실험 결과와 `--force` 안내 문구로 짐작). `--force`는 `package.json`까지 바꿔 고쳤다. 캐럿 범위면 `package.json`은 그대로 두고 잠금 파일의 버전을 올려 고쳤다(설치된 `node_modules`도 함께 바뀐다).
- 그래서 "앱의 `package.json`은 캐럿 범위, 실제 버전은 잠금 파일이 고정"이 npm에서 흔한 방식이라고 본다(추측: 얼마나 흔한지는 조사하지 않았다). 범위 덕분에 보안 수정을 쉽게 받고, 잠금 파일 덕분에 아무 때나 바뀌지 않는다.
- 이 저장소의 실습이 정확한 버전을 쓰는 것은 측정값을 다시 재기 위해서다. 운영하는 서버라면 보안 수정이 막히는 대가가 있다.

### 실험 3-2: 설치 스크립트는 기본으로 실행된다

- npm 11.19.1에서 설치 스크립트는 기본으로 실행되고 경고만 나왔다. `--ignore-scripts`와 `--strict-allow-scripts`는 막았다.
- npm 11.19.1에 함께 들어 있는 문서 두 곳이 서로 다르게 말한다. `npm install-scripts` 명령 문서는 "의존 패키지의 설치 스크립트는 기본으로 막힌다"고 적는다. 설정 문서의 `strict-allow-scripts` 항목은 "기본은 경고이고, 켜면 오류로 바뀐다"고 적는다. 실험 결과는 설정 문서와 같았다.
- `allowScripts`에 `"fake-hook": false`를 적어도 실행됐다. 이유는 npm 11.19.1에 들어 있는 판정 코드(`@npmcli/arborist`의 `script-allowed.js`)에서 확인했다. 저장소(registry)에서 받은 패키지는 잠금 파일에 적힌 내려받기 주소에서 이름과 버전을 꺼내 맞춘다. 묶음 파일, `file:`, 링크로 설치한 패키지는 설치 위치를 그대로 맞추고, 이름으로 적은 항목은 일부러 맞추지 않는다. 묶음 파일 안의 `package.json`은 아무 이름이나 적을 수 있어서 믿을 수 없기 때문이라고 코드 주석이 적는다.
- 그래서 `file:` 패키지를 막으려면 설치 위치로 적어야 한다. 시험 삼아 `npm install-scripts deny`로 기록해 보니 묶음 파일의 절대 경로로 적혔는데, 그 뒤에도 스크립트가 실행됐다. 왜 맞지 않았는지는 확인하지 못했다. 저장소 패키지에 이름 항목이 적용되는지는 이 단계에서 확인하지 않았다(진짜 저장소 패키지의 설치 스크립트를 이 단계에서는 실행하지 않았다). 6단계에서 `prisma@7.10.1`과 `@prisma/engines@7.10.1`로 확인했고, 이름으로 적은 `false`가 적용되어 스크립트가 실행되지 않았다([6단계](06-db.md) 실험 5).
- pnpm은 10 버전부터 의존 패키지의 설치 스크립트를 기본으로 실행하지 않고, 허락한 패키지만 실행한다(문서: pnpm 설정 문서와 공급망 공격 대비 문서). pnpm은 설치하지 않았고 직접 확인하지 않았다.

### 실험 4: workspaces는 "같은 저장소의 패키지를 링크로 잇는" 장치다

- 고친 코드가 다시 설치 없이 보인 것은 `node_modules/@nn/domain`이 복사본이 아니라 링크이기 때문이다. 잠금 파일은 하나라서 모든 패키지가 같은 버전 기록을 쓴다.
- 2부(8–13단계)는 NestJS 앱 하나만 만든다. 나눠서 공유할 패키지가 없으므로 workspaces를 쓰지 않는다. 3부에서 Next.js 화면과 API 서버가 같은 타입(책, 대여 결과)을 함께 써야 할 때 다시 판단한다. 그때 판단 기준은 "두 앱이 같은 코드를 함께 바꾸는가"다(추측).

## 얻는 것과 포기하는 것

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| ESM(`"type": "module"`) | ① 브라우저와 같은 표준 문법<br>② 맨 위 `await`<br>③ 순환 참조 실수를 오류로 드러냄<br>④ CommonJS 패키지도 기본값으로 가져올 수 있음(그 모듈이 오류 없이 실행될 때) | ① 일부 CommonJS 패키지는 이름으로 못 가져옴<br>② 모듈 캐시를 지울 수 없어 시험에서 모듈을 바꿔 끼우기가 번거로움 | 새로 시작하는 Node.js 서버와 이 저장소의 실습 | 직접 확인(실험 1), 문서 |
| CommonJS | ① 오래된 예제와 패키지가 그대로 돈다<br>② `require.cache`로 모듈을 다시 실행할 수 있다 | ① 맨 위 `await`가 없다<br>② 순환 참조에서 빈 객체를 조용히 받는다 | 이미 CommonJS로 된 서버를 고칠 때 | 직접 확인(실험 1) |
| 범위만 적기(잠금 파일 없음) | 설치할 때마다 범위 안 최신 버전을 받는다 | 설치하는 날마다 버전이 달라져서 "내 컴퓨터에서는 됐는데"가 생긴다 | 쓰지 않는다 | 직접 확인(실험 2-1, 2-2) |
| 캐럿 범위 + 잠금 파일 커밋 + 배포는 `npm ci` | ① 모두 같은 버전으로 설치<br>② 보안 수정은 `package.json`을 그대로 두고 잠금 파일의 버전을 올려 받음 | 버전을 올리는 일을 따로 챙겨야 한다 | 운영하는 서버(얼마나 흔한지는 조사하지 않음) | 직접 확인(실험 2-2, 3-1), 추측(맞는 상황) |
| 정확한 버전 + 잠금 파일 | 버전이 `package.json`만 봐도 분명하다 | `npm audit fix`가 고치지 못하고, 고치려면 `package.json`을 바꿔야 한다 | 측정값을 다시 재야 하는 실험, 버전 하나만 검증된 도구 | 직접 확인(실험 3-1) |
| 설치 스크립트 기본값 | 컴파일이 필요한 패키지가 그냥 설치된다 | 모든 의존 패키지가 내 권한으로 코드를 실행할 수 있다 | 쓰지 않는 편이 낫다(추측) | 직접 확인(실험 3-2) |
| `--ignore-scripts` | 모든 설치 스크립트를 실행하지 않는다 | 설치 스크립트가 꼭 필요한 패키지는 손으로 따로 빌드해야 한다 | 배포 이미지와 시험 자동화 | 직접 확인(실험 3-2, `npm install`로만) |
| `--strict-allow-scripts` | 허락 목록에 없는 설치 스크립트가 있으면 설치를 실패로 멈춘다 | 설치 스크립트가 필요한 패키지마다 허락 목록에 적어야 한다 | 새 패키지를 들일 때 무엇이 스크립트를 가졌는지 먼저 보고 싶을 때 | 직접 확인(실험 3-2, `npm install`로만), 문서 |
| npm workspaces | 한 저장소의 패키지를 링크로 이어 다시 설치 없이 바뀐 코드를 본다. 잠금 파일 하나 | 패키지 경계와 빌드 순서를 따로 관리해야 한다(추측) | 앱 둘 이상이 같은 코드를 함께 바꿀 때 | 직접 확인(실험 4), 추측 |
| Java(Maven, Gradle) | 한 프로그램에 같은 라이브러리는 한 버전 | 버전이 충돌하면 도구가 하나를 고르고, 고른 버전이 안 맞으면 실행 중에 깨질 수 있다(추측) | Spring 서버 | 문서(고르는 규칙), 추측(깨질 수 있다는 점) |

## 실제 사례

- event-stream(2018년): 주간 내려받기 약 200만 번인 패키지에 새 관리자가 들어와 `event-stream@3.3.6`에 의존 패키지 `flatmap-stream`을 더했다. `flatmap-stream@0.1.1`에 특정 비트코인 지갑 앱을 노리는 코드가 숨어 있었다. npm 보안 팀이 해당 버전을 지우고 event-stream 패키지를 넘겨받았다(사례: npm 블로그, Snyk 사후 분석). 캐럿 범위로 event-stream을 쓰던 프로젝트는 그 기간에 버전을 새로 고르면 문제 버전을 받을 수 있었다(추측).
- chalk, debug 등(2025년 9월 8일): 관리자 한 사람의 npm 계정이 피싱으로 넘어가, `debug@4.4.2`, `chalk@5.6.1` 같은 악성 버전이 올라왔다. Palo Alto Networks 분석은 18개 패키지, 약 2시간 공개로 보고한다. 악성 코드는 브라우저에서 암호화폐 거래를 가로채는 것이었다(사례: Semgrep, Palo Alto Networks 분석).
- 두 사례 모두 설치 스크립트(실험 3-2)가 아니라 패키지 코드 자체에 숨긴 경우다. 실험 3-2는 공격 경로 하나를 보여 줄 뿐이고, 이 사례들의 근거는 아니다.
- 잠금 파일이 피해를 줄였는지는 조건에 따라 다르다. 잠금 파일에 안전한 버전이 이미 적혀 있고, 그 기간에 `npm update`, 범위 변경, 잠금 파일 새로 만들기처럼 버전을 새로 고르는 일을 하지 않았다면 악성 버전을 받지 않는다(추측: 실험 2-2의 b처럼 잠금 파일이 범위를 만족하면 `npm install`은 버전을 올리지 않았다).

## 할 수 있어야 하는 일 확인 (직접 쓰기)

- [ ] `.js` 파일 하나가 ESM인지 CommonJS인지 확장자와 `package.json`의 `"type"`을 보고 말할 수 있다.
- [ ] ESM에서 CommonJS 패키지를 가져올 때 이름으로 못 가져오는 오류가 나면 고칠 수 있다.
- [ ] 캐럿 범위와 물결표 범위가 어떤 버전을 받아들이는지 0.x 버전까지 포함해 말할 수 있다.
- [ ] `npm install`과 `npm ci`가 다르게 동작하는 경우 세 가지를 실험으로 보일 수 있다.
- [ ] `npm audit` 결과에서 취약점 이름, 공지 번호, 심각도, 영향 범위를 읽고, `npm audit fix`가 고치지 못하는 경우를 설명할 수 있다.
- [ ] 설치 스크립트가 왜 위험한지 설명하고, 배포 이미지를 만들 때 막는 설정을 고를 수 있다.
- [ ] npm이 같은 패키지를 두 벌 까는 경우와 Java 빌드 도구가 한 버전을 고르는 규칙을 비교해 설명할 수 있다.

## 아직 모르는 것

- (6단계에서 확인함) npm 저장소에서 받은 패키지에는 `allowScripts`의 이름 항목이 적용됐다. `prisma@7.10.1`과 `@prisma/engines@7.10.1`을 `false`로 적자 두 설치 스크립트가 실행되지 않았고 경고도 사라졌다([6단계](06-db.md) 실험 5).
- `npm update`, `npm outdated`로 버전을 올리는 흐름은 이 단계에서 실험하지 않았다.
- 잠금 파일의 해시(`integrity`)가 내려받은 파일과 다르면 어떻게 되는지 확인하지 못했다.
- pnpm과 yarn은 설치하지 않았다. pnpm에 대해서는 설치 스크립트 기본값만 문서로 확인했다.
- Gradle 잠금(dependency locking)은 문서로만 봤다. Java와 Spring 학습 9단계(빌드와 시험)가 정리되면 그 문서와 잇는다.

## 참고 답

> Q4: 버전은 두 겹으로 고정한다. `package.json`에는 받아들일 범위(보통 캐럿 `^`)를 적고, 실제로 깐 버전은 잠금 파일(`package-lock.json`)에 적어 함께 커밋한다. 잠금 파일이 범위를 만족하면 `npm install`도 버전을 올리지 않았고(최신 2.1.3이 있어도 2.0.0 유지), `npm ci`는 잠금 파일과 어긋나면 멈추고 손으로 고친 `node_modules`도 되돌렸다(직접 확인). 그래서 배포와 시험 자동화는 `npm ci`로 한다. 정확한 버전만 적으면 `npm audit fix`가 보안 수정을 하지 못했고, 캐럿 범위면 `package.json`은 그대로 두고 잠금 파일의 버전을 올려 고쳤다(직접 확인).
>
> 새 패키지를 들일 때는 설치 스크립트를 조심한다. npm 11.19.1은 로컬 묶음 파일로 설치한 패키지의 설치 스크립트를 기본으로 실행하고 경고만 했다. `--ignore-scripts`는 실행을 막았고, `--strict-allow-scripts`는 설치를 실패로 멈췄다(직접 확인, `npm install`로). 배포 이미지에서는 이 둘 중 하나를 쓴다.
>
> 모듈 방식은 새 서버라면 ESM(`"type": "module"`)을 고른다. ESM에서 CommonJS 패키지는 기본값으로 가져올 수 있고, 맨 위 `await`를 쓸 수 있고, 순환 참조 실수를 오류로 드러냈다(직접 확인). 대신 일부 CommonJS 패키지는 이름으로 가져오지 못하고, CommonJS 쪽에서 맨 위 `await`를 쓰는 ESM을 `require`하면 실패했다(직접 확인).

## 참고 자료

- Node.js 24, Modules: Packages(`"type"` 필드, 확장자, 모듈 방식 판단): https://nodejs.org/docs/latest-v24.x/api/packages.html
- Node.js 24, Modules: CommonJS modules(`require()`로 ESM 불러오기, `ERR_REQUIRE_ASYNC_MODULE`, 순환 참조): https://nodejs.org/docs/latest-v24.x/api/modules.html
- Node.js 24, Modules: ECMAScript modules(CommonJS 가져오기와 이름 짐작): https://nodejs.org/docs/latest-v24.x/api/esm.html
- npm 11 문서, npm ci(`npm install`과의 차이 다섯 가지): https://docs.npmjs.com/cli/v11/commands/npm-ci. npm 11.19.1 설치 폴더의 `docs/content/commands/npm-ci.md`와 같은 내용을 확인했다.
- npm 11 문서, package-lock.json: https://docs.npmjs.com/cli/v11/configuring-npm/package-lock-json
- npm 11.19.1 설치 폴더의 문서 `docs/content/commands/npm-install-scripts.md`(설치 스크립트 허락 기록, "기본으로 막힌다"는 문장)와 `docs/content/using-npm/config.md`의 `strict-allow-scripts`, `allow-scripts`, `dangerously-allow-all-scripts`, `ignore-scripts` 항목
- npm 11.19.1 설치 폴더의 코드 `node_modules/@npmcli/arborist/lib/script-allowed.js`(허락 목록을 맞추는 방법)와 `node_modules/npm-pick-manifest/lib/index.js`(범위에서 버전을 고를 때 `latest` 태그를 먼저 봄)
- node-semver(캐럿, 물결표 범위 규칙): https://github.com/npm/node-semver
- pnpm 10 설정 문서(의존 패키지 설치 스크립트 허락 목록): https://pnpm.io/10.x/settings, 공급망 공격 대비: https://pnpm.io/supply-chain-security
- Maven, Introduction to the Dependency Mechanism(가장 가까운 정의를 고르는 규칙): https://maven.apache.org/guides/introduction/introduction-to-dependency-mechanism.html
- Gradle, Declaring Versions and Ranges(동적 버전, 잠금): https://docs.gradle.org/current/userguide/dependency_versions.html
- Gradle, Dependency Constraints and Conflict Resolution(가장 높은 버전 선택): https://docs.gradle.org/current/userguide/dependency_constraints_conflicts.html
- npm 블로그, Details about the event-stream incident(2018): https://blog.npmjs.org/post/180565383195/details-about-the-event-stream-incident
- Snyk, A post-mortem of the malicious event-stream backdoor: https://snyk.io/blog/a-post-mortem-of-the-malicious-event-stream-backdoor
- Semgrep, chalk, debug and color on npm compromised in new supply chain attack(2025): https://semgrep.dev/blog/2025/chalk-debug-and-color-on-npm-compromised-in-new-supply-chain-attack
- Palo Alto Networks, Breakdown: Widespread npm Supply Chain Attack(2025): https://www.paloaltonetworks.com/blog/cloud-security/npm-supply-chain-attack/
