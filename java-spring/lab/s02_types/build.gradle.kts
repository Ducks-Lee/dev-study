// 2단계: 타입과 기본 문법.
// 연체료 계산을 세 가지 타입(double, long, BigDecimal)으로 만들어 비교하고,
// 날짜 계산(반납 기한, 연체 일수)을 java.time으로 한다.

plugins {
    application
}

dependencies {
    testImplementation(platform("org.junit:junit-bom:6.1.3"))
    testImplementation("org.junit.jupiter:junit-jupiter")
    testImplementation("org.junit.jupiter:junit-jupiter-params")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

application {
    // ./gradlew :s02_types:run 으로 실행할 때 부를 클래스
    mainClass = "library.App"
}
