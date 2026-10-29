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
    ("Meeting moved to 3pm.", 0),
]


def _split() -> Split:
    items = [Item(id=f"t:{i}", dataset="smoke", text=text, label=label, subtype="x") for i, (text, label) in enumerate(TEXTS)]
    return Split(dataset="smoke", train=items, test=items, cleaning={"kept": len(items)})


def test_harness_runs_offline(tmp_path, monkeypatch):
    async def no_network(*args, **kwargs):  # Gemini must not be called in CI
        raise AssertionError("label_message should not run in the smoke test")

    monkeypatch.setattr(app_labels, "label_message", no_network)
    scenarios = load_scenarios()[:6] + load_scenarios()[-6:]
    results = run_eval.evaluate([_split()], scenarios)

    for key in ("generated_at", "datasets", "message_level", "signal_rates", "scenarios", "notes"):
        assert key in results
    row = results["message_level"][0]
    assert set(row) == {"dataset", "labeler", "threshold", "n", "precision", "recall", "f1", "fpr", "recall_ci", "fpr_ci", "confusion"}
    assert {r["labeler"] for r in results["message_level"]} == {"rules_original", "rules_improved"}
    improved = next(r for r in results["message_level"] if r["labeler"] == "rules_improved")
    assert improved["confusion"]["tp"] == 4 and improved["confusion"]["fp"] == 0
    assert set(results["scenarios"]) >= {"n_scam", "n_ordinary", "scam_outcomes", "ordinary_outcomes", "false_hold_rate", "scam_caught_rate"}
    assert results["scenarios"]["n_scam"] + results["scenarios"]["n_ordinary"] == 12

    report = run_eval.render_report(results)
    assert "Limitations" in report and "—" not in report
    (tmp_path / "latest.json").write_text(json.dumps(results))


def test_wilson_and_split_are_stable():
    assert run_eval.wilson(0, 0) == [0.0, 0.0]
    low, high = run_eval.wilson(50, 100)
    assert 0.40 < low < 0.5 < high < 0.60
    items = [Item(id=f"i{i}", dataset="d", text=f"message {i}", label=i % 2, subtype="x") for i in range(40)]
    first = split_items("d", items)
    second = split_items("d", list(reversed(items)))
    assert {i.id for i in first[1]} == {i.id for i in second[1]}
    assert len(first[1]) == 12
