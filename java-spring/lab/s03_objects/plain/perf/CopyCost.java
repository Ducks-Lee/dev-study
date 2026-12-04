import java.lang.management.ManagementFactory;
import java.util.Arrays;

/**
 * 실험 8. 값을 바꿀 때 "필드를 고치기"와 "바뀐 새 객체 만들기"의 비용.
 *
 * 네 가지를 잰다.
 *   ① 객체 하나의 정가를 1,000만 번 고친다(setter)
 *   ② 정가만 바꾼 새 record를 1,000만 번 만든다. 새 객체는 다음 회차에만 쓰이고 바깥으로 나가지 않는다
 *   ③ 객체 100만 개를 배열에 두고, 각 객체의 정가를 고친다(setter) × 10바퀴
 *   ④ record 100만 개를 배열에 두고, 각 칸을 정가만 바꾼 새 record로 바꿔 넣는다 × 10바퀴
 * 회차마다 걸린 시간(µs)과 이 스레드가 할당한 바이트 수(JVM이 세는 값)를 적는다.
 * 15회를 재서 앞 5회를 버리고, 남은 10회의 중앙값(가운데 두 값의 평균)을 적는다.
 */
public class CopyCost {

    static final class MutableBook {
        private final String title;
        private long price;

        MutableBook(String title, long price) {
            this.title = title;
            this.price = price;
        }

        long price() { return price; }
        void setPrice(long price) { this.price = price; }
    }

    record Book(String title, long price) {
        Book withPrice(long newPrice) {
            return new Book(title, newPrice);
        }
    }

    static final int LOOP = 10_000_000;
    static final int OBJECTS = 1_000_000;
    static final int LAPS = 10;

    static long sink;   // 결과를 버리지 않게 모아 두는 곳

    static final com.sun.management.ThreadMXBean THREADS =
            (com.sun.management.ThreadMXBean) ManagementFactory.getThreadMXBean();

    static long allocated() {
        return THREADS.getThreadAllocatedBytes(Thread.currentThread().threadId());
    }

    static long singleSetter() {
        MutableBook book = new MutableBook("Effective Java", 0);
        long sum = 0;
        for (int i = 0; i < LOOP; i++) {
            book.setPrice(i);
            sum += book.price();
        }
        return sum;
    }

    static long singleCopy() {
        Book book = new Book("Effective Java", 0);
        long sum = 0;
        for (int i = 0; i < LOOP; i++) {
            book = book.withPrice(i);
            sum += book.price();
        }
        return sum;
    }

    static MutableBook[] mutables;
    static Book[] records;

    static long arraySetter() {
        long sum = 0;
        for (int lap = 0; lap < LAPS; lap++) {
            for (int k = 0; k < OBJECTS; k++) {
                mutables[k].setPrice(k + lap);
                sum += mutables[k].price();
            }
        }
        return sum;
    }

    static long arrayCopy() {
        long sum = 0;
        for (int lap = 0; lap < LAPS; lap++) {
            for (int k = 0; k < OBJECTS; k++) {
                records[k] = records[k].withPrice(k + lap);
                sum += records[k].price();
            }
        }
        return sum;
    }

    interface Work {
        long run();
    }

    static void measure(String label, Work work, int rounds) {
        long[] micros = new long[rounds];
        long[] bytes = new long[rounds];
        for (int r = 0; r < rounds; r++) {
            long a0 = allocated();
            long t0 = System.nanoTime();
            sink += work.run();
            micros[r] = (System.nanoTime() - t0) / 1_000;
            bytes[r] = allocated() - a0;
        }
        long[] kept = Arrays.copyOfRange(micros, 5, rounds);
        long[] keptBytes = Arrays.copyOfRange(bytes, 5, rounds);
        System.out.printf("%s | 첫 회차 %,dµs, 중앙값 %,.1fµs | 할당: 첫 회차 %,d바이트, 중앙값 %,.1f바이트%n",
                label, micros[0], median(kept), bytes[0], median(keptBytes));
        System.out.println("    회차별 µs: " + Arrays.toString(micros));
        System.out.println("    회차별 할당 바이트: " + Arrays.toString(bytes));
    }

    static double median(long[] values) {
        long[] sorted = values.clone();
        Arrays.sort(sorted);
        int n = sorted.length;
        return n % 2 == 1 ? sorted[n / 2] : (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0;
    }

    public static void main(String[] args) {
        int rounds = args.length > 0 ? Integer.parseInt(args[0]) : 15;
        mutables = new MutableBook[OBJECTS];
        records = new Book[OBJECTS];
        for (int k = 0; k < OBJECTS; k++) {
            mutables[k] = new MutableBook("Effective Java", k);
            records[k] = new Book("Effective Java", k);
        }
        measure("① 객체 하나 setter × 1,000만        ", CopyCost::singleSetter, rounds);
        measure("② 새 record 만들기 × 1,000만        ", CopyCost::singleCopy, rounds);
        measure("③ 객체 100만 개 setter × 10바퀴      ", CopyCost::arraySetter, rounds);
        measure("④ record 100만 개 새로 만들어 바꿔 넣기 × 10바퀴", CopyCost::arrayCopy, rounds);
        System.out.println("(결과 합계를 버리지 않으려고 모은 값: " + sink + ")");
    }
}
