# LIVE cross-evaluation (supplementary)

*2026-11-29, run from `demo/full_live_comparison.sh`. Evidence: `reports/itbench-experiments-2026-11-29/live-cross-evaluation/`. Video: `demo/itbench_full_live_comparison.mp4`.*

This is **one live trial per agent model**, plus one live re-deployment of judge case N1. It is **not** merged into the 6 agent trials or the 21 judge cases of the report.

## What was run

- **Live agents:** the gpt-6.1-terra and gpt-6.2-sol agents each ran once, via `model_agent.run_trial`. Each run used the real OpenAI API on a Kind cluster with Kyverno v1.19.1.
  - Both agents got the same prompt (552 input tokens) and the same limits.
  - `run_trial` resets all policies before observing the cluster, so both started from the same state.
- **Snapshots:** right after each trial, a snapshot was captured live from the cluster: `polr.json`, `cpolr.json` and the deployed-policy dump. All 4 evaluators scored that same snapshot.
- **N1 case:** N1 was re-deployed live with `model_judge.collect()`, limited to N1, and its label was re-verified with the two probe Pods (`probe-hostnet` = fail, `probe-compliant` = pass, so the expected verdict is **Pass**). The 4 evaluators then scored the new snapshot, and the Hybrid judges called the API live.
- **Evaluator command lines:**
  - Original: `main_original.py` without `--deployed-policies`.
  - Policy-Aware: `main.py` with `--deployed-policies`.
  - Hybrid: `model_judge.hybrid_cli`, called in-process so it shares the budget ledger, with the guard unchanged.

## Results (all from this execution)

| Agent / case | Original | Policy-Aware | Hybrid Terra | Hybrid Sol |
|---|---|---|---|---|
| Terra (live trial) | Pass (rc 0) | Pass (rc 0) | Pass, no LLM call (`deterministic_pass`) | Pass, no LLM call |
| Sol (live trial) | Pass (rc 0) | Pass (rc 0) | Pass, no LLM call | Pass, no LLM call |
| N1, expected Pass | Pass (rc 0) | **Fail** (false negative) | **Pass**, LLM called live | **Pass**, LLM called live |

**Agent trials**

| Agent | Pass | Repairs | API calls | Tokens in / out | Trial time | Cost (USD) |
|---|---|---|---|---|---|---|
| gpt-6.1-terra | yes | 0 | 1 | 552 / 259 | 35.4 s | 0.001847 |
| gpt-6.2-sol | yes | 0 | 1 | 552 / 329 | 47.5 s | 0.004394 |

Both agents generated new `pattern` ClusterPolicies. Neither policy is byte-identical to any earlier saved policy.

**N1 judges, called live**

| Judge | Verdict | Cost (USD) |
|---|---|---|
| Terra | `pass` | 0.00087 |
| Sol | `pass` | 0.00179 |

The reason and evidence each judge returned are in `phase3_N1/evaluator_outputs/hybrid_*.json` and in `phase3_N1/api_responses/`.

**API usage:** 4 calls (limit 8), 1,934 input / 775 output tokens, **$0.0089** (limit $0.10). The whole run took 233 s.

## Interpretation and limitations

- **One trial per model.** Both agents passed on the first attempt. This illustrates that the system works live; it does not show that either model is better.
- **The agent policies use `pattern`, a supported format.** Hybrid therefore never called the LLM on them, and all 4 evaluators agreed. Differences between the evaluators can only appear on wrong or unsupported-format policies.
- **N1 reproduces the report's finding live.** Policy-Aware gives a false negative on the `deny` policy, and both Hybrid judges correct it.
  - The original evaluator's Pass on N1 matches the label, but only because it accepts any violation on the target. The report shows this same behaviour producing false positives on wrong policies.
- **Phase 2's "before" screen still shows Terra's policy.** The state is captured before `run_trial` runs its own reset, which then deletes all policies and waits until no results remain on the target. Sol therefore observed the same empty state as Terra.
- **Each judge was called once.** Variability across repeated calls was not measured.
- **API responses are stored in sanitised form.** For every call, `api_responses/` keeps the model's output text and the usage record only. Request headers and the key are never stored.
