"""LoCoMo evaluation provider.

Computes long-term conversational memory metrics following:
  Maharana et al., "Evaluating Very Long-Term Conversational Memory of
  LLM Agents", ACL 2024. https://arxiv.org/abs/2402.17753

Metrics
-------
locomo_f1           — token-level F1 (SQuAD-style with PorterStemmer, overall)
locomo_em           — exact match (overall)
locomo_f1_t1        — F1 on T1 (single-hop fact recall, cat 4)
locomo_f1_t2        — F1 on T2 (multi-hop / multi-session, cat 1)
locomo_f1_t3        — F1 on T3 (temporal ordering, cat 2)
locomo_f1_t4        — F1 on T4 (world knowledge + context, cat 3)
locomo_f1_t5        — F1/accuracy on T5 (adversarial, cat 5 — binary)
locomo_em_t1..t5    — EM variants for each category
locomo_bertscore    — BERTScore F1 (optional, requires bert-score package)

Scoring rules per category (from official evaluation.py):
    T1 (cat 4): standard token F1
    T2 (cat 1): multi-hop — split prediction/answer by ',' → max F1 per sub-answer
    T3 (cat 2): standard F1
    T4 (cat 3): standard F1; ground-truth trimmed at ';' before comparison
    T5 (cat 5): binary — 1 if "not mentioned" or "(a)" in prediction, else 0

Usage
-----
The provider is called by the ``eval_batch`` pipeline step when
``provider: locomo`` is set.  The CSV-based evaluation is handled by
the separate ``locomo_csv_eval_step.py`` pipeline step.
"""
from __future__ import annotations

import json
import logging
import re
import string
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from mas.lab.eval.evaluator import EvalProvider, MetricScore

logger = logging.getLogger(__name__)

# Optional PorterStemmer (matches paper's evaluation.py exactly)
try:
    from nltk.stem import PorterStemmer as _PorterStemmer
    _STEMMER: Optional[_PorterStemmer] = _PorterStemmer()
except ImportError:
    _STEMMER = None

# ---------------------------------------------------------------------------
# Metric names
# ---------------------------------------------------------------------------

_ALL_METRICS = [
    "locomo_f1",
    "locomo_em",
    "locomo_f1_t1",
    "locomo_f1_t2",
    "locomo_f1_t3",
    "locomo_f1_t4",
    "locomo_f1_t5",
    "locomo_em_t1",
    "locomo_em_t2",
    "locomo_em_t3",
    "locomo_em_t4",
    "locomo_em_t5",
    "locomo_bertscore",
]

# ---------------------------------------------------------------------------
# Normalisation + token F1 — mirrors paper's evaluation.py exactly
# ---------------------------------------------------------------------------

def _normalize_answer(s: str) -> str:
    """Lower-case, remove articles/and/punctuation/commas, fix whitespace."""
    s = s.replace(",", "")

    def remove_articles(text: str) -> str:
        return re.sub(r"\b(a|an|the|and)\b", " ", text)

    def white_space_fix(text: str) -> str:
        return " ".join(text.split())

    def remove_punc(text: str) -> str:
        exclude = set(string.punctuation)
        return "".join(ch for ch in text if ch not in exclude)

    return white_space_fix(remove_articles(remove_punc(s.lower())))


def _stem(word: str) -> str:
    if _STEMMER is not None:
        return _STEMMER.stem(word)
    return word


def _token_f1(prediction: str, ground_truth: str) -> float:
    """Compute stemmed token-level F1 between prediction and ground truth."""
    pred_tokens = [_stem(w) for w in _normalize_answer(prediction).split()]
    gt_tokens = [_stem(w) for w in _normalize_answer(ground_truth).split()]
    if not pred_tokens or not gt_tokens:
        return float(pred_tokens == gt_tokens)
    common = Counter(pred_tokens) & Counter(gt_tokens)
    num_same = sum(common.values())
    if num_same == 0:
        return 0.0
    precision = num_same / len(pred_tokens)
    recall = num_same / len(gt_tokens)
    return 2 * precision * recall / (precision + recall)


def _f1_multihop(prediction: str, ground_truth: str) -> float:
    """Multi-hop F1: split by ',' and compute partial F1 per sub-answer.

    Mirrors paper's ``f1()`` function: for each GT sub-phrase, find the best
    matching prediction sub-phrase.
    """
    predictions = [p.strip() for p in prediction.split(",")]
    ground_truths = [g.strip() for g in ground_truth.split(",")]
    if not ground_truths:
        return 0.0
    import numpy as np
    return float(np.mean([
        max(_token_f1(p, gt) for p in predictions)
        for gt in ground_truths
    ]))


def _score_adversarial(prediction: str) -> float:
    """Binary score for T5 adversarial: 1 if model correctly abstains."""
    p = prediction.lower()
    if "not mentioned in the conversation" in p:
        return 1.0
    if "not mentioned" in p:
        return 1.0
    if "no information available" in p:
        return 1.0
    # Handles multiple-choice selection of option (a) = "Not mentioned"
    stripped = p.strip()
    if stripped in ("(a)", "a"):
        return 1.0
    return 0.0


def _exact_match(prediction: str, ground_truth: str) -> float:
    """1.0 if normalized prediction equals normalized ground truth, else 0.0."""
    return float(_normalize_answer(prediction) == _normalize_answer(ground_truth))


def _best_f1(prediction: str, answers: List[str]) -> float:
    """Best token F1 over all valid answers."""
    return max((_token_f1(prediction, a) for a in answers), default=0.0)


def _best_em(prediction: str, answers: List[str]) -> float:
    """Best EM over all valid answers."""
    return max((_exact_match(prediction, a) for a in answers), default=0.0)


def compute_score_for_item(
    prediction: str,
    answers: List[str],
    category: str,
    category_int: Optional[int] = None,
) -> float:
    """Compute the official LoCoMo score for one item.

    Category-specific rules from paper evaluation.py:
        T2 (cat 1): multi-hop comma-split F1
        T3 (cat 2): standard F1
        T4 (cat 3): answer trimmed at ';' before F1
        T1 (cat 4): standard F1
        T5 (cat 5): binary adversarial score
    """
    if not answers:
        return 0.0

    if category == "T5" or category_int == 5:
        return _score_adversarial(prediction)

    # T4 (cat 3): trim answer at ';'
    if category == "T4" or category_int == 3:
        answers = [a.split(";")[0].strip() for a in answers]

    if category == "T2" or category_int == 1:
        # Multi-hop: best comma-split F1 over all answers
        return max((_f1_multihop(prediction, a) for a in answers), default=0.0)

    # T1, T3, T4: standard F1
    return _best_f1(prediction, answers)


# ---------------------------------------------------------------------------
# KG answer extraction
# ---------------------------------------------------------------------------

def _extract_answer_from_kg(kg_path: Path) -> Optional[str]:
    """Extract the agent's final answer from kg.json."""
    with open(kg_path, encoding="utf-8") as f:
        kg = json.load(f)

    messages = kg.get("messages", kg.get("conversation", []))
    for msg in reversed(messages):
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            content = msg.get("content", "")
            if isinstance(content, str) and content.strip():
                return content.strip()
            elif isinstance(content, list):
                parts = [p.get("text", "") for p in content if isinstance(p, dict)]
                joined = " ".join(parts).strip()
                if joined:
                    return joined

    response = kg.get("response", kg.get("answer", ""))
    if isinstance(response, str) and response.strip():
        return response.strip()

    logger.warning("Could not extract answer from %s", kg_path)
    return None


# ---------------------------------------------------------------------------
# Ground-truth loading
# ---------------------------------------------------------------------------

def _load_ground_truth(kg_path: Path) -> Optional[Dict[str, List[str]]]:
    """Load locomo_qa_gt.json co-located with or near kg.json."""
    candidate = kg_path.parent / "locomo_qa_gt.json"
    if candidate.exists():
        with open(candidate, encoding="utf-8") as f:
            return json.load(f)

    current = kg_path.parent
    for _ in range(6):
        data_dir = current / "data"
        if data_dir.is_dir():
            candidate = data_dir / "locomo_qa_gt.json"
            if candidate.exists():
                with open(candidate, encoding="utf-8") as f:
                    return json.load(f)
        current = current.parent

    logger.warning("locomo_qa_gt.json not found near %s.", kg_path)
    return None


def _get_item_id_from_kg(kg_path: Path) -> Optional[str]:
    with open(kg_path, encoding="utf-8") as f:
        kg = json.load(f)

    for field in ("item_id", "id", "dataset_item_id"):
        if field in kg:
            return str(kg[field])

    parent = kg_path.parent.name
    if parent.startswith("item"):
        return parent
    grandparent = kg_path.parent.parent.name
    if grandparent.startswith("item"):
        return grandparent

    return None


def _get_item_category(kg_path: Path) -> str:
    with open(kg_path, encoding="utf-8") as f:
        kg = json.load(f)

    category = kg.get("category", kg.get("item_category", ""))
    if category in ("T1", "T2", "T3", "T4", "T5"):
        return category

    item = kg.get("dataset_item", {})
    if isinstance(item, dict):
        cat = item.get("category", "")
        if cat in ("T1", "T2", "T3", "T4", "T5"):
            return cat

    return "T1"


# ---------------------------------------------------------------------------
# BERTScore (optional)
# ---------------------------------------------------------------------------

def _try_bertscore(prediction: str, answers: List[str]) -> Optional[float]:
    """Compute BERTScore F1 against the best answer. Returns None if unavailable."""
    try:
        from bert_score import score as bs_score  # type: ignore
        references = [answers[0]] if answers else [""]
        _, _, f1 = bs_score(
            [prediction], references, lang="en", verbose=False, rescale_with_baseline=True
        )
        return float(f1[0].item())
    except ImportError:
        logger.debug("bert-score not installed — skipping BERTScore metric")
        return None
    except Exception as exc:
        logger.warning("BERTScore computation failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

class LoCoMoProvider(EvalProvider):
    """Evaluation provider for the LoCoMo long-term memory benchmark."""

    name = "locomo"

    def available_metrics(self) -> List[str]:
        return _ALL_METRICS

    def compute(
        self,
        kg_path: Path,
        metric_names: List[str],
        *,
        response_agent_id: Optional[str] = None,
    ) -> Dict[str, MetricScore]:
        results: Dict[str, MetricScore] = {}

        prediction = _extract_answer_from_kg(kg_path) or ""
        item_id = _get_item_id_from_kg(kg_path)
        category = _get_item_category(kg_path)

        gt_map = _load_ground_truth(kg_path)
        answers: List[str] = []
        if gt_map and item_id and item_id in gt_map:
            answers = gt_map[item_id]
        elif gt_map and item_id:
            for key in gt_map:
                if key.endswith(item_id) or item_id.endswith(key):
                    answers = gt_map[key]
                    break

        if not answers:
            logger.warning("No ground-truth for item_id=%r in %s.", item_id, kg_path)

        overall_score = compute_score_for_item(prediction, answers, category) if answers else 0.0
        em_overall = _best_em(prediction, answers) if answers else 0.0

        for metric in metric_names:
            if metric == "locomo_f1":
                results[metric] = {
                    "value": overall_score,
                    "reasoning": f"LoCoMo score for {category} — pred: {prediction[:80]!r}",
                    "error": None,
                }

            elif metric == "locomo_em":
                results[metric] = {
                    "value": em_overall,
                    "reasoning": f"Exact match (normalized) — pred: {prediction[:80]!r}",
                    "error": None,
                }

            elif metric.startswith("locomo_f1_t"):
                target_cat = metric[-2:].upper()
                value = overall_score if category == target_cat else None
                results[metric] = {
                    "value": value,
                    "reasoning": f"Category-score for {target_cat}; item is {category}",
                    "error": None,
                }

            elif metric.startswith("locomo_em_t"):
                target_cat = metric[-2:].upper()
                value = em_overall if category == target_cat else None
                results[metric] = {
                    "value": value,
                    "reasoning": f"Category-EM for {target_cat}; item is {category}",
                    "error": None,
                }

            elif metric == "locomo_bertscore":
                bs = _try_bertscore(prediction, answers) if answers else None
                results[metric] = {
                    "value": bs,
                    "reasoning": (
                        f"BERTScore F1 — pred: {prediction[:80]!r}"
                        if bs is not None
                        else "BERTScore not available (install bert-score)"
                    ),
                    "error": None if bs is not None else "bert-score not installed",
                }

            else:
                results[metric] = {
                    "value": None,
                    "reasoning": "",
                    "error": f"Unknown LoCoMo metric: {metric!r}",
                }

        return results
