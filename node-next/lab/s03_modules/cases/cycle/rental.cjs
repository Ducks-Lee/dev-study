const member = require("./member.cjs");
// member.cjs가 아직 끝까지 실행되지 않은 상태라서 module.exports가 빈 객체다.
// member.cjs는 끝에서 module.exports를 새 객체로 바꾼다. 여기서 받아 둔 member는 그 빈 객체 그대로 남는다.
module.exports = { sawMax: member.MAX, sawKeys: Object.keys(member), laterMax: () => member.MAX };
