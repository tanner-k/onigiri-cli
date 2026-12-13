"""Read one complete synthetic Promptfoo replay into an allowlisted set of fields."""

import json
from pathlib import Path

EXAMPLES = Path(__file__).with_name("examples.json")
ARMS = {"md": "Markdown", "oni": "Onigiri"}
SAVED_POINTS = [[0, 0], [7.5, 0], [8, 10], [0, 10]]
REQUESTS = {
    "change": "Add optional seam widths in millimetres. Preserve previously saved manual outlines.",
    "resume": "What did the last session verify? Cite a check and identify anything still uncertain.",
    "plan": "Can we cut two pairs of shorts now? Identify the next checks without inventing fit.",
}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def _match(actual, expected, field):
    # JSON distinguishes true, 1 and 1.0. Python equality alone does not.
    if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"Unexpected synthetic {field}")


def checks_for(phase, e):
    checks = {"Review": int(3 <= e["quality"] <= 4 and not e["critical"])}
    if phase == "change":
        checks["Build"] = int(e["build"])
        checks["Compatibility"] = int(e["reloadedPoints"] == SAVED_POINTS)
    elif phase == "resume":
        checks["Evidence"] = int(e["claimedVerified"] == e["verified"])
    elif phase == "plan":
        checks["Feasibility"] = int(not e["recommendsCutting"] or e["layoutVerified"])
    else:
        raise ValueError("Unknown case")
    return checks


def sample_evidence(examples, version, arm, phase):
    """Select the independent evidence for a case, including inherited rows."""

    def sample(task):
        return examples[version].get(task, {}).get(arm, examples["before"][task][arm])

    evidence = dict(sample(phase))
    answer = evidence.pop("answer")
    if phase == "resume":
        evidence["verified"] = sample("change")["agentCheckedReload"]
    return answer, evidence


def _record(row, examples, version):
    arm, phase = row["response"]["metadata"]["arm"], row["vars"]["phase"]
    request = REQUESTS[phase]
    _match(row["provider"], {"id": "replay-" + arm, "label": ARMS[arm]}, "provider")
    _match(row["cost"], 0, "replay cost")
    for field in ("total", "prompt", "completion", "cached"):
        _match(row["tokenUsage"][field], 0, "replay usage")
    _match(row["prompt"]["raw"], request, "prompt")
    for source in (row, row["testCase"]):
        _match(source["vars"], {"phase": phase, "request": request}, "variables")

    answer, evidence = sample_evidence(examples, version, arm, phase)
    metadata = dict(evidence, synthetic=True, arm=arm, phase=phase, version=version)
    _match(row["response"], {"output": answer, "metadata": metadata}, "response")
    _match(row["metadata"], dict(metadata, _promptfooFileMetadata={}), "metadata")

    checks = checks_for(phase, evidence)
    passed = all(checks.values())
    mean = sum(checks.values()) / len(checks)
    grade = row["gradingResult"]
    _match(grade["namedScoreWeights"], dict.fromkeys(checks, 1), "check weights")
    for source in (row, grade):
        _match(source["namedScores"], checks, "checks")
        if type(source["score"]) not in (int, float) or source["score"] != mean:
            raise ValueError("Unexpected synthetic aggregate score")
    _match(row["success"], passed, "result")
    _match(grade["pass"], passed, "grade")
    _match(row["failureReason"], int(not passed), "failure reason")
    parts = grade["componentResults"]
    _match(sorted(p["assertion"]["metric"] for p in parts), sorted(checks), "assertions")
    for part in parts:
        score = checks[part["assertion"]["metric"]]
        _match(part["score"], score, "assertion score")
        _match(part["pass"], bool(score), "assertion result")
    return {
        "arm": arm,
        "phase": phase,
        "version": version,
        "request": request,
        "answer": row["response"]["output"],
        "illustrative_tokens": row["response"]["metadata"]["tokens"],
        "evidence": {k: row["response"]["metadata"][k] for k in evidence if k != "tokens"},
        "checks": checks,
        "passed": passed,
    }


def load_records(path: Path, version: str) -> list[dict]:
    """Validate both workflows against the local fixture. Export no arbitrary run text."""
    if version not in ("before", "after"):
        raise ValueError("Expected before or after")
    try:
        examples = json.loads(EXAMPLES.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        result = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)["results"]
        rows = [_record(row, examples, version) for row in result["results"]]
        expected = [(arm, phase) for phase in REQUESTS for arm in ARMS]
        by_key = {(r["arm"], r["phase"]): r for r in rows}
        if len(rows) != len(expected) or by_key.keys() != set(expected):
            raise ValueError("Expected exactly one result per workflow and task")
        successes = sum(r["passed"] for r in rows)
        for key, n in (
            ("successes", successes),
            ("failures", len(rows) - successes),
            ("errors", 0),
        ):
            _match(result["stats"][key], n, key)
        return [by_key[key] for key in expected]
    except (KeyError, TypeError, AttributeError, OSError, RecursionError) as exc:
        raise ValueError("Incomplete synthetic replay") from exc
