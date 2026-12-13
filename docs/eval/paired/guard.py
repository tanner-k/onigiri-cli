"""Refuse a paired-run launch that could leak context, credentials or paid usage.

Each check returns a list of problems. track.py launches only when every list is empty.
Stdlib only, Python 3.12+, POSIX. Nothing here sends a prompt: check_login runs the CLI's
local status command (`claude auth status --json`, `codex login status`).
"""

import json
import os
import pwd
import re
import shutil
import subprocess
import tomllib
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

# The only controller variables a child inherits. Everything else is set per arm with --set.
PASSTHROUGH = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR")
FORCED = {
    "claude": {
        "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",  # Git subprocesses skip ~/.gitconfig. Claude's own prompt snapshot still shows the git user while HOME is real.
        "GIT_CONFIG_NOSYSTEM": "1",
    },
    "codex": {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"},
}
HOMES = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
# Names of credentials, other providers and anything that can redirect traffic. Used for
# environment variables and for every key in a per-arm config file.
SECRET = re.compile(
    r"^(ANTHROPIC|OPENAI|CODEX_API|AZURE|AWS|GOOGLE|GEMINI|VERTEX|CLOUD_ML|CLAUDE_CODE_USE)"
    r"|API_?KEY|TOKEN(?!S|_?DATE|_?COUNT|_?TIME|_?LIMIT)|SECRET|PASSWORD|CREDENTIAL|BASE_?URL|API_?BASE|ENDPOINT|PROXY"
    r"|CA_?CERT|SSL_CERT|HEADERS|HELPER$|^ENV_KEY$|^MODEL_PROVIDERS$",
    re.I,
)
# User instructions, skills, plugins and memory that must not reach either arm.
CONTEXT = {
    "claude": ("CLAUDE.md", "skills", "agents", "commands", "plugins", "output-styles"),
    "codex": ("AGENTS.md", "AGENTS.override.md", "skills", "plugins", "memories", "prompts"),
}
MANAGED = {
    "claude": (Path("/Library/Application Support/ClaudeCode"), Path("/etc/claude-code")),
    "codex": (Path("/etc/codex"),),
}
ONIGIRI = re.compile(r"\boni\b|onigiri", re.I)
ORIENT = re.compile(r"(^|[/\s])oni\s+orient\b")


def real_dirs() -> dict[str, Path]:
    """The operator's real home, CLI homes and Onigiri store. Never mounted into an arm."""
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    return {
        "home": home,
        "claude home": home / ".claude",
        "codex home": home / ".codex",
        "Onigiri store": home / ".local" / "share" / "onigiri",
    }


def child_env(
    parent: Mapping[str, str], arm_vars: Mapping[str, str], cli: str
) -> tuple[dict[str, str], list[str]]:
    """Build a child environment from the allowlist plus explicit per-arm values."""
    env = {k: parent[k] for k in PASSTHROUGH if k in parent}
    env.update(arm_vars)
    env.update(FORCED[cli])
    problems = [
        f"{name} would reach the agent: credentials, other providers and custom endpoints are refused"
        for name in sorted(env)
        if SECRET.search(name)
    ]
    return env, problems


def walk(node: object, path: str = "") -> Iterator[tuple[str, str, object]]:
    """Yield (dotted path, key, value) for every mapping entry in parsed JSON or TOML."""
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{path}.{key}" if path else str(key)
            yield here, str(key), value
            yield from walk(value, here)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from walk(value, f"{path}[{i}]")


def flag_values(command: list[str], flag: str, variadic: bool = False) -> list[str]:
    """Values given to a CLI flag as `--flag value`, `--flag=value` or `--flag a b` (variadic)."""
    values = []
    for i, arg in enumerate(command):
        if arg.startswith(flag + "="):
            values.append(arg.split("=", 1)[1])
        elif arg == flag:
            for value in command[i + 1 :]:
                if value.startswith("-"):
                    break
                values.append(value)
                if not variadic:
                    break
    return values


def configs(cli: str, env: Mapping[str, str], workspace: Path, command: list[str]):
    """Every config the CLI would read for this arm, as (label, parsed, text) or a problem."""
    found, problems = [], []
    sources: list[tuple[str, Path | str]] = []
    home = env.get(HOMES[cli])
    if cli == "claude":
        for value in flag_values(command, "--settings") + flag_values(command, "--mcp-config", True):
            sources.append((f"argument {value[:40]}", value))
        if home:
            for name in ("settings.json", "settings.local.json", ".claude.json"):
                sources.append((f"CLAUDE_CONFIG_DIR/{name}", Path(home) / name))
        for name in (".claude/settings.json", ".claude/settings.local.json", ".mcp.json"):
            sources.append((f"workspace/{name}", workspace / name))
    else:
        overrides: dict = {}
        for value in flag_values(command, "-c") + flag_values(command, "--config"):
            key, _, raw = value.partition("=")
            try:
                parsed = tomllib.loads(f"v = {raw}")["v"]
            except ValueError:
                parsed = raw
            node = overrides
            *parents, last = key.split(".")
            for part in parents:
                node = node.setdefault(part, {}) if isinstance(node.get(part, {}), dict) else {}
            node[last] = parsed
        if overrides:
            found.append(("codex -c overrides", overrides, json.dumps(overrides)))
        if home:
            for name in ("config.toml", "hooks.json"):
                sources.append((f"CODEX_HOME/{name}", Path(home) / name))
        sources.append(("workspace/.codex/config.toml", workspace / ".codex" / "config.toml"))
    for label, source in sources:
        inline = isinstance(source, str) and source.lstrip().startswith("{")
        try:
            text = source if inline else Path(source).read_text(encoding="utf-8")
            data = tomllib.loads(text) if str(source).endswith(".toml") else json.loads(text)
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            problems.append(f"{label} cannot be verified: {type(exc).__name__}")
            continue
        found.append((label, data, text))
    return found, problems


def scan(arm: str, label: str, data: object, text: str) -> list[str]:
    """Credentials, providers, endpoints, plugins and hooks in one parsed config."""
    problems = []
    hook_file = label.endswith("hooks.json")
    hooks: list[tuple[str, object]] = []
    for path, key, value in walk(data):
        if value in (None, "", [], {}, False, 0):
            continue
        if SECRET.search(key):
            problems.append(f"{label}: {path} sets a credential, provider or endpoint")
        elif (key, str(value).lower()) in {
            ("forceLoginMethod", "console"),
            ("preferred_auth_method", "apikey"),
            ("forced_login_method", "api"),
        } or (key == "model_provider" and value != "openai"):
            problems.append(f"{label}: {path} selects API billing or another provider")
        elif key == "enabledPlugins":
            problems.append(f"{label}: plugins are enabled")
        if (hook_file or path.startswith("hooks")) and key in ("command", "prompt"):
            hooks.append((key, value))
    has_hooks = bool(hooks) or (isinstance(data, dict) and bool(data.get("hooks"))) or (
        hook_file and bool(data)
    )
    if arm == "md" and has_hooks:
        problems.append(f"{label}: the Markdown arm must have no hooks")
    if arm == "oni" and any(k != "command" or not ORIENT.search(str(v)) for k, v in hooks):
        problems.append(f"{label}: the Onigiri arm allows only `oni orient` hooks")
    if arm == "md" and ONIGIRI.search(text):
        problems.append(f"{label}: mentions Onigiri; nothing from Onigiri may reach the Markdown arm")
    return problems


def holds(path: Path) -> bool:
    """A file, or a folder with anything besides the CLI's own `.system` entries."""
    if path.is_file():
        return True
    return path.is_dir() and any(p.name not in (".system", ".DS_Store") for p in path.iterdir())


BUILTIN = re.compile(r"cc-plugin-[\w.-]+_builtin-[0-9a-f]+\.json")


def builtin_state(path: Path) -> bool:
    """A `plugins` folder holding only Claude Code's state for its built-in plugins.

    Each run writes plugins/store/cc-plugin-<name>_builtin-<hash>.json (a queued usage row);
    installed plugins, marketplaces and caches still count as user context.
    """
    store = path / "store"
    if path.name != "plugins" or path.is_symlink() or store.is_symlink() or not store.is_dir():
        return False
    return [p.name for p in path.iterdir() if p.name != ".DS_Store"] == ["store"] and all(
        p.is_file() and not p.is_symlink() and BUILTIN.fullmatch(p.name) for p in store.iterdir()
    )


def overlaps(label: str, path: Path, real: Mapping[str, Path]) -> list[str]:
    """A path must be absolute and must not equal, contain or sit inside a real home or store."""
    if not path.is_absolute():
        return [f"{label} must be an absolute path"]
    here, problems = path.resolve(), []
    for name, mine in real.items():
        mine = mine.resolve()
        if here == mine or mine.is_relative_to(here) or (name != "home" and here.is_relative_to(mine)):
            problems.append(f"{label} overlaps the real {name}")
    return problems


def check_workspace(workspace: Path, real: Mapping[str, Path] | None = None) -> list[str]:
    """A fresh copy: outside the real homes and store, not inside or linked to another repository."""
    problems = overlaps("workspace", workspace, real_dirs() if real is None else real)
    if not workspace.is_dir():
        return problems + ["workspace must be an existing directory"]
    if (workspace / ".git").is_file():
        problems.append("workspace .git links to another repository (worktree or submodule)")
    if any((parent / ".git").exists() for parent in workspace.resolve().parents):
        problems.append("workspace sits inside another repository")
    return problems


def check_shell(
    env: Mapping[str, str], sandbox: list[str], real: Mapping[str, Path] | None = None
) -> list[str]:
    """The meter shell's agent environment and sandbox prefix."""
    real = real_dirs() if real is None else real
    problems = [f"{name} would reach the agent's shell" for name in sorted(env) if SECRET.search(name)]
    for name in ("HOME", "ONIGIRI_HOME", "TMPDIR"):
        if env.get(name):
            problems += overlaps(name, Path(env[name]), real)
    if not sandbox:
        problems.append("the shell needs a sandbox command prefix")
    elif Path(sandbox[0]).name == "codex" and not any("network.enabled=false" in a for a in sandbox):
        problems.append("the codex sandbox must disable network access")
    return problems


def check_isolation(
    arm: str,
    cli: str,
    env: Mapping[str, str],
    workspace: Path,
    command: list[str],
    real: Mapping[str, Path] | None = None,
    managed: tuple[Path, ...] | None = None,
) -> list[str]:
    """Refuse real stores or homes, shared repo copies, ambient context and leaked config."""
    real = real_dirs() if real is None else real
    managed = MANAGED[cli] if managed is None else managed
    problems = [
        f"{name} must point at this capture's own disposable copy"
        for name in ("ONIGIRI_HOME", HOMES[cli])
        if not env.get(name)
    ]
    paths = {n: Path(env[n]) for n in ("ONIGIRI_HOME", *HOMES.values()) if env.get(n)}
    for label, path in paths.items():
        problems += overlaps(label, path, real)
    problems += check_workspace(workspace, real)
    home = env.get(HOMES[cli])
    if home and Path(home).is_dir():
        for entry in Path(home).iterdir():
            target = entry.resolve()
            if entry.is_symlink() and any(target.is_relative_to(r.resolve()) for r in real.values() if r != real.get("home")):
                problems.append(f"{HOMES[cli]}/{entry.name} links into a real home; copy it instead")
        for name in CONTEXT[cli]:
            if holds(Path(home) / name) and not builtin_state(Path(home) / name):
                problems.append(f"{HOMES[cli]} holds {name}: user context would reach the agent")
        if cli == "claude" and any(Path(home).glob("projects/*/memory")):
            problems.append("CLAUDE_CONFIG_DIR holds auto-memory under projects/")
    for folder in managed:
        if holds(folder):
            problems.append(f"managed {cli} policy at {folder} would reach both arms")
    if cli == "claude" and "--strict-mcp-config" not in command:
        problems.append("claude needs --strict-mcp-config so no ambient MCP server loads")
    if arm == "md" and shutil.which("oni", path=env.get("PATH", "")):
        problems.append("`oni` is on the Markdown arm's PATH")
    found, unreadable = configs(cli, env, workspace, command)
    problems += unreadable
    for label, data, text in found:
        problems += scan(arm, label, data, text)
    return problems


def check_login(
    cli: str,
    executable: str,
    env: Mapping[str, str],
    cwd: Path,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> list[str]:
    """Require the subscription login, in the exact environment the agent will get."""
    argv = [executable, "auth", "status", "--json"] if cli == "claude" else [executable, "login", "status"]
    try:
        done = run(argv, env=dict(env), cwd=cwd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"{cli} login status failed: {type(exc).__name__}"]
    if cli == "codex":
        text = f"{done.stdout}\n{done.stderr}"
        if done.returncode != 0 or "Logged in using ChatGPT" not in text or re.search("api key", text, re.I):
            return ["Codex is not logged in with a ChatGPT subscription"]
        return []
    try:
        status = json.loads(done.stdout)
    except ValueError:
        return ["claude auth status did not return JSON"]
    if not isinstance(status, dict):
        return ["claude auth status did not return an object"]
    problems = []
    if status.get("loggedIn") is not True or status.get("authMethod") != "claude.ai" or not status.get(
        "subscriptionType"
    ):
        problems.append("Claude is not logged in with a claude.ai subscription")
    if status.get("apiKeySource") or status.get("apiProvider", "firstParty") != "firstParty":
        problems.append("Claude would use an API key or another provider")
    config_dir, reported = env.get("CLAUDE_CONFIG_DIR"), status.get("configDirectory")
    if config_dir and reported and Path(reported).resolve() != Path(config_dir).resolve():
        problems.append("Claude reads a different config directory than this arm's")
    return problems


BUDGET = ("max_runs", "max_tokens_excl_cache_reads", "max_run_seconds")


def check_budget(budget: Mapping, seconds: float, runs: int, tokens: int | None) -> list[str]:
    """Explicit numeric caps, zero paid usage, and a stop once any cap is reached."""
    problems = []
    paid = budget.get("paid_usd")
    if type(paid) not in (int, float) or paid != 0:
        problems.append("paid_usd must be exactly 0: subscription only, no paid usage")
    if budget.get("extra_usage_off") is not True:
        problems.append("confirm extra usage is off on both subscriptions (init --extra-usage-off)")
    for key in BUDGET:
        if type(budget.get(key)) is not int or budget[key] <= 0:
            problems.append(f"{key} must be a positive whole number")
    if problems:
        return problems
    if seconds > budget["max_run_seconds"]:
        problems.append(f"{seconds} s exceeds max_run_seconds {budget['max_run_seconds']}")
    if runs >= budget["max_runs"]:
        problems.append(f"run budget reached: {runs} of {budget['max_runs']} launched")
    if tokens is None:
        problems.append("an earlier capture has unknown usage, so the token budget cannot be verified")
    elif tokens >= budget["max_tokens_excl_cache_reads"]:
        problems.append(f"token budget reached: {tokens} of {budget['max_tokens_excl_cache_reads']}")
    return problems
