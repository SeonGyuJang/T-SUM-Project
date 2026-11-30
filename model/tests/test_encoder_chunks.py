"""긴 글 조각 판별: 짧은 글은 예전(자르기)과 같은 점수, 긴 글은 끝까지 조각으로 나눠 평균하는지."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from realstar_model.models.encoder import mean_logit, split_ids


def test_split_ids_overlap_and_tail() -> None:
    ids = list(range(10))
    assert split_ids(ids, 10) == [ids]  # 들어가면 그대로 한 조각
    parts = split_ids(ids, 4)  # 절반(2)씩 겹치고 마지막은 끝에 맞춤
    assert parts == [[0, 1, 2, 3], [2, 3, 4, 5], [4, 5, 6, 7], [6, 7, 8, 9]]
    parts = split_ids(list(range(11)), 4)
    assert parts[-1] == [7, 8, 9, 10] and all(len(p) == 4 for p in parts)
    covered = {x for p in parts for x in p}
    assert covered == set(range(11))  # 잘려 나가는 토큰 없음


def test_mean_logit_averages_probabilities() -> None:
    assert mean_logit(np.array([1.5])) == pytest.approx(1.5)
    # 확률 0.5와 0.5 → 0.5(로짓 0), 확률 평균이므로 극단 조각 하나가 결과를 독차지하지 않는다
    assert mean_logit(np.array([0.0, 0.0])) == pytest.approx(0.0)
    p = 1 / (1 + np.exp(-mean_logit(np.array([10.0, -10.0]))))
    assert p == pytest.approx(0.5, abs=1e-3)


def _tiny_artifact(tmp_path: Path) -> Path:
    """임의 가중치의 아주 작은 ELECTRA 분류기 + 단어장. 네트워크 없이 만든다."""
    torch = pytest.importorskip("torch")
    tf = pytest.importorskip("transformers")
    enc = tmp_path / "art" / "encoder"
    enc.mkdir(parents=True)
    syll = [chr(c) for c in range(0xAC00, 0xAC00 + 300)]
    vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", *syll, *[f"##{s}" for s in syll]]
    (enc / "vocab.txt").write_text("\n".join(vocab), encoding="utf-8")
    tok = tf.BertTokenizer(str(enc / "vocab.txt"), do_lower_case=False)
    tok.save_pretrained(str(enc))
    torch.manual_seed(0)
    cfg = tf.ElectraConfig(vocab_size=len(vocab), embedding_size=16, hidden_size=16, num_hidden_layers=1,
                           num_attention_heads=2, intermediate_size=32, max_position_embeddings=512, num_labels=2)
    tf.ElectraForSequenceClassification(cfg).save_pretrained(str(enc))
    manifest = {"model_version": "det-ko-review-tiny", "model_type": "encoder", "max_length": 256,
                "calibration": {"a": 1.0, "b": 0.0}, "thresholds": {"ALL": {"T_AI": 0.9, "T_HUMAN": 0.2}}, "min_chars": 20}
    (tmp_path / "art" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path / "art"


def test_short_text_matches_old_truncation_and_long_text_is_fully_read(tmp_path: Path) -> None:
    art = _tiny_artifact(tmp_path)
    import torch

    from realstar_model.inference import Detector, ReviewInput

    det = Detector.load(art, max_length=512)
    assert det.model_version == "det-ko-review-tiny+len512"  # 학습 길이와 다르면 버전으로 구분
    assert Detector.load(art).model_version == "det-ko-review-tiny"
    sc = det.scorer
    assert sc.max_length == 512

    rng = np.random.default_rng(0)
    short = " ".join("".join(rng.choice([chr(0xAC00 + i) for i in range(300)], size=3)) for _ in range(40))
    long = " ".join("".join(rng.choice([chr(0xAC00 + i) for i in range(300)], size=3)) for _ in range(800))

    # 예전 방식(앞에서 자르기)과 짧은 글 점수가 같다
    old = sc.tok([short], truncation=True, max_length=256, return_tensors="pt")
    with torch.no_grad():
        lg = sc.model(**old).logits[0]
    old_score = float(lg[1] - lg[0])
    parts = sc.score_chunks([short, long])
    assert parts[0].size == 1 and parts[0][0] == pytest.approx(old_score, abs=1e-4)

    # 긴 글: 510토큰 창, 255토큰씩 겹쳐 끝까지
    n_tok = len(sc.tok(long, add_special_tokens=False)["input_ids"])
    assert n_tok > 1000
    expected = len(split_ids(list(range(n_tok)), 510))
    assert parts[1].size == expected >= 3

    preds = det.predict([ReviewInput("s", content=short), ReviewInput("l", content=long)])
    p_long = float(np.mean(1 / (1 + np.exp(-parts[1]))))
    assert preds[1].p_ai == pytest.approx(round(p_long, 4), abs=1e-4)
    assert preds[1].features["chunks"] == expected and preds[0].features["chunks"] == 1
    assert preds[0].model_version == "det-ko-review-tiny+len512"
