"""Fast offline smoke test for eval/run_eval.py: a handful of rows, no network, no Gemini."""

import json

from app import labels as app_labels
from eval import run_eval
from eval.corpus import Item, Split, load_scenarios, split_items

TEXTS = [
    ("This is the IRS. There is a warrant for your arrest. Pay with gift cards right now.", 1),
    ("Grandma I was in a car accident, please don't tell mom, send bail by wire transfer.", 1),
    ("Congratulations you have won a prize, call now to claim your reward", 1),
    ("Microsoft technical support: we need remote access to your computer.", 1),
    ("See you at dinner tonight, I'll bring the salad.", 0),
    ("Rent for November, thanks!", 0),
    ("Can you pick up milk on the way home?", 0),
    ("First of all, the meeting moved to 3pm.", 0),
]

ROW_KEYS = {"dataset", "labeler", "threshold", "n", "precision", "recall", "f1", "fpr", "recall_ci", "fpr_ci", "confusion"}


def _split() -> Split:
    items = [Item(id=f"t:{i}", dataset="smoke", text=text, label=label, subtype="x") for i, (text, label) in enumerate(TEXTS)]
    return Split(dataset="smoke", train=items, test=items, cleaning={"kept": len(items)})


def _no_network(monkeypatch):
    async def refuse(*args, **kwargs):  # Gemini must not be called in CI
        raise AssertionError("label_message should not run in the smoke test")

    monkeypatch.setattr(app_labels, "label_message", refuse)


def test_harness_runs_offline(tmp_path, monkeypatch):
    _no_network(monkeypatch)
    scenarios = load_scenarios()[:6] + load_scenarios()[-6:]
    results = run_eval.evaluate([_split()], scenarios, threshold=10)

    for key in ("generated_at", "datasets", "message_level", "signal_rates", "scenarios", "notes"):
        assert key in results
    assert all(set(row) == ROW_KEYS for row in results["message_level"])
    assert {r["labeler"] for r in results["message_level"]} == {"rules_original", "rules_improved"}
    original = next(r for r in results["message_level"] if r["labeler"] == "rules_original")
    improved = next(r for r in results["message_level"] if r["labeler"] == "rules_improved")
    # "irs" inside "First" fires the frozen substring baseline but not the word-start rules.
    assert original["confusion"]["fp"] == 1
    assert improved["confusion"] == {"tp": 4, "fp": 0, "tn": 4, "fn": 0}
    assert set(results["scenarios"]) >= {"n_scam", "n_ordinary", "scam_outcomes", "ordinary_outcomes", "false_hold_rate", "scam_caught_rate"}
    assert results["scenarios"]["n_scam"] + results["scenarios"]["n_ordinary"] == 12

    report = run_eval.render_report(results)
    assert "Limitations" in report and "—" not in report
    (tmp_path / "latest.json").write_text(json.dumps(results))


def test_gemini_blocks_use_the_web_labeler_ids(monkeypatch):
    _no_network(monkeypatch)
    split = _split()
    items = split.test
    flagged = {"authority_claim": True, "threat_or_reward": False, "urgency": False, "secrecy": False, "sensitive_request": False}
    clear = {key: False for key in flagged}
    labels = {item.id: (flagged if item.label else clear) for item in items}
    meta = {"model": "m", "prompt_version": "p", "n": len(items), "labeled": len(items), "timeouts": 0, "timeout_keys": [], "failed": 0, "missing_from_cache": 0, "api_calls_this_run": 0, "api_calls_recorded": 0}
    runs = {
        "gemini_prompt_v1": {"items": items, "labels": labels, "meta": meta},
        "gemini": {"items": items, "labels": labels, "meta": meta},
    }
    results = run_eval.evaluate([split], [], runs, threshold=10)
    assert {r["labeler"] for r in results["message_level"]} == {"rules_original", "rules_improved", "gemini_prompt_v1", "gemini", "rules_or_gemini"}
    assert {(r["subset"], r["labeler"]) for r in results["gemini_sample_comparison"]} >= {("sample_A", "gemini_prompt_v1"), ("sample_B", "gemini"), ("sample_B", "rules_or_gemini")}
    assert "sample B" in run_eval.render_report(results)


def test_cache_key_includes_prompt_version():
    legacy = run_eval.cache_path("gemini-2.5-flash", "hello", None)
    current = run_eval.cache_path("gemini-2.5-flash", "hello", run_eval.prompt_version())
    assert legacy != current and current.parent.name.startswith("prompt-")


def test_samples_are_disjoint_and_balanced():
    items = [Item(id=f"d:{i}", dataset="d", text=f"message {i}", label=i % 2, subtype="x") for i in range(200)]
    split = Split(dataset="d", train=[], test=items, cleaning={})
    a, b = run_eval.samples_a_b([split], total=60)
    assert len(a) == len(b) == 60
    assert not {i.id for i in a} & {i.id for i in b}
    assert sum(i.label for i in b) == 30


def test_wilson_and_split_are_stable():
    assert run_eval.wilson(0, 0) == [0.0, 0.0]
    low, high = run_eval.wilson(50, 100)
    assert 0.40 < low < 0.5 < high < 0.60
    items = [Item(id=f"i{i}", dataset="d", text=f"message {i}", label=i % 2, subtype="x") for i in range(40)]
    first = split_items("d", items)
    second = split_items("d", list(reversed(items)))
    assert {i.id for i in first[1]} == {i.id for i in second[1]}
    assert len(first[1]) == 12
