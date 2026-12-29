#!/usr/bin/env python3
"""Train a simple intent classifier and package artifacts with versioning.

Usage:
  python scripts/train_and_package.py --epochs 100 --batch 8 --upload-s3

This script trains a small Keras model on `data/intents.json`, saves the model,
tokenizer, and label encoder into the `models/` directory with a versioned
filename, and optionally uploads artifacts to S3 when `S3_BUCKET` is set.
"""

import argparse
import hashlib
import json
import logging
import os
import pathlib
import random
import subprocess
import tempfile
import time

# Allow enabling TensorFlow deterministic ops and seeding via environment for CI/repro
# Set these before attempting to import TensorFlow so they take effect.
if os.environ.get("TF_DETERMINISTIC", "").lower() in ("1", "true", "yes"):
    os.environ.setdefault("TF_DETERMINISTIC_OPS", "1")
    os.environ.setdefault("TF_CUDNN_DETERMINISM", "1")

train_seed_env = os.environ.get("TRAIN_SEED")
if train_seed_env:
    os.environ.setdefault("PYTHONHASHSEED", str(train_seed_env))

TF_AVAILABLE = True
try:
    import numpy as np
except Exception:
    np = None

TF_AVAILABLE = True
try:
    # Attempting to import tensorflow is optional for dry-run validation
    import tensorflow  # noqa: F401
except Exception:
    TF_AVAILABLE = False


# Helper: compute a stable dataset hash for provenance/versioning
def compute_dataset_hash(path):
    p = pathlib.Path(path)
    if not p.exists():
        return None
    with p.open("rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


import sys

# Ensure project root is on sys.path so imports like `config` work when invoked from scripts/
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import config
from scripts.gguf_teacher_augment import augment_intents_with_teachers, write_augmented_intents

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_TRAINING_CASES_PATH = PROJECT_ROOT / "data" / "model_training_cases.json"


def load_training_data(intents_path, training_cases_path=None):
    """Load reviewed training sources and return their combined provenance hash."""

    intents_bytes = pathlib.Path(intents_path).read_bytes()
    data = json.loads(intents_bytes.decode("utf-8"))
    texts = []
    labels = []
    known_intents = set()
    for intent in data.get("intents", []):
        tag = intent.get("tag")
        if not isinstance(tag, str) or not tag.strip():
            raise ValueError("every intent must have a non-empty string tag")
        known_intents.add(tag)
        for pattern in intent.get("patterns", []):
            if not isinstance(pattern, str) or not pattern.strip():
                raise ValueError(f"intent {tag!r} contains an invalid training pattern")
            texts.append(pattern)
            labels.append(tag)

    training_cases_hash = None
    training_case_count = 0
    combined_source = bytearray(intents_bytes)
    if training_cases_path:
        cases_bytes = pathlib.Path(training_cases_path).read_bytes()
        cases_data = json.loads(cases_bytes.decode("utf-8"))
        cases = cases_data.get("cases", [])
        if not isinstance(cases, list):
            raise ValueError("training cases must contain a JSON array named 'cases'")
        for case in cases:
            query = case.get("query") if isinstance(case, dict) else None
            intent = case.get("intent") if isinstance(case, dict) else None
            if not isinstance(query, str) or not query.strip():
                raise ValueError("every training case must have a non-empty string query")
            if intent not in known_intents:
                raise ValueError(f"training case references unknown intent: {intent!r}")
            texts.append(query)
            labels.append(intent)
        training_case_count = len(cases)
        training_cases_hash = hashlib.sha256(cases_bytes).hexdigest()
        combined_source.extend(b"\0model_training_cases\0")
        combined_source.extend(cases_bytes)

    if not texts:
        raise RuntimeError("No training data found in the configured datasets")
    return {
        "texts": texts,
        "labels": labels,
        "dataset_hash": hashlib.sha256(combined_source).hexdigest(),
        "training_cases_hash": training_cases_hash,
        "training_case_count": training_case_count,
    }


def git_short_hash():
    try:
        out = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"]).decode().strip()
        return out
    except Exception:
        return None


def build_and_train(
    intents_path,
    epochs=100,
    batch_size=8,
    *,
    seed=42,
    return_metadata=False,
    regularized=False,
    tuning=None,
    training_cases_path=None,
):
    if not TF_AVAILABLE:
        raise RuntimeError("TensorFlow and Keras are required to run training")

    training_data = load_training_data(intents_path, training_cases_path)
    unique = {}
    for text, label in zip(training_data["texts"], training_data["labels"]):
        key = " ".join(text.casefold().split())
        if unique.setdefault(key, label) != label:
            raise ValueError("Conflicting normalized training labels")
    texts = list(unique)
    labels = list(unique.values())
    dataset_hash = training_data["dataset_hash"]

    # Lazy import of Keras/TensorFlow-specific modules to allow dry-run without TF
    from sklearn.preprocessing import LabelEncoder
    from tensorflow.keras.callbacks import EarlyStopping, ReduceLROnPlateau
    from tensorflow.keras.utils import set_random_seed

    from scripts.intent_lab import split

    set_random_seed(seed)
    from tensorflow.keras.layers import Dense, Dropout, Embedding, GlobalAveragePooling1D
    from tensorflow.keras.models import Sequential
    from tensorflow.keras.optimizers import Adam

    from ai.keras_compat import Tokenizer, pad_sequences, to_categorical

    maxlen = getattr(config, "NEURAL_NET_MAXLEN", 20)
    le = LabelEncoder()
    y_int = le.fit_transform(labels)
    train_indices, validation_indices = split(texts, labels, training_cases_path, seed)
    split_hash = hashlib.sha256(
        json.dumps(
            {
                "seed": seed,
                "train": sorted(int(index) for index in train_indices),
                "validation": sorted(int(index) for index in validation_indices),
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    settings = tuning or {}
    vocab_limit = (
        settings.get("vocab", 2000)
        if regularized
        else getattr(config, "NEURAL_NET_VOCAB_SIZE", 1000)
    )

    def build_model(vocab_size, class_count):
        candidate = Sequential(
            [
                Embedding(
                    input_dim=vocab_size,
                    output_dim=settings.get("embedding", 64)
                    if regularized
                    else getattr(config, "NEURAL_NET_EMBEDDING_DIM", 16),
                    mask_zero=True,
                ),
                GlobalAveragePooling1D(),
                *([Dropout(settings.get("dropout", 0.25))] if regularized else []),
                Dense(getattr(config, "NEURAL_NET_HIDDEN_DIM", 64), activation="relu"),
                Dense(class_count, activation="softmax"),
            ]
        )
        candidate.compile(
            optimizer=Adam(learning_rate=settings.get("rate", 0.002)) if regularized else "adam",
            loss="categorical_crossentropy",
            metrics=["accuracy"],
        )
        return candidate

    validation_tokenizer = Tokenizer(num_words=vocab_limit, oov_token="<OOV>")
    validation_tokenizer.fit_on_texts([texts[index] for index in train_indices])
    validation_x = pad_sequences(
        validation_tokenizer.texts_to_sequences(texts), maxlen=maxlen, truncating="post"
    )
    all_y = to_categorical(y_int)
    validation_vocab_size = min(
        vocab_limit,
        len(validation_tokenizer.word_index) + 1,
    )
    validation_model = build_model(validation_vocab_size, all_y.shape[1])
    logger.info("Selecting epoch count: epochs=%s batch_size=%s seed=%s", epochs, batch_size, seed)

    def weights(ids):
        if not tuning:
            return None
        counts = np.bincount(ids)
        return {i: len(ids) / (len(counts) * int(n)) for i, n in enumerate(counts)}

    history = validation_model.fit(
        validation_x[train_indices],
        all_y[train_indices],
        class_weight=weights(y_int[train_indices]),
        validation_data=(validation_x[validation_indices], all_y[validation_indices]),
        epochs=epochs,
        batch_size=batch_size,
        callbacks=[
            ReduceLROnPlateau(patience=3, factor=0.5),
            EarlyStopping(monitor="val_loss", patience=8, restore_best_weights=True),
        ],
        verbose=2,
    )
    best_epoch = int(np.argmin(history.history["val_loss"])) + 1

    tokenizer = Tokenizer(num_words=vocab_limit, oov_token="<OOV>")
    tokenizer.fit_on_texts(texts)
    release_x = pad_sequences(tokenizer.texts_to_sequences(texts), maxlen=maxlen, truncating="post")
    release_vocab_size = min(vocab_limit, len(tokenizer.word_index) + 1)
    model = build_model(release_vocab_size, all_y.shape[1])
    logger.info("Training release model on all data for %s epochs", best_epoch)
    model.fit(
        release_x,
        all_y,
        class_weight=weights(y_int),
        epochs=best_epoch,
        batch_size=batch_size,
        verbose=2,
    )
    metadata = {
        "seed": seed,
        "split_hash": split_hash,
        "best_epoch": best_epoch,
        "regularized": regularized,
        "tuning": tuning,
        "training_cases_hash": training_data["training_cases_hash"],
        "training_case_count": training_data["training_case_count"],
        "training_sample_count": len(texts),
    }
    result = (model, tokenizer, le, dataset_hash)
    return (*result, metadata) if return_metadata else result


def save_artifacts(model, tokenizer, label_encoder, version_tag, out_dir="models"):
    os.makedirs(out_dir, exist_ok=True)
    model_name = f"chat_model_{version_tag}.h5"
    model_path = os.path.join(out_dir, model_name)
    tokenizer_path = os.path.join(out_dir, f"tokenizer_{version_tag}.json")
    label_path = os.path.join(out_dir, f"label_encoder_{version_tag}.json")

    logger.info("Saving model to %s", model_path)
    model.save(model_path)

    from ai.model_metadata import save_metadata

    save_metadata(tokenizer, label_encoder, tokenizer_path, label_path)

    return model_path, tokenizer_path, label_path


def write_manifest_and_update_latest(
    model_path,
    tokenizer_path,
    label_path,
    version_tag,
    out_dir="models",
    dataset_hash=None,
    source_dataset_hash=None,
    teacher_models=None,
    training_dataset_path=None,
    training_cases_path=None,
    teacher_manifest=None,
    training_metadata=None,
):
    import shutil

    manifest = {
        "version": version_tag,
        "model": "chat_model.h5",
        "tokenizer": "tokenizer.json",
        "label_encoder": "label_encoder.json",
        "versioned_artifacts": [
            os.path.basename(model_path),
            os.path.basename(tokenizer_path),
            os.path.basename(label_path),
        ],
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "git": git_short_hash(),
        "dataset_hash": dataset_hash,
        "source_dataset_hash": source_dataset_hash,
        "training_dataset": os.path.basename(training_dataset_path)
        if training_dataset_path
        else None,
        "training_cases": os.path.basename(training_cases_path) if training_cases_path else None,
        "training_cases_hash": (training_metadata or {}).get("training_cases_hash"),
        "training_case_count": (training_metadata or {}).get("training_case_count", 0),
        "training_sample_count": (training_metadata or {}).get("training_sample_count"),
        "teacher_models": [os.path.basename(path) for path in teacher_models]
        if teacher_models
        else [],
        "teacher_manifest": os.path.basename(teacher_manifest) if teacher_manifest else None,
        "augmentation_provenance": "local_gguf_teachers"
        if teacher_models
        else (
            "synthetic_variants"
            if training_cases_path
            and any(
                "family" in row
                for row in json.loads(pathlib.Path(training_cases_path).read_text("utf8")).get(
                    "cases", []
                )
            )
            else "human_reviewed"
        ),
        "seed": (training_metadata or {}).get("seed", 42),
        "split_hash": (training_metadata or {}).get("split_hash"),
        "best_epoch": (training_metadata or {}).get("best_epoch"),
        "tuning": (training_metadata or {}).get("tuning"),
        "regularized": (training_metadata or {}).get("regularized", False),
        "runtime_threshold": getattr(config, "NEURAL_NET_CONFIDENCE_THRESHOLD", 0.8),
    }

    # Update canonical filenames so the app can load `models/chat_model.h5` etc.
    canonical_model = os.path.join(out_dir, "chat_model.h5")
    canonical_tokenizer = os.path.join(out_dir, "tokenizer.json")
    canonical_label = os.path.join(out_dir, "label_encoder.json")

    # Use atomic replace where possible
    shutil.copyfile(model_path, canonical_model)
    shutil.copyfile(tokenizer_path, canonical_tokenizer)
    shutil.copyfile(label_path, canonical_label)

    manifest["artifact_sha256"] = {
        os.path.basename(path): compute_dataset_hash(path)
        for path in (
            model_path,
            tokenizer_path,
            label_path,
            canonical_model,
            canonical_tokenizer,
            canonical_label,
        )
    }
    from core.release_manifest import build_manifest

    manifest.update(
        build_manifest(
            [canonical_model, canonical_tokenizer, canonical_label], application_version=version_tag
        )
    )
    manifest["maxlen"] = config.NEURAL_NET_MAXLEN
    for artifact, role in zip(manifest["artifacts"], ("model", "tokenizer", "label_encoder")):
        artifact["role"] = role
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    return manifest_path, canonical_model, canonical_tokenizer, canonical_label


def upload_to_s3(paths):
    try:
        import boto3
    except Exception:
        logger.error("boto3 not available; cannot upload to S3")
        return False

    bucket = os.environ.get("S3_BUCKET")
    prefix = os.environ.get("S3_PREFIX", "meero-models")
    if not bucket:
        logger.error("S3_BUCKET not set; skipping upload")
        return False

    s3 = boto3.client("s3")
    for p in paths:
        key = os.path.join(prefix, os.path.basename(p))
        logger.info("Uploading %s -> s3://%s/%s", p, bucket, key)
        s3.upload_file(p, bucket, key)

    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--v4-setting")
    parser.add_argument("--regularized", action="store_true")
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--version", type=str, default=None)
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Optional random seed to make training deterministic when possible",
    )
    parser.add_argument(
        "--teacher-model",
        action="append",
        default=[],
        help="Path to a local GGUF teacher model; repeat for multiple teachers",
    )
    parser.add_argument(
        "--use-default-teachers",
        action="store_true",
        help="Use the bundled local GGUF teacher models from models/",
    )
    parser.add_argument(
        "--teacher-examples-per-model",
        type=int,
        default=2,
        help="Number of synthetic examples to request from each teacher per intent",
    )
    parser.add_argument("--teacher-temperature", type=float, default=0.2)
    parser.add_argument("--teacher-max-tokens", type=int, default=256)
    parser.add_argument(
        "--teacher-output",
        type=str,
        default=None,
        help="Optional path to write the teacher-augmented intents JSON",
    )
    parser.add_argument("--upload-s3", action="store_true")
    parser.add_argument(
        "--upload-hf",
        action="store_true",
        help="Upload artifacts to Hugging Face Hub (requires HF_TOKEN and HF_REPO env vars)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate credentials and repo access without training or uploading",
    )
    parser.add_argument("--out-dir", type=str, default="build/candidates/neural")
    parser.add_argument(
        "--training-cases",
        type=str,
        default=str(DEFAULT_TRAINING_CASES_PATH),
        help="Path to additional human-reviewed training cases JSON",
    )
    args = parser.parse_args()

    version = args.version or time.strftime("%Y%m%d%H%M%S")
    git_hash = git_short_hash()
    if git_hash:
        version = f"{version}-{git_hash}"

    # If dry-run, validate credentials and repo access without training or uploading
    if args.dry_run:
        ok = True
        if args.upload_hf:
            hf_token = os.environ.get("HF_TOKEN")
            hf_repo = os.environ.get("HF_REPO") or os.environ.get("HF_MODEL_REPO")
            if not hf_token or not hf_repo:
                logger.error(
                    "HF_TOKEN/HF_REPO required for HF validation; current values: token=%s repo=%s",
                    bool(hf_token),
                    hf_repo,
                )
                ok = False
            else:
                ok = ok and validate_hf(hf_token, hf_repo)

        if args.upload_s3:
            ok = ok and validate_s3()

        if ok:
            logger.info("Dry-run validation succeeded.")
            return 0
        else:
            logger.error("Dry-run validation failed.")
            return 2

    # Normal run: train and save artifacts
    # Seed random sources where requested to improve reproducibility
    if args.seed is not None:
        os.environ["PYTHONHASHSEED"] = str(args.seed)
        try:
            import numpy as _np

            _np.random.seed(args.seed)
        except Exception:
            pass
        try:
            random.seed(args.seed)
        except Exception:
            pass
        # Try to set TF seed if available
        try:
            import tensorflow as _tf

            _tf.random.set_seed(args.seed)
        except Exception:
            pass

    teacher_models = list(args.teacher_model)
    if args.use_default_teachers and not teacher_models:
        teacher_models = list(getattr(config, "DEFAULT_GGUF_TEACHER_MODEL_PATHS", []))

    training_dataset_path = config.INTENTS_FILE
    teacher_manifest_path = None
    source_dataset_hash = compute_dataset_hash(config.INTENTS_FILE)

    if teacher_models:
        with open(config.INTENTS_FILE, "r", encoding="utf-8") as f:
            source_intents = json.load(f)

        augmented_intents, teacher_manifest = augment_intents_with_teachers(
            source_intents,
            teacher_models,
            examples_per_model=args.teacher_examples_per_model,
            temperature=args.teacher_temperature,
            max_tokens=args.teacher_max_tokens,
        )

        os.makedirs(args.out_dir, exist_ok=True)
        teacher_output = args.teacher_output or os.path.join(
            args.out_dir, "intents.teacher_augmented.json"
        )
        training_dataset_path, teacher_manifest_path = write_augmented_intents(
            teacher_output, augmented_intents, teacher_manifest
        )
        logger.info("Teacher-augmented dataset written to %s", training_dataset_path)
        logger.info("Teacher augmentation manifest written to %s", teacher_manifest_path)

    tuning = None
    if args.v4_setting:
        from scripts.compare_intents import grid

        if args.v4_setting not in grid():
            parser.error("Unknown V4 configuration")
        tuning = grid()[args.v4_setting]
    model, tokenizer, le, dataset_hash, training_metadata = build_and_train(
        training_dataset_path,
        epochs=args.epochs,
        regularized=args.regularized or bool(args.v4_setting),
        tuning=tuning,
        batch_size=args.batch,
        seed=args.seed,
        return_metadata=True,
        training_cases_path=args.training_cases,
    )
    model_path, tokenizer_path, label_path = save_artifacts(
        model, tokenizer, le, version, out_dir=args.out_dir
    )

    logger.info("Artifacts saved: %s, %s, %s", model_path, tokenizer_path, label_path)

    # Write manifest and update canonical latest filenames
    manifest_path, canonical_model, canonical_tokenizer, canonical_label = (
        write_manifest_and_update_latest(
            model_path,
            tokenizer_path,
            label_path,
            version,
            out_dir=args.out_dir,
            dataset_hash=dataset_hash,
            source_dataset_hash=source_dataset_hash,
            teacher_models=teacher_models,
            training_dataset_path=training_dataset_path,
            training_cases_path=args.training_cases,
            teacher_manifest=teacher_manifest_path,
            training_metadata=training_metadata,
        )
    )
    logger.info("Manifest written to %s", manifest_path)

    if args.upload_s3:
        ok = upload_to_s3([model_path, tokenizer_path, label_path])
        if ok:
            logger.info("Upload completed.")
        else:
            logger.error("Upload failed or skipped.")

    if args.upload_hf:
        # Upload to Hugging Face Hub
        hf_token = os.environ.get("HF_TOKEN")
        hf_repo = os.environ.get("HF_REPO") or os.environ.get("HF_MODEL_REPO")
        if not hf_token:
            logger.error("HF_TOKEN not set; skipping Hugging Face upload")
        elif not hf_repo:
            logger.error("HF_REPO not set; set HF_REPO=username/repo or HF_MODEL_REPO")
        else:
            try:
                from huggingface_hub import HfApi, create_repo, upload_file

                api = HfApi()
                # Create repo if it doesn't exist
                try:
                    create_repo(repo_id=hf_repo, token=hf_token, exist_ok=True)
                except Exception:
                    logger.info("Repository may already exist; continuing")

                # Upload files
                for p in [model_path, tokenizer_path, label_path, manifest_path]:
                    filename = os.path.basename(p)
                    logger.info("Uploading %s to HF repo %s", filename, hf_repo)
                    upload_file(
                        path_or_fileobj=p, path_in_repo=filename, repo_id=hf_repo, token=hf_token
                    )

                logger.info("Hugging Face upload completed.")
            except Exception:
                logger.exception(
                    "Hugging Face upload failed; ensure huggingface_hub is installed and HF_TOKEN/HF_REPO are set"
                )

    print("DONE: version=", version)
    return 0


def validate_hf(hf_token, hf_repo):
    try:
        from huggingface_hub import HfApi

        api = HfApi()
        # validate token
        user = api.whoami(token=hf_token)
        logger.info(
            "HF token valid for user: %s", user.get("name") or user.get("user", {}).get("name")
        )
        # validate repo access (repo_info will raise if inaccessible)
        try:
            api.repo_info(repo_id=hf_repo, token=hf_token)
            logger.info("HF repo '%s' is accessible", hf_repo)
        except Exception:
            logger.info(
                "HF repo '%s' not accessible or does not exist; token appears valid", hf_repo
            )
        return True
    except Exception:
        logger.exception("Hugging Face validation failed")
        return False


def validate_s3():
    try:
        import boto3
    except Exception:
        logger.error("boto3 not available; cannot validate S3")
        return False

    bucket = os.environ.get("S3_BUCKET")
    if not bucket:
        logger.error("S3_BUCKET not set")
        return False
    try:
        s3 = boto3.client("s3")
        # simple call to list buckets (permission-dependent) as smoke check
        s3.list_buckets()
        logger.info("S3 client appears usable (bucket set: %s)", bucket)
        return True
    except Exception:
        logger.exception("S3 validation failed; boto3 may not be configured")
        return False


if __name__ == "__main__":
    main()
