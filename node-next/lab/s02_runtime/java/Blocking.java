// 2단계 Java 비교. HTTP 서버는 띄우지 않는다. 요청 하나를 작업 하나로 보고, 실행기(스레드 묶음)에 넣어 처리한다.
// 실행(JDK 21 이상): java java/Blocking.java
//
// 실험 A. 계산 요청 4개(각 200ms) 뒤 10ms에 가벼운 요청 하나를 넣고, 가벼운 요청이 끝날 때까지 걸린 시간을 잰다.
//   - 스레드 8개 묶음: 요청마다 스레드를 따로 쓰는 서버(Spring MVC의 기본 방식과 같은 모양)
//   - 스레드 1개 묶음: Node.js의 이벤트 루프에서 동기 계산이 줄을 서는 모양만 흉내 낸다.
//     (Node.js는 기다리는 동안 다음 요청을 처리하지만, 이 실행기는 Thread.sleep 동안 다음 작업을 시작하지 못한다)
//   - 계산은 CPU 시간이 아니라 시계로 200ms가 지날 때까지 돈다.
// 실험 B. 100ms 기다리는 요청을 한꺼번에 넣고 모두 끝날 때까지 걸린 시간을 잰다.
//   - 플랫폼 스레드(운영체제 스레드 하나에 연결된 Java 스레드) 10개 묶음에 200개
//   - 가상 스레드(요청마다 하나)에 같은 200개, 그리고 10,000개
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

public class Blocking {
    static void spin(long ms) {
        long end = System.nanoTime() + ms * 1_000_000;
        while (System.nanoTime() < end) {
            // 일부러 시간만 쓴다
        }
    }

    // 가벼운 요청이 끝날 때까지 걸린 시간(ms, 소수 첫째 자리까지)
    static double lightRequestMs(ExecutorService pool) throws Exception {
        for (int i = 0; i < 4; i++) pool.submit(() -> spin(200));
        Thread.sleep(10);
        long t = System.nanoTime();
        pool.submit(() -> { }).get();
        return Math.round((System.nanoTime() - t) / 100_000.0) / 10.0;
    }

    static long waitAll(ExecutorService pool, int n) throws Exception {
        long t = System.nanoTime();
        List<Future<?>> fs = new ArrayList<>();
        for (int i = 0; i < n; i++) {
            fs.add(pool.submit(() -> {
                Thread.sleep(100);
                return null;
            }));
        }
        for (Future<?> f : fs) f.get();
        return (System.nanoTime() - t) / 1_000_000;
    }

    public static void main(String[] args) throws Exception {
        double eight;
        double one;
        try (ExecutorService pool = Executors.newFixedThreadPool(8)) {
            lightRequestMs(pool); // 준비 운동
            Thread.sleep(1000);
            eight = lightRequestMs(pool);
        }
        try (ExecutorService pool = Executors.newSingleThreadExecutor()) {
            one = lightRequestMs(pool);
        }
        long fixed10;
        long virtual200;
        long virtual10000;
        try (ExecutorService pool = Executors.newFixedThreadPool(10)) {
            fixed10 = waitAll(pool, 200);
        }
        try (ExecutorService pool = Executors.newVirtualThreadPerTaskExecutor()) {
            virtual200 = waitAll(pool, 200);
        }
        try (ExecutorService pool = Executors.newVirtualThreadPerTaskExecutor()) {
            virtual10000 = waitAll(pool, 10_000);
        }
        System.out.printf(java.util.Locale.ROOT,
            "{\"java\":\"%s\",\"lightWithPool8Ms\":%.1f,\"lightWithPool1Ms\":%.1f,\"fixed10x200WaitMs\":%d,\"virtual200WaitMs\":%d,\"virtual10000WaitMs\":%d}%n",
            System.getProperty("java.version"), eight, one, fixed10, virtual200, virtual10000);
    }
}
