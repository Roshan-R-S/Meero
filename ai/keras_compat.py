import logging

logger = logging.getLogger(__name__)

__all__ = [
    "load_model_compat",
    "pad_sequences",
    "to_categorical",
    "Tokenizer",
]


def _patch_layer_from_config(layer_cls):
    if getattr(layer_cls, "_meero_quantization_config_patch", False):
        return

    original_from_config = layer_cls.from_config

    @classmethod
    def from_config_without_quantization(cls, config):
        cleaned = dict(config)
        if cleaned.get("quantization_config") is None:
            cleaned.pop("quantization_config", None)
        # Keras 3.16 writes explicit default axes which older Keras rejects.
        # Preserve non-default axes so unsupported initializers fail closed.
        init = cleaned.get("kernel_initializer")
        if isinstance(init, dict) and init.get("class_name") == "GlorotUniform":
            settings = dict(init["config"])
            for field in ("input_axes", "output_axes"):
                if settings.get(field) is None:
                    settings.pop(field, None)
            cleaned["kernel_initializer"] = {**init, "config": settings}
        return original_from_config(cleaned)

    layer_cls.from_config = from_config_without_quantization
    layer_cls._meero_quantization_config_patch = True


def _patch_quantization_config_layers():
    try:
        from tensorflow.keras.layers import Dense, Embedding
    except Exception:
        logger.exception("Unable to import Keras layers for compatibility patch")
        return

    for layer_cls in (Dense, Embedding):
        _patch_layer_from_config(layer_cls)


def load_model_compat(model_path):
    from tensorflow.keras.models import load_model

    try:
        return load_model(model_path)
    except TypeError as exc:
        if not any(key in str(exc) for key in ("quantization_config", "input_axes", "output_axes")):
            raise
        logger.warning("Retrying Keras model load with legacy layer defaults")
        _patch_quantization_config_layers()
        return load_model(model_path)


try:
    from tensorflow.keras.preprocessing.sequence import pad_sequences
except ImportError:
    try:
        from keras.preprocessing.sequence import pad_sequences
    except ImportError:
        try:
            from tf_keras.preprocessing.sequence import pad_sequences
        except ImportError:
            from keras.utils import pad_sequences

try:
    from tensorflow.keras.utils import to_categorical
except ImportError:
    try:
        from keras.utils import to_categorical
    except ImportError:
        try:
            from tf_keras.utils import to_categorical
        except ImportError:
            from keras.utils.np_utils import to_categorical

try:
    from tensorflow.keras.preprocessing.text import Tokenizer
except ImportError:
    try:
        from keras.preprocessing.text import Tokenizer
    except ImportError:
        try:
            from tf_keras.preprocessing.text import Tokenizer
        except ImportError:
            from keras._tf_keras.keras.preprocessing.text import Tokenizer
