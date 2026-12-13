"""Local ONI-145 worksheet. Only 'capture' executes a command, and only after guard.py passes.

Commands: init, capture, blind, lock, report. Python 3.12+, POSIX, stdlib only.
"""

import argparse
import hashlib
import json
import math
import os
import random
import re
import secrets
import signal
import sys
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

import grading
import guard

PHASES = ("change", "resume", "plan")
ARMS = ("oni", "md")
TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
GRADES = grading.GRADES
# Each capture needs its own workspace and store. A CLI home may serve one arm only.
PER_CAPTURE = ("workspace", "ONIGIRI_HOME")
PATHS = ("ONIGIRI_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME")


def write_csv(path, rows, fields=None):
    grading.write_csv(path, rows, fields or list(rows[0]))


def schedule(plan):
    """Seeded run order with private slot labels. init assigns the random IDs graders see."""
    rng = random.Random(plan["seed"])
    first = rng.randrange(2)
    pairs = [
        (job, rep, (j + rep + first) % 2)
        for j, job in enumerate(plan["jobs"])
        for rep in range(1, plan["repeats"] + 1)
    ]
    rng.shuffle(pairs)
    for job, rep, reverse in pairs:
        order = ARMS[::-1] if reverse else ARMS
        for phase in PHASES:
            for arm in order:
                yield {
                    "slot": f"{job}-r{rep}-{arm}-{phase}",
                    "job": job,
                    "repeat": rep,
                    "arm": arm,
                    "phase": phase,
                }


def read_schedule(root):
    rows = grading.read_csv(root / "schedule.csv")
    for row in rows:
        row["repeat"] = int(row["repeat"])
    return rows


def init(args):
    if len(set(args.jobs)) != len(args.jobs) or not all(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", job) for job in args.jobs
    ):
        raise SystemExit("Use distinct job IDs with letters, numbers, hyphens or underscores.")
    if min(args.max_runs, args.max_tokens, args.max_run_seconds) <= 0:
        raise SystemExit("Budgets must be positive whole numbers.")
    plan = {
        "jobs": args.jobs,
        "repeats": args.repeats,
        "seed": args.seed,
        "model": args.model,
        "cli": args.cli,
    }
    budget = {
        "paid_usd": 0,
        "extra_usage_off": args.extra_usage_off,
        "max_runs": args.max_runs,
        "max_tokens_excl_cache_reads": args.max_tokens,
        "max_run_seconds": args.max_run_seconds,
    }
    rows = list(schedule(plan))
    ids: list[str] = []
    while len(ids) < len(rows):
        token = secrets.token_hex(4)
        if token not in ids:
            ids.append(token)
    rows = [{"id": token, **row} for token, row in zip(ids, rows, strict=True)]
    args.directory.mkdir(mode=0o700)
    (args.directory / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    (args.directory / "budget.json").write_text(json.dumps(budget, indent=2) + "\n")
    write_csv(args.directory / "schedule.csv", rows)
    blind_rows = sorted(rows, key=lambda r: r["id"])  # No run order, arm or pairing.
    write_csv(
        args.directory / "grades.csv",
        [{"id": r["id"], "job": r["job"], "phase": r["phase"], **dict.fromkeys(GRADES)} for r in blind_rows],
    )
    write_csv(args.directory / "graders.csv", [], grading.GRADER_FIELDS)
    write_csv(
        args.directory / "review.csv",
        [{"job": job, "repeat": 1, "pick": "", "reason": ""} for job in args.jobs],
    )
    write_csv(
        args.directory / "overhead.csv",
        [
            {
                "job": job,
                "arm": arm,
                "prep_tokens": "",
                "prep_min": "",
                "review_min": "",
                "correction_min": "",
                "extra_tokens": "",
                "notes": "",
            }
            for job in args.jobs
            for arm in ARMS
        ],
    )
    print(f"{len(rows)} phases scheduled under random IDs. No commands started.")
    print("schedule.csv maps IDs to arms: keep it from graders until grades are locked.")


def launch(command, dest, seconds, env, cwd, meta):
    """Time one invocation in the given environment. Refuses to overwrite any attempt."""
    dest.mkdir(mode=0o700)
    meta = {"started": datetime.now(UTC).isoformat(), "status": "started", "exit_code": None, **meta}
    record = dest / "process.json"
    record.write_text(json.dumps(meta))
    start = time.monotonic()
    with (dest / "result.json").open("wb") as out, (dest / "stderr.log").open("wb") as err:
        try:
            proc = subprocess.Popen(
                command, stdout=out, stderr=err, start_new_session=True, env=env, cwd=cwd
            )
            try:
                code = proc.wait(timeout=seconds)
                meta.update(status="ok" if code == 0 else "error", exit_code=code)
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass  # The process may have exited while handling the timeout.
                meta.update(
                    status="timeout"
                    if isinstance(exc, subprocess.TimeoutExpired)
                    else "interrupted",
                    exit_code=proc.wait(),
                )
        except OSError as exc:
            err.write(str(exc).encode())
            meta.update(status="launch_error")
    meta["wall_s"] = round(time.monotonic() - start, 3)
    record.write_text(json.dumps(meta) + "\n")
    return meta


def spent(root, plan):
    """Runs launched and tokens excluding cache reads so far. None when any usage is unknown."""
    runs, tokens = 0, 0
    for record in sorted(root.glob("*/process.json")):
        runs += 1
        if read_json(record).get("status") == "launch_error":
            continue  # Nothing started, so nothing was used.
        used = measure(record.parent, plan["model"], plan.get("cli", "claude"))["tokens_excl_cache_reads"]
        tokens = None if tokens is None or used is None else tokens + used
    return runs, tokens


def reused(root, arm, paths):
    problems = []
    for record in sorted(root.glob("*/process.json")):
        meta = read_json(record)
        for name, path in (meta.get("paths") or {}).items():
            if paths.get(name) == path and (name in PER_CAPTURE or meta.get("arm") != arm):
                problems.append(f"{name} was already used by capture {record.parent.name}")
    return problems


def capture(args):
    """Launch one scheduled command, but only when every guard passes."""
    if not args.command or args.seconds <= 0:
        raise SystemExit("Supply a positive timeout and a command after --.")
    dest, root = args.directory, args.directory.parent
    plan = json.loads((root / "plan.json").read_text())
    row = next((r for r in read_schedule(root) if r["id"] == dest.name), None)
    if row is None:
        raise SystemExit(f"{dest.name} is not a scheduled ID in this study.")
    cli = Path(args.command[0]).name
    if cli != plan.get("cli", "claude"):
        raise SystemExit(f"This study runs {plan.get('cli', 'claude')}, not {cli}.")
    if any("=" not in pair for pair in args.set):
        raise SystemExit("Use --set NAME=VALUE.")
    env, problems = guard.child_env(os.environ, dict(p.split("=", 1) for p in args.set), cli)
    workspace = args.workspace.resolve()
    paths = {"workspace": str(workspace)}
    paths.update({n: str(Path(env[n]).resolve()) for n in PATHS if env.get(n)})
    problems += guard.check_isolation(row["arm"], cli, env, workspace, args.command)
    problems += reused(root, row["arm"], paths)
    problems += guard.check_budget(read_json(root / "budget.json"), args.seconds, *spent(root, plan))
    if not problems:  # Only now run the CLI's local login status, in the agent's environment.
        problems = guard.check_login(cli, args.command[0], env, workspace)
    if problems:
        raise SystemExit(f"Refusing to launch {dest.name}:\n- " + "\n- ".join(problems))
    meta = {"arm": row["arm"], "paths": paths, "env_names": sorted(env)}
    if cli == "codex":
        # Record only the exact requested model. Prompts and secrets can occur in argv.
        pins = [
            args.command[i + 1]
            for i, flag in enumerate(args.command[:-1])
            if flag in ("-m", "--model")
        ]
        meta["requested_model"] = pins[0] if len(pins) == 1 else None
    meta = launch(args.command, dest, args.seconds, env, workspace, meta)
    print(json.dumps({k: meta[k] for k in ("status", "exit_code", "wall_s")}))
    left = guard.check_budget(read_json(root / "budget.json"), args.seconds, *spent(root, plan))
    if left:
        print("Budget stop: further launches are refused. " + "; ".join(left))
    return 0 if meta["status"] == "ok" else 1


def read_json(path):
    try:
        obj = json.loads(path.read_bytes())
        return obj if isinstance(obj, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def number(x, *, integer=False):
    if type(x) is int and x >= 0:
        return x
    if not integer and type(x) is float and math.isfinite(x) and x >= 0:
        return x
    return None


def codex_usage(raw, meta, model, status):
    """One fresh codex exec --json invocation per phase. Never sum item usage."""
    try:
        events = [json.loads(line) for line in raw.read_bytes().splitlines() if line.strip()]
    except (FileNotFoundError, ValueError):
        events = []
    if not all(isinstance(e, dict) and isinstance(e.get("type"), str) for e in events):
        events = []
    ends = [e for e in events if e["type"] in ("turn.completed", "turn.failed")]
    end = ends[0] if len(ends) == 1 else {}
    requested = meta.get("requested_model")
    observed = {e["model"] for e in events if isinstance(e.get("model"), str)}
    if status == "ok":
        if end.get("type") == "turn.failed" or meta.get("exit_code") != 0:
            status = "error"
        elif not end or sum(e["type"] == "turn.started" for e in events) != 1:
            status = "invalid_result"
        elif requested != model or (observed and observed != {model}):
            status = "check_model"
    usage = end.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    fields = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
    counts = {k: number(usage.get(k), integer=True) for k in fields}
    inputs, cached, outputs, reasoning = counts.values()
    # Cache reads and reasoning tokens are already included in their parent totals.
    total = uncached = share = None
    if (
        inputs is not None
        and outputs is not None
        and cached is not None
        and cached <= inputs
        and (reasoning is None or reasoning <= outputs)
    ):
        total = (inputs + outputs) or None
        uncached = inputs - cached + outputs if total else None
        share = round(cached / inputs, 4) if inputs else None
    return dict(
        status=status,
        result_type=end.get("type"),
        requested_model=requested,
        models="|".join(sorted(observed)),
        **counts,
        tokens=total,
        tokens_excl_cache_reads=uncached,
        cache_share=share,
        turns=1 if end.get("type") == "turn.completed" else None,
        estimated_usd=None,
    )


def measure(path, model, cli="claude"):
    meta = read_json(path / "process.json")
    status = meta.get("status", "incomplete" if path.exists() else "pending")
    raw = path / "result.json"
    shared = {
        "cli": cli,
        "process_status": meta.get("status"),
        "started": meta.get("started"),
        "exit_code": meta.get("exit_code"),
        "wall_s": number(meta.get("wall_s")),
        "result_sha256": hashlib.sha256(raw.read_bytes()).hexdigest() if raw.exists() else None,
    }
    if cli == "codex":
        return {**shared, **codex_usage(raw, meta, model, status)}
    result = read_json(raw)
    valid = result.get("type") == "result"
    if not valid:
        result = {}
    models = result.get("modelUsage")
    models = sorted(models) if isinstance(models, dict) else []
    if models and models != [model]:
        status = "check_model"
    elif status == "ok":
        if not valid or not number(result.get("num_turns"), integer=True):
            status = "invalid_result"
        elif (
            meta.get("exit_code") != 0
            or result.get("is_error") is not False
            or result.get("subtype") != "success"
        ):
            status = "error"
        elif not models:
            status = "check_model"
    usage = result.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    counts = {k: number(usage.get(k), integer=True) for k in TOKENS}
    total = (sum(counts.values()) or None) if None not in counts.values() else None
    reads = counts["cache_read_input_tokens"]
    inputs = total and total - counts["output_tokens"]
    return dict(
        **shared,
        status=status,
        result_type=result.get("subtype"),
        models="|".join(models),
        **counts,
        tokens=total,
        tokens_excl_cache_reads=total - reads if total else None,
        cache_share=round(reads / inputs, 4) if inputs else None,
        estimated_usd=number(result.get("total_cost_usd")) or None,
        turns=number(result.get("num_turns"), integer=True),
    )


def outcome(row):
    if row["status"] == "pending":
        return "pending"
    if row["status"] in {"check_model", "started", "incomplete", "launch_error", "invalid_result"}:
        return "check"
    if row["status"] != "ok":
        return "fail"
    checks = ("gate", "build", "hidden") if row["phase"] == "change" else ()
    if (
        any(row[k] == "fail" for k in checks)
        or row["critical"] == "yes"
        or row["quality"] in ("0", "1", "2")
    ):
        return "fail"
    if (
        all(row[k] == "pass" for k in checks)
        and row["critical"] == "no"
        and row["quality"] in ("3", "4")
    ):
        return "pass"
    return "ungraded"


def stats(values):
    known = [v for v in values if v is not None]
    if not known:
        return "?"
    return f"{median(known):g} [{min(known):g}..{max(known):g}] ({len(known)}/{len(values)})"


def pick(rows, job, rep, phase, arm):
    return next(r for r in rows if (r["job"], r["repeat"], r["phase"], r["arm"]) == (job, rep, phase, arm))


def summarize(rows, plan):
    """Descriptive only. No pass threshold until variability is measured, and no winner."""
    print(f"{plan.get('cli', 'claude')} / {plan['model']}. Report each model separately.")
    print(
        "Descriptive only: no pass threshold until repeated, counterbalanced runs measure "
        "variability. Medians [min..max] (observed/planned). ? = unknown."
    )
    for phase in PHASES:
        noun = "accepted change" if phase == "change" else "accepted answer"
        print(f"\n{phase.upper()}")
        for arm in ARMS:
            runs = [r for r in rows if r["phase"] == phase and r["arm"] == arm]
            accepted = sum(r["outcome"] == "pass" for r in runs)
            failed = sum(r["outcome"] == "fail" for r in runs)
            critical = sum(r["critical"] == "yes" for r in runs)
            print(f"{arm}: {accepted} accepted, {failed} failed, {len(runs) - accepted - failed} unresolved of {len(runs)}; {critical} critical")
            uncached = [r["tokens_excl_cache_reads"] for r in runs]
            total = sum(uncached) if None not in uncached else None
            final = all(r["outcome"] in ("pass", "fail") for r in runs)
            per = f"{total / accepted:g}" if final and accepted and total is not None else "?"
            print(f"  tokens excl. cache reads per {noun}: {per} (all attempts {total if total is not None else '?'})")
            keys = ("tokens_excl_cache_reads", "tokens", "cache_share", "wall_s", "turns")
            print("  " + "  ".join(f"{k} {stats([r[k] for r in runs])}" for k in keys))
            if phase == "change":
                for check in ("gate", "build", "hidden", "regression"):
                    yes = sum(r[check] in ("pass", "yes") for r in runs)
                    no = sum(r[check] in ("fail", "no") for r in runs)
                    print(f"  {check}: {yes} pass, {no} fail, {len(runs) - yes - no} unresolved")
            else:
                print(f"  handoff quality {stats([int(r['quality']) if r['quality'] else None for r in runs])}")
        for job in plan["jobs"]:
            paired = []
            for rep in range(1, plan["repeats"] + 1):
                oni, md = (pick(rows, job, rep, phase, arm) for arm in ARMS)
                a, b = oni["tokens_excl_cache_reads"], md["tokens_excl_cache_reads"]
                both = oni["outcome"] == md["outcome"] == "pass"
                paired.append(100 * (b - a) / b if both and a and b else None)
            print(f"  {job} paired difference when both accepted, % of md: {stats(paired)}")


def report(args):
    root = args.directory
    hidden = grading.lock_problems(root)
    if hidden:
        raise SystemExit("Usage and savings stay hidden: " + "; ".join(hidden))
    plan = json.loads((root / "plan.json").read_text())
    rows = read_schedule(root)
    stray = {p.parent.name for p in root.glob("*/process.json")} - {r["id"] for r in rows}
    if stray:
        raise SystemExit(f"Unplanned captures found. Reconcile before reporting: {sorted(stray)}")
    grades = {g["id"]: g for g in grading.read_csv(root / "grades.csv")}
    for row in rows:
        row.update(measure(root / row["id"], plan["model"], plan.get("cli", "claude")))
        row.update({k: grades[row["id"]].get(k) or "" for k in GRADES})
        row["outcome"] = outcome(row)
    write_csv(root / "results.csv", rows)
    summarize(rows, plan)


def blind(args):
    plan = json.loads((args.directory / "plan.json").read_text())
    count = grading.blind(args.directory, args.out, read_schedule(args.directory), plan.get("cli", "claude"))
    print(f"{count} answers by random ID. No usage, timing, model or arm. Return grades.csv to the study.")


def lock(args):
    count = grading.lock(args.directory, read_schedule(args.directory), args.answer_key)
    print(f"Locked {count} grade rows. `report` can now show usage.")


def split(argv):
    """Everything after the first `--` is the agent command, never parsed as options."""
    cut = argv.index("--") if "--" in argv else len(argv)
    return argv[:cut], argv[cut + 1 :]


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    setup = sub.add_parser("init", help="Create a private schedule, budget and blind grading sheet")
    setup.add_argument("directory", type=Path)
    setup.add_argument("jobs", nargs="+")
    setup.add_argument("--repeats", type=int, choices=(1, 3), default=1)
    setup.add_argument("--model", required=True)
    setup.add_argument("--cli", choices=("claude", "codex"), default="claude")
    setup.add_argument("--seed", type=int, default=145)
    setup.add_argument("--max-runs", type=int, required=True)
    setup.add_argument("--max-tokens", type=int, required=True, help="tokens excluding cache reads, all runs")
    setup.add_argument("--max-run-seconds", type=int, required=True)
    setup.add_argument("--extra-usage-off", action="store_true", help="attest extra usage is off on both subscriptions")
    setup.set_defaults(func=init)
    run = sub.add_parser("capture", help="Launch one scheduled command after every guard passes")
    run.add_argument("directory", type=Path, help="<study>/<scheduled id>")
    run.add_argument("seconds", type=int)
    run.add_argument("--workspace", type=Path, required=True, help="this capture's own copy")
    run.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    run.set_defaults(func=capture)
    packet = sub.add_parser("blind", help="Write answers by random ID, without usage or arms")
    packet.add_argument("directory", type=Path)
    packet.add_argument("out", type=Path)
    packet.set_defaults(func=blind)
    freeze = sub.add_parser("lock", help="Validate and freeze grades before usage is shown")
    freeze.add_argument("directory", type=Path)
    freeze.add_argument("--answer-key", type=Path)
    freeze.set_defaults(func=lock)
    show = sub.add_parser("report", help="After lock: rebuild results.csv and print metrics")
    show.add_argument("directory", type=Path)
    show.set_defaults(func=report)
    options, command = split(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(options)
    args.command = command
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
