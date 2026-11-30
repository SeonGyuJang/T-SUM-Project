"""한국어 인코더 분류기 추론 (Detector가 씀). 학습은 model/kor-ai-detector/train.py, 내보내기는 export_for_service.py.

- 점수 = logit(ai) − logit(human). 보정(Platt)·임계값은 아티팩트 manifest.json에 들어 있다.
- 긴 글: 앞부분만 자르지 않는다. max_length 토큰(특수 토큰 포함)에 들어가지 않으면 절반씩 겹치는 조각으로 나눠
  조각마다 점수를 내고(score_chunks), Detector가 조각별 P(AI)를 평균한다. 짧은 글은 예전과 똑같이 한 번에 처리한다.
- pip install -e "model[encoder]" (torch·transformers). GPU가 없으면 CPU·Apple MPS로 돈다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np


def pick_device() -> Any:
    import torch

    if torch.cuda.is_available():
        return torch.device("cuda")
    if getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


class EncoderScorer:
    """저장된 인코더로 원점수(logit_ai − logit_human)를 낸다. Detector가 쓴다."""

    batch_call = True

    def __init__(self, path: Path, max_length: int = 256, device: Any = None) -> None:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch = torch
        self.device = device or pick_device()
        self.tok = AutoTokenizer.from_pretrained(str(path))
        self.model = AutoModelForSequenceClassification.from_pretrained(str(path)).to(self.device).eval()
        # 위치 임베딩 수(KcELECTRA는 512)를 넘을 수 없다
        limit = int(getattr(self.model.config, "max_position_embeddings", max_length) or max_length)
        self.max_length = min(int(max_length), limit)

    def score_chunks(self, texts: list[str], batch_size: int = 64) -> list[np.ndarray]:
        """글마다 조각별 원점수 배열. 짧은 글은 조각 1개."""
        return score_chunks(self.model, self.tok, texts, self.max_length, batch_size, self.device)

    def __call__(self, texts: list[str], batch_size: int = 64) -> np.ndarray:
        """글마다 원점수 하나(조각이 여러 개면 조각별 확률 평균을 다시 로짓으로)."""
        return np.asarray([mean_logit(s) for s in self.score_chunks(texts, batch_size)])


def mean_logit(chunk_scores: np.ndarray) -> float:
    """조각별 로짓 → 확률 평균 → 로짓. 조각이 하나면 그대로."""
    s = np.asarray(chunk_scores, dtype=float)
    if s.size == 1:
        return float(s[0])
    p = float(np.clip(np.mean(1.0 / (1.0 + np.exp(-s))), 1e-6, 1 - 1e-6))
    return float(np.log(p / (1 - p)))


def split_ids(ids: list[int], window: int) -> list[list[int]]:
    """토큰 id를 window 길이 조각으로 나눈다. 조각끼리 절반씩 겹치고, 마지막 조각은 끝에 맞춘다."""
    if len(ids) <= window:
        return [ids]
    stride = max(1, window // 2)
    starts = list(range(0, len(ids) - window + 1, stride))
    if starts[-1] + window < len(ids):
        starts.append(len(ids) - window)
    return [ids[s:s + window] for s in starts]


def _with_specials(tok: Any, piece: list[int]) -> list[int]:
    """[CLS] 조각 [SEP]. transformers 4.x·5.x 모두에서 tok(text)와 같은 id를 만든다."""
    build = getattr(tok, "build_inputs_with_special_tokens", None)
    if callable(build):
        return list(build(piece))
    return [tok.cls_token_id, *piece, tok.sep_token_id]


def score_chunks(model: Any, tok: Any, texts: list[str], max_length: int, batch_size: int, device: Any) -> list[np.ndarray]:
    import torch

    window = max_length - (len(_with_specials(tok, [])) or 2)
    ids = tok(texts, add_special_tokens=False, truncation=False, verbose=False)["input_ids"]
    pieces: list[list[int]] = []
    owner: list[int] = []
    for i, x in enumerate(ids):
        for piece in split_ids(list(x), window):
            pieces.append(piece)
            owner.append(i)
    scores: list[float] = []
    model.eval()
    with torch.no_grad():
        for k in range(0, len(pieces), batch_size):
            batch = [_with_specials(tok, p) for p in pieces[k:k + batch_size]]
            width = max(len(b) for b in batch)
            pad = tok.pad_token_id or 0
            input_ids = torch.tensor([b + [pad] * (width - len(b)) for b in batch], device=device)
            attention = torch.tensor([[1] * len(b) + [0] * (width - len(b)) for b in batch], device=device)
            logits = model(input_ids=input_ids, attention_mask=attention, token_type_ids=torch.zeros_like(input_ids)).logits.float()
            scores.extend((logits[:, 1] - logits[:, 0]).cpu().tolist())
    out: list[list[float]] = [[] for _ in texts]
    for i, s in zip(owner, scores, strict=True):
        out[i].append(s)
    return [np.asarray(v) for v in out]


def score_texts(model: Any, tok: Any, texts: list[str], max_length: int, batch_size: int, device: Any) -> np.ndarray:
    """글마다 원점수 하나(긴 글은 조각별 확률 평균)."""
    return np.asarray([mean_logit(s) for s in score_chunks(model, tok, texts, max_length, batch_size, device)])
