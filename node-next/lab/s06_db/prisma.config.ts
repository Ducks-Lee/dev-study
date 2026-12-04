// Prisma 7 설정 파일. 접속 주소는 환경 변수 DATABASE_URL이 있으면 그것을, 없으면 실험용 DB를 쓴다.
import { defineConfig } from "prisma/config";

export default defineConfig({
  schema: "prisma/schema.prisma",
  migrations: { path: "prisma/migrations" },
  datasource: {
    url: process.env.DATABASE_URL ?? "postgresql://nn:study@127.0.0.1:5590/library_test",
  },
});
