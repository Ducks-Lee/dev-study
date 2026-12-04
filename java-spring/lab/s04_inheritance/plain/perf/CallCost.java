import java.util.Arrays;

/**
 * 실험 8. 등급별 규칙을 고르는 방법에 따라 호출 비용이 다른가.
 * 원소 100만 개 배열을 돌며 한도를 더한다 × 20바퀴. 회차를 25번 재고 앞 5번을 버린 뒤 20번의 중앙값(가운데 두 값의 평균)을 적는다.
 *   ① 인터페이스 호출, 배열에 구현 클래스 1종만
 *   ② 인터페이스 호출, 2종을 번갈아
 *   ③ 인터페이스 호출, 4종을 돌아가며
 *   ④ sealed 인터페이스 + record 4종, 패턴 switch
 *   ⑤ enum 4개, 상수의 필드 읽기
 * 이 측정은 JMH(24단계) 없이 System.nanoTime으로 잰 것이다. JIT 컴파일러의 결정에 따라 달라지므로 "몇 배 차이인가"의 크기만 본다.
 */
public class CallCost {

    interface Policy {
        int limit();
    }

    static final class P0 implements Policy {
        public int limit() { return 3; }
    }

    static final class P1 implements Policy {
        public int limit() { return 5; }
    }

    static final class P2 implements Policy {
        public int limit() { return 2; }
    }

    static final class P3 implements Policy {
        public int limit() { return 7; }
    }

    sealed interface Kind permits K0, K1, K2, K3 {
    }

    record K0() implements Kind {
    }

    record K1() implements Kind {
    }

    record K2() implements Kind {
    }

    record K3() implements Kind {
    }

    enum Grade {
        G0(3), G1(5), G2(2), G3(7);

        final int limit;

        Grade(int limit) {
            this.limit = limit;
        }
    }

    static final int N = 1_000_000;
    static final int LAPS = 20;
    static long sink;

    static Policy[] policies(int kinds) {
        Policy[] all = {new P0(), new P1(), new P2(), new P3()};
        Policy[] a = new Policy[N];
        for (int i = 0; i < N; i++) {
            a[i] = all[i % kinds];
        }
        return a;
    }

    static long sumPolicies(Policy[] a) {
        long sum = 0;
        for (int lap = 0; lap < LAPS; lap++) {
            for (Policy p : a) {
                sum += p.limit();
            }
        }
        return sum;
    }

    static long sumKinds(Kind[] a) {
        long sum = 0;
        for (int lap = 0; lap < LAPS; lap++) {
            for (Kind k : a) {
                sum += switch (k) {
                    case K0 x -> 3;
                    case K1 x -> 5;
                    case K2 x -> 2;
                    case K3 x -> 7;
                };
            }
        }
        return sum;
    }

    static long sumGrades(Grade[] a) {
        long sum = 0;
        for (int lap = 0; lap < LAPS; lap++) {
            for (Grade g : a) {
                sum += g.limit;
            }
        }
        return sum;
    }

    interface Body {
        long run();
    }

    /** 중앙값, 최솟값, 최댓값을 "중앙값 (최소–최대)" 모양 글자로 돌려준다. */
    static String stats(Body body, int rounds, int warmup) {
        double[] ns = new double[rounds - warmup];   // 회차마다 호출 한 번당 ns
        for (int r = 0; r < rounds; r++) {
            long t0 = System.nanoTime();
            sink += body.run();
            long t1 = System.nanoTime();
            if (r >= warmup) {
                ns[r - warmup] = (t1 - t0) / (double) ((long) N * LAPS);
            }
        }
        Arrays.sort(ns);
        int m = ns.length / 2;
        double median = ns.length % 2 == 0 ? (ns[m - 1] + ns[m]) / 2 : ns[m];
        return String.format("%.3f ns/호출 (최소 %.3f, 최대 %.3f)", median, ns[0], ns[ns.length - 1]);
    }

    public static void main(String[] args) {
        int rounds = args.length > 0 ? Integer.parseInt(args[0]) : 25;
        int warmup = 5;
        Policy[] mono = policies(1);
        Policy[] bi = policies(2);
        Policy[] mega = policies(4);
        Kind[] allKinds = {new K0(), new K1(), new K2(), new K3()};
        Kind[] kinds = new Kind[N];
        Grade[] grades = new Grade[N];
        for (int i = 0; i < N; i++) {
            kinds[i] = allKinds[i % 4];
            grades[i] = Grade.values()[i % 4];
        }
        System.out.println("① 인터페이스, 1종: " + stats(() -> sumPolicies(mono), rounds, warmup));
        System.out.println("② 인터페이스, 2종: " + stats(() -> sumPolicies(bi), rounds, warmup));
        System.out.println("③ 인터페이스, 4종: " + stats(() -> sumPolicies(mega), rounds, warmup));
        System.out.println("④ sealed 패턴 switch, 4종: " + stats(() -> sumKinds(kinds), rounds, warmup));
        System.out.println("⑤ enum 필드, 4종: " + stats(() -> sumGrades(grades), rounds, warmup));
        System.out.println("(결과를 버리지 않게 모은 값: " + sink + ")");
    }
}
