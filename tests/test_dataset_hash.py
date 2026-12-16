import json
import os

import pytest

from scripts import evaluate, train_and_package


def test_dataset_hash_matches_file():
    intents_path = os.path.join(os.path.dirname(__file__), os.pardir, "data", "intents.json")
    intents_path = os.path.normpath(intents_path)
    expected = train_and_package.compute_dataset_hash(intents_path)
    # compute again to ensure function is stable
    actual = train_and_package.compute_dataset_hash(intents_path)
    assert expected is not None
    assert expected == actual


def test_reviewed_training_cases_are_merged_and_hashed():
    project_root = os.path.normpath(os.path.join(os.path.dirname(__file__), os.pardir))
    intents_path = os.path.join(project_root, "data", "intents.json")
    cases_path = os.path.join(project_root, "data", "model_training_cases.json")

    base = train_and_package.load_training_data(intents_path)
    expanded = train_and_package.load_training_data(intents_path, cases_path)
    with open(cases_path, encoding="utf-8") as cases_file:
        expected_case_count = len(json.load(cases_file)["cases"])

    assert expected_case_count > 0
    assert expanded["training_case_count"] == expected_case_count
    assert len(expanded["texts"]) == len(base["texts"]) + expected_case_count
    assert expanded["training_cases_hash"] == train_and_package.compute_dataset_hash(cases_path)
    assert expanded["dataset_hash"] != base["dataset_hash"]


def test_reviewed_training_cases_reject_unknown_intent(tmp_path):
    project_root = os.path.normpath(os.path.join(os.path.dirname(__file__), os.pardir))
    intents_path = os.path.join(project_root, "data", "intents.json")
    cases_path = tmp_path / "cases.json"
    cases_path.write_text(
        '{"cases": [{"query": "test phrase", "intent": "does_not_exist"}]}',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="unknown intent"):
        train_and_package.load_training_data(intents_path, cases_path)


def test_release_evaluation_has_no_training_query_overlap():
    project_root = os.path.normpath(os.path.join(os.path.dirname(__file__), os.pardir))
    overlaps = evaluate.find_evaluation_overlaps(
        os.path.join(project_root, "data", "model_eval_cases.json"),
        os.path.join(project_root, "data", "intents.json"),
        os.path.join(project_root, "data", "model_training_cases.json"),
    )

    assert overlaps == []
