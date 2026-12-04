// 버전 범위 판단(규칙 계층). npm이 쓰는 semver 라이브러리로 "이 범위에 어떤 버전이 들어가는가"를 계산한다.
// 패키지 저장소(registry)에 묻는 일은 여기서 하지 않는다. 버전 목록은 부르는 쪽이 넘긴다.
import semver from "semver";

/** 범위에 들어가는 버전만 순서대로 돌려준다. 미리 보기 버전(예: 3.0.0-beta.2)은 범위에 적힌 경우가 아니면 빠진다. */
export function matchingVersions(range: string, versions: readonly string[]): string[] {
  return versions.filter((v) => semver.satisfies(v, range)).sort(semver.compare);
}

/**
 * 범위에 드는 가장 높은 버전(semver 계산). 없으면 null.
 * npm이 실제로 고르는 버전과 늘 같지는 않다. npm은 latest 태그가 가리키는 버전이 범위 안이면 그 버전을 먼저 고른다
 * (npm 11.19.1에 들어 있는 npm-pick-manifest). 실험한 ms는 latest 태그가 정식 버전 중 가장 높은 2.1.3이라 둘이 같았다.
 */
export function newestInRange(range: string, versions: readonly string[]): string | null {
  return semver.maxSatisfying([...versions], range);
}

/** 잠금 파일에 적힌 버전이 package.json 범위를 만족하는가. 만족하지 않으면 npm ci는 멈춘다. */
export function lockFitsRange(lockedVersion: string, range: string): boolean {
  return semver.satisfies(lockedVersion, range);
}

/** 두 범위가 겹치는가. 겹치지 않으면 npm은 같은 패키지를 두 벌 깔아야 한다(node_modules 안에 중첩). */
export function rangesOverlap(a: string, b: string): boolean {
  return semver.intersects(a, b);
}
