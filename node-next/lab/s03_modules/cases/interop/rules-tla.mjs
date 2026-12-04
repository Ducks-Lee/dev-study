// ESM 모듈. 맨 위에서 기다린다(설정을 불러오는 흉내).
const config = await Promise.resolve({ maxRentals: 3 });
export const MAX_RENTALS = config.maxRentals;
