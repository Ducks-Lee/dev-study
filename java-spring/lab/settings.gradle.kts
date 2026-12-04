// Java와 Spring 학습 실습 코드 전체를 묶는 Gradle 설정이다.
// 단계마다 하위 프로젝트(폴더) 하나를 두고, 아래 include 목록에 추가한다.

plugins {
    // 기준 JDK(25)가 이 컴퓨터에 없으면 Gradle이 내려받아 사용자 폴더의 .gradle/jdks 에 둔다.
    // 시스템 전체 설정(PATH, JAVA_HOME)은 바꾸지 않는다.
    id("org.gradle.toolchains.foojay-resolver-convention") version "1.0.0"
}

rootProject.name = "java-spring-lab"

include("s01_setup")
include("s02_types")
include("s03_objects")
include("s04_inheritance")
