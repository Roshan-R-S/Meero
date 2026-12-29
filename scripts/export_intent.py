"""Export only the known masked embedding architecture and verify inference parity."""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ai.desktop_intent import DesktopIntent


def export(folder):
    import onnx
    from onnx import TensorProto as T
    from onnx import helper as h
    from onnx import numpy_helper as nh

    from ai.keras_compat import load_model_compat, pad_sequences
    from ai.model_metadata import load_metadata

    model = load_model_compat(folder / "chat_model.h5")
    if [
        layer.__class__.__name__ for layer in model.layers if layer.__class__.__name__ != "Dropout"
    ] != [
        "Embedding",
        "GlobalAveragePooling1D",
        "Dense",
        "Dense",
    ] or not model.layers[0].mask_zero:
        raise ValueError("Unsupported architecture")
    tokenizer, encoder = load_metadata(folder / "tokenizer.json", folder / "label_encoder.json")
    weights = [
        nh.from_array(v, name=n)
        for n, v in zip(("emb", "w", "b", "out", "bias"), model.get_weights(), strict=True)
    ]
    weights.extend(
        [
            nh.from_array(np.array(v, dtype=d), name=n)
            for n, v, d in [
                ("zero", 0, np.int64),
                ("one", 1, np.float32),
                ("axis", [1], np.int64),
                ("last", [2], np.int64),
            ]
        ]
    )
    nodes = []

    def add(op, inputs, y, **kw):
        nodes.append(h.make_node(op, inputs.split(), [y], **kw))

    add("Gather", "emb ids", "vectors")
    add("Greater", "ids zero", "known")
    add("Cast", "known", "mask", to=T.FLOAT)
    add("Unsqueeze", "mask last", "m")
    add("Mul", "vectors m", "masked")
    add("ReduceSum", "masked axis", "sum", keepdims=0)
    add("ReduceSum", "m axis", "count", keepdims=0)
    add("Max", "one count", "divisor")
    add("Div", "sum divisor", "avg")
    add("Gemm", "avg w b", "hidden")
    add("Relu", "hidden", "active")
    add("Gemm", "active out bias", "logits")
    add("Softmax", "logits", "prob", axis=1)
    graph = h.make_graph(
        nodes,
        "meero",
        [h.make_tensor_value_info("ids", T.INT64, [None, 20])],
        [h.make_tensor_value_info("prob", T.FLOAT, [None, len(encoder.classes_)])],
        weights,
    )
    portable = h.make_model(graph, opset_imports=[h.make_opsetid("", 17)], ir_version=8)
    onnx.checker.check_model(portable)
    path = folder / "staged.onnx"
    onnx.save(portable, path)
    runtime = DesktopIntent(path, folder / "tokenizer.json", folder / "label_encoder.json")
    queries = [
        c["query"] for c in json.loads((folder / "train.json").read_text("utf8"))["cases"]
    ] + ["qzzzx", "test " * 40, "", "?!"]
    x = pad_sequences(tokenizer.texts_to_sequences(queries), maxlen=20, truncating="post")
    if not np.array_equal(x, runtime.encoder.encode(queries)):
        raise ValueError("Tokenization mismatch")
    x = x[np.any(x, axis=1)]
    ref = model(x, training=False).numpy()
    scores = runtime.scores(x.astype("int64"))
    error = float(np.max(np.abs(scores - ref)))
    if len(x) < 1000 or not error <= 1e-4 or not np.array_equal(scores.argmax(1), ref.argmax(1)):
        raise ValueError("Parity failed")
    np.savez(folder / "parity.npz", ids=x, prob=ref)
    path.replace(folder / "chat_model.onnx")
    print(json.dumps(dict(samples=len(x), max_error=error)))


def verify(folder):
    runtime = DesktopIntent(
        folder / "chat_model.onnx", folder / "tokenizer.json", folder / "label_encoder.json"
    )
    with np.load(folder / "parity.npz", allow_pickle=False) as data:
        x = data["ids"].astype("int64")
        ref = data["prob"]
    times = []
    scores = []
    for row in x:
        start = time.perf_counter()
        scores.append(runtime.scores(row[None])[0])
        times.append((time.perf_counter() - start) * 1000)
    scores = np.array(scores)
    error = float(np.max(np.abs(scores - ref)))
    p95 = float(np.percentile(times, 95))
    print(json.dumps(dict(samples=len(x), max_error=error, p95_ms=p95)))
    if (
        len(x) < 1000
        or not error <= 1e-4
        or not np.array_equal(scores.argmax(1), ref.argmax(1))
        or p95 > 100
    ):
        raise ValueError("Windows parity or latency failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    (verify if args.verify else export)(args.folder)
