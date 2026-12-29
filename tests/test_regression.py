import os

import pytest


def test_model_evaluation_report_is_well_formed():
    # Skip if TensorFlow isn't available in the environment (keeps fast CI green)
    pytest.importorskip("tensorflow")

    from pathlib import Path

    from scripts import evaluate

    root = Path(__file__).resolve().parents[1]
    model_root = Path(os.getenv("MEERO_TEST_MODEL_DIR", root / "models"))
    model_path = model_root / "chat_model.h5"
    tokenizer_path = model_root / "tokenizer.json"
    label_path = model_root / "label_encoder.json"
    intents_path = root / "data" / "intents.json"
    model_path = os.path.normpath(model_path)
    tokenizer_path = os.path.normpath(tokenizer_path)
    label_path = os.path.normpath(label_path)
    intents_path = os.path.normpath(intents_path)

    missing_artifacts = [
        path for path in (model_path, tokenizer_path, label_path) if not os.path.exists(path)
    ]
    if missing_artifacts:
        pytest.skip(
            "Generated model artifacts are not available: "
            + ", ".join(os.path.basename(path) for path in missing_artifacts)
        )

    report = evaluate.evaluate(model_path, tokenizer_path, label_path, intents_path)
    assert report["samples"] > 0
    assert 0.0 <= report["accuracy"] <= 1.0
    assert report["dataset"] == "intents.json"
    assert "classification_report" in report
    assert "accuracy" in report["classification_report"]
