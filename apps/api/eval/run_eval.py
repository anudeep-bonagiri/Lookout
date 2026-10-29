"""Measured evaluation of Lookout's message labels and payment scoring.

Run from apps/api:
    .venv/bin/python eval/run_eval.py               # full run; Gemini labels come from eval/cache when present
    .venv/bin/python eval/run_eval.py --no-gemini   # offline only

Writes eval/results/latest.json and eval/REPORT.md. See eval/DATA.md for the data.

Gemini is measured twice, on two disjoint random samples of the test split:
  * sample A (seed 20261028) with the first labeling prompt ("gemini_prompt_v1").
    These labels were collected before the prompt changed and are read from the
    legacy cache only. That prompt no longer exists in app/labels.py, so they
    cannot be re-collected.
  * sample B (seed 20261029, never overlapping sample A) with the current prompt
    ("gemini"). The prompt was revised after error analysis on sample A, so it is
    measured only on sample B.
"""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import hashlib
import inspect
import json
import logging
import math
import random
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app import labels as app_labels  # noqa: E402
from app.labels import MESSAGE_SIGNALS, label_heuristic  # noqa: E402
from app.reasons import POINTS  # noqa: E402
from app.scoring import score_signals, wallet_signals  # noqa: E402
from app.why import EMERGENCY_CUES as CURRENT_EMERGENCY_CUES  # noqa: E402
from eval import baseline_rules  # noqa: E402
from eval.corpus import DATASETS, SEED, TEST_FRACTION, Item, Split, load_scenarios, load_split  # noqa: E402

EVAL_DIR = Path(__file__).resolve().parent
RESULTS = EVAL_DIR / "results" / "latest.json"
REPORT = EVAL_DIR / "REPORT.md"
CACHE = EVAL_DIR / "cache"

THRESHOLD_CANDIDATES = (10, 15, 20, 25, 30, 35, 40)
GEMINI_SAMPLE_MAX = 300
SAMPLE_A_SEED = SEED  # 20261028, used for the prompt v1 labels
SAMPLE_B_SEED = SEED + 1  # 20261029, used for the current prompt
PROMPT_V1_COMMIT = "ff83c73"  # app/labels.py at this commit holds the v1 prompt
DEFAULT_CALL_BUDGET = 450

log = logging.getLogger("lookout.eval")


# ---------------------------------------------------------------- statistics


def wilson(successes: int, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def message_points(signals: dict[str, bool]) -> int:
    return sum(POINTS[key] for key in MESSAGE_SIGNALS if signals.get(key))


def metrics(labels: list[int], preds: list[bool]) -> dict:
    tp = sum(1 for y, p in zip(labels, preds) if y == 1 and p)
    fp = sum(1 for y, p in zip(labels, preds) if y == 0 and p)
    tn = sum(1 for y, p in zip(labels, preds) if y == 0 and not p)
    fn = sum(1 for y, p in zip(labels, preds) if y == 1 and not p)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {
        "n": len(labels),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "fpr": round(fpr, 4),
        "recall_ci": wilson(tp, tp + fn),
        "fpr_ci": wilson(fp, fp + tn),
        "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
    }


def precision_at_prevalence(recall: float, fpr: float, prevalence: float) -> float | None:
    hit = recall * prevalence
    false = fpr * (1 - prevalence)
    return round(hit / (hit + false), 4) if hit + false else None


# ---------------------------------------------------------------- labelers


def rules_original(text: str) -> dict[str, bool]:
    """Frozen baseline: original phrases, plain substring matching."""
    return baseline_rules.label_original(text)


def rules_improved(text: str) -> dict[str, bool]:
    """Current app rules: added phrases plus word-start matching in app.labels._hit."""
    return label_heuristic(text, "en").signals


def rules_variant(text: str, new_phrases: bool, word_start: bool) -> dict[str, bool]:
    """Ablation: separate the effect of the added phrases from the matching change."""
    src = app_labels if new_phrases else baseline_rules
    cues = CURRENT_EMERGENCY_CUES if new_phrases else baseline_rules.EMERGENCY_CUES
    hit = app_labels._hit if word_start else baseline_rules._hit
    haystack = text.lower()
    return {
        "authority_claim": hit(haystack, tuple(src.AUTHORITY)),
        "threat_or_reward": hit(haystack, tuple(src.THREAT)),
        "urgency": hit(haystack, tuple(src.URGENCY)) or hit(haystack, tuple(cues)),
        "secrecy": hit(haystack, tuple(src.SECRECY)),
        "sensitive_request": hit(haystack, tuple(src.SENSITIVE)),
    }


def union(a: dict[str, bool], b: dict[str, bool]) -> dict[str, bool]:
    return {key: bool(a.get(key)) or bool(b.get(key)) for key in MESSAGE_SIGNALS}


# ---------------------------------------------------------------- samples


def stratified_sample(splits: list[Split], total: int, seed: int, exclude: frozenset[str] = frozenset()) -> list[Item]:
    """Random sample of the TEST split: equal share per dataset, balanced by label, skipping `exclude` ids."""
    rng = random.Random(seed)
    per_dataset = total // max(1, len(splits))
    chosen: list[Item] = []
    for split in splits:
        for label in (1, 0):
            pool = sorted((item for item in split.test if item.label == label and item.id not in exclude), key=lambda item: item.id)
            want = min(len(pool), per_dataset // 2)
            chosen.extend(rng.sample(pool, want))
    return chosen


def samples_a_b(splits: list[Split], total: int = GEMINI_SAMPLE_MAX) -> tuple[list[Item], list[Item]]:
    sample_a = stratified_sample(splits, total, SAMPLE_A_SEED)
    sample_b = stratified_sample(splits, total, SAMPLE_B_SEED, exclude=frozenset(item.id for item in sample_a))
    assert not {i.id for i in sample_a} & {i.id for i in sample_b}, "samples A and B must not overlap"
    return sample_a, sample_b


# ---------------------------------------------------------------- Gemini runner


def prompt_version() -> str:
    """Hash of the current _label_gemini source, which contains the prompt template."""
    source = inspect.getsource(app_labels._label_gemini)
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]


def cache_path(model: str, text: str, prompt: str | None) -> Path:
    """prompt=None is the legacy (prompt v1) layout; any other value gets its own folder."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    base = CACHE / "gemini" / re.sub(r"[^A-Za-z0-9._-]", "_", model)
    if prompt:
        base = base / f"prompt-{prompt}"
    return base / f"{digest}.json"


_CALL_LOG: contextvars.ContextVar[list | None] = contextvars.ContextVar("lookout_eval_call_log", default=None)


class _CallLog(logging.Handler):
    """Collects the 'lookout' log records emitted during one label_message call (per asyncio task)."""

    def emit(self, record: logging.LogRecord) -> None:
        bucket = _CALL_LOG.get()
        if bucket is not None:
            bucket.append(record)


def classify_fallback(records: list[logging.LogRecord]) -> str:
    for record in records:
        message = record.getMessage()
        if message.startswith("Gemini took over"):
            return "timeout"
        if record.exc_info and record.exc_info[0] is not None:
            name = record.exc_info[0].__name__
            text = str(record.exc_info[1])
            if "timeout" in name.lower() or "timed out" in text.lower():
                return "timeout"
            if "429" in text or "RESOURCE_EXHAUSTED" in text:
                return "rate_limited"
            return f"error:{name}"
    return "unknown_fallback"


async def run_gemini(
    entries: list[tuple[str, str]],
    prompt: str | None,
    allow_calls: bool,
    concurrency: int = 4,
    attempts: int = 5,
    budget: dict | None = None,
) -> tuple[dict[str, dict[str, bool]], dict]:
    """Label (key, text) pairs with app.labels.label_message, through the cache.

    Timeouts (label_message falls back to rules after its own limit) are cached
    as timeouts and not retried, because that is what the product would do.
    Other failures (for example HTTP 429) are retried with backoff.
    """
    from app.config import get_settings

    settings = get_settings()
    meta: dict = {
        "model": settings.gemini_model,
        "prompt_version": prompt or f"v1 (app/labels.py at {PROMPT_V1_COMMIT})",
        "n": len(entries),
        "labeled": 0,
        "timeouts": 0,
        "timeout_keys": [],
        "failed": 0,
        "failed_keys": [],
        "missing_from_cache": 0,
        "from_cache": 0,
        "api_calls_this_run": 0,
        "api_calls_recorded": 0,
        "fallback_reasons_this_run": {},
    }
    if allow_calls and not settings.gemini_api_key:
        meta["skipped"] = "GEMINI_API_KEY is not set"
        return {}, meta
    budget = budget if budget is not None else {"left": DEFAULT_CALL_BUDGET}
    labels: dict[str, dict[str, bool]] = {}
    latencies: list[float] = []
    reasons: Counter = Counter()
    gate = asyncio.Semaphore(concurrency)

    def store(path: Path, key: str, status: str, signals: dict, extra: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "model": settings.gemini_model,
            "prompt_version": prompt,
            "key": key,
            "status": status,
            "signals": signals,
            "labeled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **extra,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    async def one(key: str, text: str) -> None:
        path = cache_path(settings.gemini_model, text, prompt)
        if path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
            meta["from_cache"] += 1
            meta["api_calls_recorded"] += int(cached.get("attempts", 1))
            status = cached.get("status", "gemini")  # legacy v1 files hold successes only
            if status == "gemini":
                labels[key] = {k: bool(cached["signals"].get(k)) for k in MESSAGE_SIGNALS}
                if cached.get("seconds") is not None:
                    latencies.append(float(cached["seconds"]))
            else:
                meta["timeouts"] += 1
                meta["timeout_keys"].append(key)
            return
        if not allow_calls:
            meta["missing_from_cache"] += 1
            return
        used = 0
        for attempt in range(attempts):
            if budget["left"] <= 0:
                meta["failed"] += 1
                meta["failed_keys"].append(key)
                reasons["call_budget_exhausted"] += 1
                return
            bucket: list = []
            token = _CALL_LOG.set(bucket)
            try:
                async with gate:
                    budget["left"] -= 1
                    meta["api_calls_this_run"] += 1
                    used += 1
                    started = time.monotonic()
                    result = await app_labels.label_message(text, None, "en")
                    seconds = round(time.monotonic() - started, 2)
            finally:
                _CALL_LOG.reset(token)
            meta["api_calls_recorded"] += 1
            if result.source == "gemini":
                store(path, key, "gemini", result.signals, {"reasons": result.reasons, "seconds": seconds, "attempts": used})
                labels[key] = {k: bool(result.signals.get(k)) for k in MESSAGE_SIGNALS}
                latencies.append(seconds)
                return
            kind = classify_fallback(bucket)
            reasons[kind] += 1
            if kind == "timeout":
                store(path, key, "timeout", {}, {"seconds": seconds, "attempts": used})
                meta["timeouts"] += 1
                meta["timeout_keys"].append(key)
                return
            wait = min(60, 5 * 2**attempt) if kind == "rate_limited" else min(30, 2 ** (attempt + 1))
            await asyncio.sleep(wait + random.random())
        meta["failed"] += 1
        meta["failed_keys"].append(key)

    lookout_log = logging.getLogger("lookout")
    handler = _CallLog()
    saved = (lookout_log.level, lookout_log.propagate)
    lookout_log.setLevel(logging.WARNING)
    lookout_log.propagate = False  # keep fallback tracebacks out of the console; we count them instead
    lookout_log.addHandler(handler)
    started = time.monotonic()
    try:
        await asyncio.gather(*(one(key, text) for key, text in entries))
    finally:
        lookout_log.removeHandler(handler)
        lookout_log.setLevel(saved[0])
        lookout_log.propagate = saved[1]
    meta["labeled"] = len(labels)
    meta["seconds"] = round(time.monotonic() - started, 1)
    meta["fallback_reasons_this_run"] = dict(reasons)
    if latencies:
        ordered = sorted(latencies)
        meta["latency_seconds"] = {
            "n": len(ordered),
            "median": round(statistics.median(ordered), 2),
            "p90": round(ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))], 2),
            "max": round(ordered[-1], 2),
        }
    return labels, meta


# ---------------------------------------------------------------- evaluation


def choose_threshold(splits: list[Split]) -> dict:
    """Pick the message threshold on the TRAIN split with the original rules (macro F1 across datasets)."""
    table = []
    for threshold in THRESHOLD_CANDIDATES:
        f1s = {}
        for split in splits:
            ys = [item.label for item in split.train]
            ps = [message_points(rules_original(item.text)) >= threshold for item in split.train]
            f1s[split.dataset] = metrics(ys, ps)["f1"]
        table.append({"threshold": threshold, "macro_f1": round(sum(f1s.values()) / len(f1s), 4), "f1": f1s})
    best = max(table, key=lambda row: (row["macro_f1"], -row["threshold"]))
    return {"chosen": best["threshold"], "rule": "max macro-F1 of rules_original on the train split", "train_sweep": table}


def scenario_block(scenarios: list[dict], labeler, name: str, n_excluded: int = 0) -> dict:
    """labeler(row) -> message signals, or None for wallet signals only."""
    outcomes = {"scam": Counter(), "ordinary": Counter()}
    by_category: dict[str, Counter] = defaultdict(Counter)
    for row in scenarios:
        known = set() if row["payee_is_new"] else {row["payee"].strip().lower()}
        wallet = wallet_signals(float(row["amount"]), row["payee"], row["method"], known, [float(x) for x in row["past_amounts"]])
        message = labeler(row) if labeler else {}
        result = score_signals({**wallet, **message}, "en")
        outcomes[row["label"]][result.outcome] += 1
        by_category[f"{row['label']}:{row['category']}"][result.outcome] += 1
    n_scam = sum(outcomes["scam"].values())
    n_ord = sum(outcomes["ordinary"].values())
    fill = lambda c: {key: c.get(key, 0) for key in ("allow", "verify", "hold")}  # noqa: E731
    return {
        "labeler": name,
        "n_scam": n_scam,
        "n_ordinary": n_ord,
        "scam_outcomes": fill(outcomes["scam"]),
        "ordinary_outcomes": fill(outcomes["ordinary"]),
        "false_hold_rate": round(outcomes["ordinary"]["hold"] / n_ord, 4) if n_ord else 0.0,
        "scam_caught_rate": round((outcomes["scam"]["verify"] + outcomes["scam"]["hold"]) / n_scam, 4) if n_scam else 0.0,
        "ordinary_friction_rate": round((outcomes["ordinary"]["verify"] + outcomes["ordinary"]["hold"]) / n_ord, 4) if n_ord else 0.0,
        "n_excluded": n_excluded,
        "by_category": {key: fill(value) for key, value in sorted(by_category.items())},
    }


def signal_rates(dataset: str, items: list[Item], labeled: dict[str, dict[str, bool]]) -> list[dict]:
    scam = [item for item in items if item.label == 1 and item.id in labeled]
    legit = [item for item in items if item.label == 0 and item.id in labeled]
    rows = []
    for signal in MESSAGE_SIGNALS:
        rows.append(
            {
                "dataset": dataset,
                "signal": signal,
                "scam_rate": round(sum(labeled[i.id][signal] for i in scam) / len(scam), 4) if scam else 0.0,
                "legit_rate": round(sum(labeled[i.id][signal] for i in legit) / len(legit), 4) if legit else 0.0,
            }
        )
    return rows


def irs_substring_check(splits: list[Split]) -> list[dict]:
    """How often 'irs' sits inside another word (first, theirs, ...), and whether each rule set fires on it."""
    out = []
    for split in splits:
        legit = [item for item in split.test if item.label == 0]
        inside = [item for item in legit if "irs" in item.text.lower() and not re.search(r"\birs\b", item.text.lower())]
        out.append(
            {
                "dataset": split.dataset,
                "legit_test": len(legit),
                "irs_inside_other_word": len(inside),
                "authority_fired_original": sum(rules_original(item.text)["authority_claim"] for item in inside),
                "authority_fired_improved": sum(rules_improved(item.text)["authority_claim"] for item in inside),
            }
        )
    return out


GEMINI_RUNS = (
    # (labeler id, sample id) in the order they are reported
    ("gemini_prompt_v1", "sample_A"),
    ("gemini", "sample_B"),
)


def evaluate(splits: list[Split], scenarios: list[dict], gemini_runs: dict | None = None, threshold: int | None = None) -> dict:
    """gemini_runs maps "gemini_prompt_v1" / "gemini" to {"items", "labels", "meta"}, and
    "gemini_scenarios" to {"labels" (keyed by scenario id), "meta"}. Any of them may be absent."""
    selection = choose_threshold(splits) if threshold is None else {"chosen": threshold, "rule": "fixed by caller", "train_sweep": []}
    t = selection["chosen"]
    gemini_runs = gemini_runs or {}

    datasets, message_level, comparison, deployed, sweep, ablation = [], [], [], [], [], []
    rates, rates_by_labeler, legit_flags = [], [], []
    for split in splits:
        meta = DATASETS.get(split.dataset, {"name": split.dataset, "source_url": "", "license": ""})
        test = split.test
        ys = [item.label for item in test]
        n_scam = sum(ys)
        prevalence = n_scam / len(test) if test else 0.0
        datasets.append(
            {
                "id": split.dataset,
                "name": meta["name"],
                "source_url": meta["source_url"],
                "license": meta["license"],
                "n_test": len(test),
                "n_scam": n_scam,
                "n_legit": len(test) - n_scam,
                "n_train": len(split.train),
                "cleaning": split.cleaning,
            }
        )
        orig = {item.id: rules_original(item.text) for item in test}
        impr = {item.id: rules_improved(item.text) for item in test}
        for name, labeled in (("rules_original", orig), ("rules_improved", impr)):
            row = {"dataset": split.dataset, "labeler": name, "threshold": t}
            row.update(metrics(ys, [message_points(labeled[item.id]) >= t for item in test]))
            message_level.append(row)
            for cand in THRESHOLD_CANDIDATES:
                m = metrics(ys, [message_points(labeled[item.id]) >= cand for item in test])
                sweep.append({"dataset": split.dataset, "labeler": name, "threshold": cand, **{k: m[k] for k in ("precision", "recall", "f1", "fpr")}})
            block = signal_rates(split.dataset, test, labeled)
            rates_by_labeler.extend({**row_, "labeler": name, "subset": "full_test"} for row_ in block)
            if name == "rules_improved":
                rates.extend(block)
        for new_phrases in (False, True):
            for word_start in (False, True):
                m = metrics(ys, [message_points(rules_variant(item.text, new_phrases, word_start)) >= t for item in test])
                ablation.append(
                    {
                        "dataset": split.dataset,
                        "phrases": "original + added" if new_phrases else "original",
                        "matching": "word start" if word_start else "substring",
                        **{k: m[k] for k in ("precision", "recall", "f1", "fpr", "confusion")},
                    }
                )

        for run_id, subset in GEMINI_RUNS:
            run = gemini_runs.get(run_id)
            if not run:
                continue
            gem = run["labels"]
            drawn = [item for item in run["items"] if item.dataset == split.dataset]
            sample = [item for item in drawn if item.id in gem]
            if not sample:
                continue
            sy = [item.label for item in sample]
            per = {"rules_original": orig, "rules_improved": impr, run_id: gem}
            if run_id == "gemini":
                per["rules_or_gemini"] = {item.id: union(impr[item.id], gem[item.id]) for item in sample}
            for name, labeled in per.items():
                m = metrics(sy, [message_points(labeled[item.id]) >= t for item in sample])
                row = {"dataset": split.dataset, "labeler": name, "threshold": t, **m}
                comparison.append(
                    {
                        **row,
                        "subset": subset,
                        "n_drawn": len(drawn),
                        "n_excluded_timeout_or_failed": len(drawn) - len(sample),
                        "precision_at_test_prevalence": precision_at_prevalence(m["recall"], m["fpr"], prevalence),
                    }
                )
                if name in (run_id, "rules_or_gemini"):
                    message_level.append(row)
            for name in ("rules_improved", run_id):
                subtypes = Counter(item.subtype for item in sample if item.label == 0)
                flagged = Counter(item.subtype for item in sample if item.label == 0 and message_points(per[name][item.id]) >= t)
                legit_flags.extend(
                    {"dataset": split.dataset, "labeler": name, "subset": subset, "subtype": sub, "n": n, "flagged": flagged.get(sub, 0)}
                    for sub, n in sorted(subtypes.items())
                )
            for name in [n for n in per if n.startswith("gemini") or n == "rules_or_gemini"]:
                block = signal_rates(split.dataset, sample, per[name])
                rates_by_labeler.extend({**row_, "labeler": name, "subset": subset} for row_ in block)
            if run_id == "gemini":
                # What the product does: on a timeout label_message returns the offline rules.
                timed_out = set(run["meta"].get("timeout_keys", []))
                usable = [item for item in drawn if item.id in gem or item.id in timed_out]
                as_deployed = {item.id: gem[item.id] if item.id in gem else impr[item.id] for item in usable}
                m = metrics([i.label for i in usable], [message_points(as_deployed[i.id]) >= t for i in usable])
                deployed.append(
                    {
                        "dataset": split.dataset,
                        "labeler": "gemini_with_timeout_fallback",
                        "subset": subset,
                        "n_timeouts_scored_by_rules": sum(1 for i in usable if i.id not in gem),
                        "precision_at_test_prevalence": precision_at_prevalence(m["recall"], m["fpr"], prevalence),
                        **m,
                    }
                )

    def by_message(fn):
        return lambda row: fn(row["message"])

    scen = scenario_block(scenarios, by_message(rules_improved), "rules_improved")
    scen_other = [
        scenario_block(scenarios, by_message(rules_original), "rules_original"),
        scenario_block(scenarios, None, "wallet_only"),
    ]
    scen_run = gemini_runs.get("gemini_scenarios")
    if scen_run:
        gem = scen_run["labels"]
        kept = [row for row in scenarios if row["id"] in gem]
        dropped = len(scenarios) - len(kept)
        scen_other += [
            scenario_block(kept, lambda row: gem[row["id"]], "gemini", dropped),
            scenario_block(kept, lambda row: union(rules_improved(row["message"]), gem[row["id"]]), "rules_or_gemini", dropped),
            scenario_block(kept, by_message(rules_improved), "rules_improved_same_rows", dropped),
        ]

    run_meta = {key: value["meta"] for key, value in gemini_runs.items()}
    notes = [
        "Message-level numbers come from held-out test splits that were not used to choose phrases or the threshold.",
        "rules_original is the frozen baseline: the original phrases with plain substring matching. rules_improved adds phrases chosen on the train split and matches phrases only at the start of a word, so 'irs' no longer fires inside 'first'.",
        "The scam_dialogue dataset is LLM-generated (Llama-3-70B), not recorded calls. Results on it measure agreement with synthetic scripts.",
        "The Mendeley smishing set is real SMS, but most of it is UK premium-rate and prize spam from the 2000s plus some bank phishing. It is not live coercion.",
        f"gemini_prompt_v1 is the first labeling prompt, measured on sample A (seed {SAMPLE_A_SEED}). The prompt was then rewritten after error analysis on sample A. The current prompt ('gemini') is measured only on sample B (seed {SAMPLE_B_SEED}), a fresh random sample of the test split that shares no message with sample A.",
        "Gemini samples are balanced (about half scam), so their raw precision is higher than it would be at the real mix. gemini_sample_comparison gives the rules on the same messages and a prevalence-adjusted precision.",
        "Calls where label_message hit its 8 second limit and fell back to the offline rules are excluded from the Gemini metrics and counted in gemini_run. gemini_as_deployed scores them with the rules, as the product would.",
        "rules_or_gemini is the union of fired signals from rules_improved and the current Gemini prompt, on sample B.",
        "The payment scenario set is author-written synthetic data for an end-to-end sanity check. It is not a measure of real-world accuracy.",
        f"Threshold: a message counts as scam pressure when the POINTS of its fired message signals sum to at least {t}. It was chosen on the train split.",
    ]
    for key, meta_ in run_meta.items():
        if meta_.get("skipped"):
            notes.append(f"{key} was not run: {meta_['skipped']}.")

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "datasets": datasets,
        "message_level": message_level,
        "signal_rates": rates,
        "scenarios": scen,
        "notes": notes,
        # Extra blocks below are not rendered by the console; REPORT.md uses them.
        "split": {"seed": SEED, "test_fraction": TEST_FRACTION, "method": "stratified by label, ordered by sha256(seed|dataset|normalised text)"},
        "gemini_samples": {
            "sample_A": {"seed": SAMPLE_A_SEED, "labeler": "gemini_prompt_v1", "size": len(gemini_runs.get("gemini_prompt_v1", {}).get("items", []))},
            "sample_B": {"seed": SAMPLE_B_SEED, "labeler": "gemini", "size": len(gemini_runs.get("gemini", {}).get("items", [])), "excludes": "every message in sample_A"},
        },
        "threshold_selection": selection,
        "threshold_sweep_test": sweep,
        "rules_ablation": ablation,
        "gemini_sample_comparison": comparison,
        "gemini_as_deployed": deployed,
        "gemini_run": run_meta or {"skipped": "not requested"},
        "signal_rates_by_labeler": rates_by_labeler,
        "scenarios_other_labelers": scen_other,
        "gemini_legit_flags_by_subtype": legit_flags,
        "irs_substring_check": irs_substring_check(splits),
        "phrases_added": phrases_added(),
    }


def phrases_added() -> dict[str, list[str]]:
    pairs = {
        "AUTHORITY": (baseline_rules.AUTHORITY, app_labels.AUTHORITY),
        "THREAT": (baseline_rules.THREAT, app_labels.THREAT),
        "URGENCY": (baseline_rules.URGENCY, app_labels.URGENCY),
        "SECRECY": (baseline_rules.SECRECY, app_labels.SECRECY),
        "SENSITIVE": (baseline_rules.SENSITIVE, app_labels.SENSITIVE),
    }
    return {name: [p for p in new if p not in old] for name, (old, new) in pairs.items()}


# ---------------------------------------------------------------- report


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


def _ci(ci: list[float]) -> str:
    return f"{100 * ci[0]:.1f} to {100 * ci[1]:.1f}"


def _run_sentence(name: str, meta: dict) -> str:
    if meta.get("skipped"):
        return f"{name}: not run ({meta['skipped']})."
    parts = [
        f"{name}: model `{meta['model']}`, prompt {meta['prompt_version']}, {meta['n']} messages",
        f"{meta['labeled']} labeled by Gemini",
        f"{meta['timeouts']} fell back to the rules after the 8 second limit",
        f"{meta['failed']} failed after retries",
    ]
    if meta.get("missing_from_cache"):
        parts.append(f"{meta['missing_from_cache']} missing from the cache")
    s = ", ".join(parts) + "."
    s += f" API calls: {meta['api_calls_this_run']} in this run, {meta['api_calls_recorded']} recorded in the cache files used."
    if meta.get("latency_seconds"):
        lat = meta["latency_seconds"]
        s += f" Latency of successful calls: median {lat['median']}s, 90th percentile {lat['p90']}s, max {lat['max']}s."
    return s


def render_report(results: dict) -> str:
    t = results["threshold_selection"]["chosen"]
    runs = results["gemini_run"] if isinstance(results["gemini_run"], dict) else {}
    lines: list[str] = []
    w = lines.append

    w("# Lookout evaluation report")
    w("")
    w(f"Generated {results['generated_at']} by `eval/run_eval.py`. The raw output is `eval/results/latest.json`. Gemini labels are read from `eval/cache/` when present, so a rerun reproduces the same numbers without new API calls.")
    w("")
    w("## What is measured")
    w("")
    w("Lookout labels a message (or the words of a call) with five pressure signals: authority_claim, threat_or_reward, urgency, secrecy, sensitive_request. Each signal carries points in `app/reasons.py`. For this evaluation a message is predicted to be scam pressure when the points of its fired signals add up to at least the threshold. Labelers:")
    w("")
    w("- rules_original: the offline phrase rules as they were before this work, with plain substring matching (frozen copy in `eval/baseline_rules.py`).")
    w("- rules_improved: the current offline rules in `app/labels.py`. Two changes: phrases added using the train split only, and phrases now match only at the start of a word (so `irs` no longer fires inside \"first\"). An ablation below separates the two.")
    w(f"- gemini_prompt_v1: `app.labels.label_message` with the first Gemini prompt (in `app/labels.py` at commit {PROMPT_V1_COMMIT}), on random sample A of the test split.")
    w("- gemini: `label_message` with the current prompt, which defines each signal and says ordinary business, delivery, appointment, and insurance messages usually have every flag false. Measured on random sample B.")
    w("- rules_or_gemini: the union of signals from rules_improved and the current Gemini prompt, on sample B.")
    w("")
    w("**About the two prompts.** The v1 prompt was rewritten after we looked at its errors on sample A (it called ordinary delivery and insurance calls authority claims). Measuring the new prompt on sample A would reward fixing errors we had already seen, so the new prompt is measured only on sample B, a fresh random sample of the test split that shares no message with sample A. The two samples are drawn the same way (same size, same per-dataset and per-label balance) but contain different messages, so the comparison between prompts carries sampling noise; the rules are scored on both samples to show how much.")
    w("")
    w("We also run the full payment score (wallet signals plus message signals) on a small author-written scenario set.")
    w("")
    w("## Data")
    w("")
    w("| Dataset | License | Train | Test | Test scam | Test legit |")
    w("|---|---|---|---|---|---|")
    for d in results["datasets"]:
        w(f"| [{d['name']}]({d['source_url']}) | {d['license']} | {d['n_train']} | {d['n_test']} | {d['n_scam']} | {d['n_legit']} |")
    w("")
    w("Label mapping, cleaning, and the reasons we did not use the UCI SMS Spam Collection separately are in `eval/DATA.md`. Duplicates and texts with conflicting labels were removed before splitting, so no text is in both train and test.")
    w("")
    sp = results["split"]
    w(f"Split: {int(100 * (1 - sp['test_fraction']))}/{int(100 * sp['test_fraction'])} train/test, stratified by label, seed {sp['seed']}. Each item's position is set by a hash of the seed and its text, so the split does not depend on file order.")
    w("")
    gs = results["gemini_samples"]
    w(f"Gemini samples: sample A uses seed {gs['sample_A']['seed']} and sample B seed {gs['sample_B']['seed']}. Each takes up to 150 test messages per dataset, half scam and half legitimate. Sample B is drawn from the test messages that are not in sample A.")
    w("")
    w("## Threshold")
    w("")
    w(f"The threshold is picked by a fixed rule that only reads the train split: the value in {list(THRESHOLD_CANDIDATES)} with the best macro F1 for rules_original on the train split. It came out at **{t}** points. Every message signal is worth 10 or 15 points, so a threshold of 10 means any single signal counts, and 25 means at least two must fire.")
    w("")
    w("| Threshold | Train macro F1 (rules_original) |")
    w("|---|---|")
    for row in results["threshold_selection"]["train_sweep"]:
        w(f"| {row['threshold']} | {row['macro_f1']:.3f} |")
    w("")
    w("## Results on the full test split (offline rules)")
    w("")
    w("| Dataset | Labeler | n | Precision | Recall (95% CI) | F1 | False positive rate (95% CI) | TP / FP / TN / FN |")
    w("|---|---|---|---|---|---|---|---|")
    for row in results["message_level"]:
        if row["labeler"] not in ("rules_original", "rules_improved"):
            continue
        c = row["confusion"]
        w(f"| {row['dataset']} | {row['labeler']} | {row['n']} | {_pct(row['precision'])} | {_pct(row['recall'])} ({_ci(row['recall_ci'])}) | {row['f1']:.3f} | {_pct(row['fpr'])} ({_ci(row['fpr_ci'])}) | {c['tp']} / {c['fp']} / {c['tn']} / {c['fn']} |")
    w("")
    w("Ablation: which of the two rule changes did what (full test split).")
    w("")
    w("| Dataset | Phrases | Matching | Precision | Recall | F1 | FPR |")
    w("|---|---|---|---|---|---|---|")
    for row in results["rules_ablation"]:
        w(f"| {row['dataset']} | {row['phrases']} | {row['matching']} | {_pct(row['precision'])} | {_pct(row['recall'])} | {row['f1']:.3f} | {_pct(row['fpr'])} |")
    w("")
    w("Threshold sweep on the test split (reported for transparency; not used to pick anything):")
    w("")
    w("| Dataset | Labeler | Threshold | Precision | Recall | F1 | FPR |")
    w("|---|---|---|---|---|---|---|")
    for row in results["threshold_sweep_test"]:
        if row["threshold"] > 30:
            continue
        w(f"| {row['dataset']} | {row['labeler']} | {row['threshold']} | {_pct(row['precision'])} | {_pct(row['recall'])} | {row['f1']:.3f} | {_pct(row['fpr'])} |")
    w("")
    w("## Gemini")
    w("")
    for key in ("gemini_prompt_v1", "gemini", "gemini_scenarios"):
        if key in runs:
            w(f"- {_run_sentence(key, runs[key])}")
    w("")
    if results["gemini_sample_comparison"]:
        w("Because each sample is about half scam, raw precision here is not comparable with the full-test table. \"Precision at test mix\" re-weights precision to the dataset's real test mix using the sample's recall and false positive rate. Within each sample, all labelers are scored on the same messages; messages where Gemini timed out or failed are left out for every labeler.")
        w("")
        w("| Dataset | Sample | Labeler | n | Precision (sample) | Precision at test mix | Recall (95% CI) | F1 | FPR (95% CI) | TP / FP / TN / FN |")
        w("|---|---|---|---|---|---|---|---|---|---|")
        for row in results["gemini_sample_comparison"]:
            c = row["confusion"]
            w(f"| {row['dataset']} | {row['subset']} | {row['labeler']} | {row['n']} | {_pct(row['precision'])} | {_pct(row['precision_at_test_prevalence'])} | {_pct(row['recall'])} ({_ci(row['recall_ci'])}) | {row['f1']:.3f} | {_pct(row['fpr'])} ({_ci(row['fpr_ci'])}) | {c['tp']} / {c['fp']} / {c['tn']} / {c['fn']} |")
        w("")
    if results["gemini_as_deployed"]:
        w("As deployed, a timed-out call is labeled by the offline rules. Scoring sample B that way (timeouts included):")
        w("")
        w("| Dataset | n | Timeouts scored by rules | Precision at test mix | Recall | FPR |")
        w("|---|---|---|---|---|---|")
        for row in results["gemini_as_deployed"]:
            w(f"| {row['dataset']} | {row['n']} | {row['n_timeouts_scored_by_rules']} | {_pct(row['precision_at_test_prevalence'])} | {_pct(row['recall'])} | {_pct(row['fpr'])} |")
        w("")
    flags = results["gemini_legit_flags_by_subtype"]
    if flags:
        w("Legitimate messages flagged, by the dataset's own type label:")
        w("")
        w("| Dataset | Sample | Labeler | Type | Flagged |")
        w("|---|---|---|---|---|")
        for row in flags:
            w(f"| {row['dataset']} | {row['subset']} | {row['labeler']} | {row['subtype']} | {row['flagged']} of {row['n']} |")
        w("")
    w("## What the numbers say")
    w("")
    for line in findings(results):
        w(f"- {line}")
    w("")
    w("## How often each signal fires")
    w("")
    w("| Dataset | Labeler | Subset | Signal | On scam | On legit |")
    w("|---|---|---|---|---|---|")
    for row in results["signal_rates_by_labeler"]:
        w(f"| {row['dataset']} | {row['labeler']} | {row['subset']} | {row['signal']} | {_pct(row['scam_rate'])} | {_pct(row['legit_rate'])} |")
    w("")
    w("## Payment scenarios (author-written, synthetic)")
    w("")
    w("These rows were written by the author to cover the scam types Lookout targets and ordinary payments, and were written before any phrase was added. They exercise the full score: wallet signals (new recipient, unusual amount, irreversible method) plus message signals. Allow is 0 to 39 points, verify 40 to 69, hold 70 and up. Only the message text is available here, so signals that come from the live product (on a call, pulse, flagged number, stated reason) are off. This is a sanity check, not an accuracy estimate. No Gemini labels existed for these rows before the current prompt was written.")
    w("")
    w("| Labeler | Rows left out | Scam: allow / verify / hold | Ordinary: allow / verify / hold | Scams reaching verify or hold | Ordinary sent to hold | Ordinary sent to verify or hold |")
    w("|---|---|---|---|---|---|---|")
    for block in [results["scenarios"], *results["scenarios_other_labelers"]]:
        s, o = block["scam_outcomes"], block["ordinary_outcomes"]
        w(f"| {block['labeler']} | {block.get('n_excluded', 0)} | {s['allow']} / {s['verify']} / {s['hold']} | {o['allow']} / {o['verify']} / {o['hold']} | {_pct(block['scam_caught_rate'])} of {block['n_scam']} | {_pct(block['false_hold_rate'])} of {block['n_ordinary']} | {_pct(block['ordinary_friction_rate'])} |")
    w("")
    w("Rows left out are scenarios where Gemini timed out or failed; the Gemini rows and `rules_improved_same_rows` use the same remaining rows.")
    w("")
    w("By category with rules_improved (allow / verify / hold):")
    w("")
    w("| Category | Allow | Verify | Hold |")
    w("|---|---|---|---|")
    for key, value in results["scenarios"]["by_category"].items():
        w(f"| {key} | {value['allow']} | {value['verify']} | {value['hold']} |")
    w("")
    w("## Changes to the offline rules")
    w("")
    w("Phrases were chosen by reading `eval/mine_phrases.py` output and counting hits on the train split only, with the old substring matching. A phrase was kept when it (1) describes the signal it is filed under, (2) appears in at least 3 train scam messages, and (3) fires on at most 0.5% of train legitimate messages in each dataset. Some phrases that passed the counts were left out because they would plainly fire on ordinary payment notes (for example \"account number\", \"debit card\", \"congratulations\", \"officer\") or because they were dataset artifacts (UK premium-rate wording such as \"valid 12hrs\"). No Spanish phrases were added because neither dataset has Spanish text. No existing phrase was removed.")
    w("")
    for group, phrases in results["phrases_added"].items():
        if phrases:
            w(f"- {group}: " + ", ".join(f"`{p}`" for p in phrases))
    w("")
    w("Word-start matching: the first version of this report found that the rules matched plain substrings, so the AUTHORITY phrase `irs` fired inside words such as \"first\" and \"theirs\". `app.labels._hit` now requires each phrase to start at a word boundary (phrase stems such as `congelad` still match longer words). Legitimate test messages where `irs` appears only inside another word, and whether authority_claim fired on them:")
    w("")
    for row in results["irs_substring_check"]:
        w(f"- {row['dataset']}: {row['irs_inside_other_word']} of {row['legit_test']} legitimate messages; authority_claim fired on {row['authority_fired_original']} with rules_original and {row['authority_fired_improved']} with rules_improved.")
    w("")
    w("## Limitations")
    w("")
    w("- Neither public dataset is what Lookout actually sees: a person being pressured, in real time, to send a payment. The SMS set is mostly marketing and prize spam and some bank phishing; the call set is generated by a language model and its scripts are repetitive. Good numbers here do not show that Lookout catches live coercion, and weak numbers on SMS partly reflect spam that has no pressure wording at all.")
    w("- The scam_dialogue scripts follow a few templates per scam type, so phrases learned from its train split transfer to its test split more easily than they would to real calls. Treat the improvement on that dataset as an upper bound.")
    w("- The Mendeley set reuses many messages from the UCI SMS Spam Collection, so it is not independent of that well-known corpus.")
    w("- The prompt v1 and current prompt numbers come from different samples of about 150 messages per dataset. Differences of a few points are within sampling noise; compare the confidence intervals, and compare how the rules score on each sample.")
    w("- The prompt change was designed after looking at sample A errors. Sample B removes that bias for the measurement, but the new prompt's wording still reflects what those errors looked like on this kind of data.")
    w("- Gemini messages that hit the 8 second limit are left out of the Gemini metrics. If slow messages are harder (for example long call transcripts), leaving them out flatters Gemini; the as-deployed table shows the effect of scoring them with the rules instead. Timeouts also depend on network and load at the time of the run.")
    w("- The model and the prompt can change. v1 labels are cached by model and text; current-prompt labels are cached by model, a hash of the `_label_gemini` source, and text.")
    w("- The scenario set is small, synthetic, and written by the same person who wrote the rules, so it cannot show real-world accuracy. It only checks that the pieces fit together and shows which kinds of scam the text-only score misses.")
    w("- Results are English only. The product also supports Spanish, which is not measured here.")
    w("")
    w("## Reproduce")
    w("")
    w("From `apps/api`:")
    w("")
    w("```")
    w(".venv/bin/python -I eval/fetch_data.py      # only if eval/data/raw is missing")
    w(".venv/bin/python eval/run_eval.py           # add --no-gemini to stay offline")
    w(".venv/bin/python -m pytest -q tests/test_eval_smoke.py")
    w("```")
    w("")
    return "\n".join(lines)


def findings(results: dict) -> list[str]:
    out: list[str] = []
    ids = [d["id"] for d in results["datasets"]]
    full = {(r["dataset"], r["labeler"]): r for r in results["message_level"] if r["labeler"].startswith("rules_") and r["labeler"] != "rules_or_gemini"}
    for dataset in ids:
        a, b = full.get((dataset, "rules_original")), full.get((dataset, "rules_improved"))
        if a and b:
            out.append(
                f"{dataset}, full test split: rules_improved moved recall from {_pct(a['recall'])} to {_pct(b['recall'])} "
                f"and the false positive rate from {_pct(a['fpr'])} to {_pct(b['fpr'])} (F1 {a['f1']:.3f} to {b['f1']:.3f})."
            )
    comp = {(r["dataset"], r["subset"], r["labeler"]): r for r in results["gemini_sample_comparison"]}
    for dataset in ids:
        v1 = comp.get((dataset, "sample_A", "gemini_prompt_v1"))
        v2 = comp.get((dataset, "sample_B", "gemini"))
        ra = comp.get((dataset, "sample_A", "rules_improved"))
        rb = comp.get((dataset, "sample_B", "rules_improved"))
        if v1 and v2:
            out.append(
                f"{dataset}: prompt v1 on sample A had recall {_pct(v1['recall'])} and false positive rate {_pct(v1['fpr'])} "
                f"(precision at test mix {_pct(v1['precision_at_test_prevalence'])}); the current prompt on sample B had recall {_pct(v2['recall'])} "
                f"and false positive rate {_pct(v2['fpr'])} (precision at test mix {_pct(v2['precision_at_test_prevalence'])})."
                + (
                    f" For scale, rules_improved scored recall {_pct(ra['recall'])} / FPR {_pct(ra['fpr'])} on sample A and {_pct(rb['recall'])} / {_pct(rb['fpr'])} on sample B."
                    if ra and rb
                    else ""
                )
            )
            better_fpr = v2["fpr_ci"][1] < v1["fpr_ci"][0]
            worse_fpr = v2["fpr_ci"][0] > v1["fpr_ci"][1]
            better_rec = v2["recall_ci"][0] > v1["recall_ci"][1]
            worse_rec = v2["recall_ci"][1] < v1["recall_ci"][0]
            verdict = []
            if better_fpr:
                verdict.append("the false positive rate dropped by more than the confidence intervals allow for noise")
            elif worse_fpr:
                verdict.append("the false positive rate rose by more than the confidence intervals allow for noise")
            else:
                verdict.append("the false positive rate intervals overlap, so the change in false positives is not clearly real")
            if worse_rec:
                verdict.append("recall fell clearly")
            elif better_rec:
                verdict.append("recall rose clearly")
            else:
                verdict.append("the recall intervals overlap")
            out.append(f"{dataset}, prompt v1 versus current: " + "; ".join(verdict) + ".")
        if v2 and rb:
            out.append(
                f"{dataset}, sample B: the current Gemini prompt against rules_improved on the same messages: recall {_pct(v2['recall'])} vs {_pct(rb['recall'])}, "
                f"false positive rate {_pct(v2['fpr'])} vs {_pct(rb['fpr'])}, precision at test mix {_pct(v2['precision_at_test_prevalence'])} vs {_pct(rb['precision_at_test_prevalence'])}."
            )
    sig = {(r["dataset"], r["labeler"], r["signal"]): r for r in results["signal_rates_by_labeler"]}
    for dataset in ids:
        shifts = []
        for signal in MESSAGE_SIGNALS:
            a, b = sig.get((dataset, "gemini_prompt_v1", signal)), sig.get((dataset, "gemini", signal))
            if a and b and abs(b["scam_rate"] - a["scam_rate"]) >= 0.2:
                shifts.append(f"{signal} {_pct(a['scam_rate'])} to {_pct(b['scam_rate'])}")
        if shifts:
            out.append(
                f"{dataset}: share of scam messages on which a Gemini signal fired, prompt v1 (sample A) to current (sample B), for signals that moved 20 points or more: "
                + "; ".join(shifts)
                + ". The samples differ, so part of this is sampling noise. A message still counts as scam pressure when any one signal fires, so a drop in one signal only costs recall when no other signal fires on that message."
            )
    runs = results["gemini_run"] if isinstance(results["gemini_run"], dict) else {}
    total_timeouts = sum(m.get("timeouts", 0) for k, m in runs.items() if k != "gemini_prompt_v1" and isinstance(m, dict))
    total_n = sum(m.get("n", 0) for k, m in runs.items() if k != "gemini_prompt_v1" and isinstance(m, dict))
    if total_n:
        out.append(f"Timeouts: {total_timeouts} of {total_n} current-prompt calls hit the 8 second limit and fell back to the rules.")
    scen = results["scenarios"]
    others = {b["labeler"]: b for b in results["scenarios_other_labelers"]}
    wallet = others.get("wallet_only")
    if wallet:
        out.append(
            f"Payment scenarios: with rules_improved, {_pct(scen['scam_caught_rate'])} of the {scen['n_scam']} scam rows reach verify or hold "
            f"({scen['scam_outcomes']['hold']} reach hold); wallet signals alone already reach verify or hold on {_pct(wallet['scam_caught_rate'])}. "
            f"{scen['ordinary_outcomes']['hold']} of {scen['n_ordinary']} ordinary rows were held and {scen['ordinary_outcomes']['verify']} were sent to verify."
        )
    gem = others.get("gemini")
    same = others.get("rules_improved_same_rows")
    if gem and same:
        out.append(
            f"Scenarios with the current Gemini prompt ({gem['n_scam'] + gem['n_ordinary']} rows): {_pct(gem['scam_caught_rate'])} of scams reach verify or hold "
            f"({gem['scam_outcomes']['hold']} reach hold) and {gem['ordinary_outcomes']['hold']} ordinary rows are held, against {_pct(same['scam_caught_rate'])} "
            f"({same['scam_outcomes']['hold']} hold) and {same['ordinary_outcomes']['hold']} for rules_improved on the same rows."
        )
    out.append("Reaching hold usually needs signals a text-only check cannot supply (on a call, flagged number, pulse, stated reason), so most scenario scams stop at verify.")
    return out


# ---------------------------------------------------------------- main


async def collect_gemini(splits: list[Split], scenarios: list[dict], args) -> dict:
    sample_a, sample_b = samples_a_b(splits, min(args.gemini_sample, GEMINI_SAMPLE_MAX))
    budget = {"left": args.call_budget}
    pv = prompt_version()
    runs: dict = {}
    labels, meta = await run_gemini([(i.id, i.text) for i in sample_a], prompt=None, allow_calls=False, concurrency=args.concurrency)
    runs["gemini_prompt_v1"] = {"items": sample_a, "labels": labels, "meta": meta}
    labels, meta = await run_gemini([(i.id, i.text) for i in sample_b], prompt=pv, allow_calls=True, concurrency=args.concurrency, budget=budget)
    runs["gemini"] = {"items": sample_b, "labels": labels, "meta": meta}
    if not args.no_gemini_scenarios:
        labels, meta = await run_gemini([(row["id"], row["message"]) for row in scenarios], prompt=pv, allow_calls=True, concurrency=args.concurrency, budget=budget)
        runs["gemini_scenarios"] = {"labels": labels, "meta": meta}
    return runs


def main(argv: list[str] | None = None) -> dict:
    parser = argparse.ArgumentParser(description="Run the Lookout evaluation.")
    parser.add_argument("--no-gemini", action="store_true", help="skip Gemini entirely")
    parser.add_argument("--no-gemini-scenarios", action="store_true", help="do not send the scenario set to Gemini")
    parser.add_argument("--gemini-sample", type=int, default=GEMINI_SAMPLE_MAX, help="messages per Gemini sample (cap 300)")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--call-budget", type=int, default=DEFAULT_CALL_BUDGET, help="max new Gemini API calls in this run, retries included")
    parser.add_argument("--out", type=Path, default=RESULTS)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args(argv)
    args.concurrency = max(1, min(args.concurrency, 4))

    splits = [load_split(name) for name in DATASETS]
    scenarios = load_scenarios()
    runs = {} if args.no_gemini else asyncio.run(collect_gemini(splits, scenarios, args))
    results = evaluate(splits, scenarios, runs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    args.report.write_text(render_report(results), encoding="utf-8")
    print(f"wrote {args.out} and {args.report}")
    for row in results["message_level"]:
        print(f"  {row['dataset']:18s} {row['labeler']:17s} n={row['n']:5d} P={row['precision']:.3f} R={row['recall']:.3f} F1={row['f1']:.3f} FPR={row['fpr']:.3f}")
    s = results["scenarios"]
    print(f"  scenarios (rules_improved): scam caught {s['scam_caught_rate']:.3f}, ordinary false hold {s['false_hold_rate']:.3f}")
    for key, meta in (results["gemini_run"] or {}).items():
        if isinstance(meta, dict) and not meta.get("skipped"):
            print(f"  {key}: {meta['api_calls_this_run']} API calls this run, {meta['from_cache']} cached, {meta['timeouts']} timeouts, {meta['failed']} failed, {meta.get('missing_from_cache', 0)} missing")
    return results


if __name__ == "__main__":
    main()
