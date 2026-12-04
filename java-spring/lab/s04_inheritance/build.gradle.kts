// 4단계: 상속, 인터페이스, 다형성.
// 회원 등급(일반, 우수, 학생)마다 다른 대여 한도와 연체료 할인을 네 가지 방법(상속, 인터페이스, enum, sealed)으로 나눠 보고,
// 새 등급이 생겼을 때 고칠 곳을 컴파일러가 알려 주는지 비교한다.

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
    // ./gradlew :s04_inheritance:run 으로 실행할 때 부를 클래스
    mainClass = "library.App"
}
