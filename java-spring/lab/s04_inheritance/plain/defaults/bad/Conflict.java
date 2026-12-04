// 같은 이름의 default 메서드를 가진 인터페이스 둘을 구현하고 직접 정의하지 않으면 컴파일 오류다.
public class Conflict {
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
    }
}
