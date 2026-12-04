// Zod 오류를 RFC 9457 Problem Details로 바꾸는 표현 계층 함수.
// 모양과 판단 순서(415 → 400 → 404 → 422)는 API 3단계(api/03-validation-errors.md)에서 정한 것을 따른다.
// errors, code, pointer, parameter는 RFC 9457이 정한 필드가 아니라 이 API가 더한 확장 필드다.
import type { z } from "zod";

export const PROBLEM_BASE = "https://example.com/problems/";

export type ProblemItem = { detail: string; code: string; pointer?: string; parameter?: string };

export type Problem = {
  type: string;
  title: string;
  status: number;
  detail: string;
  instance: string;
  errors?: ProblemItem[];
  [extension: string]: unknown;
};

export function problem(
  status: number,
  detail: string,
  opts: { typeSlug?: string; title?: string; extra?: Record<string, unknown> } = {},
): Problem {
  return {
    type: opts.typeSlug ? PROBLEM_BASE + opts.typeSlug : "about:blank",
    title: opts.title ?? STATUS_TITLE[status] ?? "Error",
    status,
    detail,
    instance: `urn:uuid:${crypto.randomUUID()}`,
    ...opts.extra,
  };
}

const STATUS_TITLE: Record<number, string> = {
  400: "Bad Request",
  404: "Not Found",
  409: "Conflict",
  413: "Content Too Large",
  415: "Unsupported Media Type",
  422: "Unprocessable Content",
  500: "Internal Server Error",
};

// JSON 포인터(RFC 6901)를 URI 조각으로 쓴다. 칸 이름의 '~'는 '~0'으로, '/'는 '~1'로 바꾸고, 공백 같은 글자는 퍼센트 인코딩한다.
// 예: ["a/b~c %"] → "#/a~1b~0c%20%25". 경로가 비면 본문 전체를 뜻하는 "#".
// JSON 키에는 짝이 없는 서로게이트(반쪽 글자, JSON에서 "\ud800"처럼 적은 것)가 올 수 있다. encodeURIComponent는 그런 글자에
// 오류를 던지므로 toWellFormed()로 먼저 대체 글자(U+FFFD)로 바꾼다. 그 칸의 위치 표시는 정확하지 않을 수 있지만 422 응답은 나간다.
export function toPointer(path: readonly PropertyKey[]): string {
  return (
    "#" +
    path
      .map((p) => "/" + encodeFragment(String(p).toWellFormed().replaceAll("~", "~0").replaceAll("/", "~1")))
      .join("")
  );
}

function encodeFragment(token: string): string {
  // encodeURIComponent가 바꾼 글자 가운데 URI 조각에 그대로 써도 되는 글자($ & + , ; = : @)는 다시 되돌린다.
  return encodeURIComponent(token).replace(/%(24|26|2B|2C|3B|3D|3A|40)/g, (m) => decodeURIComponent(m));
}

// 오류 종류(code)마다 한국어 문장을 만든다. 보낸 값(input)은 응답에 되돌려 주지 않는다(API 3단계와 같은 이유).
export function messageOf(issue: z.core.$ZodIssue): string {
  switch (issue.code) {
    case "invalid_type":
      // Zod 4의 오류에는 보낸 값(input)이 기본으로 들어 있지 않다. safeParse(값, { reportInput: true })로 불러야
      // "칸이 아예 없음"과 "타입이 다름"을 구분할 수 있다. 보낸 값은 문장을 고르는 데만 쓰고 응답에는 넣지 않는다.
      if ("input" in issue && issue.input === undefined) return "꼭 보내야 하는 값입니다";
      return issue.expected === "int" ? "정수여야 합니다" : `${KIND[issue.expected] ?? issue.expected}여야 합니다`;
    case "too_small":
      return issue.origin === "string" ? `${issue.minimum}글자 이상이어야 합니다` : `${issue.minimum} 이상이어야 합니다`;
    case "too_big":
      return issue.origin === "string" ? `${issue.maximum}글자 이하여야 합니다` : `${issue.maximum} 이하여야 합니다`;
    case "invalid_format":
      return "형식이 맞지 않습니다";
    case "invalid_value":
      return `다음 중 하나여야 합니다: ${issue.values.map(String).join(", ")}`;
    case "unrecognized_keys":
      return `받지 않는 칸입니다: ${issue.keys.join(", ")}`;
    default:
      return "규칙에 맞지 않습니다";
  }
}

const KIND: Record<string, string> = { number: "숫자", string: "글자", object: "객체", boolean: "참이나 거짓", array: "배열" };

// 한 요청의 오류 묶음. where는 오류가 난 곳(본문, 쿼리, 주소).
export type Located = { where: "body" | "query" | "path"; issues: readonly z.core.$ZodIssue[] };

// 여러 곳의 오류를 받아 응답 하나로 만든다.
// 주소 값만 틀렸으면 404(그런 주소의 자원은 없다), 그 밖에는 422로 검사에서 찾은 오류를 모두 errors에 담는다.
// 책이 실제로 있는지는 이 검사를 통과한 뒤에 본다. 그래서 없는 책 번호와 틀린 회원 번호를 함께 보내면 422다.
export function validationProblem(located: readonly Located[]): Problem {
  const nonEmpty = located.filter((l) => l.issues.length > 0);
  if (nonEmpty.length > 0 && nonEmpty.every((l) => l.where === "path")) {
    return problem(404, "주소의 번호에 해당하는 자원이 없습니다. 번호는 1부터 999999999까지의 정수를 앞에 0 없이 씁니다");
  }
  const items: ProblemItem[] = [];
  for (const l of nonEmpty) {
    for (const issue of l.issues) {
      const item: ProblemItem = { detail: messageOf(issue), code: issue.code };
      // unrecognized_keys는 칸 하나가 아니라 객체에 붙는다. 모르는 이름마다 항목을 따로 만든다.
      if (issue.code === "unrecognized_keys") {
        for (const key of issue.keys) {
          items.push(
            l.where === "body"
              ? { ...item, detail: "받지 않는 칸입니다", pointer: toPointer([...issue.path, key]) }
              : { ...item, detail: "받지 않는 값입니다", parameter: `${l.where}.${key}` },
          );
        }
        continue;
      }
      if (l.where === "body") item.pointer = toPointer(issue.path);
      else item.parameter = `${l.where}.${String(issue.path[issue.path.length - 1] ?? "")}`;
      items.push(item);
    }
  }
  return problem(422, `요청 값 ${items.length}개가 규칙에 맞지 않습니다. errors 목록에서 고칠 곳을 확인하세요`, {
    typeSlug: "validation-error",
    title: "요청 값이 올바르지 않습니다",
    extra: { errors: items },
  });
}
