"""표현 계층 공용: Authorization 헤더(REST, GraphQL)와 authorization 메타데이터(gRPC)에서 토큰을 꺼낸다."""


def bearer_token(header_value: str | None) -> str | None:
    """'Bearer <토큰>' 에서 토큰만 꺼낸다. 형식이 다르면 None."""
    if not header_value:
        return None
    scheme, _, token = header_value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()
