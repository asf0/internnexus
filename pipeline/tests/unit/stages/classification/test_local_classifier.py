"""Unit tests for pipeline/stages/classification/local_classifier.py."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pipeline.stages.classification.local_classifier import (
    LocalJobClassifier,
    LocalPrediction,
    extract_title_tokens,
    get_local_classifier,
    reset_local_classifier,
)
from pipeline.stages.classification.mapping import CANONICAL_CATEGORIES


def _write_dummy_artifact(
    path: Path,
    *,
    emb_dim: int = 8,
    title_dim: int = 4,
    hidden: int = 6,
    hidden2: int = 4,
    classes: list[str] | None = None,
    embedding_model: str = "qwen3-embedding-4b",
    format_version: int = 1,
    bias_class_index: int = 0,
) -> Path:
    classes = classes or CANONICAL_CATEGORIES[:3]
    num_classes = len(classes)
    vocab_tokens = ["w:software", "w:engineer", "w:software engineer", "c: sof", "w:nurse"]
    vocab_idf = np.ones(len(vocab_tokens), dtype=np.float32)

    def _mlp_arrays(prefix: str, in_dim: int) -> dict[str, np.ndarray]:
        out_bias = np.zeros(num_classes, dtype=np.float32)
        out_bias[bias_class_index] = 5.0
        return {
            f"{prefix}in_lin_w": np.zeros((hidden, in_dim), dtype=np.float16),
            f"{prefix}in_lin_b": np.zeros(hidden, dtype=np.float32),
            f"{prefix}in_ln_w": np.ones(hidden, dtype=np.float32),
            f"{prefix}in_ln_b": np.zeros(hidden, dtype=np.float32),
            f"{prefix}res_lin_w": np.zeros((hidden, hidden), dtype=np.float16),
            f"{prefix}res_lin_b": np.zeros(hidden, dtype=np.float32),
            f"{prefix}res_ln_w": np.ones(hidden, dtype=np.float32),
            f"{prefix}res_ln_b": np.zeros(hidden, dtype=np.float32),
            f"{prefix}h2_lin_w": np.zeros((hidden2, hidden), dtype=np.float16),
            f"{prefix}h2_lin_b": np.zeros(hidden2, dtype=np.float32),
            f"{prefix}h2_ln_w": np.ones(hidden2, dtype=np.float32),
            f"{prefix}h2_ln_b": np.zeros(hidden2, dtype=np.float32),
            f"{prefix}out_lin_w": np.zeros((num_classes, hidden2), dtype=np.float32),
            f"{prefix}out_lin_b": out_bias,
        }

    arrays: dict[str, np.ndarray] = {}
    arrays.update(_mlp_arrays("emb_", emb_dim))
    arrays.update(_mlp_arrays("hyb_mlp_", emb_dim + title_dim))
    arrays["hyb_title_bag_w"] = np.ones((len(vocab_tokens), title_dim), dtype=np.float16) * 0.1
    arrays["hyb_dense_ln_w"] = np.ones(emb_dim, dtype=np.float32)
    arrays["hyb_dense_ln_b"] = np.zeros(emb_dim, dtype=np.float32)
    arrays["hyb_title_ln_w"] = np.ones(title_dim, dtype=np.float32)
    arrays["hyb_title_ln_b"] = np.zeros(title_dim, dtype=np.float32)
    arrays["vocab_idf"] = vocab_idf

    metadata = {
        "format_version": format_version,
        "embedding_model": embedding_model,
        "embedding_dimensions": emb_dim,
        "classes": classes,
        "calibration": {
            "t_emb": 1.0,
            "t_hyb": 1.0,
            "t_ens": 1.0,
            "w_emb": 0.45,
            "w_hyb": 0.55,
        },
    }
    arrays["metadata_json"] = np.array(json.dumps(metadata))
    arrays["vocab_tokens_json"] = np.array(json.dumps(vocab_tokens))
    np.savez_compressed(path, **arrays)
    return path


def test_extract_title_tokens_word_and_char_ngrams():
    tokens = extract_title_tokens("Senior Software Engineer")
    assert tokens["w:senior"] == 1
    assert tokens["w:software engineer"] == 1
    assert tokens["w:senior software engineer"] == 1
    assert tokens["c: sen"] >= 1
    assert tokens["c:eer "] >= 1


def test_load_and_predict_batch_with_halfvector_like_inputs(tmp_path: Path):
    model_path = _write_dummy_artifact(tmp_path / "model.npz", emb_dim=8, bias_class_index=1)
    clf = LocalJobClassifier.load(
        model_path,
        expected_embedding_model="qwen3-embedding-4b",
        expected_dimensions=8,
    )

    class _FakeHalfVector:
        def __init__(self, values: list[float]):
            self._values = values

        def to_list(self) -> list[float]:
            return self._values

    preds = clf.predict_batch(
        [_FakeHalfVector([1.0] * 8), np.arange(8, dtype=np.float32)],
        ["Software Engineer", "Nurse"],
    )
    assert len(preds) == 2
    for pred in preds:
        assert isinstance(pred, LocalPrediction)
        assert pred.category == CANONICAL_CATEGORIES[1]
        assert pred.confidence > 0.95

    assert clf.predict_batch([], []) == []


def test_load_rejects_mismatched_embedding_model(tmp_path: Path):
    model_path = _write_dummy_artifact(tmp_path / "model.npz", emb_dim=8, embedding_model="other-model")
    with pytest.raises(ValueError, match="embedding_model"):
        LocalJobClassifier.load(model_path, expected_embedding_model="qwen3-embedding-4b", expected_dimensions=8)


def test_load_rejects_non_canonical_category(tmp_path: Path):
    model_path = _write_dummy_artifact(tmp_path / "model.npz", emb_dim=8, classes=["software_engineering", "not_real"])
    with pytest.raises(ValueError, match="non-canonical"):
        LocalJobClassifier.load(model_path, expected_dimensions=8)


def test_get_local_classifier_returns_none_when_disabled_or_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import pipeline.stages.classification.local_classifier as mod

    reset_local_classifier()
    monkeypatch.setattr(
        mod,
        "get_settings",
        lambda: SimpleNamespace(
            classification_local_enabled=False,
            classification_local_model_path=str(tmp_path / "missing.npz"),
            embedding_model="qwen3-embedding-4b",
            embedding_dimensions=8,
        ),
    )
    assert get_local_classifier() is None

    reset_local_classifier()
    monkeypatch.setattr(
        mod,
        "get_settings",
        lambda: SimpleNamespace(
            classification_local_enabled=True,
            classification_local_model_path=str(tmp_path / "missing.npz"),
            embedding_model="qwen3-embedding-4b",
            embedding_dimensions=8,
        ),
    )
    assert get_local_classifier() is None
    reset_local_classifier()
