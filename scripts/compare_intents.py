"""Local development comparison. Never use the Windows acceptance set for selection."""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import LabelEncoder
from tensorflow import keras

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ai.desktop_intent import eligible
from ai.keras_compat import Tokenizer, pad_sequences
from scripts.intent_lab import split
from scripts.train_and_package import load_training_data


def calibration(probs, negative_probs, expected, ids, negative_ids):
    """Development only. Report no qualifying operating point instead of relaxing targets."""
    pred = probs.argmax(1)
    results = []
    for temp in (0.5, 0.75, 1, 1.5, 2):

        def scale(values, temperature=temp):
            scaled = np.maximum(values, 1e-12) ** (1 / temperature)
            return scaled / scaled.sum(axis=1, keepdims=True)

        dev, ood = scale(probs), scale(negative_probs)
        valid, unrelated = [
            np.array([eligible(row, tokens, 1) for row, tokens in zip(values, encoded)])
            for values, encoded in [(dev, ids), (ood, negative_ids)]
        ]
        for threshold in (0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 0.99):
            mask = valid & (dev.max(1) >= threshold)
            bad = int((unrelated & (ood.max(1) >= threshold)).sum())
            correct = int(((pred == expected) & mask).sum())
            precision = correct / max(1, int(mask.sum()) + bad)
            # Project coverage at the reviewed 720/280 mix because negatives are oversampled.
            coverage = float(0.72 * mask.mean() + 0.28 * bad / len(ood))
            minimum = min(float(mask[expected == i].mean()) for i in np.unique(expected))
            rate = bad / len(ood)
            if (
                precision >= 0.97
                and rate <= 0.03
                and coverage >= 0.70
                and minimum >= 0.8
                and np.mean(pred == expected) >= 0.95
            ):
                results.append(
                    dict(
                        temperature=temp,
                        threshold=threshold,
                        coverage=coverage,
                        precision=precision,
                        ood=rate,
                    )
                )
    return max(results, key=lambda x: x["coverage"], default=None)


def grid():
    # Nine balanced combinations. Each pair of settings occurs once.
    return {
        f"v4-{i}{j}": dict(
            vocab=(1000, 2000, 4000)[i],
            embedding=(32, 64, 128)[j],
            dropout=(0.1, 0.25, 0.4)[(i + j) % 3],
            rate=(0.0005, 0.001, 0.002)[(i + 2 * j) % 3],
        )
        for i in range(3)
        for j in range(3)
    }


def diagnostic(probs, negatives, ids, other_ids, expected, names):
    from collections import Counter

    pred = probs.argmax(1)

    def accepted(matrix, tokens):
        return np.array(
            [max(row) >= 0.8 and eligible(row, seq, 1) for row, seq in zip(matrix, tokens)]
        )

    mask = accepted(probs, ids)
    bad = accepted(negatives, other_ids)
    return dict(
        oov_rows=int((ids == 1).any(axis=1).sum()),
        accepted=int(mask.sum()),
        false_accepts=int(bad.sum()),
        negatives=len(bad),
        unrelated_rate=float(bad.mean()),
        precision=int(((pred == expected) & mask).sum()) / max(1, int(mask.sum() + bad.sum())),
        coverage=float(0.72 * mask.mean() + 0.28 * bad.mean()),
        per_class={
            str(tag): dict(
                recall=float((pred[expected == i] == i).mean()),
                coverage=float(mask[expected == i].mean()),
                unrelated=int((negatives.argmax(1)[bad] == i).sum()),
            )
            for i, tag in enumerate(names)
        },
        confusion=Counter(f"{names[a]} -> {names[b]}" for a, b in zip(expected, pred) if a != b),
    )


def compare(seed, source, configs=None):
    data = load_training_data(ROOT / "data/intents.json", source)
    unique = {}
    for text, label in zip(data["texts"], data["labels"]):
        key = " ".join(text.lower().split())
        if key in unique and unique[key] != label:
            raise ValueError("Conflicting training examples")
        unique[key] = label
    encoder = LabelEncoder()
    y = encoder.fit_transform(list(unique.values()))
    x = list(unique)
    a, b = split(x, y, source, 42)
    train, dev = [x[i] for i in a], [x[i] for i in b]
    labels, expected = y[a], y[b]
    scores = {}

    negatives = source.with_name("negatives.json")
    other = (
        [c["query"] for c in json.loads(negatives.read_text("utf8"))["cases"]]
        if negatives.exists()
        else []
    )

    tokenizer = Tokenizer(num_words=1000, oov_token="<OOV>")
    tokenizer.fit_on_texts(train)

    def encode(samples):
        return pad_sequences(tokenizer.texts_to_sequences(samples), maxlen=20, truncating="post")

    predictions = {}
    dev_ids, other_ids = encode(dev), encode(other)

    def measure(name, probs, started, negative_probs):
        predictions[name] = (probs, negative_probs)
        pred = probs.argmax(axis=1)
        scores[name] = dict(
            accuracy=float(np.mean(pred == expected)),
            macro_f1=float(f1_score(expected, pred, average="macro")),
            seconds=time.perf_counter() - started,
            calibration=calibration(probs, negative_probs, expected, dev_ids, other_ids)
            if other
            else None,
        )
        print(json.dumps(dict(seed=seed, name=name, **scores[name])), flush=True)
        if other:
            scores[name]["diagnostic"] = diagnostic(
                probs, negative_probs, dev_ids, other_ids, expected, encoder.classes_
            )

    for analyzer, ngrams in [] if configs else [("char_wb", (3, 5)), ("word", (1, 2))]:
        started = time.perf_counter()
        linear = make_pipeline(
            TfidfVectorizer(analyzer=analyzer, ngram_range=ngrams),
            LogisticRegression(C=15, random_state=seed),
        )
        linear.fit(train, labels)
        measure(
            analyzer,
            linear.predict_proba(dev),
            started,
            linear.predict_proba(other) if other else None,
        )
    for name in configs or ["masked", "gru", "conv", "regularized"]:
        settings = configs[name] if configs else {}
        tuned = name == "regularized" or bool(settings)
        if tuned:
            tokenizer = Tokenizer(num_words=settings.get("vocab", 2000), oov_token="<OOV>")
            tokenizer.fit_on_texts(train)
            dev_ids, other_ids = encode(dev), encode(other)
        keras.backend.clear_session()
        keras.utils.set_random_seed(seed)
        started = time.perf_counter()
        pool = {
            "masked": keras.layers.GlobalAveragePooling1D(),
            "regularized": keras.layers.GlobalAveragePooling1D(),
            "gru": keras.layers.Bidirectional(keras.layers.GRU(32)),
            "conv": keras.Sequential(
                [keras.layers.Conv1D(32, 3, activation="relu"), keras.layers.GlobalMaxPooling1D()]
            ),
        }["regularized" if settings else name]
        model = keras.Sequential(
            [
                keras.layers.Embedding(
                    len(tokenizer.word_index) + 1,
                    settings.get("embedding", 64) if tuned else 32,
                    mask_zero=tuned or name in {"masked", "gru", "regularized"},
                ),
                pool,
                *([keras.layers.Dropout(settings.get("dropout", 0.25))] if tuned else []),
                keras.layers.Dense(64, activation="relu"),
                keras.layers.Dense(len(set(y)), activation="softmax"),
            ]
        )
        model.compile(
            keras.optimizers.Adam(learning_rate=settings.get("rate", 0.002) if tuned else 0.001),
            "sparse_categorical_crossentropy",
            metrics=["accuracy"],
        )
        model.fit(
            encode(train),
            labels,
            batch_size=settings.get("batch", 64),
            epochs=60 if settings else 40 if tuned else 25,
            class_weight={
                i: len(labels) / (len(set(y)) * int(n)) for i, n in enumerate(np.bincount(labels))
            }
            if settings
            else None,
            verbose=0,
            **(
                dict(
                    validation_data=(dev_ids, expected),
                    callbacks=[
                        keras.callbacks.EarlyStopping(patience=4, restore_best_weights=True)
                    ],
                )
                if tuned
                else {}
            ),
        )
        measure(
            name,
            model.predict(encode(dev), verbose=0),
            started,
            model.predict(encode(other), verbose=0) if other else None,
        )
    tokenizer = Tokenizer(num_words=1000, oov_token="<OOV>")
    tokenizer.fit_on_texts(train)
    dev_ids, other_ids = encode(dev), encode(other)
    if configs:
        return scores
    for name, weights in [("lexical", (0.5, 0.5, 0)), ("hybrid", (0.35, 0.35, 0.30))]:
        started = time.perf_counter()
        combined = [
            sum(w * predictions[k][i] for w, k in zip(weights, ("char_wb", "word", "masked")))
            for i in range(2 if other else 1)
        ]
        measure(name, combined[0], started, combined[1] if other else None)
    return scores


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT / "build/candidates/lab/train.json")
    parser.add_argument("--screen", action="store_true")
    args = parser.parse_args()
    src = args.source
    if not src.with_name("negatives.json").exists():
        parser.error("Generate training and negative sets with intent_lab first")
    if args.screen:
        settings = grid()
        first = compare(42, src, settings)

        def rank(row):
            d = row["diagnostic"]
            return (
                row["calibration"] is not None,
                row["macro_f1"] - d["unrelated_rate"],
                row["accuracy"],
            )

        top = sorted(first, key=lambda k: rank(first[k]), reverse=True)[:3]
        second = compare(42, src, {k: dict(settings[k], batch=32) for k in top})
        for k in top:
            settings[k]["batch"] = 32 if rank(second[k]) > rank(first[k]) else 64
        trials = {42: {k: (second[k] if settings[k]["batch"] == 32 else first[k]) for k in top}}
        for seed in (53, 71):
            trials[seed] = compare(seed, src, {k: settings[k] for k in top})
        best = max(top, key=lambda k: min(rank(r[k]) for r in trials.values()))
        output = src.with_name("screen.json")
        output.write_text(
            json.dumps(
                dict(
                    screen64=first,
                    screen32=second,
                    settings=settings,
                    trials=trials,
                    shortlist=top,
                    best=best,
                ),
                indent=2,
            ),
            encoding="utf8",
        )
        print("Development ranking only", best, settings[best])
        return
    reports = [compare(seed, src) for seed in (42, 53, 71)]
    print(
        json.dumps(
            {
                name: float(np.mean([report[name]["accuracy"] for report in reports]))
                for name in reports[0]
            }
        )
    )


if __name__ == "__main__":
    main()
