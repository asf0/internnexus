"""Pure-NumPy local job category classifier (Mode A confidence-gated cascade).

Runs inference using the compressed ``.npz`` artifact exported by the GPU
training script (two-model ensemble: embedding ResMLP + embedding/title-TF-IDF
ResMLP), with zero PyTorch or scikit-learn runtime dependencies.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from pipeline.infra.paths import local_classifier_model_path
from pipeline.infra.settings import get_settings
from pipeline.infra.singletons import SingletonManager
from pipeline.stages.classification.mapping import CANONICAL_CATEGORIES

logger = logging.getLogger(__name__)

SUPPORTED_FORMAT_VERSION = 1

_WORD_RE = re.compile(r"(?u)\b\w\w+\b")


@dataclass(frozen=True, slots=True)
class LocalPrediction:
    """Single prediction returned by :class:`LocalJobClassifier`."""

    category: str
    confidence: float


def extract_title_tokens(title: str) -> Counter[str]:
    """Extract word (1-3) and char_wb (3-5) n-grams identically to training."""
    words = _WORD_RE.findall((title or "").lower())
    counts: Counter[str] = Counter()
    n = len(words)
    for i, word in enumerate(words):
        counts[f"w:{word}"] += 1
        if i + 1 < n:
            counts[f"w:{word} {words[i + 1]}"] += 1
        if i + 2 < n:
            counts[f"w:{word} {words[i + 1]} {words[i + 2]}"] += 1
        padded = f" {word} "
        plen = len(padded)
        for gram_len in (3, 4, 5):
            if plen >= gram_len:
                for start in range(plen - gram_len + 1):
                    counts[f"c:{padded[start : start + gram_len]}"] += 1
    return counts


def _layer_norm(x: np.ndarray, weight: np.ndarray, bias: np.ndarray, eps: float = 1e-5) -> np.ndarray:
    mean = x.mean(axis=-1, keepdims=True)
    var = ((x - mean) ** 2).mean(axis=-1, keepdims=True)
    return ((x - mean) / np.sqrt(var + eps)) * weight + bias


def _gelu(x: np.ndarray) -> np.ndarray:
    return 0.5 * x * (1.0 + np.tanh(math.sqrt(2.0 / math.pi) * (x + 0.044715 * (x * x * x))))


def _coerce_embedding_row(raw: Any, expected_dim: int) -> np.ndarray:
    if hasattr(raw, "to_list"):
        raw = raw.to_list()
    arr = np.asarray(raw, dtype=np.float32)
    if arr.ndim != 1 or arr.shape[0] != expected_dim:
        raise ValueError(f"Expected 1D embedding of length {expected_dim}, got shape {arr.shape}")
    return arr


class LocalJobClassifier:
    """Pure-NumPy ensemble classifier over Qwen3 job embeddings and titles."""

    def __init__(
        self,
        *,
        classes: list[str],
        embedding_model: str,
        embedding_dimensions: int,
        token_to_idx: dict[str, int],
        vocab_idf: np.ndarray,
        weights: dict[str, np.ndarray],
        calibration: dict[str, float],
    ) -> None:
        self.classes = classes
        self.embedding_model = embedding_model
        self.embedding_dimensions = embedding_dimensions
        self._token_to_idx = token_to_idx
        self._vocab_idf = vocab_idf
        self._w = weights
        self._t_emb = float(calibration["t_emb"])
        self._t_hyb = float(calibration["t_hyb"])
        self._t_ens = float(calibration["t_ens"])
        self._w_emb = float(calibration["w_emb"])
        self._w_hyb = float(calibration["w_hyb"])

    @classmethod
    def load(
        cls,
        path: Path,
        *,
        expected_embedding_model: str | None = None,
        expected_dimensions: int = 1024,
    ) -> LocalJobClassifier:
        """Load and validate a compressed ``.npz`` artifact."""
        with np.load(path, allow_pickle=False) as data:
            metadata = json.loads(str(data["metadata_json"]))
            fmt = int(metadata.get("format_version", 0))
            if fmt != SUPPORTED_FORMAT_VERSION:
                raise ValueError(f"Unsupported local classifier format_version={fmt} (expected {SUPPORTED_FORMAT_VERSION})")

            emb_dim = int(metadata["embedding_dimensions"])
            if emb_dim != expected_dimensions:
                raise ValueError(
                    f"Local classifier embedding_dimensions={emb_dim} does not match expected {expected_dimensions}"
                )

            emb_model = str(metadata["embedding_model"])
            if expected_embedding_model and emb_model != expected_embedding_model:
                raise ValueError(
                    f"Local classifier trained for embedding_model={emb_model!r}, "
                    f"but pipeline is configured for {expected_embedding_model!r}"
                )

            classes = list(metadata["classes"])
            invalid = [c for c in classes if c not in CANONICAL_CATEGORIES]
            if invalid:
                raise ValueError(f"Local classifier contains non-canonical categories: {invalid}")

            vocab_tokens = json.loads(str(data["vocab_tokens_json"]))
            token_to_idx = {tok: idx for idx, tok in enumerate(vocab_tokens)}
            vocab_idf = data["vocab_idf"].astype(np.float32)

            weights: dict[str, np.ndarray] = {}
            for key in data.files:
                if key.startswith(("emb_", "hyb_")):
                    # Keep the large sparse title lookup table in float16 in RAM and
                    # upcast only the few active rows per job; keep dense MLP weights
                    # in float32 for fast BLAS matmuls.
                    if key == "hyb_title_bag_w":
                        weights[key] = data[key].astype(np.float16)
                    else:
                        weights[key] = data[key].astype(np.float32)

            calibration = dict(metadata["calibration"])

        return cls(
            classes=classes,
            embedding_model=emb_model,
            embedding_dimensions=emb_dim,
            token_to_idx=token_to_idx,
            vocab_idf=vocab_idf,
            weights=weights,
            calibration=calibration,
        )

    def _forward_resmlp(self, x: np.ndarray, prefix: str) -> np.ndarray:
        w = self._w
        h = _gelu(_layer_norm(x @ w[f"{prefix}in_lin_w"].T + w[f"{prefix}in_lin_b"], w[f"{prefix}in_ln_w"], w[f"{prefix}in_ln_b"]))
        h = h + _gelu(_layer_norm(h @ w[f"{prefix}res_lin_w"].T + w[f"{prefix}res_lin_b"], w[f"{prefix}res_ln_w"], w[f"{prefix}res_ln_b"]))
        h2 = _gelu(_layer_norm(h @ w[f"{prefix}h2_lin_w"].T + w[f"{prefix}h2_lin_b"], w[f"{prefix}h2_ln_w"], w[f"{prefix}h2_ln_b"]))
        return h2 @ w[f"{prefix}out_lin_w"].T + w[f"{prefix}out_lin_b"]

    def _encode_titles(self, titles: Sequence[str]) -> np.ndarray:
        bag_w = self._w["hyb_title_bag_w"]
        out = np.zeros((len(titles), bag_w.shape[1]), dtype=np.float32)
        token_to_idx = self._token_to_idx
        vocab_idf = self._vocab_idf
        for row_i, title in enumerate(titles):
            counts = extract_title_tokens(title)
            idxs: list[int] = []
            vals: list[float] = []
            norm_sq = 0.0
            for tok, cnt in counts.items():
                idx = token_to_idx.get(tok)
                if idx is not None:
                    val = (1.0 + math.log(cnt)) * float(vocab_idf[idx])
                    idxs.append(idx)
                    vals.append(val)
                    norm_sq += val * val
            if idxs:
                inv_norm = 1.0 / math.sqrt(norm_sq)
                weights = np.array([v * inv_norm for v in vals], dtype=np.float32)
                out[row_i] = weights @ bag_w[idxs].astype(np.float32)
        return out

    def predict_proba_batch(self, embeddings: Sequence[Any], titles: Sequence[str]) -> np.ndarray:
        """Compute calibrated class probabilities for a batch of embedded jobs."""
        if len(embeddings) != len(titles):
            raise ValueError(f"Mismatched batch lengths: {len(embeddings)} embeddings vs {len(titles)} titles")
        if not embeddings:
            return np.empty((0, len(self.classes)), dtype=np.float32)

        x = np.stack([_coerce_embedding_row(emb, self.embedding_dimensions) for emb in embeddings], axis=0)
        norms = np.linalg.norm(x, axis=1, keepdims=True)
        x = np.where(norms > 0, x / np.maximum(norms, 1e-12), x)

        logits_emb = self._forward_resmlp(x, "emb_")
        title_vecs = self._encode_titles(titles)
        x_hyb = np.concatenate(
            [
                _layer_norm(x, self._w["hyb_dense_ln_w"], self._w["hyb_dense_ln_b"]),
                _layer_norm(title_vecs, self._w["hyb_title_ln_w"], self._w["hyb_title_ln_b"]),
            ],
            axis=1,
        )
        logits_hyb = self._forward_resmlp(x_hyb, "hyb_mlp_")

        ens = (self._w_emb * (logits_emb / self._t_emb) + self._w_hyb * (logits_hyb / self._t_hyb)) / self._t_ens
        ens = ens - ens.max(axis=1, keepdims=True)
        exp_ens = np.exp(ens)
        return (exp_ens / exp_ens.sum(axis=1, keepdims=True)).astype(np.float32)

    def predict_batch(self, embeddings: Sequence[Any], titles: Sequence[str]) -> list[LocalPrediction]:
        """Predict top-1 category and calibrated confidence for each job."""
        probs = self.predict_proba_batch(embeddings, titles)
        if probs.shape[0] == 0:
            return []
        top_indices = probs.argmax(axis=1)
        top_confs = probs[np.arange(probs.shape[0]), top_indices]
        return [
            LocalPrediction(category=self.classes[int(idx)], confidence=float(conf))
            for idx, conf in zip(top_indices, top_confs, strict=True)
        ]


def _load_configured_local_classifier() -> LocalJobClassifier | None:
    settings = get_settings()
    if not settings.classification_local_enabled:
        logger.info("Local job classifier disabled via CLASSIFICATION_LOCAL_ENABLED=false")
        return None

    model_path = (
        Path(settings.classification_local_model_path).expanduser()
        if settings.classification_local_model_path
        else local_classifier_model_path()
    )
    if not model_path.is_file():
        logger.info(
            "Local job classifier artifact not found at %s; using LLM classification for all jobs",
            model_path,
        )
        return None

    try:
        clf = LocalJobClassifier.load(
            model_path,
            expected_embedding_model=settings.embedding_model,
            expected_dimensions=settings.embedding_dimensions,
        )
    except Exception as exc:  # noqa: BLE001  # bad/mismatched artifact degrades cleanly to LLM
        logger.warning(
            "Failed to load local job classifier from %s (%s); falling back to LLM classification",
            model_path,
            exc,
        )
        return None

    logger.info(
        "Loaded local job classifier from %s (embedding_model=%s, classes=%d)",
        model_path,
        clf.embedding_model,
        len(clf.classes),
    )
    return clf


_local_classifier: SingletonManager[LocalJobClassifier | None] = SingletonManager(
    factory=_load_configured_local_classifier,
)


def get_local_classifier() -> LocalJobClassifier | None:
    """Return the configured local classifier singleton, or ``None`` if unavailable."""
    return _local_classifier.get()


def reset_local_classifier() -> None:
    """Release the local classifier singleton and free its in-memory weights."""
    _local_classifier.reset()
