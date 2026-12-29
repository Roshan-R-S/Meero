"""Data-only encoding and CPU inference for the staged masked-average model."""

import json
from pathlib import Path

import numpy as np


def read(path):
    p = Path(path)
    if p.suffix != ".json" or not 0 < p.stat().st_size <= 8_000_000:
        raise ValueError("Invalid metadata file")
    return json.loads(p.read_text("utf8"))


class Encoder:
    def __init__(self, tokenizer, labels):
        self.labels = read(labels)
        raw = read(tokenizer)
        c = raw["config"]
        if (
            raw["class_name"] != "Tokenizer"
            or c["char_level"]
            or not c["lower"]
            or c["split"] != " "
        ):
            raise ValueError("Unsupported tokenizer")
        if (
            not isinstance(self.labels, list)
            or not self.labels
            or not all(isinstance(x, str) and x for x in self.labels)
            or len(set(self.labels)) != len(self.labels)
        ):
            raise ValueError("Invalid label map")
        self.words = json.loads(c["word_index"])
        self.limit = c["num_words"]
        self.oov = self.words[c["oov_token"]]
        self.table = str.maketrans(dict.fromkeys(c["filters"], " "))
        if (
            not self.words
            or any(type(i) is not int or i < 1 for i in self.words.values())
            or not 0 < self.oov < self.limit
        ):
            raise ValueError("Invalid vocabulary")

    def encode(self, texts, width=20):
        result = np.zeros((len(texts), width), dtype=np.int64)
        for row, text in enumerate(texts):
            tokens = [
                self.words.get(w, self.oov)
                for w in text.lower().translate(self.table).split(" ")
                if w
            ][:width]
            if tokens:
                result[row, -len(tokens) :] = [i if i < self.limit else self.oov for i in tokens]
        return result


def eligible(scores, ids, oov, margin=0.1, max_unknown=0.5):
    values = np.asarray(scores)
    nonzero = ids[ids != 0]
    if len(nonzero) == 0 or np.mean(nonzero == oov) > max_unknown:
        return False
    if (
        values.ndim != 1
        or values.size < 2
        or not np.isfinite(values).all()
        or values.min() < 0
        or not np.isclose(values.sum(), 1, atol=1e-4)
    ):
        return False
    first, second = sorted(values, reverse=True)[:2]
    return bool(first - second >= margin)


class DesktopIntent:
    def __init__(self, path, tokenizer, labels):
        import onnxruntime as ort

        self.encoder = Encoder(tokenizer, labels)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        self.session = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
        if self.session.get_outputs()[0].shape[-1] != len(self.encoder.labels):
            raise ValueError("Output labels mismatch")

    def scores(self, ids):
        return self.session.run(None, {"ids": ids})[0]
