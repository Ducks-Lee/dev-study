import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

// 실험 8. 타입 선택이 속도와 메모리에 주는 영향.
// System.nanoTime으로 회차를 재는 간단한 방법이다. JIT이 데워지도록 앞 회차를 버리고 뒤 회차의 중앙값을 쓴다.
// 정밀한 측정은 24단계에서 JMH로 다시 한다.
public class Perf {

    static final int N = 5_000_000;
    static volatile Object sink;   // 결과를 어딘가에 써야 JIT이 계산을 없애 버리지 않는다

    public static void main(String[] args) {
        int rounds = args.length > 0 ? Integer.parseInt(args[0]) : 15;
        timeSums(rounds);
        measureMemory();
        timeStrings();
    }

    // 람다 안에서 쓰는 지역 변수는 값을 다시 넣지 않는 변수(effectively final)여야 한다.
    // 그래서 배열을 이 메서드의 지역 변수로 두고, 메서드가 끝나면 GC가 치울 수 있게 한다.
    static void timeSums(int rounds) {
        long[] prims = new long[N];
        List<Long> boxed = new ArrayList<>(N);
        double[] doubles = new double[N];
        BigDecimal[] decimals = new BigDecimal[N];
        for (int i = 0; i < N; i++) {
            long fee = 100 + (i % 5_000);          // 100원부터 5,099원까지
            prims[i] = fee;
            boxed.add(fee);
            doubles[i] = fee + 0.5;
            decimals[i] = BigDecimal.valueOf(fee * 10 + 5, 1);   // fee.5
        }

        report("long[] 합계", rounds, () -> {
            long s = 0;
            for (long v : prims) s += v;
            sink = s;
        });
        report("List<Long> 합계 (풀어서 더함)", rounds, () -> {
            long s = 0;
            for (Long v : boxed) s += v;
            sink = s;
        });
        report("Long 변수에 누적 (더할 때마다 풀고 다시 감쌈)", rounds, () -> {
            Long s = 0L;
            for (long v : prims) s += v;
            sink = s;
        });
        report("double[] 합계", rounds, () -> {
            double s = 0;
            for (double v : doubles) s += v;
            sink = s;
        });
        report("BigDecimal[] 합계", rounds, () -> {
            BigDecimal s = BigDecimal.ZERO;
            for (BigDecimal v : decimals) s = s.add(v);
            sink = s;
        });

    }

    // 메모리: 사용 중인 힙 크기의 차이로 어림한다(GC를 부른 뒤 잰다). 정확한 객체 크기는 31단계에서 도구로 본다.
    static void measureMemory() {
        sink = null;
        System.out.printf("memory long[1,000,000] : %.1f MiB%n", measure(() -> {
            long[] a = new long[1_000_000];
            for (int i = 0; i < a.length; i++) a[i] = 1_000 + i;
            return a;
        }));
        System.out.printf("memory ArrayList<Long> 1,000,000 : %.1f MiB%n", measure(() -> {
            List<Long> l = new ArrayList<>(1_000_000);
            for (int i = 0; i < 1_000_000; i++) l.add(1_000L + i);
            return l;
        }));
        System.out.printf("memory BigDecimal[1,000,000] : %.1f MiB%n", measure(() -> {
            BigDecimal[] a = new BigDecimal[1_000_000];
            for (int i = 0; i < a.length; i++) a[i] = BigDecimal.valueOf(10_005L + i * 10L, 1);
            return a;
        }));

    }

    static void timeStrings() {
        // 글자 이어 붙이기: String은 바뀌지 않는 객체라 += 할 때마다 새 글자를 만든다.
        report("String += 20,000번", 5, () -> {
            String s = "";
            for (int i = 0; i < 20_000; i++) s += "책";
            sink = s;
        });
        report("StringBuilder.append 20,000번", 5, () -> {
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < 20_000; i++) sb.append("책");
            sink = sb.toString();
        });
    }

    static void report(String label, int rounds, Runnable body) {
        long[] times = new long[rounds];
        for (int r = 0; r < rounds; r++) {
            long start = System.nanoTime();
            body.run();
            times[r] = (System.nanoTime() - start) / 1_000;
        }
        // 앞 1/3 회차는 데우는 회차로 보고 버린다.
        long[] measured = Arrays.copyOfRange(times, rounds / 3, rounds);
        Arrays.sort(measured);
        int n = measured.length;
        // 중앙값: 개수가 짝수면 가운데 두 값의 평균
        double median = n % 2 == 1 ? measured[n / 2] : (measured[n / 2 - 1] + measured[n / 2]) / 2.0;
        System.out.printf("time %s : first %d us, median_after_warmup %.0f us (measured %d rounds: %s)%n",
                label, times[0], median, n, Arrays.toString(measured));
    }

    interface Maker { Object make(); }

    static double measure(Maker maker) {
        Runtime rt = Runtime.getRuntime();
        gc();
        long before = rt.totalMemory() - rt.freeMemory();
        Object kept = maker.make();
        gc();
        long after = rt.totalMemory() - rt.freeMemory();
        sink = kept;
        sink = null;
        return (after - before) / 1024.0 / 1024.0;
    }

    static void gc() {
        for (int i = 0; i < 3; i++) {
            System.gc();
            try { Thread.sleep(50); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        }
    }
}
