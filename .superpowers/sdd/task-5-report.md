# Task 5 report — goal web services

## Implemented

- Replaced `query.all_goals` with bounded `list_goals` and uncapped `goal_count` helpers.
- Added service/query-backed `/goals` and `/goals/{slug}` routes, including advancing work resolution and goal-only history.
- Added strict `GoalEdit` validation plus `POST /api/goals/{slug}`.
- Preserved Summary behavior and supplied `active_goals` and `active_goal_count` context.
- Added minimal semantic `goals.html` and `goal.html` templates so the routes render end-to-end.

## TDD evidence

### RED

Command:

```text
uv run pytest -q tests/test_query.py tests/test_web_views.py tests/test_web_api.py -k goal --cov-fail-under=0
```

Result: 6 failures and 2 passes. The failures were expected missing work: `query.list_goals` and `query.goal_count` raised `AttributeError`; the new page and API routes returned 404.

### GREEN

Command:

```text
uv run pytest -q tests/test_query.py tests/test_web_views.py tests/test_web_api.py -k goal --cov-fail-under=0
```

Result: `10 passed`.

## Verification

```text
uv run pytest -q
```

Result: full suite passed; total coverage `95.78%` (required minimum: 80%).

`git diff --check` also completed without output.

## Files changed

- `src/onigiri/query.py`
- `src/onigiri/web/views.py`
- `src/onigiri/web/api.py`
- `src/onigiri/web/templates/goals.html`
- `src/onigiri/web/templates/goal.html`
- `tests/test_query.py`
- `tests/test_web_views.py`
- `tests/test_web_api.py`

## Self-review

No concerns. The only intentionally limited template work is the semantic route coverage requested by Task 5; Task 6 remains responsible for the complete goal template design.
