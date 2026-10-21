"""Charts over the event log: a TOML file becomes a Vega-Lite spec.

A chart config is close to a pass-through onto Vega-Lite's own spec format —
``[encoding.x]`` in the TOML *is* ``encoding.x`` in the spec — because
Vega-Lite's ``encoding`` object already is the config format a chart needs.
There is no chart-type registry and no spec-builder DSL: ``mark`` and
``encoding`` from the file land in the spec almost verbatim, and any other
top-level key (``transform``, ``width``, ``height``, ...) passes through
untouched, so a config author who needs Vega-Lite's own reshaping (a
``transform`` block) already has it without this module knowing what a
transform is.

The rows come from SQLite directly — no polars, no pandas. SQLite already
returns a list of rows and Vega-Lite's own ``transform`` block already
reshapes them; a dataframe library in between would just convert a list of
dicts into a list of dicts.

**The trust boundary.** A chart's ``sql`` is user-authored (it lives in a
TOML file the user can edit) and runs against Onigiri's real database, so
:func:`render` opens the connection ``read_only=True`` — SQLite itself then
refuses INSERT/UPDATE/DELETE against the main database. **That alone is not
enough**, which is the non-obvious part: ``ATTACH DATABASE ... AS x`` opens a
*second*, ordinarily writable file that ``mode=ro`` says nothing about, and
``PRAGMA writable_schema=ON`` is accepted outright. So :func:`render` also
installs a `sqlite3` authorizer that allows only reads and denies everything
else — an allowlist, so a SQLite action code nobody here has heard of fails
closed instead of being admitted. On top of both of those, ``mark`` must be one of
:data:`MARKS` and every ``encoding.*.field`` must be a column the query
actually returned — checked against Onigiri's own vocabulary, which produces
a far more useful error than bouncing the spec off a JSON Schema would.
"""

from __future__ import annotations

import re
import sqlite3
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from onigiri import db

HERE = Path(__file__).parent

#: The three examples shipped inside the package: cycle time by actor,
#: throughput per week, time in red. Always loaded first — see load_all().
EXAMPLES_DIR: Path = HERE / "chart_examples"

VL_SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"

#: Marks a config may request. Deliberately smaller than Vega-Lite's own
#: list — this is the vocabulary Onigiri's data actually supports, not
#: everything the renderer happens to accept.
MARKS: frozenset[str] = frozenset(
    {"bar", "line", "point", "circle", "square", "tick", "area", "boxplot", "rule", "arc"}
)

#: A date-only ISO string (``2026-08-01``, no time-of-day). ECMAScript's
#: `Date` parses exactly this shape as UTC midnight, so in any zone west of
#: UTC (`new Date("2026-08-01").getDate()` is `31` in America/Denver) every
#: daily bucket renders one calendar day early. Appending a local
#: midnight time-of-day (`_localize`, below) makes the browser parse it as
#: midnight in the *viewer's* zone instead of UTC.
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: Keys a chart config must define; everything else is either optional
#: (nothing else is, today) or passed through verbatim into the spec.
_REQUIRED_KEYS = ("title", "mark", "sql", "encoding")


class ChartError(Exception):
    """A chart config or its query is broken. The message always names the file."""


@dataclass(frozen=True, slots=True)
class ChartConfig:
    """One chart, parsed from a TOML file.

    When a file fails to parse, :func:`load` does not raise — it returns a
    ``ChartConfig`` with ``error`` set instead, so one broken file cannot
    take the rest of the directory down with it (see the ``/charts`` view,
    which renders each error beside the charts that loaded fine). When
    ``error`` is set the remaining fields are placeholders and must not be
    used for anything but the error display.
    """

    name: str
    source: Path
    title: str = ""
    mark: str = ""
    sql: str = ""
    encoding: dict[str, object] = field(default_factory=dict)
    extra: dict[str, object] = field(default_factory=dict)
    error: str | None = None


def user_dir() -> Path:
    """Where a person's own chart configs live, layered on the shipped examples.

    Not under ``ONIGIRI_HOME`` — that directory holds the database, which
    ``ONIGIRI_HOME`` relocates wholesale for tests and for multi-vault setups.
    Chart configs are UI preferences, not vault data, so they follow the
    machine's own config home instead.
    """
    return Path.home() / ".config" / "onigiri" / "charts"


def _parse(path: Path) -> ChartConfig:
    """Parse one chart file. Raises ChartError, naming ``path``, on anything wrong."""
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ChartError(f"{path}: {exc}") from exc
    except OSError as exc:
        raise ChartError(f"{path}: {exc}") from exc

    missing = [key for key in _REQUIRED_KEYS if key not in raw]
    if missing:
        raise ChartError(f"{path}: missing required key(s) {', '.join(missing)}")

    title, mark, sql, encoding = raw["title"], raw["mark"], raw["sql"], raw["encoding"]
    if not isinstance(title, str):
        raise ChartError(f"{path}: title must be a string, got {type(title).__name__}")
    if not isinstance(mark, str):
        raise ChartError(f"{path}: mark must be a string, got {type(mark).__name__}")
    if not isinstance(sql, str):
        raise ChartError(f"{path}: sql must be a string, got {type(sql).__name__}")
    if not isinstance(encoding, dict):
        raise ChartError(f"{path}: encoding must be a table, got {type(encoding).__name__}")

    extra = {k: v for k, v in raw.items() if k not in _REQUIRED_KEYS}
    return ChartConfig(
        name=path.stem, source=path, title=title, mark=mark, sql=sql,
        encoding=encoding, extra=extra,
    )


def load(directory: Path) -> list[ChartConfig]:
    """Every ``*.toml`` file in ``directory``, parsed into a :class:`ChartConfig`.

    A missing directory is not an error — it just contributes no charts, so
    a person who has never created ``~/.config/onigiri/charts`` sees the
    shipped examples and nothing else. A file that fails to parse becomes a
    ``ChartConfig`` with ``error`` set rather than raising (see
    :class:`ChartConfig`); a directory that exists but cannot be listed
    (permissions) becomes one such entry naming the directory itself.
    """
    if not directory.is_dir():
        return []
    try:
        paths = sorted(directory.glob("*.toml"))
    except OSError as exc:
        return [ChartConfig(name=directory.name, source=directory, error=f"{directory}: {exc}")]

    configs: list[ChartConfig] = []
    for path in paths:
        try:
            configs.append(_parse(path))
        except ChartError as exc:
            configs.append(ChartConfig(name=path.stem, source=path, error=str(exc)))
    return configs


def load_all() -> list[ChartConfig]:
    """The shipped examples, then the user's own configs layered on top.

    A user file whose name (stem) matches a shipped example replaces it —
    the only way to customise or disable a shipped chart without editing the
    installed package. A user file with a new name is added alongside them.
    """
    by_name: dict[str, ChartConfig] = {cfg.name: cfg for cfg in load(EXAMPLES_DIR)}
    by_name.update({cfg.name: cfg for cfg in load(user_dir())})
    return list(by_name.values())


#: Everything a chart query legitimately needs: read a table, read a column,
#: call a function, and the SELECT itself. Anything else — ATTACH, PRAGMA,
#: any DDL, any write — is denied. An allowlist rather than a denylist because
#: SQLite adds action codes over time, and a denylist silently admits each new
#: one; this fails closed on a code nobody here has heard of.
_ALLOWED_ACTIONS = frozenset({
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
})

_PRIVATE_ITEM_COLUMNS = frozenset({"claim_token"})


def _read_only(
    action: int, arg1: str | None, arg2: str | None, dbname: str | None, source: str | None
) -> int:
    """SQLite authorizer: allow public reads, refuse everything else.

    ``mode=ro`` alone is not enough, which is worth stating because it is the
    obvious assumption. It does make SQLite refuse INSERT, UPDATE, and DELETE
    against the main database — verified, not guessed: those raise
    ``OperationalError: attempt to write a readonly database``. But **ATTACH
    DATABASE never goes through that path** — it opens a *second*, ordinarily
    writable file — and ``PRAGMA writable_schema=ON`` is likewise accepted.

    The second one is only harmless today because ``Connection.execute`` runs
    exactly one statement, so the follow-up write that would exploit it cannot
    be sent in the same call. That is a thin thing to rest on: swapping in
    ``executescript`` to support multi-statement configs would silently remove
    it. This allowlist means the guarantee does not depend on that detail.

    ``item.claim_token`` is an acquisition credential, not chart data. Deny
    its ``SQLITE_READ`` action so SQLite rejects direct, star, aliased, and
    expression projections before rows can be serialized. A chart that asks
    for it therefore fails as a broken query instead of receiving a null or
    secret-bearing column.
    """
    if action == sqlite3.SQLITE_READ and arg1 == "item" and arg2 in _PRIVATE_ITEM_COLUMNS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def _localize(value: object) -> object:
    """Append local midnight to a date-only ISO string; leave everything else alone."""
    if isinstance(value, str) and _DATE_ONLY_RE.match(value):
        return value + "T00:00:00"
    return value


def _fields(encoding: dict[str, object]) -> set[str]:
    """Every ``field`` named across the encoding's channels.

    A channel may be a single field definition or a list of them — ``tooltip``
    is routinely written as a list. Walking only the dict form let a field
    named solely inside a list skip the "must exist in the result" check and
    reach Vega-Lite as a silently empty column.
    """
    names: set[str] = set()

    def collect(channel: object) -> None:
        if isinstance(channel, dict):
            field = channel.get("field")
            if isinstance(field, str):
                names.add(field)
        elif isinstance(channel, list):
            for entry in channel:
                collect(entry)

    for channel in encoding.values():
        collect(channel)
    return names


def render(
    db_path: Path, cfg: ChartConfig, params: dict[str, object] | None = None
) -> dict[str, object]:
    """Run ``cfg.sql`` read-only and map the result onto a Vega-Lite spec.

    Args:
        db_path: Path to the Onigiri database.
        cfg: A config with no ``error`` (see :class:`ChartConfig`).
        params: Bind parameters for ``cfg.sql``'s named placeholders, if any.

    Returns:
        A Vega-Lite spec: ``{"$schema", "title", "mark", "encoding", "data",
        "width"}`` plus any of the config's own extra top-level keys
        (``transform``, ``height``, ...), passed through untouched.

    Raises:
        ChartError: ``cfg`` itself was never valid, the query fails
            (including any write or ATTACH, which the read-only connection
            and the authorizer both refuse), ``cfg.mark`` is not in
            :data:`MARKS`, or an encoding field is absent from the result.
    """
    if cfg.error is not None:
        raise ChartError(cfg.error)

    try:
        conn = db.connect(db_path, read_only=True)
    except sqlite3.Error as exc:
        raise ChartError(f"{cfg.source}: cannot open the database: {exc}") from exc

    try:
        conn.set_authorizer(_read_only)
        try:
            cursor = conn.execute(cfg.sql, {"project": None, "visible_keys": None, **(params or {})})
            columns = {d[0] for d in cursor.description} if cursor.description else set()
            rows = [dict(row) for row in cursor.fetchall()]
        except sqlite3.Error as exc:
            raise ChartError(f"{cfg.source}: query failed: {exc}") from exc
    finally:
        conn.close()

    if cfg.mark not in MARKS:
        raise ChartError(
            f"{cfg.source}: mark {cfg.mark!r} is not one of {', '.join(sorted(MARKS))}"
        )

    missing = _fields(cfg.encoding) - columns
    if missing:
        raise ChartError(
            f"{cfg.source}: encoding field(s) {', '.join(sorted(missing))} not returned by"
            f" the query, which returns {', '.join(sorted(columns)) or '(no columns)'}"
        )

    rows = [{k: _localize(v) for k, v in row.items()} for row in rows]

    spec: dict[str, object] = {
        "$schema": VL_SCHEMA,
        "title": cfg.title,
        "mark": cfg.mark,
        "encoding": cfg.encoding,
        "data": {"values": rows},
        "width": "container",
    }
    spec.update(cfg.extra)
    return spec
