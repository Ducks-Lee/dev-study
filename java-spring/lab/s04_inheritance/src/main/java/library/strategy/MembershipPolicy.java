package library.strategy;

import library.LateFees;

import java.time.LocalDate;
import java.util.Objects;

/**
 * 방법 B: 인터페이스. 등급마다 이 인터페이스를 구현한 클래스를 하나씩 만든다.
 *
 * <p>공통 흐름은 default 메서드로 둔다. 방법 A와 다른 점:
 * <ul>
 *   <li>인터페이스는 필드(상태)를 가질 수 없다. 공통 흐름이 쓰는 값은 모두 메서드로 물어본다</li>
 *   <li>default 메서드는 final로 막을 수 없다. 구현 클래스가 canRent를 다시 정의해 규칙을 바꿀 수 있다</li>
 *   <li>한 클래스가 인터페이스 여러 개를 구현할 수 있다. 클래스 상속은 하나뿐이다</li>
 *   <li>누구나 새 구현을 더할 수 있다(sealed가 아니므로). 그래서 "등급이 모두 몇 개인지"를 컴파일러가 모른다</li>
 * </ul>
 *
 * <p>규칙은 방법 A와 같다. 지금 빌린 권수 0 이상 100 이하, 기준 날짜 null 불가. 검사 순서도 같다(null 확인 → 범위 확인).
 *
 * <p>공개 조회 메서드({@link #rentalLimit}, {@link #discountPercent})는 구현 클래스가 직접 정의하므로, "기준 날짜가 null이면
 * NullPointerException"을 인터페이스가 강제할 수 없다. 방법 A는 부모의 final 메서드 한 곳에서 검사하지만, 여기서는 구현마다
 * 같은 검사를 되풀이해야 한다. 이 저장소의 세 구현은 모두 검사한다(ApproachesTest). 새 구현이 빠뜨려도 컴파일러는 알려 주지 않는다.
 */
public interface MembershipPolicy {

    int MAX_CURRENT_LOANS = 100;   // 인터페이스의 필드는 자동으로 public static final 이다

    int rentalLimit(LocalDate on);

    int discountPercent(LocalDate on);

    String name();

    default boolean canRent(int currentLoans, LocalDate on) {
        Objects.requireNonNull(on, "on");
        if (currentLoans < 0 || currentLoans > MAX_CURRENT_LOANS) {
            throw new IllegalArgumentException("지금 빌린 권수는 0 이상 " + MAX_CURRENT_LOANS + " 이하여야 한다: " + currentLoans);
        }
        return currentLoans < rentalLimit(on);
    }

    default long lateFeeWon(long listPriceWon, long overdueDays, LocalDate on) {
        Objects.requireNonNull(on, "on");
        return LateFees.feeWon(listPriceWon, overdueDays, discountPercent(on));
    }
}
