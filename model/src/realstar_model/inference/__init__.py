"""추론 API — service ↔ model 계약.

  from realstar_model.inference import Detector, ReviewInput
  det = Detector.load("artifacts/det-ko-review-v0.1")
  preds = det.predict([ReviewInput(review_id="r1", title=None, content="배송 빠르고 좋아요", star=5)], batch_size=64)

predict는 내부에서 반드시 4.4 전처리(clean_review)를 적용한다. service는 전처리를 다시 구현하지 않는다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from realstar_model.fusion.thresholds import apply_platt, decide
from realstar_model.preprocess import MIN_CHARS, clean_review


@dataclass
class ReviewInput:
    review_id: str
    title: str | None = None
    content: str = ""
    star: int | None = None
    category: str | None = None


@dataclass
class Prediction:
    review_id: str
    p_ai: float
    p_human: float
    label: str               # ai | human | uncertain
    len_bucket: str
    model_version: str
    features: dict[str, Any] = field(default_factory=dict)
    reason_tags: list[str] = field(default_factory=list)


class Detector:
    def __init__(self, path: Path, manifest: dict[str, Any], scorer: Any) -> None:
        self.path = path
        self.manifest = manifest
        self.scorer = scorer  # texts -> 원점수(보정 전 로짓)
        self.model_version = str(manifest["model_version"])
        self.thresholds = manifest["thresholds"]
        self.calibration = manifest["calibration"]
        self.min_chars = int(manifest.get("min_chars", MIN_CHARS))

    @classmethod
    def load(cls, path: str | Path, max_length: int | None = None) -> Detector:
        """max_length: 한 번에 넣을 최대 토큰 수(기본은 학습 때 값). 넘는 글은 조각으로 나눠 평균한다.

        학습 때와 다른 값을 주면 긴 글의 점수가 달라지므로 model_version 뒤에 +len{값}을 붙여 예전 판별 결과와 구분한다.
        """
        p = Path(path)
        manifest = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
        kind = manifest.get("model_type")
        trained = int(manifest.get("max_length", 256))
        if kind == "encoder":
            from realstar_model.models.encoder import EncoderScorer

            scorer = EncoderScorer(p / "encoder", max_length=max_length or trained)
        else:
            raise ValueError(f"알 수 없는 model_type: {kind!r} ({p}/manifest.json)")
        det = cls(p, manifest, scorer)
        used = int(getattr(scorer, "max_length", trained))
        if used != trained:
            det.model_version = f"{det.model_version}+len{used}"
        return det

    def predict(self, inputs: list[ReviewInput], batch_size: int = 64) -> list[Prediction]:
        if not inputs:
            return []
        cleaned = [clean_review(i.title, i.content) for i in inputs]
        texts = [c.text_for_model for c in cleaned]
        # 글마다 조각별 원점수. 긴 글은 여러 조각 → 조각별 P(AI)를 평균한다(앞부분만 보고 자르지 않음)
        per_text: list[np.ndarray] = []
        for k in range(0, len(texts), max(1, batch_size)):
            chunk = texts[k:k + batch_size]
            if hasattr(self.scorer, "score_chunks"):
                per_text.extend(np.asarray(x, dtype=float).ravel() for x in self.scorer.score_chunks(chunk, batch_size=batch_size))
            else:
                out = self.scorer(chunk, batch_size=batch_size) if hasattr(self.scorer, "batch_call") else self.scorer(chunk)
                per_text.extend(np.asarray([float(s)]) for s in np.asarray(out).ravel())
        scores = [float(np.mean(x)) for x in per_text]
        probs = [float(np.mean(apply_platt(x, self.calibration))) for x in per_text]
        preds = []
        for inp, c, s, p, parts in zip(inputs, cleaned, scores, probs, per_text, strict=True):
            p = float(np.clip(p, 0.0, 1.0))
            label = decide(p, c.len_bucket, c.len_chars, self.thresholds, self.min_chars)
            tags = ["짧은 리뷰(판단 보류)"] if c.len_chars < self.min_chars else []
            preds.append(Prediction(
                review_id=inp.review_id, p_ai=round(p, 4), p_human=round(1 - p, 4), label=label, len_bucket=c.len_bucket,
                model_version=self.model_version, reason_tags=tags,
                features={"raw_score": round(s, 4), "chunks": int(parts.size), "len_chars": c.len_chars, "newline_count": c.newline_count,
                          "is_sponsored": c.is_sponsored, "is_cash_event": c.is_cash_event},
            ))
        return preds


__all__ = ["Detector", "Prediction", "ReviewInput"]
