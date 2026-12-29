#!/usr/bin/env python3
"""Evaluate a saved intent classification model.

Outputs selective-classification quality, calibration, and latency metrics.
"""

import argparse
import hashlib
import json
import os

# Ensure project root is on sys.path so we can import config when executed from scripts/
import pathlib
import statistics
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import config

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_TRAINING_CASES_PATH = PROJECT_ROOT / "data" / "model_training_cases.json"


def compute_dataset_hash(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def load_dataset(intents_path):
    with open(intents_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    texts = []
    labels = []
    for intent in data.get("intents", []):
        tag = intent.get("tag")
        for pattern in intent.get("patterns", []):
            texts.append(pattern)
            labels.append(tag)
    return texts, labels


def load_eval_cases(eval_cases_path):
    """Load evaluation cases from a separate JSON file.

    Expected format:
    {"cases": [{"query": "...", "expected_intent": "..."}]}
    """
    with open(eval_cases_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    texts = []
    labels = []
    for case in data.get("cases", []):
        texts.append(case["query"])
        labels.append(case.get("expected_intent", "__ood__"))
    return texts, labels


def load_training_case_queries(training_cases_path):
    with open(training_cases_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return [case["query"] for case in data.get("cases", [])]


def find_evaluation_overlaps(eval_cases_path, intents_path, training_cases_path=None):
    """Return exact normalized queries shared by release evaluation and training."""

    training_texts, _ = load_dataset(intents_path)
    if training_cases_path:
        training_texts.extend(load_training_case_queries(training_cases_path))
    eval_texts, _ = load_eval_cases(eval_cases_path)

    def normalize(value):
        return " ".join(value.casefold().split())

    normalized_training = {normalize(text) for text in training_texts}
    return sorted({text for text in eval_texts if normalize(text) in normalized_training})


def evaluate(
    model_path,
    tokenizer_path,
    label_encoder_path,
    intents_path,
    maxlen=None,
    threshold=0.8,
    sample_latency_n=100,
    eval_cases_path=None,
):
    import numpy as np
    from sklearn.metrics import classification_report, confusion_matrix

    from ai.keras_compat import load_model_compat, pad_sequences
    from ai.model_metadata import load_metadata

    tokenizer, label_encoder = load_metadata(tokenizer_path, label_encoder_path)
    model = load_model_compat(model_path)

    if eval_cases_path:
        texts, labels = load_eval_cases(eval_cases_path)
        dataset_label = os.path.basename(eval_cases_path)
        dataset_hash = compute_dataset_hash(eval_cases_path)
    else:
        texts, labels = load_dataset(intents_path)
        dataset_label = os.path.basename(intents_path)
        dataset_hash = compute_dataset_hash(intents_path)

    if not texts:
        raise RuntimeError("No evaluation data found")

    maxlen = maxlen or getattr(config, "NEURAL_NET_MAXLEN", 20)
    sequences = tokenizer.texts_to_sequences(texts)
    X = pad_sequences(sequences, maxlen=maxlen, truncating="post")

    # Model predictions (batch)
    probs = model.predict(X, verbose=0)
    top_probs = probs.max(axis=1)
    preds_idx = probs.argmax(axis=1)
    preds = label_encoder.inverse_transform(preds_idx)

    ood_labels = {"__ood__", "ood", "out_of_domain", None}
    in_domain = [label not in ood_labels for label in labels]
    from ai.desktop_intent import eligible

    oov = tokenizer.word_index.get(tokenizer.oov_token, 1)
    accepted = [
        float(probability) >= threshold and eligible(scores, ids, oov)
        for probability, scores, ids in zip(top_probs, probs, X)
    ]
    correct = [pred == target for pred, target in zip(preds, labels)]
    in_domain_total = sum(in_domain)
    raw_correct = sum(ok for ok, is_in_domain in zip(correct, in_domain) if is_in_domain)
    accuracy = raw_correct / in_domain_total if in_domain_total else 0.0
    accepted_count = sum(accepted)
    selective_correct = sum(
        ok and is_in_domain
        for ok, is_in_domain, is_accepted in zip(correct, in_domain, accepted)
        if is_accepted
    )
    coverage = accepted_count / len(labels)
    abstention_rate = 1.0 - coverage
    selective_accuracy = selective_correct / accepted_count if accepted_count else 0.0
    ood_total = len(labels) - in_domain_total
    ood_accepted = sum(
        is_accepted and not is_in_domain for is_accepted, is_in_domain in zip(accepted, in_domain)
    )
    ood_false_accept_rate = ood_accepted / ood_total if ood_total else 0.0

    per_intent = {}
    for intent in sorted({label for label in labels if label not in ood_labels}):
        indices = [index for index, label in enumerate(labels) if label == intent]
        accepted_for_intent = sum(accepted[index] for index in indices)
        accepted_correct = sum(accepted[index] and correct[index] for index in indices)
        per_intent[intent] = {
            "samples": len(indices),
            "coverage": accepted_for_intent / len(indices),
            "recall": accepted_correct / len(indices),
            "accepted_correct": accepted_correct,
        }

    # Latency: measure single-sample prediction latency on up to sample_latency_n samples
    latencies = []
    n = min(sample_latency_n, len(X))
    for i in range(n):
        x = np.expand_dims(X[i], 0)
        t0 = time.perf_counter()
        _ = model.predict(x, verbose=0)
        t1 = time.perf_counter()
        latencies.append(t1 - t0)

    report = {
        "model": os.path.basename(model_path),
        "tokenizer": os.path.basename(tokenizer_path),
        "label_encoder": os.path.basename(label_encoder_path),
        "dataset": dataset_label,
        "dataset_hash": dataset_hash,
        "samples": len(labels),
        "accuracy": accuracy,
        "threshold": threshold,
        "coverage": coverage,
        "abstention_rate": abstention_rate,
        "selective_accuracy": selective_accuracy,
        "out_of_domain_samples": ood_total,
        "out_of_domain_false_accept_rate": ood_false_accept_rate,
        "per_intent": per_intent,
        # Deprecated compatibility alias. Remove after downstream report consumers migrate.
        "hallucination_rate": abstention_rate,
        "confidence_mean": float(top_probs.mean()),
        "confidence_median": float(statistics.median(top_probs)),
        "confidence_distribution": {
            "p10": float(np.percentile(top_probs, 10)),
            "p50": float(np.percentile(top_probs, 50)),
            "p90": float(np.percentile(top_probs, 90)),
        },
        "latency_mean_s": float(statistics.mean(latencies)) if latencies else None,
        "latency_median_s": float(statistics.median(latencies)) if latencies else None,
        "latency_p50_s": float(np.percentile(latencies, 50)) if latencies else None,
        "latency_p95_s": float(np.percentile(latencies, 95)) if latencies else None,
        "classification_report": classification_report(
            labels,
            preds,
            output_dict=True,
            zero_division=0,
        ),
        "confusion_matrix": confusion_matrix(labels, preds).tolist(),
    }

    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=str, default="models/chat_model.h5")
    parser.add_argument("--tokenizer", type=str, default="models/tokenizer.json")
    parser.add_argument("--label-encoder", type=str, default="models/label_encoder.json")
    parser.add_argument("--intents", type=str, default="data/intents.json")
    parser.add_argument(
        "--training-cases",
        type=str,
        default=str(DEFAULT_TRAINING_CASES_PATH),
        help="Human-reviewed training cases to exclude from release evaluation",
    )
    parser.add_argument(
        "--eval-cases",
        type=str,
        default=None,
        help="Path to unseen eval cases JSON file (overrides --intents for evaluation)",
    )
    parser.add_argument("--maxlen", type=int, default=None)
    parser.add_argument("--threshold", type=float, default=0.8)
    parser.add_argument(
        "--allow-training-data",
        action="store_true",
        help="Explicitly allow evaluation against --intents (never use for release CI)",
    )
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=float(os.environ.get("MODEL_MIN_ACCURACY", "0.85")),
        help="Fail with exit code 2 when accuracy is below this value",
    )
    parser.add_argument(
        "--min-intent-accuracy",
        type=float,
        default=0.0,
        help="Fail with exit code 2 if any specific intent accuracy is below this value",
    )
    parser.add_argument("--latency-samples", type=int, default=100)
    parser.add_argument("--min-selective-accuracy", type=float, default=0.95)
    parser.add_argument("--min-coverage", type=float, default=0.70)
    parser.add_argument("--min-per-intent-coverage", type=float, default=0.40)
    parser.add_argument("--max-ood-false-accept", type=float, default=0.05)
    parser.add_argument("--out", type=str, default=None, help="Write JSON report to file")
    args = parser.parse_args()

    if not args.eval_cases and not args.allow_training_data:
        parser.error("--eval-cases is required unless --allow-training-data is explicitly set")
    if args.eval_cases and compute_dataset_hash(args.eval_cases) == compute_dataset_hash(
        args.intents
    ):
        parser.error("evaluation data must be independent from the training dataset")
    if args.eval_cases:
        overlaps = find_evaluation_overlaps(
            args.eval_cases,
            args.intents,
            args.training_cases,
        )
        if overlaps:
            preview = ", ".join(repr(text) for text in overlaps[:3])
            parser.error(f"evaluation cases overlap training queries: {preview}")

    report = evaluate(
        args.model,
        args.tokenizer,
        args.label_encoder,
        args.intents,
        maxlen=args.maxlen,
        threshold=args.threshold,
        sample_latency_n=args.latency_samples,
        eval_cases_path=args.eval_cases,
    )

    print("Evaluation summary:")
    print(json.dumps(report, indent=2))

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"Wrote report to {args.out}")

    if report["accuracy"] < args.min_accuracy:
        print(f"Accuracy too low: {report['accuracy']:.4f} < {args.min_accuracy:.4f}")
        sys.exit(2)

    if args.min_intent_accuracy > 0:
        cr = report["classification_report"]
        failed_intents = []
        for intent, metrics in cr.items():
            if isinstance(metrics, dict) and "precision" in metrics:
                # We can use f1-score or recall as the measure for intent accuracy
                if metrics["f1-score"] < args.min_intent_accuracy:
                    failed_intents.append((intent, metrics["f1-score"]))
        if failed_intents:
            print("The following intents failed the minimum intent accuracy check:")
            for intent, score in failed_intents:
                print(f"  - {intent}: {score:.4f} < {args.min_intent_accuracy:.4f}")
            sys.exit(2)

    gate_failures = []
    if report["selective_accuracy"] < args.min_selective_accuracy:
        gate_failures.append("selective_accuracy")
    if report["coverage"] < args.min_coverage:
        gate_failures.append("coverage")
    if report["out_of_domain_false_accept_rate"] > args.max_ood_false_accept:
        gate_failures.append("out_of_domain_false_accept_rate")
    for intent, metrics in report["per_intent"].items():
        if metrics["coverage"] < args.min_per_intent_coverage:
            gate_failures.append(f"per_intent_coverage:{intent}")
        if metrics["accepted_correct"] == 0:
            gate_failures.append(f"zero_accepted_correct:{intent}")
    if gate_failures:
        print("Release gates failed: " + ", ".join(gate_failures))
        sys.exit(2)


if __name__ == "__main__":
    main()
