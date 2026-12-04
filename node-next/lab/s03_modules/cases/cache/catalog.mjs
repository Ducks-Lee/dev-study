// 처음 불러올 때 한 번 실행되는 코드. 실행될 때마다 전역 카운터를 올린다.
globalThis.catalogLoads = (globalThis.catalogLoads ?? 0) + 1;
export const books = [];
export function add(title) {
  books.push(title);
}
