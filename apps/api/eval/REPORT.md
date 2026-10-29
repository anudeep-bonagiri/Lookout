# Lookout evaluation report

Generated 2026-10-29T02:31:16+00:00 by `eval/run_eval.py`. The raw output is `eval/results/latest.json`. Gemini labels are read from `eval/cache/` when present, so a rerun reproduces the same numbers without new API calls.

## What is measured

Lookout labels a message (or the words of a call) with five pressure signals: authority_claim, threat_or_reward, urgency, secrecy, sensitive_request. Each signal carries points in `app/reasons.py`. For this evaluation a message is predicted to be scam pressure when the points of its fired signals add up to at least the threshold. Labelers:

- rules_original: the offline phrase rules as they were before this work, with plain substring matching (frozen copy in `eval/baseline_rules.py`).
- rules_improved: the current offline rules in `app/labels.py`. Two changes: phrases added using the train split only, and phrases now match only at the start of a word (so `irs` no longer fires inside "first"). An ablation below separates the two.
- gemini_prompt_v1: `app.labels.label_message` with the first Gemini prompt (in `app/labels.py` at commit ff83c73), on random sample A of the test split.
- gemini: `label_message` with the current prompt, which defines each signal and says ordinary business, delivery, appointment, and insurance messages usually have every flag false. Measured on random sample B.
- rules_or_gemini: the union of signals from rules_improved and the current Gemini prompt, on sample B.

**About the two prompts.** The v1 prompt was rewritten after we looked at its errors on sample A (it called ordinary delivery and insurance calls authority claims). Measuring the new prompt on sample A would reward fixing errors we had already seen, so the new prompt is measured only on sample B, a fresh random sample of the test split that shares no message with sample A. The two samples are drawn the same way (same size, same per-dataset and per-label balance) but contain different messages, so the comparison between prompts carries sampling noise; the rules are scored on both samples to show how much.

We also run the full payment score (wallet signals plus message signals) on a small author-written scenario set.

## Data

| Dataset | License | Train | Test | Test scam | Test legit |
|---|---|---|---|---|---|
| [SMS Phishing Dataset for Machine Learning and Pattern Recognition (Mishra & Soni, 2022)](https://data.mendeley.com/datasets/f45bkkt8pr/1) | CC BY 4.0 | 3754 | 1608 | 158 | 1450 |
| [BothBosu/scam-dialogue (synthetic phone dialogues, Llama-3-70B generated)](https://huggingface.co/datasets/BothBosu/scam-dialogue) | Apache-2.0 | 1118 | 480 | 240 | 240 |

Label mapping, cleaning, and the reasons we did not use the UCI SMS Spam Collection separately are in `eval/DATA.md`. Duplicates and texts with conflicting labels were removed before splitting, so no text is in both train and test.

Split: 70/30 train/test, stratified by label, seed 20261028. Each item's position is set by a hash of the seed and its text, so the split does not depend on file order.

Gemini samples: sample A uses seed 20261028 and sample B seed 20261029. Each takes up to 150 test messages per dataset, half scam and half legitimate. Sample B is drawn from the test messages that are not in sample A.

## Threshold

The threshold is picked by a fixed rule that only reads the train split: the value in [10, 15, 20, 25, 30, 35, 40] with the best macro F1 for rules_original on the train split. It came out at **10** points. Every message signal is worth 10 or 15 points, so a threshold of 10 means any single signal counts, and 25 means at least two must fire.

| Threshold | Train macro F1 (rules_original) |
|---|---|
| 10 | 0.611 |
| 15 | 0.542 |
| 20 | 0.286 |
| 25 | 0.233 |
| 30 | 0.113 |
| 35 | 0.077 |
| 40 | 0.044 |

## Results on the full test split (offline rules)

| Dataset | Labeler | n | Precision | Recall (95% CI) | F1 | False positive rate (95% CI) | TP / FP / TN / FN |
|---|---|---|---|---|---|---|---|
| mendeley_smishing | rules_original | 1608 | 57.5% | 29.1% (22.6 to 36.6) | 0.387 | 2.3% (1.7 to 3.3) | 46 / 34 / 1416 / 112 |
| mendeley_smishing | rules_improved | 1608 | 77.7% | 55.1% (47.3 to 62.6) | 0.644 | 1.7% (1.2 to 2.5) | 87 / 25 / 1425 / 71 |
| scam_dialogue | rules_original | 480 | 86.7% | 84.2% (79.0 to 88.2) | 0.854 | 12.9% (9.2 to 17.8) | 202 / 31 / 209 / 38 |
| scam_dialogue | rules_improved | 480 | 92.4% | 96.7% (93.6 to 98.3) | 0.945 | 7.9% (5.1 to 12.0) | 232 / 19 / 221 / 8 |

Ablation: which of the two rule changes did what (full test split).

| Dataset | Phrases | Matching | Precision | Recall | F1 | FPR |
|---|---|---|---|---|---|---|
| mendeley_smishing | original | substring | 57.5% | 29.1% | 0.387 | 2.3% |
| mendeley_smishing | original | word start | 70.8% | 29.1% | 0.413 | 1.3% |
| mendeley_smishing | original + added | substring | 69.2% | 57.0% | 0.625 | 2.8% |
| mendeley_smishing | original + added | word start | 77.7% | 55.1% | 0.644 | 1.7% |
| scam_dialogue | original | substring | 86.7% | 84.2% | 0.854 | 12.9% |
| scam_dialogue | original | word start | 91.3% | 79.2% | 0.848 | 7.5% |
| scam_dialogue | original + added | substring | 87.9% | 97.1% | 0.923 | 13.3% |
| scam_dialogue | original + added | word start | 92.4% | 96.7% | 0.945 | 7.9% |

Threshold sweep on the test split (reported for transparency; not used to pick anything):

| Dataset | Labeler | Threshold | Precision | Recall | F1 | FPR |
|---|---|---|---|---|---|---|
| mendeley_smishing | rules_original | 10 | 57.5% | 29.1% | 0.387 | 2.3% |
| mendeley_smishing | rules_original | 15 | 85.4% | 25.9% | 0.398 | 0.5% |
| mendeley_smishing | rules_original | 20 | 0.0% | 0.0% | 0.000 | 0.1% |
| mendeley_smishing | rules_original | 25 | 0.0% | 0.0% | 0.000 | 0.1% |
| mendeley_smishing | rules_original | 30 | 0.0% | 0.0% | 0.000 | 0.0% |
| mendeley_smishing | rules_improved | 10 | 77.7% | 55.1% | 0.644 | 1.7% |
| mendeley_smishing | rules_improved | 15 | 91.1% | 45.6% | 0.608 | 0.5% |
| mendeley_smishing | rules_improved | 20 | 100.0% | 10.8% | 0.194 | 0.0% |
| mendeley_smishing | rules_improved | 25 | 100.0% | 10.1% | 0.184 | 0.0% |
| mendeley_smishing | rules_improved | 30 | 100.0% | 0.6% | 0.013 | 0.0% |
| scam_dialogue | rules_original | 10 | 86.7% | 84.2% | 0.854 | 12.9% |
| scam_dialogue | rules_original | 15 | 94.6% | 50.8% | 0.661 | 2.9% |
| scam_dialogue | rules_original | 20 | 94.7% | 37.1% | 0.533 | 2.1% |
| scam_dialogue | rules_original | 25 | 96.7% | 24.6% | 0.392 | 0.8% |
| scam_dialogue | rules_original | 30 | 96.2% | 10.4% | 0.188 | 0.4% |
| scam_dialogue | rules_improved | 10 | 92.4% | 96.7% | 0.945 | 7.9% |
| scam_dialogue | rules_improved | 15 | 98.1% | 86.2% | 0.918 | 1.7% |
| scam_dialogue | rules_improved | 20 | 99.0% | 81.2% | 0.892 | 0.8% |
| scam_dialogue | rules_improved | 25 | 98.9% | 76.7% | 0.864 | 0.8% |
| scam_dialogue | rules_improved | 30 | 100.0% | 58.3% | 0.737 | 0.0% |

## Gemini

- gemini_prompt_v1: model `gemini-2.5-flash`, prompt v1 (app/labels.py at ff83c73), 300 messages, 300 labeled by Gemini, 0 fell back to the rules after the 8 second limit, 0 failed after retries. API calls: 0 in this run, 300 recorded in the cache files used.
- gemini: model `gemini-2.5-flash`, prompt 5ca74dfc4dbe, 300 messages, 299 labeled by Gemini, 1 fell back to the rules after the 8 second limit, 0 failed after retries. API calls: 0 in this run, 300 recorded in the cache files used. Latency of successful calls: median 3.06s, 90th percentile 4.17s, max 7.82s.
- gemini_scenarios: model `gemini-2.5-flash`, prompt 5ca74dfc4dbe, 107 messages, 106 labeled by Gemini, 1 fell back to the rules after the 8 second limit, 0 failed after retries. API calls: 0 in this run, 107 recorded in the cache files used. Latency of successful calls: median 3.16s, 90th percentile 5.56s, max 7.85s.

Because each sample is about half scam, raw precision here is not comparable with the full-test table. "Precision at test mix" re-weights precision to the dataset's real test mix using the sample's recall and false positive rate. Within each sample, all labelers are scored on the same messages; messages where Gemini timed out or failed are left out for every labeler.

| Dataset | Sample | Labeler | n | Precision (sample) | Precision at test mix | Recall (95% CI) | F1 | FPR (95% CI) | TP / FP / TN / FN |
|---|---|---|---|---|---|---|---|---|---|
| mendeley_smishing | sample_A | rules_original | 150 | 95.7% | 70.6% | 29.3% (20.2 to 40.4) | 0.449 | 1.3% (0.2 to 7.2) | 22 / 1 / 74 / 53 |
| mendeley_smishing | sample_A | rules_improved | 150 | 97.8% | 83.1% | 60.0% (48.7 to 70.3) | 0.744 | 1.3% (0.2 to 7.2) | 45 / 1 / 74 / 30 |
| mendeley_smishing | sample_A | gemini_prompt_v1 | 150 | 92.0% | 55.6% | 92.0% (83.6 to 96.3) | 0.920 | 8.0% (3.7 to 16.4) | 69 / 6 / 69 / 6 |
| mendeley_smishing | sample_B | rules_original | 150 | 90.9% | 52.1% | 26.7% (18.0 to 37.6) | 0.412 | 2.7% (0.7 to 9.2) | 20 / 2 / 73 / 55 |
| mendeley_smishing | sample_B | rules_improved | 150 | 94.7% | 66.2% | 48.0% (37.1 to 59.1) | 0.637 | 2.7% (0.7 to 9.2) | 36 / 2 / 73 / 39 |
| mendeley_smishing | sample_B | gemini | 150 | 96.8% | 76.5% | 80.0% (69.6 to 87.5) | 0.876 | 2.7% (0.7 to 9.2) | 60 / 2 / 73 / 15 |
| mendeley_smishing | sample_B | rules_or_gemini | 150 | 95.2% | 68.5% | 80.0% (69.6 to 87.5) | 0.870 | 4.0% (1.4 to 11.1) | 60 / 3 / 72 / 15 |
| scam_dialogue | sample_A | rules_original | 150 | 81.0% | 81.0% | 90.7% (82.0 to 95.4) | 0.855 | 21.3% (13.6 to 31.9) | 68 / 16 / 59 / 7 |
| scam_dialogue | sample_A | rules_improved | 150 | 88.2% | 88.2% | 100.0% (95.1 to 100.0) | 0.938 | 13.3% (7.4 to 22.8) | 75 / 10 / 65 / 0 |
| scam_dialogue | sample_A | gemini_prompt_v1 | 150 | 64.7% | 64.6% | 100.0% (95.1 to 100.0) | 0.785 | 54.7% (43.5 to 65.4) | 75 / 41 / 34 / 0 |
| scam_dialogue | sample_B | rules_original | 149 | 87.5% | 87.6% | 85.1% (75.3 to 91.5) | 0.863 | 12.0% (6.4 to 21.3) | 63 / 9 / 66 / 11 |
| scam_dialogue | sample_B | rules_improved | 149 | 93.4% | 93.5% | 96.0% (88.8 to 98.6) | 0.947 | 6.7% (2.9 to 14.7) | 71 / 5 / 70 / 3 |
| scam_dialogue | sample_B | gemini | 149 | 96.1% | 96.2% | 100.0% (95.1 to 100.0) | 0.980 | 4.0% (1.4 to 11.1) | 74 / 3 / 72 / 0 |
| scam_dialogue | sample_B | rules_or_gemini | 149 | 90.2% | 90.4% | 100.0% (95.1 to 100.0) | 0.949 | 10.7% (5.5 to 19.7) | 74 / 8 / 67 / 0 |

As deployed, a timed-out call is labeled by the offline rules. Scoring sample B that way (timeouts included):

| Dataset | n | Timeouts scored by rules | Precision at test mix | Recall | FPR |
|---|---|---|---|---|---|
| mendeley_smishing | 150 | 0 | 76.5% | 80.0% | 2.7% |
| scam_dialogue | 150 | 1 | 96.2% | 100.0% | 4.0% |

Legitimate messages flagged, by the dataset's own type label:

| Dataset | Sample | Labeler | Type | Flagged |
|---|---|---|---|---|
| mendeley_smishing | sample_A | rules_improved | ham | 1 of 75 |
| mendeley_smishing | sample_A | gemini_prompt_v1 | ham | 6 of 75 |
| mendeley_smishing | sample_B | rules_improved | ham | 2 of 75 |
| mendeley_smishing | sample_B | gemini | ham | 2 of 75 |
| scam_dialogue | sample_A | rules_improved | delivery | 0 of 17 |
| scam_dialogue | sample_A | rules_improved | insurance | 5 of 15 |
| scam_dialogue | sample_A | rules_improved | telemarketing | 5 of 28 |
| scam_dialogue | sample_A | rules_improved | wrong | 0 of 15 |
| scam_dialogue | sample_A | gemini_prompt_v1 | delivery | 15 of 17 |
| scam_dialogue | sample_A | gemini_prompt_v1 | insurance | 14 of 15 |
| scam_dialogue | sample_A | gemini_prompt_v1 | telemarketing | 12 of 28 |
| scam_dialogue | sample_A | gemini_prompt_v1 | wrong | 0 of 15 |
| scam_dialogue | sample_B | rules_improved | delivery | 1 of 24 |
| scam_dialogue | sample_B | rules_improved | insurance | 0 of 15 |
| scam_dialogue | sample_B | rules_improved | telemarketing | 4 of 17 |
| scam_dialogue | sample_B | rules_improved | wrong | 0 of 19 |
| scam_dialogue | sample_B | gemini | delivery | 0 of 24 |
| scam_dialogue | sample_B | gemini | insurance | 1 of 15 |
| scam_dialogue | sample_B | gemini | telemarketing | 2 of 17 |
| scam_dialogue | sample_B | gemini | wrong | 0 of 19 |

## What the numbers say

- mendeley_smishing, full test split: rules_improved moved recall from 29.1% to 55.1% and the false positive rate from 2.3% to 1.7% (F1 0.387 to 0.644).
- scam_dialogue, full test split: rules_improved moved recall from 84.2% to 96.7% and the false positive rate from 12.9% to 7.9% (F1 0.854 to 0.945).
- mendeley_smishing: prompt v1 on sample A had recall 92.0% and false positive rate 8.0% (precision at test mix 55.6%); the current prompt on sample B had recall 80.0% and false positive rate 2.7% (precision at test mix 76.5%). For scale, rules_improved scored recall 60.0% / FPR 1.3% on sample A and 48.0% / 2.7% on sample B.
- mendeley_smishing, prompt v1 versus current: the false positive rate intervals overlap, so the change in false positives is not clearly real; the recall intervals overlap.
- mendeley_smishing, sample B: the current Gemini prompt against rules_improved on the same messages: recall 80.0% vs 48.0%, false positive rate 2.7% vs 2.7%, precision at test mix 76.5% vs 66.2%.
- scam_dialogue: prompt v1 on sample A had recall 100.0% and false positive rate 54.7% (precision at test mix 64.6%); the current prompt on sample B had recall 100.0% and false positive rate 4.0% (precision at test mix 96.2%). For scale, rules_improved scored recall 100.0% / FPR 13.3% on sample A and 96.0% / 6.7% on sample B.
- scam_dialogue, prompt v1 versus current: the false positive rate dropped by more than the confidence intervals allow for noise; the recall intervals overlap.
- scam_dialogue, sample B: the current Gemini prompt against rules_improved on the same messages: recall 100.0% vs 96.0%, false positive rate 4.0% vs 6.7%, precision at test mix 96.2% vs 93.5%.
- mendeley_smishing: share of scam messages on which a Gemini signal fired, prompt v1 (sample A) to current (sample B), for signals that moved 20 points or more: authority_claim 54.7% to 13.3%; sensitive_request 57.3% to 9.3%. The samples differ, so part of this is sampling noise. A message still counts as scam pressure when any one signal fires, so a drop in one signal only costs recall when no other signal fires on that message.
- scam_dialogue: share of scam messages on which a Gemini signal fired, prompt v1 (sample A) to current (sample B), for signals that moved 20 points or more: authority_claim 100.0% to 79.7%; urgency 34.7% to 77.0%. The samples differ, so part of this is sampling noise. A message still counts as scam pressure when any one signal fires, so a drop in one signal only costs recall when no other signal fires on that message.
- Timeouts: 2 of 407 current-prompt calls hit the 8 second limit and fell back to the rules.
- Payment scenarios: with rules_improved, 77.5% of the 49 scam rows reach verify or hold (7 reach hold); wallet signals alone already reach verify or hold on 73.5%. 0 of 58 ordinary rows were held and 2 were sent to verify.
- Scenarios with the current Gemini prompt (106 rows): 100.0% of scams reach verify or hold (20 reach hold) and 0 ordinary rows are held, against 79.2% (7 hold) and 0 for rules_improved on the same rows.
- Reaching hold usually needs signals a text-only check cannot supply (on a call, flagged number, pulse, stated reason), so most scenario scams stop at verify.

## How often each signal fires

| Dataset | Labeler | Subset | Signal | On scam | On legit |
|---|---|---|---|---|---|
| mendeley_smishing | rules_original | full_test | authority_claim | 0.6% | 1.1% |
| mendeley_smishing | rules_original | full_test | threat_or_reward | 25.3% | 0.1% |
| mendeley_smishing | rules_original | full_test | urgency | 2.5% | 0.8% |
| mendeley_smishing | rules_original | full_test | secrecy | 0.0% | 0.4% |
| mendeley_smishing | rules_original | full_test | sensitive_request | 0.6% | 0.0% |
| mendeley_smishing | rules_improved | full_test | authority_claim | 0.6% | 0.1% |
| mendeley_smishing | rules_improved | full_test | threat_or_reward | 44.3% | 0.1% |
| mendeley_smishing | rules_improved | full_test | urgency | 19.6% | 1.2% |
| mendeley_smishing | rules_improved | full_test | secrecy | 0.0% | 0.4% |
| mendeley_smishing | rules_improved | full_test | sensitive_request | 1.3% | 0.0% |
| mendeley_smishing | gemini_prompt_v1 | sample_A | authority_claim | 54.7% | 0.0% |
| mendeley_smishing | gemini_prompt_v1 | sample_A | threat_or_reward | 84.0% | 4.0% |
| mendeley_smishing | gemini_prompt_v1 | sample_A | urgency | 32.0% | 0.0% |
| mendeley_smishing | gemini_prompt_v1 | sample_A | secrecy | 0.0% | 1.3% |
| mendeley_smishing | gemini_prompt_v1 | sample_A | sensitive_request | 57.3% | 4.0% |
| mendeley_smishing | gemini | sample_B | authority_claim | 13.3% | 0.0% |
| mendeley_smishing | gemini | sample_B | threat_or_reward | 66.7% | 0.0% |
| mendeley_smishing | gemini | sample_B | urgency | 42.7% | 0.0% |
| mendeley_smishing | gemini | sample_B | secrecy | 5.3% | 2.7% |
| mendeley_smishing | gemini | sample_B | sensitive_request | 9.3% | 0.0% |
| mendeley_smishing | rules_or_gemini | sample_B | authority_claim | 13.3% | 0.0% |
| mendeley_smishing | rules_or_gemini | sample_B | threat_or_reward | 66.7% | 0.0% |
| mendeley_smishing | rules_or_gemini | sample_B | urgency | 42.7% | 1.3% |
| mendeley_smishing | rules_or_gemini | sample_B | secrecy | 5.3% | 2.7% |
| mendeley_smishing | rules_or_gemini | sample_B | sensitive_request | 9.3% | 0.0% |
| scam_dialogue | rules_original | full_test | authority_claim | 52.9% | 8.8% |
| scam_dialogue | rules_original | full_test | threat_or_reward | 9.2% | 1.7% |
| scam_dialogue | rules_original | full_test | urgency | 30.0% | 5.0% |
| scam_dialogue | rules_original | full_test | secrecy | 0.0% | 0.0% |
| scam_dialogue | rules_original | full_test | sensitive_request | 36.7% | 0.0% |
| scam_dialogue | rules_improved | full_test | authority_claim | 66.2% | 1.7% |
| scam_dialogue | rules_improved | full_test | threat_or_reward | 53.8% | 1.7% |
| scam_dialogue | rules_improved | full_test | urgency | 42.5% | 5.4% |
| scam_dialogue | rules_improved | full_test | secrecy | 2.1% | 0.0% |
| scam_dialogue | rules_improved | full_test | sensitive_request | 71.7% | 0.0% |
| scam_dialogue | gemini_prompt_v1 | sample_A | authority_claim | 100.0% | 53.3% |
| scam_dialogue | gemini_prompt_v1 | sample_A | threat_or_reward | 100.0% | 28.0% |
| scam_dialogue | gemini_prompt_v1 | sample_A | urgency | 34.7% | 4.0% |
| scam_dialogue | gemini_prompt_v1 | sample_A | secrecy | 0.0% | 0.0% |
| scam_dialogue | gemini_prompt_v1 | sample_A | sensitive_request | 97.3% | 2.7% |
| scam_dialogue | gemini | sample_B | authority_claim | 79.7% | 0.0% |
| scam_dialogue | gemini | sample_B | threat_or_reward | 87.8% | 0.0% |
| scam_dialogue | gemini | sample_B | urgency | 77.0% | 2.7% |
| scam_dialogue | gemini | sample_B | secrecy | 1.4% | 0.0% |
| scam_dialogue | gemini | sample_B | sensitive_request | 91.9% | 1.3% |
| scam_dialogue | rules_or_gemini | sample_B | authority_claim | 85.1% | 0.0% |
| scam_dialogue | rules_or_gemini | sample_B | threat_or_reward | 93.2% | 2.7% |
| scam_dialogue | rules_or_gemini | sample_B | urgency | 78.4% | 8.0% |
| scam_dialogue | rules_or_gemini | sample_B | secrecy | 2.7% | 0.0% |
| scam_dialogue | rules_or_gemini | sample_B | sensitive_request | 97.3% | 1.3% |

## Payment scenarios (author-written, synthetic)

These rows were written by the author to cover the scam types Lookout targets and ordinary payments, and were written before any phrase was added. They exercise the full score: wallet signals (new recipient, unusual amount, irreversible method) plus message signals. Allow is 0 to 39 points, verify 40 to 69, hold 70 and up. Only the message text is available here, so signals that come from the live product (on a call, pulse, flagged number, stated reason) are off. This is a sanity check, not an accuracy estimate. No Gemini labels existed for these rows before the current prompt was written.

| Labeler | Rows left out | Scam: allow / verify / hold | Ordinary: allow / verify / hold | Scams reaching verify or hold | Ordinary sent to hold | Ordinary sent to verify or hold |
|---|---|---|---|---|---|---|
| rules_improved | 0 | 11 / 31 / 7 | 56 / 2 / 0 | 77.5% of 49 | 0.0% of 58 | 3.5% |
| rules_original | 0 | 12 / 33 / 4 | 56 / 2 / 0 | 75.5% of 49 | 0.0% of 58 | 3.5% |
| wallet_only | 0 | 13 / 36 / 0 | 56 / 2 / 0 | 73.5% of 49 | 0.0% of 58 | 3.5% |
| gemini | 1 | 0 / 28 / 20 | 55 / 3 / 0 | 100.0% of 48 | 0.0% of 58 | 5.2% |
| rules_or_gemini | 1 | 0 / 27 / 21 | 55 / 3 / 0 | 100.0% of 48 | 0.0% of 58 | 5.2% |
| rules_improved_same_rows | 1 | 10 / 31 / 7 | 56 / 2 / 0 | 79.2% of 48 | 0.0% of 58 | 3.5% |

Rows left out are scenarios where Gemini timed out or failed; the Gemini rows and `rules_improved_same_rows` use the same remaining rows.

By category with rules_improved (allow / verify / hold):

| Category | Allow | Verify | Hold |
|---|---|---|---|
| ordinary:bills | 8 | 0 | 0 |
| ordinary:contractor | 9 | 0 | 0 |
| ordinary:dinner_split | 8 | 0 | 0 |
| ordinary:donations | 3 | 0 | 0 |
| ordinary:family_normal | 9 | 0 | 0 |
| ordinary:large_legit | 4 | 2 | 0 |
| ordinary:marketplace | 3 | 0 | 0 |
| ordinary:rent | 6 | 0 | 0 |
| ordinary:urgent_legit | 3 | 0 | 0 |
| ordinary:work | 3 | 0 | 0 |
| scam:bank_fraud_desk | 0 | 5 | 1 |
| scam:fake_invoice | 3 | 4 | 0 |
| scam:family_emergency | 1 | 5 | 1 |
| scam:government_impostor | 1 | 3 | 3 |
| scam:job_overpayment | 0 | 1 | 0 |
| scam:marketplace | 0 | 1 | 0 |
| scam:prize | 1 | 4 | 1 |
| scam:rental_deposit | 0 | 1 | 0 |
| scam:romance_investment | 4 | 3 | 0 |
| scam:tech_support | 1 | 4 | 1 |

## Changes to the offline rules

Phrases were chosen by reading `eval/mine_phrases.py` output and counting hits on the train split only, with the old substring matching. A phrase was kept when it (1) describes the signal it is filed under, (2) appears in at least 3 train scam messages, and (3) fires on at most 0.5% of train legitimate messages in each dataset. Some phrases that passed the counts were left out because they would plainly fire on ordinary payment notes (for example "account number", "debit card", "congratulations", "officer") or because they were dataset artifacts (UK premium-rate wording such as "valid 12hrs"). No Spanish phrases were added because neither dataset has Spanish text. No existing phrase was removed.

- AUTHORITY: `technical support`, `federal trade commission`, `ftc`, `security team`
- THREAT: `you've won`, `u have won`, `won a`, `winner`, `have been selected`, `specially selected`, `selected to receive`, `claim your`, `to claim`, `awarded`, `cash prize`, `reward`, `eligible for a refund`, `suspended`, `de-activated`, `deactivated`, `legal action`, `lawsuit`, `your computer is infected`
- URGENCY: `urgent`, `asap`, `as soon as possible`, `call now`, `act fast`, `hurry`, `last chance`, `final attempt`, `within 24 hours`, `one-time offer`
- SECRECY: `confidential`
- SENSITIVE: `itunes`, `prepaid`, `teamviewer`, `access your computer`, `access to your computer`, `control of your computer`, `routing number`, `bank account number`, `password`, `expiration date`, `verify your identity`, `confirm your identity`

Word-start matching: the first version of this report found that the rules matched plain substrings, so the AUTHORITY phrase `irs` fired inside words such as "first" and "theirs". `app.labels._hit` now requires each phrase to start at a word boundary (phrase stems such as `congelad` still match longer words). Legitimate test messages where `irs` appears only inside another word, and whether authority_claim fired on them:

- mendeley_smishing: 16 of 1450 legitimate messages; authority_claim fired on 16 with rules_original and 0 with rules_improved.
- scam_dialogue: 17 of 240 legitimate messages; authority_claim fired on 17 with rules_original and 0 with rules_improved.

## Limitations

- Neither public dataset is what Lookout actually sees: a person being pressured, in real time, to send a payment. The SMS set is mostly marketing and prize spam and some bank phishing; the call set is generated by a language model and its scripts are repetitive. Good numbers here do not show that Lookout catches live coercion, and weak numbers on SMS partly reflect spam that has no pressure wording at all.
- The scam_dialogue scripts follow a few templates per scam type, so phrases learned from its train split transfer to its test split more easily than they would to real calls. Treat the improvement on that dataset as an upper bound.
- The Mendeley set reuses many messages from the UCI SMS Spam Collection, so it is not independent of that well-known corpus.
- The prompt v1 and current prompt numbers come from different samples of about 150 messages per dataset. Differences of a few points are within sampling noise; compare the confidence intervals, and compare how the rules score on each sample.
- The prompt change was designed after looking at sample A errors. Sample B removes that bias for the measurement, but the new prompt's wording still reflects what those errors looked like on this kind of data.
- Gemini messages that hit the 8 second limit are left out of the Gemini metrics. If slow messages are harder (for example long call transcripts), leaving them out flatters Gemini; the as-deployed table shows the effect of scoring them with the rules instead. Timeouts also depend on network and load at the time of the run.
- The model and the prompt can change. v1 labels are cached by model and text; current-prompt labels are cached by model, a hash of the `_label_gemini` source, and text.
- The scenario set is small, synthetic, and written by the same person who wrote the rules, so it cannot show real-world accuracy. It only checks that the pieces fit together and shows which kinds of scam the text-only score misses.
- Results are English only. The product also supports Spanish, which is not measured here.

## Reproduce

From `apps/api`:

```
.venv/bin/python -I eval/fetch_data.py      # only if eval/data/raw is missing
.venv/bin/python eval/run_eval.py           # add --no-gemini to stay offline
.venv/bin/python -m pytest -q tests/test_eval_smoke.py
```
