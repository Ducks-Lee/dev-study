// 같은 계산을 여러 번 되풀이하면서 한 번마다 걸린 시간을 잰다.
// JVM은 처음에는 바이트코드를 한 줄씩 해석해서 실행하다가, 자주 쓰는 코드를
// 기계어로 바꿔(JIT 컴파일) 빠르게 실행한다. 그래서 앞 회차가 느릴 것이다.
public class Warmup {

    static int countPrimes(int limit) {
        int count = 0;
        for (int n = 2; n < limit; n++) {
            boolean prime = true;
            for (int d = 2; (long) d * d <= n; d++) {
                if (n % d == 0) {
                    prime = false;
                    break;
                }
            }
            if (prime) {
                count++;
            }
        }
        return count;
    }

    public static void main(String[] args) {
        int rounds = args.length > 0 ? Integer.parseInt(args[0]) : 10;
        int limit = args.length > 1 ? Integer.parseInt(args[1]) : 200_000;
        for (int r = 1; r <= rounds; r++) {
            long start = System.nanoTime();
            int result = countPrimes(limit);
            long micros = (System.nanoTime() - start) / 1_000;
            System.out.printf("round %d: %d us (primes=%d)%n", r, micros, result);
        }
    }
}
