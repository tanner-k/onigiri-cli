"""Re-evaluate the same synthetic outputs with LangSmith's local Python SDK."""

from uuid import UUID, uuid5

from langsmith import Client, evaluate, tracing_context
from langsmith.schemas import Example, LangSmithInfo
from records import ARMS, REQUESTS, checks_for


def dataset(dataset_id: UUID):
    return [
        Example(
            id=uuid5(dataset_id, phase),
            dataset_id=dataset_id,
            inputs={"phase": phase, "request": request},
        )
        for phase, request in REQUESTS.items()
    ]


def _experiment(client, examples, records, name):
    # The target is a lookup. It never starts a second agent or reads a live repository.
    by_phase = {row["phase"]: row for row in records}

    def replay(inputs):
        row = by_phase[inputs["phase"]]
        return {key: row[key] for key in ("answer", "evidence", "illustrative_tokens")}

    def grade(inputs, outputs):
        checks = checks_for(inputs["phase"], outputs["evidence"])
        return [
            {"key": key, "score": value}
            for key, value in {
                **checks,
                "Passed": int(all(checks.values())),
                "IllustrativeTokens": outputs["illustrative_tokens"],
            }.items()
        ]

    results = evaluate(
        replay,
        data=examples,
        evaluators=[grade],
        client=client,
        experiment_prefix=name,
        upload_runs=False,
        disable_evaluator_tracing=True,
        max_concurrency=0,
    )
    graded = {}
    for entry in results:
        run = entry["run"]
        example = entry["example"]
        phase = example.inputs["phase"]
        row = by_phase[phase]
        feedback = entry["evaluation_results"]["results"]
        scores = {item.key: item.score for item in feedback}
        expected = {
            **row["checks"],
            "Passed": int(row["passed"]),
            "IllustrativeTokens": row["illustrative_tokens"],
        }
        if (
            run.error
            or run.reference_example_id != example.id
            or run.inputs != example.inputs
            or not run.outputs
            or run.outputs != replay(example.inputs)
            or phase in graded
            or len(feedback) != len(expected)
            or scores != expected
        ):
            raise ValueError(f"LangSmith replay disagrees with Promptfoo for {name}/{phase}")
        graded[phase] = {
            **row,
            "example_id": str(example.id),
            "run_id": str(run.id),
            "experiment": results.experiment_name,
        }
    if graded.keys() != REQUESTS.keys():
        raise ValueError(f"Incomplete experiment {name}")
    return [graded[phase] for phase in REQUESTS]


def replay_local(batches, dataset_id: UUID):
    """Never depend on an ambient API key, profile, or cloud tracing configuration."""
    client = Client(
        api_url="http://127.0.0.1:1",
        api_key="offline",
        auto_batch_tracing=False,
        info=LangSmithInfo(),
        omit_traced_runtime_info=True,
    )
    examples = dataset(dataset_id)
    rows = []
    try:
        with tracing_context(enabled=False, client=client):
            for version in ("before", "after"):
                for arm in ARMS:
                    subset = [r for r in batches[version] if r["arm"] == arm]
                    rows.extend(_experiment(client, examples, subset, f"oni-demo-{version}-{arm}"))
    finally:
        client.close()
    return rows
