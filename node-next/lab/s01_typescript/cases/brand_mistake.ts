// 실험 1-2: 브랜드(표식)를 붙이면 모양이 같은 번호라도 섞어 쓸 수 없다.
type BookId = number & { readonly __brand: "BookId" };
type MemberId = number & { readonly __brand: "MemberId" };

function loadBook(id: BookId): number {
  return id;
}
const memberId = 7 as MemberId;
loadBook(memberId); // 회원 번호를 책 번호 자리에 넣는 실수
loadBook(7); // 맨 숫자도 막힌다
