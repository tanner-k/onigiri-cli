# Task 1 implementation report

## Implementation details

- Added light-theme semantic tokens for Project, Epic, Story, and Task colors in `src/onigiri/web/static/app.css`.
- Added the specified dark-theme overrides for the same tokens.
- Added the neutral `.kind` / `.kind-badge` fallback using `var(--border)`.
- Added `.kind-project`, `.kind-epic`, `.kind-story`, and `.kind-task` modifiers that set `--kind-color`.
- Added the `.kind-badge` outline using `var(--kind-color)`.
- Added `test_item_hierarchy_styles_define_theme_tokens_and_fallback` to assert the complete CSS contract.

## Files changed

- `src/onigiri/web/static/app.css`
- `tests/test_web_assets.py`

## Self-review

- The implementation matches every declaration and selector required by the brief.
- The change is limited to the requested CSS and contract test; no unrelated code was changed.
- `git diff --check` completed without whitespace errors.

## TDD evidence

- RED: `uv run pytest --no-cov -q tests/test_web_assets.py::test_item_hierarchy_styles_define_theme_tokens_and_fallback` failed on the missing `--kind-project` assertion before implementation.
- GREEN: The same focused test passed after the CSS contract was added.

## Test commands/results

- `uv run pytest --no-cov -q tests/test_web_assets.py::test_item_hierarchy_styles_define_theme_tokens_and_fallback` — PASS.
- `uv run pytest --no-cov -q tests/test_web_assets.py` — PASS (14 tests).
- `uv run pytest --no-cov -q` — PASS (full suite).
- `git diff --check` — PASS.
