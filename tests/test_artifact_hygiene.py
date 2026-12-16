from scripts.check_artifact_hygiene import tracked_artifacts


def test_runtime_and_generated_artifacts_are_rejected():
    paths = [
        "data/tasks.db",
        "data/tasks.db-wal",
        "data/audit.jsonl",
        "frontend/dist/index.html",
        "models/main_eval.json",
        "models/chat_model.h5",
    ]

    assert tracked_artifacts(paths) == sorted(paths)


def test_source_datasets_and_release_manifest_are_allowed():
    assert (
        tracked_artifacts(
            ["data/intents.json", "data/intent_eval_cases.json", "models/manifest.json"]
        )
        == []
    )
