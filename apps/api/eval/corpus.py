"""Load, clean, and split the public datasets.

Cleaning, applied before splitting so no text can sit in both train and test:
  * normalise whitespace and case for comparison only (the stored text is untouched),
  * drop exact duplicate texts (keep the first),
  * drop texts that appear more than once with different labels.

Split: stratified by label. Inside each label the items are ordered by
sha256(f"{SEED}|{dataset}|{normalised text}") and the first TEST_FRACTION go
to test. The split depends only on the seed and the text, not on file order.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
RAW = EVAL_DIR / "data" / "raw"
SCENARIOS = EVAL_DIR / "data" / "scenarios.jsonl"

SEED = 20261028
TEST_FRACTION = 0.30

DATASETS = {
    "mendeley_smishing": {
        "name": "SMS Phishing Dataset for Machine Learning and Pattern Recognition (Mishra & Soni, 2022)",
        "source_url": "https://data.mendeley.com/datasets/f45bkkt8pr/1",
        "license": "CC BY 4.0",
        "file": RAW / "mendeley_smishing" / "Dataset_5971.csv",
    },
    "scam_dialogue": {
        "name": "BothBosu/scam-dialogue (synthetic phone dialogues, Llama-3-70B generated)",
        "source_url": "https://huggingface.co/datasets/BothBosu/scam-dialogue",
        "license": "Apache-2.0",
        "file": RAW / "scam_dialogue" / "scam-dialogue_all.csv",
    },
}


@dataclass(frozen=True)
class Item:
    id: str
    dataset: str
    text: str
    label: int  # 1 = scam, 0 = legitimate
    subtype: str


@dataclass
class Split:
    dataset: str
    train: list[Item]
    test: list[Item]
    cleaning: dict


def norm(text: str) -> str:
    return " ".join(text.lower().split())


def _read_mendeley(path: Path) -> list[tuple[str, str]]:
    rows = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8")))
    return [(row["TEXT"], row["LABEL"].strip().lower()) for row in rows]


def _read_dialogue(path: Path) -> list[tuple[str, str]]:
    rows = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
    return [(row["dialogue"], f"{row['label']}:{row['type']}") for row in rows]


def _clean(dataset: str, raw: list[tuple[str, str]], to_label) -> tuple[list[Item], dict]:
    labels_by_text: dict[str, set[str]] = defaultdict(set)
    for text, raw_label in raw:
        labels_by_text[norm(text)].add(raw_label)
    seen: set[str] = set()
    items: list[Item] = []
    dropped_dup = dropped_conflict = dropped_excluded = 0
    for text, raw_label in raw:
        key = norm(text)
        if not key:
            continue
        if len(labels_by_text[key]) > 1:
            dropped_conflict += 1
            continue
        if key in seen:
            dropped_dup += 1
            continue
        seen.add(key)
        mapped = to_label(raw_label)
        if mapped is None:
            dropped_excluded += 1
            continue
        label, subtype = mapped
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
        items.append(Item(id=f"{dataset}:{digest}", dataset=dataset, text=text, label=label, subtype=subtype))
    stats = {
        "raw_rows": len(raw),
        "dropped_duplicate": dropped_dup,
        "dropped_conflicting_label": dropped_conflict,
        "dropped_excluded_class": dropped_excluded,
        "kept": len(items),
    }
    return items, stats


def _mendeley_label(raw_label: str):
    if raw_label == "smishing":
        return 1, "smishing"
    if raw_label == "ham":
        return 0, "ham"
    return None  # commercial "spam" is excluded, see DATA.md


def _dialogue_label(raw_label: str):
    flag, kind = raw_label.split(":", 1)
    return int(flag), kind


def load_items(dataset: str) -> tuple[list[Item], dict]:
    meta = DATASETS[dataset]
    path: Path = meta["file"]
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing. Run: .venv/bin/python -I eval/fetch_data.py")
    if dataset == "mendeley_smishing":
        return _clean(dataset, _read_mendeley(path), _mendeley_label)
    return _clean(dataset, _read_dialogue(path), _dialogue_label)


def split_items(dataset: str, items: list[Item], seed: int = SEED, test_fraction: float = TEST_FRACTION) -> tuple[list[Item], list[Item]]:
    train: list[Item] = []
    test: list[Item] = []
    for label in (0, 1):
        group = [item for item in items if item.label == label]
        group.sort(key=lambda item: hashlib.sha256(f"{seed}|{dataset}|{norm(item.text)}".encode("utf-8")).hexdigest())
        cut = round(len(group) * test_fraction)
        test.extend(group[:cut])
        train.extend(group[cut:])
    return train, test


def load_split(dataset: str) -> Split:
    items, stats = load_items(dataset)
    train, test = split_items(dataset, items)
    return Split(dataset=dataset, train=train, test=test, cleaning=stats)


def load_scenarios(path: Path = SCENARIOS) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]
