import json
import logging
import random

import numpy as np

import config
from ai.desktop_intent import DesktopIntent, eligible

logger = logging.getLogger(__name__)


class NeuralNet:
    def __init__(self):
        self.desktop = None
        if config.NEURAL_BACKEND == "onnx":
            self.desktop = DesktopIntent(
                config.MODEL_FILE, config.TOKENIZER_FILE, config.LABEL_ENCODER_FILE
            )
            self.intents_data = self._load_intents(config.INTENTS_FILE)
            return
        from ai.model_metadata import load_metadata

        self.tokenizer, self.label_encoder = load_metadata(
            config.TOKENIZER_FILE, config.LABEL_ENCODER_FILE
        )
        self.model = self._load_model(config.MODEL_FILE)
        if self.model is None or self.model.output_shape[-1] != len(self.label_encoder.classes_):
            raise ValueError("Model and label mapping do not match")
        self.intents_data = self._load_intents(config.INTENTS_FILE)
        self._warmup_model()

    def _warmup_model(self):
        if self.model:
            try:
                dummy = np.ones((1, config.NEURAL_NET_MAXLEN), dtype=np.int32)
                self.model.predict(dummy, verbose=0)
                logger.info("Neural net graph pre-compiled.")
            except Exception:
                pass

    @staticmethod
    def _load_model(model_path):
        try:
            from ai.keras_compat import load_model_compat

            return load_model_compat(model_path)
        except Exception:
            logger.exception("Failed to load neural model from %s", model_path)
            return None

    @staticmethod
    def _load_intents(path):
        try:
            with open(path) as file_handle:
                return json.load(file_handle)
        except Exception:
            logger.exception("Failed to load intents from %s", path)
            return {"intents": []}

    def predict(self, query):
        resp, conf, tag = self.predict_with_confidence(query)
        if resp and conf >= getattr(config, "NEURAL_NET_CONFIDENCE_THRESHOLD", 0.8):
            return resp
        return None

    def predict_with_confidence(self, query):
        if not query or query == "None":
            return None, 0.0, None

        if self.desktop:
            enc = self.desktop.encoder
            ids = enc.encode([query])
            scores = self.desktop.scores(ids)[0]
            if not eligible(scores, ids, enc.oov):
                return None, 0.0, None
            idx = int(scores.argmax())
            tag = enc.labels[idx]
            for item in self.intents_data.get("intents", []):
                if item.get("tag") == tag:
                    return random.choice(item.get("responses") or [None]), float(scores[idx]), tag
            return None, 0.0, None
        from ai.keras_compat import pad_sequences

        if not self.model or not self.tokenizer or not self.label_encoder:
            return None, 0.0, None

        try:
            padded_sequences = pad_sequences(
                self.tokenizer.texts_to_sequences([query]),
                maxlen=config.NEURAL_NET_MAXLEN,
                truncating="post",
            )
        except Exception:
            return None, 0.0, None

        try:
            result = self.model.predict(padded_sequences, verbose=0)
        except Exception:
            return None, 0.0, None

        if not eligible(
            result[0], padded_sequences, self.tokenizer.word_index.get(self.tokenizer.oov_token, 1)
        ):
            return None, 0.0, None
        max_prob = float(np.max(result))
        predicted_idx = int(np.argmax(result))

        try:
            tag = self.label_encoder.inverse_transform([predicted_idx])[0]
        except Exception:
            return None, max_prob, None

        for item in self.intents_data.get("intents", []):
            if item.get("tag") == tag:
                return random.choice(item.get("responses") or [None]), max_prob, tag

        return None, max_prob, tag
