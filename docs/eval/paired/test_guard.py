"""Offline regression tests for the launch guards. No CLI, model, real home or store is used."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import guard

# Names really present in the controller's environment during the 2026-12-12 pilot.
LEAKY_PARENT = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/nowhere",
    "LANG": "C",
    "ANTHROPIC_API_KEY": "x",
    "ANTHROPIC_BASE_URL": "x",
    "GEMINI_API_KEY": "x",
    "GOOGLE_GENERATIVE_AI_API_KEY": "x",
    "OPENAI_API_KEY": "x",
    "CLAUDE_CODE_OAUTH_TOKEN": "x",
    "UNRELATED": "x",
}
CLAUDE = ["claude", "-p", "--strict-mcp-config", "--settings", '{"disableAllHooks": true}']
CODEX = ["codex", "exec", "--json", "-c", 'model_reasoning_effort="medium"']
ORIENT_HOOK = {
    "hooks": {
        "SessionStart": [
            {"matcher": "startup", "hooks": [{"type": "command", "command": "/t/oni orient --hook"}]}
        ]
    }
}


class GuardTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        self.real = {
            "home": root / "real",
            "claude home": root / "real" / ".claude",
            "codex home": root / "real" / ".codex",
            "Onigiri store": root / "real" / ".local" / "share" / "onigiri",
        }
        for path in self.real.values():
            path.mkdir(parents=True, exist_ok=True)
        arm = root / "arm"
        self.ws, self.store, self.bin = arm / "ws", arm / "store", arm / "bin"
        self.homes = {"claude": arm / "claude", "codex": arm / "codex"}
        for path in (self.ws, self.store, self.bin, *self.homes.values()):
            path.mkdir(parents=True)
        self.oni_bin = arm / "bin-oni"
        self.oni_bin.mkdir()
        (self.oni_bin / "oni").write_text("#!/bin/sh\n")
        (self.oni_bin / "oni").chmod(0o755)

    def env(self, cli="claude", **extra):
        values = {"PATH": str(self.bin), "ONIGIRI_HOME": str(self.store)}
        values[guard.HOMES[cli]] = str(self.homes[cli])
        values.update(extra)
        return values

    def isolation(self, arm="md", cli="claude", env=None, command=None, managed=()):
        command = command or (CLAUDE if cli == "claude" else CODEX)
        env = self.env(cli) if env is None else env
        return guard.check_isolation(arm, cli, env, self.ws, command, self.real, managed)

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data))

    def test_child_env_is_an_allowlist(self):
        env, problems = guard.child_env(LEAKY_PARENT, {"CLAUDE_CONFIG_DIR": "/a"}, "claude")
        self.assertEqual(problems, [])
        self.assertEqual(set(env), {"PATH", "HOME", "LANG", "CLAUDE_CONFIG_DIR", *guard.FORCED["claude"]})
        env, problems = guard.child_env(LEAKY_PARENT, {}, "codex")
        self.assertEqual((set(env), problems), ({"PATH", "HOME", "LANG", *guard.FORCED["codex"]}, []))

    def test_explicit_credentials_providers_and_endpoints_are_refused(self):
        for name in (
            "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN",
            "CLAUDE_CODE_USE_BEDROCK", "GEMINI_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY",
            "AWS_PROFILE", "HTTPS_PROXY", "https_proxy", "NODE_EXTRA_CA_CERTS",
        ):
            self.assertTrue(guard.child_env({}, {name: "x"}, "codex")[1], name)
        for name in ("MAX_THINKING_TOKENS", "CODEX_HOME", "ONIGIRI_HOME", "CLAUDE_CONFIG_DIR", "claudeCodeFirstTokenDate"):
            self.assertEqual(guard.child_env({}, {name: "x"}, "claude")[1], [], name)

    def test_clean_arms_pass(self):
        self.assertEqual(self.isolation("md", "claude"), [])
        self.assertEqual(self.isolation("md", "codex"), [])
        settings = ["--settings", json.dumps(ORIENT_HOOK)]
        oni = self.env("claude", PATH=str(self.oni_bin))
        self.assertEqual(self.isolation("oni", "claude", oni, CLAUDE[:3] + settings), [])
        self.write(self.homes["codex"] / "hooks.json", ORIENT_HOOK)
        self.assertEqual(self.isolation("oni", "codex", self.env("codex", PATH=str(self.oni_bin))), [])

    def test_real_homes_store_and_missing_copies_are_refused(self):
        cases = {
            "ONIGIRI_HOME": self.real["Onigiri store"],
            "CLAUDE_CONFIG_DIR": self.real["claude home"],
        }
        for name, path in cases.items():
            problems = self.isolation(env=self.env(**{name: str(path)}))
            self.assertTrue(any("overlaps the real" in p for p in problems), name)
        inside = self.real["Onigiri store"] / "copy"
        self.assertTrue(self.isolation(env=self.env(ONIGIRI_HOME=str(inside))))
        codex = self.env("codex", CODEX_HOME=str(self.real["codex home"]))
        self.assertTrue(self.isolation(cli="codex", env=codex))
        self.ws = self.real["home"]
        self.assertTrue(any("workspace overlaps" in p for p in self.isolation()))
        missing = {"PATH": str(self.bin)}
        self.assertEqual(len([p for p in self.isolation(env=missing) if "must point" in p]), 2)
        self.assertTrue(self.isolation(env=self.env(ONIGIRI_HOME="relative/store")))

    def test_builtin_plugin_state_is_not_user_context(self):
        plugins = self.homes["claude"] / "plugins"
        self.write(plugins / "store" / "cc-plugin-agents-md_builtin-b049b47b3618.json", {"usage-rows-queued": "s ok"})
        self.assertEqual([p for p in self.isolation() if "plugins" in p], [])
        self.write(plugins / "installed_plugins.json", {"plugins": {}})
        self.assertTrue([p for p in self.isolation() if "plugins" in p])

    def test_markdown_arm_refuses_ambient_context(self):
        def home():
            return self.homes["claude"]

        cases = {
            "global instructions": lambda: self.write(home() / "CLAUDE.md", "Use oni"),
            "skills": lambda: self.write(home() / "skills" / "x" / "SKILL.md", "x"),
            "auto-memory": lambda: self.write(home() / "projects" / "p" / "memory" / "m.md", "x"),
            "user hooks": lambda: self.write(home() / "settings.json", ORIENT_HOOK),
            "project MCP": lambda: self.write(self.ws / ".mcp.json", {"mcpServers": {"onigiri": {}}}),
            "plugins": lambda: self.write(home() / "settings.json", {"enabledPlugins": {"p": True}}),
        }
        for name, make in cases.items():
            with self.subTest(name):
                self.setUp()
                make()
                self.assertTrue(self.isolation(), name)
        self.setUp()
        hooked = CLAUDE[:3] + ["--settings", json.dumps(ORIENT_HOOK)]
        self.assertTrue(self.isolation(command=hooked))
        self.assertTrue(self.isolation(command=["claude", "-p"]))
        self.assertTrue(self.isolation(env=self.env(PATH=str(self.oni_bin))))
        codex_cases = {
            "AGENTS.md": "Read the Onigiri block",
            "hooks.json": json.dumps({"hooks": {"Stop": [{"hooks": [{"command": "x"}]}]}}),
            "config.toml": '[mcp_servers.onigiri]\ncommand = "oni-mcp"\n',
        }
        for name, text in codex_cases.items():
            with self.subTest(name):
                self.setUp()
                self.write(self.homes["codex"] / name, text)
                self.assertTrue(self.isolation(cli="codex"), name)

    def test_onigiri_arm_allows_only_orient_hooks(self):
        oni = self.env("claude", PATH=str(self.oni_bin))
        for command in ("curl https://example.invalid", "/t/oni recall x"):
            hook = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": command}]}]}}
            argv = CLAUDE[:3] + ["--settings", json.dumps(hook)]
            self.assertTrue(self.isolation("oni", env=oni, command=argv), command)
        prompt = {"hooks": {"Stop": [{"hooks": [{"type": "prompt", "prompt": "oni orient"}]}]}}
        self.assertTrue(self.isolation("oni", env=oni, command=CLAUDE[:3] + ["--settings", json.dumps(prompt)]))

    def test_credentials_providers_and_endpoints_in_config_are_refused(self):
        settings = {
            "apiKeyHelper": {"apiKeyHelper": "/bin/echo key"},
            "settings env": {"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:9"}},
            "console billing": {"forceLoginMethod": "console"},
            "MCP env key": {"mcpServers": {"meter": {"command": "m", "env": {"OPENAI_API_KEY": "x"}}}},
        }
        for name, data in settings.items():
            argv = CLAUDE[:3] + ["--settings", json.dumps(data)]
            self.assertTrue(self.isolation(command=argv), name)
        toml = {
            "custom provider": 'model_provider = "proxy"\n',
            "provider table": '[model_providers.proxy]\nname = "p"\n',
            "API billing": 'preferred_auth_method = "apikey"\n',
            "base URL": 'chatgpt_base_url = "http://127.0.0.1:9"\n',
        }
        for name, text in toml.items():
            with self.subTest(name):
                self.setUp()
                self.write(self.homes["codex"] / "config.toml", text)
                self.assertTrue(self.isolation(cli="codex"), name)
        self.setUp()
        for override in ('openai_base_url="http://127.0.0.1:9"', 'shell_environment_policy.set={OPENAI_API_KEY="x"}'):
            self.assertTrue(self.isolation(cli="codex", command=CODEX + ["-c", override]), override)
        self.write(self.homes["claude"] / "settings.json", "{not json")
        self.assertTrue(any("cannot be verified" in p for p in self.isolation()))

    def test_shared_repo_copies_and_linked_logins_are_refused(self):
        self.write(self.ws / ".git", "gitdir: /elsewhere/.git/worktrees/x")
        self.assertTrue(any("links to another repository" in p for p in self.isolation()))
        self.setUp()
        (self.ws.parent / ".git").mkdir()
        self.assertTrue(any("inside another repository" in p for p in self.isolation()))
        self.setUp()
        fake_login = self.real["codex home"] / "auth.json"
        fake_login.write_text("{}")  # A stand-in file in a temp dir, not a credential.
        (self.homes["codex"] / "auth.json").symlink_to(fake_login)
        self.assertTrue(any("links into a real home" in p for p in self.isolation(cli="codex")))

    def test_managed_policy_is_refused(self):
        policy = self.ws.parent / "managed"
        self.write(policy / "managed-settings.json", {"hooks": {}})
        self.assertTrue(self.isolation(managed=(policy,)))

    def login(self, cli, stdout="", stderr="", code=0, error=None, env=None):
        seen = {}

        def run(argv, **kwargs):
            seen.update(argv=argv, env=kwargs["env"])
            if error:
                raise error
            return subprocess.CompletedProcess(argv, code, stdout, stderr)

        env = env or {"CLAUDE_CONFIG_DIR": str(self.homes["claude"])}
        return guard.check_login(cli, f"/bin/{cli}", env, self.ws, run), seen

    def test_login_must_be_the_subscription_in_the_arm_environment(self):
        good = {
            "loggedIn": True,
            "authMethod": "claude.ai",
            "apiProvider": "firstParty",
            "subscriptionType": "pro",
            "configDirectory": str(self.homes["claude"]),
        }
        problems, seen = self.login("claude", json.dumps(good))
        self.assertEqual(problems, [])
        self.assertEqual(seen["argv"], ["/bin/claude", "auth", "status", "--json"])
        self.assertEqual(seen["env"], {"CLAUDE_CONFIG_DIR": str(self.homes["claude"])})
        for change in (
            {"authMethod": "console"},
            {"apiKeySource": "ANTHROPIC_API_KEY"},
            {"apiProvider": "bedrock"},
            {"loggedIn": False},
            {"subscriptionType": None},
            {"configDirectory": "/somewhere/else"},
        ):
            self.assertTrue(self.login("claude", json.dumps({**good, **change}))[0], change)
        self.assertTrue(self.login("claude", "Logged in")[0])
        self.assertEqual(self.login("codex", stderr="Logged in using ChatGPT\n")[0], [])
        self.assertTrue(self.login("codex", "Logged in using an API key - sk-***")[0])
        self.assertTrue(self.login("codex", "Logged in using ChatGPT", code=1)[0])
        self.assertTrue(self.login("codex", error=FileNotFoundError())[0])

    def test_budget_needs_explicit_caps_and_zero_paid_usage(self):
        budget = {
            "paid_usd": 0,
            "extra_usage_off": True,
            "max_runs": 4,
            "max_tokens_excl_cache_reads": 1000,
            "max_run_seconds": 600,
        }
        self.assertEqual(guard.check_budget(budget, 600, 3, 999), [])
        for change in (
            {"paid_usd": 0.01},
            {"paid_usd": True},
            {"paid_usd": None},
            {"extra_usage_off": False},
            {"max_runs": "4"},
            {"max_tokens_excl_cache_reads": 0},
            {"max_run_seconds": 1.5},
        ):
            self.assertTrue(guard.check_budget({**budget, **change}, 60, 0, 0), change)
        self.assertTrue(guard.check_budget({}, 60, 0, 0))
        self.assertTrue(guard.check_budget(budget, 601, 0, 0))
        self.assertTrue(guard.check_budget(budget, 60, 4, 0))
        self.assertTrue(guard.check_budget(budget, 60, 0, 1000))
        self.assertTrue(guard.check_budget(budget, 60, 0, None))


if __name__ == "__main__":
    unittest.main()
