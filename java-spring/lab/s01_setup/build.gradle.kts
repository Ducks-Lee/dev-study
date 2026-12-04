// 1단계: 개발 환경과 첫 프로그램.
// 책 목록을 콘솔에 출력하는 작은 프로그램과 그 시험이다.

plugins {
    application
}

dependencies {
    testImplementation(platform("org.junit:junit-bom:6.1.3"))
    testImplementation("org.junit.jupiter:junit-jupiter")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

application {
    // ./gradlew :s01_setup:run 으로 실행할 때 부를 클래스
    mainClass = "library.App"
}

tasks.jar {
    // java -jar 로 바로 실행할 수 있게 실행할 클래스를 jar 안내 파일(MANIFEST.MF)에 적는다.
    manifest {
        attributes["Main-Class"] = "library.App"
    }
}
