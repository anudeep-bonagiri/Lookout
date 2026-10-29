"""Suggest candidate phrases from the TRAIN split only.

This prints n-grams that are common in train-split scam messages and rare in
train-split legitimate ones, plus which existing phrases fire on legitimate
train messages. A person then picks phrases that describe a real pressure
pattern (not dataset artifacts such as short codes) and adds them to the
phrase tuples in app/labels.py. The test split is never loaded here.

Usage (from apps/api):  .venv/bin/python eval/mine_phrases.py [--top 40]
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval.baseline_rules import (  # noqa: E402
    AUTHORITY,
    EMERGENCY_CUES,
    SECRECY,
    SENSITIVE,
    THREAT,
    URGENCY,
    label_original,
)
from eval.corpus import DATASETS, load_split  # noqa: E402

WORD = re.compile(r"[a-z][a-z'\-]*")


def ngrams(text: str, max_n: int = 4) -> set[str]:
    words = WORD.findall(text.lower())
    grams: set[str] = set()
    for n in range(1, max_n + 1):
        for i in range(len(words) - n + 1):
            grams.add(" ".join(words[i : i + n]))
    return grams


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", type=int, default=40)
    parser.add_argument("--min-scam", type=int, default=8)
    args = parser.parse_args()
    groups = {
        "AUTHORITY": AUTHORITY,
        "THREAT": THREAT,
        "URGENCY": URGENCY + EMERGENCY_CUES,
        "SECRECY": SECRECY,
        "SENSITIVE": SENSITIVE,
    }
    for dataset in DATASETS:
        train = load_split(dataset).train
        scam = [item for item in train if item.label == 1]
        legit = [item for item in train if item.label == 0]
        print(f"\n=== {dataset} train: {len(scam)} scam, {len(legit)} legit")

        print("-- existing phrases: hits on scam / legit train messages")
        for group, phrases in groups.items():
            for phrase in phrases:
                s = sum(phrase in item.text.lower() for item in scam)
                l = sum(phrase in item.text.lower() for item in legit)
                if s or l:
                    print(f"   {group:9s} {phrase!r:28s} scam {s:4d}  legit {l:4d}")

        missed = [item for item in scam if not any(label_original(item.text).values())]
        print(f"-- scam train messages with no signal from the original rules: {len(missed)}")

        scam_counts = Counter(g for item in scam for g in ngrams(item.text))
        legit_counts = Counter(g for item in legit for g in ngrams(item.text))
        missed_counts = Counter(g for item in missed for g in ngrams(item.text))
        rows = []
        for gram, s in scam_counts.items():
            if s < args.min_scam:
                continue
            l = legit_counts.get(gram, 0)
            scam_rate = s / len(scam)
            legit_rate = l / len(legit)
            rows.append((scam_rate - 3 * legit_rate, gram, s, l, missed_counts.get(gram, 0)))
        rows.sort(reverse=True)
        print("-- candidate n-grams (score = scam_rate - 3 * legit_rate)")
        for score, gram, s, l, m in rows[: args.top]:
            print(f"   {gram!r:40s} scam {s:4d}  legit {l:4d}  in-missed {m:4d}  score {score:.3f}")


if __name__ == "__main__":
    main()
