/**
 * 실험 6. default 메서드가 겹칠 때.
 *   a. 두 인터페이스의 같은 default 메서드 → 구현 클래스가 직접 정의해야 한다(안 하면 컴파일 오류, bad/Conflict.java)
 *      직접 정의하면서 한쪽을 골라 부를 수 있다: Notifier.super.channel()
 *   b. 부모 클래스와 인터페이스가 같은 메서드를 가지면 클래스 쪽이 이긴다
 *   c. 인터페이스를 더 구체적으로 넓힌 인터페이스가 있으면 그쪽이 이긴다
 */
public class Defaults {

    interface Notifier {
        default String channel() {
            return "메일";
        }
    }

    interface Messenger {
        default String channel() {
            return "문자";
        }
    }

    static class Both implements Notifier, Messenger {
        @Override
        public String channel() {
            return Notifier.super.channel() + "+" + Messenger.super.channel();
        }
    }

    static class BaseService {
        public String channel() {
            return "부모 클래스의 앱 알림";
        }
    }

    static class Service extends BaseService implements Notifier {
    }

    interface UrgentNotifier extends Notifier {
        @Override
        default String channel() {
            return "전화";
        }
    }

    static class Urgent implements Notifier, UrgentNotifier {
    }

    public static void main(String[] args) {
        System.out.println("a. Both.channel() = " + new Both().channel());
        System.out.println("b. Service.channel() = " + new Service().channel());
        System.out.println("c. Urgent.channel() = " + new Urgent().channel());
    }
}
