// ESM 모듈. 맨 위에서 기다리는 코드(top-level await)가 없다.
export const MAX_RENTALS = 3;
export function canRent(count) {
  return count < MAX_RENTALS;
}
