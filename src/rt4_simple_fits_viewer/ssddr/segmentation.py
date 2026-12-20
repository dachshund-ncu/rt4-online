"""Factory-only CPU inference adapted from SSDDR 1.41 ml/segmentation.py and ml/bundles.py.

Copyright (c) 2022 Jamnik zagłady. See factory/SSDDR-LICENSE.txt.
"""

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from .workspace import ReviewError


FACTORY = Path(__file__).with_name("factory")
VERSION = "0.1.0"
MANIFEST_SHA256 = "300c5fa221a8fcfb7e1241ba0564228438489d15637e9cb3a8f0fca2fef5308d"
CLASS_IDS = {"continuum": 0, "rfi": 1, "emission": 2, "edge": 3}
CPU_PROVIDER = "CPUExecutionProvider"
SUPPORTED_LENGTHS = (2048, 4096)
PREPROCESSING_V1 = {
    "location": "NumPy client before ONNX inference",
    "statistics_dtype": "float64",
    "quartiles": "linear interpolation",
    "center": "median",
    "scale": "Q75 - Q25; use 1 when IQR is below the floor",
    "iqr_floor": 1e-8,
    "clip": [-64.0, 64.0],
    "nonfinite": "reject",
    "pytorch_required": False,
}


def preprocess(spectra, lengths=SUPPORTED_LENGTHS):
    """Apply preprocessing version 1 to raw (L,), (B,L) or (B,1,L) spectra."""
    values = np.asarray(spectra)
    if values.dtype.kind not in "iuf":
        raise ValueError("Spectra must contain real numbers.")
    if values.ndim == 1:
        values = values[None, None, :]
    elif values.ndim == 2:
        values = values[:, None, :]
    if values.ndim != 3 or not values.shape[0] or values.shape[1] != 1:
        raise ValueError("Expected a nonempty spectrum or batch with one series per item.")
    if values.shape[-1] not in lengths:
        raise ValueError(f"Spectrum length {values.shape[-1]} is unsupported. Expected {lengths} channels.")
    if not np.isfinite(values).all():
        raise ValueError("Spectra must be finite.")
    with np.errstate(over="ignore"):
        values = values.astype(np.float64, copy=False)
    if np.any(np.abs(values) > np.finfo(np.float32).max):
        raise ValueError("Spectra must be in the finite float32 range.")
    q25, median, q75 = np.quantile(values, [0.25, 0.5, 0.75], axis=-1, keepdims=True, method="linear")
    iqr = q75 - q25
    scale = np.where(iqr >= PREPROCESSING_V1["iqr_floor"], iqr, 1.0)
    return np.ascontiguousarray(np.clip((values - median) / scale, *PREPROCESSING_V1["clip"]), dtype=np.float32)


@dataclass(frozen=True)
class SegmentationModel:
    session: object
    stage: str
    lengths: tuple[int, ...]
    class_ids: tuple[int, ...]

    def logits(self, normalized):
        logits, = self.session.run(["logits"], {"spectrum": normalized})
        expected = (len(normalized), len(self.class_ids), normalized.shape[-1])
        if logits.shape != expected or logits.dtype != np.float32 or not np.isfinite(logits).all():
            raise ValueError(f"{self.stage} model must return finite float32 logits shaped {expected}; "
                             f"received {logits.shape} with dtype {logits.dtype}.")
        return logits

    def predict(self, spectra, *, batch_size=32, checkpoint=lambda: None):
        """Return B × L × C class probabilities in manifest order."""
        spectra = np.asarray(spectra)
        if spectra.ndim != 2 or not spectra.shape[0]:
            raise ValueError("Segmentation requires a nonempty spectra-by-channel matrix.")
        if batch_size < 1:
            raise ValueError("Inference batch size must be positive.")
        probabilities = []
        for start in range(0, len(spectra), batch_size):
            checkpoint()
            normalized = preprocess(spectra[start:start + batch_size], self.lengths)
            logits = self.logits(normalized).astype(np.float64)
            weights = np.exp(logits - logits.max(axis=1, keepdims=True))
            probabilities.append((weights / weights.sum(axis=1, keepdims=True)).transpose(0, 2, 1))
        return np.concatenate(probabilities, axis=0)


def translate_probabilities(probabilities, shape, class_ids):
    """Validate N × L × C probabilities and map labels to SSDDR class IDs."""
    probabilities = np.asarray(probabilities)
    if (probabilities.ndim != 3 or probabilities.shape[:2] != shape or probabilities.shape[2] not in (3, 4)
            or len(class_ids) != probabilities.shape[2]):
        raise ValueError(f"Segmentation output shape {probabilities.shape}; "
                         f"expected {shape} followed by the model's three or four classes.")
    if (probabilities.dtype.kind != "f" or not np.isfinite(probabilities).all()
            or np.any(probabilities < 0) or np.any(probabilities > 1)
            or not np.allclose(probabilities.sum(axis=-1), 1, rtol=0, atol=1e-5)):
        raise ValueError("Segmentation output must contain finite, normalized class probabilities.")
    return np.asarray(class_ids, dtype=np.uint8)[np.argmax(probabilities, axis=-1)]


def _load(directory):
    import onnxruntime as ort

    # Pin the complete contract (including preprocessing, class order and both
    # weight digests). A worker restarted halfway through a batch must match.
    raw = (directory / "manifest.json").read_bytes()
    if sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("Invalid manifest.json checksum")
    manifest = json.loads(raw)
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    models = {}
    identity = dict(version=VERSION, manifest=MANIFEST_SHA256, runtime=f"ONNX Runtime {ort.__version__} CPU")
    for stage, spec in manifest["models"].items():
        payload = (directory / spec["file"]).read_bytes()
        if sha256(payload).hexdigest() != spec["sha256"]:
            raise ValueError(f"Invalid {spec['file']} checksum")
        session = ort.InferenceSession(payload, sess_options=options, providers=[CPU_PROVIDER])
        classes = spec["class_index"]
        mapping = tuple(CLASS_IDS[classes[str(i)]] for i in range(len(classes)))
        if session.get_providers() != [CPU_PROVIDER]:
            raise ValueError("CPU inference unavailable")
        for nodes, key in ((session.get_inputs(), "input"), (session.get_outputs(), "output")):
            item = spec[key]
            if [(n.name, n.type, n.shape) for n in nodes] != [(item["name"], "tensor(float)", item["shape"])]:
                raise ValueError(f"Invalid {stage} graph {key}")
        model = SegmentationModel(session, stage, tuple(spec["supported_lengths"]), mapping)
        for length in model.lengths:
            normalized = preprocess(np.stack((np.zeros(length), np.linspace(-1., 1., length))))
            model.logits(normalized)
            model.logits(normalized[:1])
        models[stage] = model
        identity[stage] = spec["sha256"]
    return models, identity


@lru_cache(maxsize=1)
def load_factory():
    """The warm worker serves exactly one scientific request at a time."""
    try:
        return _load(FACTORY)
    except Exception as exc:
        raise ReviewError(f"Factory models unavailable. Reinstall SSDDR Online and CPU ONNX Runtime. {exc}") from exc
