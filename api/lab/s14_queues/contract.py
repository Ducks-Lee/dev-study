"""문서(OpenAPI)와 실제 응답이 맞는지 보는 도구(8단계). 시험(test_openapi_contract.py)과 실험(doc_probe.py)이 함께 쓴다.

계층으로는 어디에도 속하지 않는 시험 도구다. 서비스 코드(layered)를 불러오지 않는다. 그래서 7단계 앱에도 쓸 수 있다.

한 응답마다 다섯 가지를 본다.
1. 주소: 문서에 그 주소와 메서드가 있는가
2. 상태 코드: 그 주소의 문서에 이 상태 코드가 있는가
3. 본문 형식: 문서에 적힌 Content-Type 인가(예: 문서는 application/json 인데 실제는 application/problem+json).
   본문이 없어야 할 곳에 본문이 오거나, 본문이 있어야 할 곳에 본문이 없는 것도 잡는다.
   JSON 이라고 적힌 형식인데 JSON 으로 읽을 수 없는 본문도 잡는다
4. 본문 모양: 문서의 스키마(JSON Schema 2020-12, OpenAPI 3.1 이 쓰는 형식)에 맞는가. jsonschema 라이브러리로 검사한다.
   JSON null 도 값이므로 검사한다(빈 본문과 구분한다)
   스키마가 필드를 하나도 적지 않았으면(아무 객체나 됨) 검사는 늘 통과하므로, 그 자체를 "모양이 없는 본문"으로 따로 센다
5. 헤더: 이 서비스가 의미를 담아 보내는 헤더(아래 HEADERS)가 문서에 적혀 있는가

보지 않는 것: 문서에 적은 헤더가 실제로 오는지(반대 방향), 요청 쪽(매개변수 기본값, 요청 본문, 보안 요구), 예시 값이 실제와 같은지.

응답 본문은 body_of(응답)로 꺼내서 넘긴다. 본문이 없으면 NO_BODY, JSON 형식이면 읽은 값(null 이면 None),
그 밖의 형식이거나 JSON 으로 읽지 못하면 RawText(글자 그대로)다.
"""

import re
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

# 이 서비스가 의미를 담아 보내는 헤더. Content-Type, Content-Length, Vary 처럼 HTTP 가 늘 쓰는 헤더는 뺐다
HEADERS = ("Link", "Location", "WWW-Authenticate", "Retry-After", "Cache-Control", "Deprecation", "Sunset", "Api-Version",
           "ETag", "Last-Modified", "RateLimit", "RateLimit-Policy",  # 9단계: 이 줄의 네 개를 더했다
           "Idempotent-Replayed")  # 10단계
DOC_URI = "urn:openapi-doc"


class _NoBody:
    def __repr__(self) -> str:
        return "NO_BODY"


NO_BODY = _NoBody()  # 본문이 없는 응답. JSON null(None)과 구분하려고 따로 둔다


class RawText(str):
    """JSON 으로 읽지 않은(또는 읽지 못한) 본문의 글자."""


def is_json(media: str) -> bool:
    return media == "application/json" or media.endswith("+json")


def body_of(response) -> object:
    """응답에서 검사할 본문을 꺼낸다. 형식(Content-Type)과 본문 유무를 먼저 보고, JSON 형식일 때만 JSON 으로 읽는다."""
    if not response.content:
        return NO_BODY
    media = response.headers.get("content-type", "").split(";")[0].strip()
    if is_json(media):
        try:
            return response.json()
        except ValueError:
            return RawText(response.text)
    return RawText(response.text)


def _template_regex(template: str) -> re.Pattern:
    return re.compile("^" + re.sub(r"\\\{[^/]+?\\\}", "[^/]+", re.escape(template)) + "$")


def find_operation(doc: dict, method: str, path: str) -> tuple[str, dict] | None:
    """요청 주소에 맞는 문서의 주소 틀과 작업을 찾는다. 틀 없는 주소(/books/me 같은)를 틀 있는 주소보다 먼저 본다."""
    path = urlsplit(path).path
    candidates = sorted(doc.get("paths", {}).items(), key=lambda kv: kv[0].count("{"))
    for template, item in candidates:
        if _template_regex(template).match(path) and method.lower() in item:
            return template, item[method.lower()]
    return None


def _pointer(*parts: str) -> str:
    return "#/" + "/".join(p.replace("~", "~0").replace("/", "~1") for p in parts)


def check(doc: dict, method: str, path: str, status: int, headers: dict, body: object) -> list[str]:
    """어긋난 곳을 쉬운 말로 돌려준다. 비어 있으면 문서와 맞는 응답이다. headers 의 이름은 대소문자를 가리지 않는다.
    body: 본문이 없으면 NO_BODY, JSON 이면 읽은 값(null 은 None), 그 밖에는 RawText. body_of() 로 만든다."""
    found = find_operation(doc, method, path)
    if found is None:
        return [f"문서에 없는 주소: {method} {path}"]
    template, operation = found
    responses = operation.get("responses", {})
    key = str(status) if str(status) in responses else f"{str(status)[0]}XX" if f"{str(status)[0]}XX" in responses else "default"
    if key not in responses:
        return [f"문서에 없는 상태 코드: {method} {template} → {status}"]
    entry = responses[key]
    problems = []
    lower = {k.lower(): v for k, v in headers.items()}
    media = lower.get("content-type", "").split(";")[0].strip()
    content = entry.get("content", {})
    where = f"{method} {template} {status}"
    if body is NO_BODY:
        if content:
            problems.append(f"문서에 있는 본문이 없음: {where} 문서={sorted(content)}")
    elif media not in content:
        problems.append(f"문서와 다른 본문 형식: {where} 문서={sorted(content) or '없음'} 실제={media or '없음'}")
    elif is_json(media) and isinstance(body, RawText):
        problems.append(f"문서와 다른 본문 형식: {where} {media} 라고 했지만 JSON 으로 읽을 수 없음")
    elif is_json(media):
        if "schema" in content[media]:
            if _is_vague(content[media]["schema"]):
                problems.append(f"문서에 모양이 없는 본문: {where} (아무 객체나 된다고 적혀 있음)")
            problems += _schema_problems(doc, (*_path_parts(template, method, key), "content", media, "schema"), body, where)
    documented = {h.lower() for h in entry.get("headers", {})}
    for name in HEADERS:
        if name.lower() in lower and name.lower() not in documented:
            problems.append(f"문서에 없는 헤더: {method} {template} {status} {name}")
    return problems


def check_request(doc: dict, method: str, path: str, media: str | None, body: object) -> list[str]:
    """요청 본문이 문서의 requestBody 와 맞는지 본다(설계 문서로 앱 개발자가 요청을 만들 수 있는지 확인하는 용도).
    media 가 None 이면 본문 없이 보내는 요청이다. 응답 쪽 check 와 달리 매개변수와 헤더는 보지 않는다."""
    found = find_operation(doc, method, path)
    if found is None:
        return [f"문서에 없는 주소: {method} {path}"]
    template, operation = found
    where = f"{method} {template} 요청"
    spec = operation.get("requestBody")
    if spec is None:
        return [] if media is None else [f"문서에 없는 요청 본문: {where}"]
    if media is None:
        return [f"문서가 요구하는 요청 본문이 없음: {where}"] if spec.get("required") else []
    content = spec.get("content", {})
    if media not in content:
        return [f"문서와 다른 요청 본문 형식: {where} 문서={sorted(content)} 실제={media}"]
    if "schema" not in content[media]:
        return []
    parts = ("paths", template, method.lower(), "requestBody", "content", media, "schema")
    return [p.replace("문서의 모양과 다른 본문", "문서의 모양과 다른 요청 본문", 1) for p in _schema_problems(doc, parts, body, where)]


def _is_vague(schema: dict) -> bool:
    """필드를 하나도 적지 않은 스키마인가. FastAPI 는 반환 형식이 dict 뿐이면 {"type": "object", "additionalProperties": true} 를 적는다."""
    if any(k in schema for k in ("$ref", "properties", "anyOf", "oneOf", "allOf", "enum", "const")):
        return False
    if schema.get("type") == "array":
        return _is_vague(schema.get("items", {}))
    return schema.get("type") in (None, "object")


def _path_parts(template: str, method: str, key: str) -> tuple[str, ...]:
    return ("paths", template, method.lower(), "responses", key)


def _schema_problems(doc: dict, parts: tuple[str, ...], body: object, where: str) -> list[str]:
    registry = Registry().with_resource(DOC_URI, Resource.from_contents(doc, default_specification=DRAFT202012))
    # 문서 안의 $ref("#/components/...")가 문서 전체를 기준으로 풀리도록, 스키마를 문서 주소 아래의 포인터로 가리킨다
    validator = Draft202012Validator({"$ref": DOC_URI + _pointer(*parts)}, registry=registry)
    out = []
    for error in sorted(validator.iter_errors(body), key=lambda e: list(e.absolute_path)):
        at = "/".join(str(p) for p in error.absolute_path) or "(본문 전체)"
        out.append(f"문서의 모양과 다른 본문: {where} 위치 {at}: {error.message[:120]}")
    return out
