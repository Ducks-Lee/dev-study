// 3단계: 클래스와 객체.
// 책(값), 회원(번호로 구별하는 객체), 대여 기록(상태가 한 번 바뀌는 객체)을 만들고,
// 바뀌면 안 되는 값을 지키는 방법과 "같다"를 정하는 방법을 비교한다.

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
    // ./gradlew :s03_objects:run 으로 실행할 때 부를 클래스
    mainClass = "library.App"
}
