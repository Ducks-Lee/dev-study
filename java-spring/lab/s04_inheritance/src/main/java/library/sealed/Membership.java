package library.sealed;

import java.time.LocalDate;
import java.util.Objects;

/**
 * 방법 D: sealed 인터페이스 + record + 패턴 switch.
 *
 * <p>등급의 종류를 permits 목록으로 닫는다. sealed가 막는 것은 "직접" 구현하는 타입이다. 이 목록 밖의 클래스는
 * Membership을 직접 구현할 수 없다(컴파일 오류). 허락받은 세 타입이 모두 record(자동으로 final)라서 그 아래로도
 * 더 내려갈 수 없고, 그래서 등급의 종류 전체가 닫힌다. 허락받은 타입이 non-sealed였다면 그 아래는 다시 열린다.
 *
 * <p>종류가 닫혀 있으므로, 등급에 따라 갈라지는 switch 식(또는 패턴을 쓴 switch 문)에 default를 쓰지 않으면 컴파일러가
 * "빠진 종류가 없는지"를 검사한다. 새 등급을 permits에 더하면 그런 switch 가운데 새 등급을 다루지 않는 곳이 컴파일 오류가 된다
 * (실험 2 마). if 사슬, default가 있는 switch, 새 등급의 할인율이 맞는지는 이 검사의 범위 밖이다.
 *
 * <p>방법 B(열린 인터페이스)와 반대로, 규칙(동작)은 종류 안이 아니라 {@link MembershipRules} 한 곳에 모은다.
 * 종류마다 다른 "값"(학생증 만료일)은 그 종류의 record 칸에 둔다. 방법 C(enum)와 달리 회원마다 다른 값을 담을 수 있다.
 */
public sealed interface Membership permits Membership.Regular, Membership.Premium, Membership.Student {

    /** 일반 회원. */
    record Regular() implements Membership {
    }

    /** 우수 회원. */
    record Premium() implements Membership {
    }

    /** 학생 회원. 학생증 만료일을 담는다. */
    record Student(LocalDate cardExpiresOn) implements Membership {
        public Student {
            Objects.requireNonNull(cardExpiresOn, "cardExpiresOn");
        }
    }
}
