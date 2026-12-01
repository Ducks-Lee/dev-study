"""표현 계층(GraphQL): strawberry 로 만든 스키마. 리졸버는 응용 계층(LibraryService)만 부른다.

리졸버를 두 방식으로 바꿔 끼울 수 있다(설정 BOOKS_GRAPHQL_LOADER).
- naive: 책의 저자, 대여의 책을 리졸버마다 번호 하나로 읽는다. 책 50권의 저자를 물으면 조회가 50번 더 나간다(N+1)
- dataloader: 한 요청 안에서 같은 차례에 나온 번호를 모아 한 번에 읽는다(strawberry.dataloader.DataLoader).
  같은 번호는 요청 안에서 한 번만 읽는다(요청마다 새 DataLoader 를 만들어, 다른 사용자의 결과와 섞이지 않는다)

지키는 것
- 권한: 회원 필드(member)와 그 아래 필드(rentals, fee, recommendations)는 리졸버마다 응용 계층의 권한 확인을 거친다.
  남의 회원 번호를 물으면 data.member 는 null 이고 errors 에 NOT_FOUND 가 온다(있는지도 숨긴다)
- 제한(설정 BOOKS_GRAPHQL_LIMITS=on): 토큰 수(strawberry 의 MaxTokensLimiter), 깊이와 별칭 수와 비용(아래 limit_rule). 모두 실행 전에 문서만 보고 거절한다
- 예상하지 못한 오류(버그, DB 오류)의 메시지는 감춘다(MaskErrors). strawberry 기본값은 예외 메시지를 그대로 보낸다(직접 확인)
- 스키마 조회(인트로스펙션)는 설정 BOOKS_GRAPHQL_INTROSPECTION=on 일 때만 연다

리졸버는 비동기 함수이고, 저장소 호출(동기 psycopg)은 asyncio.to_thread 로 스레드에서 돌린다. 이벤트 루프를 막지 않기 위해서다.
"""

import asyncio
from datetime import date

import strawberry
from graphql import (FieldNode, GraphQLError, SchemaMetaFieldDef, TypeMetaFieldDef, TypeNameMetaFieldDef, InlineFragmentNode, IntValueNode, ValidationRule,
                     VariableNode, get_named_type, get_nullable_type, is_list_type)
from strawberry.dataloader import DataLoader
from strawberry.extensions import AddValidationRules, DisableIntrospection, MaskErrors, MaxTokensLimiter
from strawberry.fastapi import BaseContext
from strawberry.types import Info

from .domain import Author, Book, DEFAULT_RECOMMENDATIONS, DomainError, InvalidInput, Member, NotFound, Rental, \
    Unauthenticated, Viewer
from .services import LibraryService

ERROR_CODES = {NotFound: "NOT_FOUND", Unauthenticated: "UNAUTHENTICATED", InvalidInput: "BAD_USER_INPUT"}
MAX_ALIASES = 30
MAX_TOKENS = 2000
NESTED_PAGE_DEFAULT = 10   # 안쪽 목록(저자의 책, 회원의 대여)을 한 번에 담는 기본 개수
NESTED_PAGE_MAX = 50       # 안쪽 목록의 first 상한. 비용 계산이 이 값을 상한으로 쓰므로 실제로도 이보다 많이 담지 않는다


def _check_nested_first(first: int) -> None:
    if not 1 <= first <= NESTED_PAGE_MAX:
        raise domain_error(InvalidInput(f"first 는 1 이상 {NESTED_PAGE_MAX} 이하여야 합니다"))


def domain_error(e: DomainError) -> GraphQLError:
    code = next((c for t, c in ERROR_CODES.items() if isinstance(e, t)), "BAD_REQUEST")
    return GraphQLError(str(e), extensions={"code": code})


class Loaders:
    """요청 하나에 쓰는 DataLoader 묶음. 요청마다 새로 만든다."""

    def __init__(self, svc: LibraryService):
        async def books(keys: list[int]) -> list[Book | None]:
            found = await asyncio.to_thread(svc.books_by_ids, list(keys))
            return [found.get(k) for k in keys]

        async def authors(keys: list[int]) -> list[Author | None]:
            found = await asyncio.to_thread(svc.authors_by_ids, list(keys))
            return [found.get(k) for k in keys]

        async def books_of_author(keys: list[int]) -> list[list[Book]]:
            found = await asyncio.to_thread(svc.books_by_author_ids, list(keys))
            return [found.get(k, []) for k in keys]

        self.book = DataLoader(load_fn=books)
        self.author = DataLoader(load_fn=authors)
        self.books_of_author = DataLoader(load_fn=books_of_author)


class Context(BaseContext):
    """리졸버가 info.context 로 받는 값. strawberry 는 사전(dict)을 돌려주면 자기 기본 사전과 합쳐 새 사전을 만들기 때문에
    (직접 확인), 속성을 가진 클래스로 둔다."""

    def __init__(self, svc: LibraryService, viewer: Viewer | None, loaders: "Loaders | None"):
        super().__init__()
        self.svc, self.viewer, self.loaders = svc, viewer, loaders


async def _call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except DomainError as e:
        raise domain_error(e) from None


async def load_book(info: Info, book_id: int) -> Book | None:
    ctx: Context = info.context
    if ctx.loaders:
        return await ctx.loaders.book.load(book_id)
    return (await _call(ctx.svc.books_by_ids, [book_id])).get(book_id)


async def load_author(info: Info, author_id: int) -> Author | None:
    ctx: Context = info.context
    if ctx.loaders:
        return await ctx.loaders.author.load(author_id)
    return (await _call(ctx.svc.authors_by_ids, [author_id])).get(author_id)


async def load_books_of_author(info: Info, author_id: int) -> list[Book]:
    ctx: Context = info.context
    if ctx.loaders:
        return await ctx.loaders.books_of_author.load(author_id)
    return (await _call(ctx.svc.books_by_author_ids, [author_id])).get(author_id, [])


# ── 스키마 ───────────────────────────────────────────────
@strawberry.type(name="Author")
class AuthorType:
    id: int
    name: str

    @strawberry.field
    async def books(self, info: Info, first: int = NESTED_PAGE_DEFAULT) -> list["BookType"]:
        _check_nested_first(first)
        # 저장소는 저자의 책을 모두 읽고(DataLoader 가 저자 번호를 모아 한 번에), 응답에는 앞에서 first 권만 담는다
        return [BookType.of(b) for b in (await load_books_of_author(info, self.id))[:first]]

    @staticmethod
    def of(a: Author) -> "AuthorType":
        return AuthorType(id=a.id, name=a.name)


@strawberry.type(name="Book")
class BookType:
    id: int
    title: str
    copies: int
    author_id: strawberry.Private[int]

    @strawberry.field
    async def author(self, info: Info) -> AuthorType:
        author = await load_author(info, self.author_id)
        if author is None:  # 외래 키가 있으므로 생기지 않지만, 생기면 감춰진 오류(Unexpected error)가 된다
            raise RuntimeError(f"저자 {self.author_id} 가 없다")
        return AuthorType.of(author)

    @staticmethod
    def of(b: Book) -> "BookType":
        return BookType(id=b.id, title=b.title, copies=b.copies, author_id=b.author_id)


@strawberry.type(name="Rental")
class RentalType:
    id: int
    due_on: date
    overdue_days: int
    book_id: strawberry.Private[int]

    @strawberry.field
    async def book(self, info: Info) -> BookType:
        book = await load_book(info, self.book_id)
        if book is None:
            raise RuntimeError(f"책 {self.book_id} 이 없다")
        return BookType.of(book)


@strawberry.type(name="Fee")
class FeeType:
    total: int
    currency: str


@strawberry.type(name="Member")
class MemberType:
    id: int
    name: str

    @strawberry.field
    async def rentals(self, info: Info, first: int = NESTED_PAGE_DEFAULT) -> list[RentalType]:
        _check_nested_first(first)
        ctx: Context = info.context
        rentals: list[Rental] = await _call(ctx.svc.active_rentals, ctx.viewer, self.id)  # 리졸버에서도 권한을 다시 확인한다
        return [RentalType(id=r.id, due_on=r.due_on, overdue_days=ctx.svc.overdue_days(r), book_id=r.book_id)
                for r in rentals[:first]]

    @strawberry.field
    async def fee(self, info: Info) -> FeeType:
        ctx: Context = info.context
        return FeeType(total=await _call(ctx.svc.fee_total, ctx.viewer, self.id), currency="KRW")

    @strawberry.field
    async def recommendations(self, info: Info, limit: int = DEFAULT_RECOMMENDATIONS) -> list[BookType]:
        ctx: Context = info.context
        return [BookType.of(b) for b in await _call(ctx.svc.recommendations, ctx.viewer, self.id, limit)]

    @staticmethod
    def of(m: Member) -> "MemberType":
        return MemberType(id=m.id, name=m.name)


@strawberry.type
class Query:
    @strawberry.field
    async def member(self, info: Info, id: int) -> MemberType | None:
        ctx: Context = info.context
        return MemberType.of(await _call(ctx.svc.member, ctx.viewer, id))

    @strawberry.field
    async def book(self, info: Info, id: int) -> BookType | None:
        return BookType.of(await _call(info.context.svc.book, id))

    @strawberry.field
    async def author(self, info: Info, id: int) -> AuthorType | None:
        return AuthorType.of(await _call(info.context.svc.author, id))

    @strawberry.field
    async def books(self, info: Info, first: int = 10, after: int = 0) -> list[BookType]:
        return [BookType.of(b) for b in await _call(info.context.svc.list_books, first, after)]

    @strawberry.field
    async def authors(self, info: Info, first: int = 10, after: int = 0) -> list[AuthorType]:
        return [AuthorType.of(a) for a in await _call(info.context.svc.list_authors, first, after)]


# ── 비용 제한 ────────────────────────────────────────────
# 필드 하나 = 비용 1. 목록 필드 아래의 필드는 "목록에서 나올 수 있는 개수"만큼 곱한다.
# (타입, 필드) → (개수를 정하는 인자 이름, 인자가 없을 때 개수, 인자가 변수일 때 개수(그 인자의 상한))
# 모든 목록이 리졸버에서 실제로 이 상한 안으로 잘린다. 그래서 비용은 "응답에 담길 수 있는 필드 수"의 상한이다.
# 데이터가 적으면 실제 응답은 이보다 훨씬 작다(추정 비용 ≥ 실제로 푼 필드 수).
# 저장소가 읽는 행 수는 따로다. 저자의 책은 저자마다 모두 읽은 뒤 응답에서 자른다(11-api-styles.md "비용 제한" 절).
LIST_SIZES = {
    ("Query", "books"): ("first", 10, 100),
    ("Query", "authors"): ("first", 10, 100),
    ("Member", "recommendations"): ("limit", DEFAULT_RECOMMENDATIONS, 20),
    ("Member", "rentals"): ("first", NESTED_PAGE_DEFAULT, NESTED_PAGE_MAX),
    ("Author", "books"): ("first", NESTED_PAGE_DEFAULT, NESTED_PAGE_MAX),
}


def _meta_list_size(schema) -> int:
    """스키마 조회 타입(__Schema, __Type 등) 아래 목록의 상한: 이 스키마에서 가장 긴 목록의 길이.
    타입 수, 타입마다 필드·열거값·입력 필드 수, 필드마다 인자 수, 지시자 수 중 가장 큰 값이다."""
    sizes = [len(schema.type_map), len(schema.directives)]
    for t in schema.type_map.values():
        fields = getattr(t, "fields", None) or {}
        sizes += [len(fields), len(getattr(t, "values", None) or {})]
        sizes += [len(getattr(f, "args", None) or {}) for f in fields.values()]
    return max(sizes)


def _list_size(parent: str, field: FieldNode, schema=None) -> int:
    if parent.startswith("__") and schema is not None:
        return _meta_list_size(schema)
    arg_name, default, cap = LIST_SIZES.get((parent, field.name.value), (None, 10, 10))
    for arg in field.arguments or ():
        if arg.name.value == arg_name:
            if isinstance(arg.value, IntValueNode):
                return max(0, min(int(arg.value.value), cap))
            if isinstance(arg.value, VariableNode):
                return cap  # 변수 값은 검증 단계에서 모르므로 상한으로 친다
    return default


# 스키마 조회 필드(__schema, __type, __typename)는 타입의 fields 에 없으므로 따로 찾는다. 조회를 켰을 때 그 아래 필드도 비용에 넣기 위해서다
META_FIELDS = {"__schema": SchemaMetaFieldDef, "__type": TypeMetaFieldDef, "__typename": TypeNameMetaFieldDef}


def measure(selection_set, parent_type, schema, fragments, memo, visiting=frozenset()) -> tuple[int, int, int]:
    """선택 집합의 (비용, 깊이, 별칭 수). 비용은 바깥 곱셈 전 값이고, 깊이는 필드가 겹친 단계 수(맨 위 필드가 1)다.
    별칭 수는 조각을 펼쳤을 때 나오는 별칭의 개수다.
    조각(fragment)은 이름별로 한 번만 계산해 기억한다. 조각이 앞 조각을 두 번씩 펼치는 '조각 폭탄'은 펼친 모양이
    단계마다 두 배로 커지는데, 기억해 두면 검사 시간은 조각 수에 비례한다(experiment.py 실험 4)."""
    cost = depth = aliases = 0
    for sel in selection_set.selections:
        if isinstance(sel, FieldNode):
            cost += 1
            depth = max(depth, 1)
            aliases += sel.alias is not None
            field_def = META_FIELDS.get(sel.name.value) or getattr(parent_type, "fields", {}).get(sel.name.value)
            if field_def is None or sel.selection_set is None:
                continue
            c, d, a = measure(sel.selection_set, get_named_type(field_def.type), schema, fragments, memo, visiting)
            cost += (_list_size(parent_type.name, sel, schema) if is_list_type(get_nullable_type(field_def.type)) else 1) * c
            depth = max(depth, d + 1)
            aliases += a
        else:
            if isinstance(sel, InlineFragmentNode):
                cond = schema.get_type(sel.type_condition.name.value) if sel.type_condition else parent_type
                c, d, a = measure(sel.selection_set, cond or parent_type, schema, fragments, memo, visiting)
            else:  # FragmentSpreadNode
                name = sel.name.value
                if name in visiting or name not in fragments:
                    continue  # 순환과 없는 조각은 graphql-core 의 기본 검증 규칙이 오류로 잡는다
                if name not in memo:
                    frag = fragments[name]
                    cond = schema.get_type(frag.type_condition.name.value) or parent_type
                    memo[name] = measure(frag.selection_set, cond, schema, fragments, memo, visiting | {name})
                c, d, a = memo[name]
            cost += c
            depth = max(depth, d)
            aliases += a
    return cost, depth, aliases


def limit_rule(max_depth: int, max_cost: int, max_aliases: int = MAX_ALIASES):
    """깊이, 별칭 수, 비용을 한 번에 재는 검증 규칙.
    strawberry 의 QueryDepthLimiter, MaxAliasesLimiter 를 쓰지 않는 이유: 0.343.1 의 두 확장은 조각을 만날 때마다
    다시 펼쳐서, 조각 폭탄에서 검사 시간이 조각 단계 2개마다 약 4배로 늘었다(직접 측정, experiment.py 실험 4)."""
    class QueryLimits(ValidationRule):
        def enter_operation_definition(self, node, *_args):
            schema = self.context.schema
            root = {"query": schema.query_type, "mutation": schema.mutation_type,
                    "subscription": schema.subscription_type}[node.operation.value]
            if root is None:
                return
            fragments = {d.name.value: d for d in self.context.document.definitions if d.kind == "fragment_definition"}
            cost, depth, aliases = measure(node.selection_set, root, schema, fragments, {})
            if depth > max_depth:
                self.report_error(GraphQLError(f"쿼리 깊이 {depth} 가 상한 {max_depth} 를 넘습니다", node,
                                               extensions={"code": "QUERY_TOO_DEEP", "depth": depth}))
            elif aliases > max_aliases:
                self.report_error(GraphQLError(f"별칭 {aliases} 개가 상한 {max_aliases} 개를 넘습니다", node,
                                               extensions={"code": "TOO_MANY_ALIASES", "aliases": aliases}))
            elif cost > max_cost:
                self.report_error(GraphQLError(f"쿼리 비용 {cost} 이 상한 {max_cost} 를 넘습니다", node,
                                               extensions={"code": "QUERY_TOO_COSTLY", "cost": cost}))
    return QueryLimits


def _should_mask(error: GraphQLError) -> bool:
    # 리졸버에서 난 예상하지 못한 예외(GraphQLError 가 아닌 것)만 감춘다. 검증 오류와 domain_error 는 그대로 보낸다
    return error.original_error is not None and not isinstance(error.original_error, GraphQLError)


class LibrarySchema(strawberry.Schema):
    def process_errors(self, errors, execution_context=None):
        # strawberry 는 오류를 모두 서버 기록에 남긴다. 검증 오류와 예상한 오류(NOT_FOUND 등)는 사용자 쪽 문제라 빼고,
        # 감출 오류(예상하지 못한 예외)만 남긴다. 이 함수는 MaskErrors 가 감추기 전의 원래 오류를 받는다
        super().process_errors([e for e in errors if _should_mask(e)], execution_context)


def build_schema(*, limits: bool = True, max_depth: int = 8, max_cost: int = 2000, introspection: bool = False):
    extensions = [lambda: MaskErrors(should_mask_error=_should_mask, error_message="내부 오류가 났습니다")]
    if limits:
        extensions += [
            lambda: MaxTokensLimiter(max_token_count=MAX_TOKENS),
            lambda: AddValidationRules([limit_rule(max_depth, max_cost)]),
        ]
    if not introspection:
        extensions.append(DisableIntrospection)
    return LibrarySchema(query=Query, extensions=extensions)


def make_context(service: LibraryService, viewer: Viewer | None, loader: str) -> Context:
    return Context(service, viewer, Loaders(service) if loader == "dataloader" else None)


# 저장해 둔 쿼리(persisted query). 앱이 쿼리 글 대신 이름만 GET 으로 보낸다(main.py 의 /graphql/persisted/{name})
HOME_QUERY = """query Home($id: Int!, $limit: Int!) {
  member(id: $id) {
    id name
    rentals { id dueOn overdueDays book { id title author { id name } } }
    fee { total }
    recommendations(limit: $limit) { id title author { id name } }
  }
}"""
BOOKS_QUERY = """query Books($first: Int!, $after: Int!) {
  books(first: $first, after: $after) { id title author { id name } }
}"""
PERSISTED = {"home": HOME_QUERY, "books": BOOKS_QUERY}
