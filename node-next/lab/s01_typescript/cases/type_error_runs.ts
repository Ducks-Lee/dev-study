// 실험 3-2: 타입 오류가 있는 파일. tsc는 오류를 내지만 node는 그대로 실행한다.
const stock: number = "2" as unknown as number; // 거짓 단언
const wrong: number = "3"; // 타입 오류
console.log(JSON.stringify({ sum1: stock + 1, sum2: wrong + 1 }));
