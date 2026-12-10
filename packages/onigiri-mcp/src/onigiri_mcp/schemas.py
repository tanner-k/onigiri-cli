from datetime import date
from typing import Annotated, Literal, TypedDict, cast

from onigiri.models import Item
from onigiri.search import SearchHit
from pydantic import AfterValidator, ConfigDict, Field, with_config

KEY_LIMIT = 128
TITLE_LIMIT = 240
BODY_LIMIT = 8192
SEARCH_LIMIT = 1000
SNIPPET_LIMIT = 480
READ_BYTE_LIMIT = 131_072
MAX_REVISION = 2**63 - 1

TOOL_INPUT_CONFIG = ConfigDict(extra="forbid", strict=True)


def nonblank(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("value must contain a non-whitespace character")
    return stripped


def calendar_date(value: str) -> str:
    date.fromisoformat(value)
    return value


Key = Annotated[str, Field(strict=True, min_length=1, max_length=KEY_LIMIT), AfterValidator(nonblank)]
Title = Annotated[str, Field(strict=True, min_length=1, max_length=TITLE_LIMIT), AfterValidator(nonblank)]
Body = Annotated[str, Field(strict=True, max_length=BODY_LIMIT)]
SearchText = Annotated[str, Field(strict=True, min_length=1, max_length=SEARCH_LIMIT), AfterValidator(nonblank)]
SearchLimit = Annotated[int, Field(strict=True, ge=1, le=25)]
TaskLimit = Annotated[int, Field(strict=True, ge=1, le=50)]
Revision = Annotated[int, Field(strict=True, ge=1, le=MAX_REVISION)]
DueDate = Annotated[
    str,
    Field(
        strict=True,
        pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
        min_length=10,
        max_length=10,
        json_schema_extra={"format": "date"},
    ),
    AfterValidator(calendar_date),
]
Status = Literal["backlog", "working", "waiting", "done", "dropped"]
ItemKind = Literal["project", "epic", "story", "task"]
TestStatus = Literal["none", "red", "green"]
DisplayTitle = Annotated[str, Field(max_length=TITLE_LIMIT)]
DisplayBody = Annotated[str, Field(max_length=BODY_LIMIT)]
DisplaySnippet = Annotated[str, Field(max_length=SNIPPET_LIMIT)]


@with_config(ConfigDict(extra="forbid"))
class Hit(TypedDict):
    kind: Literal["item", "note"]
    ident: str
    title: DisplayTitle
    snippet: DisplaySnippet
    rank: float
    truncated_fields: list[str]


@with_config(ConfigDict(extra="forbid"))
class TaskSummary(TypedDict):
    key: str
    title: DisplayTitle
    status: Status
    revision: int
    due: str | None
    truncated_fields: list[str]


@with_config(ConfigDict(extra="forbid"))
class ItemView(TaskSummary):
    kind: ItemKind
    body: DisplayBody
    test_status: TestStatus
    claimed: bool
    claim_expires_at: str | None
    title_characters: int
    body_characters: int


class StoredData(TypedDict):
    data_type: Literal["stored_data"]


@with_config(ConfigDict(extra="forbid"))
class SearchResult(StoredData):
    hits: list[Hit]


@with_config(ConfigDict(extra="forbid"))
class TaskList(StoredData):
    tasks: list[TaskSummary]


@with_config(ConfigDict(extra="forbid"))
class ItemResult(StoredData):
    item: ItemView


@with_config(ConfigDict(extra="forbid"))
class CreatedTask(StoredData):
    key: str
    title: Title
    revision: int


@with_config(ConfigDict(extra="forbid"))
class CapturedNote(StoredData):
    slug: str
    title: Title


@with_config(ConfigDict(extra="forbid"))
class TaskStatus(StoredData):
    key: str
    status: Status
    revision: int


def search_hit(hit: SearchHit) -> Hit:
    return Hit(
        kind=cast(Literal["item", "note"], hit.kind),
        ident=hit.ident,
        title=hit.title[:TITLE_LIMIT],
        snippet=hit.snippet[:SNIPPET_LIMIT],
        rank=hit.rank,
        truncated_fields=[
            name for name, text, limit in (
                ("title", hit.title, TITLE_LIMIT), ("snippet", hit.snippet, SNIPPET_LIMIT),
            ) if len(text) > limit
        ],
    )


def task_summary(item: Item) -> TaskSummary:
    return TaskSummary(
        key=item.key,
        title=item.title[:TITLE_LIMIT],
        status=cast(Status, item.status),
        revision=item.revision,
        due=item.due,
        truncated_fields=["title"] if len(item.title) > TITLE_LIMIT else [],
    )


def item_view(item: Item) -> ItemView:
    view = task_summary(item)
    if len(item.body) > BODY_LIMIT:
        view["truncated_fields"].append("body")
    return ItemView(
        **view,
        kind=cast(ItemKind, item.kind),
        body=item.body[:BODY_LIMIT],
        test_status=cast(TestStatus, item.test_status),
        claimed=item.claim_owner is not None,
        claim_expires_at=item.claim_expires_at,
        title_characters=len(item.title),
        body_characters=len(item.body),
    )
