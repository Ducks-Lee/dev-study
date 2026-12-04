// 모든 단계 프로젝트에 공통으로 적용하는 설정이다.

subprojects {
    plugins.withType<JavaPlugin> {
        extensions.configure<JavaPluginExtension> {
            // 기준 Java 버전과 배포판. PATH나 JAVA_HOME의 java와 상관없이 이 JDK로 컴파일하고 시험한다.
            // 고정되는 것은 주 버전(25)과 배포판이다. 패치 버전(25.0.x)은 컴퓨터마다 다를 수 있다.
            toolchain {
                languageVersion = JavaLanguageVersion.of(25)
                vendor = JvmVendorSpec.ADOPTIUM
            }
        }
    }

    tasks.withType<JavaCompile>().configureEach {
        // 소스 파일을 UTF-8로 읽는다. JDK 18부터 기본값이 UTF-8이지만, 빌드 설정에 적어 두면 JDK가 바뀌어도 같다.
        options.encoding = "UTF-8"
    }

    repositories {
        mavenCentral()
    }

    tasks.withType<Test>().configureEach {
        useJUnitPlatform()
        testLogging {
            events("passed", "failed", "skipped")
        }
    }
}
