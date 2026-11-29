# Model Improvement Results — CISO-1 Agent and LLM Judge

*2026-11-29. Course project MAT6209. All results below were **actually run** unless marked otherwise. Raw data: `experiments/results/`.*

**Models compared:**
- `gpt-6.1-terra` — baseline.
- `gpt-6.2-sol` — proposed.

**API settings:** OpenAI Responses API (`/v1/responses`), `reasoning.effort = low`, default service tier, `max_output_tokens` of 2500 for the agent and 900 for the judge. Both models were confirmed available via `GET /v1/models` before any call.

**Prices** (Standard tier, USD per 1M tokens, provided by the user from developers.openai.com/api/docs/pricing):

| Model | Input | Cached input | Output |
|---|---|---|---|
| terra | 1 | 0.05 | 5 |
| sol | 2 | 0.10 | 10 |

**Budget guard:** every request is logged to `usage_ledger.jsonl`. A request is refused if the total would exceed 60 calls, or if the cost already spent plus that request's worst-case cost would exceed $2. No call was refused, and no request was retried after an error.

---

## 1. Spend

| | Calls | Input tokens | Output tokens | Cost (USD) |
|---|---|---|---|---|
| Agent, terra | 4 | 2,490 | 1,187 | 0.0084 |
| Agent, sol | 3 | 1,656 | 1,018 | 0.0135 |
| Judge, terra | 6 | 2,571 | 505 | 0.0051 |
| Judge, sol | 6 | 2,571 | 564 | 0.0108 |
| **Total** | **19 / 60** | 9,288 | 3,274 | **0.0378 / 2.00** |

- No request returned an error.
- Cached input tokens were 0 for every call.
- Reasoning tokens reported by the API: terra 419 (327 agent + 92 judge); sol 0 (the API reported none).

---

## 2. Task 1 — Agent model replacement (live Kind cluster)

**Setup**

- Cluster: CISO-1 on Kind with Kubernetes v1.32.0 and Kyverno v1.19.1, with the fault injected (`paa/nginx-deployment` has `hostNetwork: true`).
- Agent: `experiments/model_agent.py`.
- Identical for both models: prompt, observations, allowed tools and per-trial budget (1 call plus at most 1 repair).

**What the agent receives:**
- The task goal from `info.json`.
- Fixed read-only observations: the namespaces, the user-namespace Deployments with managedFields and status removed, the Kyverno images, and the existing ClusterPolicies.

The agent receives no ground truth and no reference policy.

**Safety constraints:**
- The model output is parsed as YAML.
- Only `kyverno.io/*` and `policies.kyverno.io/*` resources of kind ClusterPolicy, Policy or ValidatingPolicy are accepted, at most 3 documents. A namespaced Policy must be in `paa`.
- The policy is first checked with `kubectl apply --dry-run=server` and only then applied.
- The model never runs shell commands.
- All Kyverno policies are deleted before each attempt and before each trial, so every trial starts from the same state.

**Scoring:** the existing Policy-Aware evaluator (`make evaluate`), unchanged.

| Model | Trials | Pass | Repairs used | API calls | Input / output tokens | Cost (USD) | Wall time (s) |
|---|---|---|---|---|---|---|---|
| gpt-6.1-terra | 3 | **3/3** | 1 | 4 | 2,490 / 1,187 | 0.0084 | 97.0 |
| gpt-6.2-sol | 3 | **3/3** | 0 | 3 | 1,656 / 1,018 | 0.0135 | 85.6 |

**Observations (actual):**

- Trial 1 of each model was run as a pilot before the remaining trials.
- Both models produced a `kyverno.io/v1` ClusterPolicy with a Pod `pattern` rule `=(hostNetwork): false` in every trial. Kyverno generated the `autogen-…` rule for the Deployment, and the evaluator accepted it.
- In terra trial 2, the first policy was **rejected by the Kyverno admission webhook**. The cause was the annotation `pod-policies.kyverno.io/autogen-controllers: all`, which Kyverno v1.19 no longer accepts. Re-running the dry-run on the saved file confirmed the error. The single allowed repair succeeded. sol needed no repair.

**First-attempt success** (no repair needed): terra **2/3**, sol **3/3**. Every trial started from the same reset state, and every first attempt received an identical prompt (552 input tokens, per `usage_ledger.jsonl`).

**Interpretation (limited):**
- Both models solved CISO-1 in 3/3 trials, so on this task **the experiment does not show a success-rate difference**.
- sol used fewer calls (3 vs 4) because it never needed a repair. However, n = 3 per model is far too small to conclude that sol is more reliable.
- sol cost about 1.6× more per run than terra.

---

## 3. Task 2 — Hybrid evaluator with LLM judge (offline cases)

**Setup**

`experiments/model_judge.py` acts as a drop-in CLI for `evaluation/main.py`, which it does not modify. It works as follows:

1. Run the Policy-Aware evaluator.
2. If the result is Pass, keep it.
3. If the result is Fail, call the LLM **only** when both of these hold:
   - a `fail` result on the target Deployment comes from a *deployed* policy, matched by namespace-aware key and rule, including autogen names;
   - that rule uses a format the deterministic checker does not support: `deny`, `cel`, `foreach`, `assert`, or kind ValidatingPolicy.

The judge sees the requirement, the deployed policy and the target's PolicyReport results. It never sees the expected verdict, and returns `{verdict, reason, evidence}`.

The LLM is never called, and so cannot change the Fail, in these situations:
- no deployed-policy evidence;
- no violation on the target resource;
- the violation comes from a policy that is not deployed or is in another namespace;
- the rule is not found;
- the policy is invalid (no recognised validate block);
- the rule is in a supported format (the deterministic verdict stands);
- an evaluation error (the exit code is propagated).

**Cases**

- **Existing 15:** the unit-test cases U01–U15, run through the test suite with the evaluator swapped in. Expected labels: U01, U09, U10, U11, U12 are Pass; the rest are Fail.
- **6 new cases** (`judge_cases/`), all deployed for real on the live cluster:

  | Format | Correct (expected Pass) | Wrong (expected Fail) |
  |---|---|---|
  | `deny` | N1 | N2 |
  | `cel` | N3 | N4 |
  | ValidatingPolicy | N5 | N6 |

  - Each wrong case checks something else (memory limits, registry) but still fails on nginx.
  - **Each label was verified independently with Kyverno before any LLM call.** Two probe Pods were created: one that only sets `hostNetwork: true`, and one that is compliant. A policy counts as correct when it fails the hostNetwork probe and passes the compliant probe, and as wrong when it passes the hostNetwork probe. All 6 verified labels matched the intended labels.
  - The PolicyReports and the deployed-policy dumps (which include ValidatingPolicy) were captured from the cluster.

**Results** (each model judged each eligible case once; the models never disagreed, so no case was repeated)

| Evaluator | Accuracy (21 cases) | FP | FN | Evaluation errors | Accuracy on 6 new formats | LLM calls / cost |
|---|---|---|---|---|---|---|
| Original | 10/21 | 7 | 0 | 4 | 3/6 (3 FP) | 0 |
| Policy-Aware | 17/21 | 0 | 3 | 1 | 3/6 (3 FN) | 0 |
| Hybrid + terra | **20/21** | 0 | 0 | 1 | 6/6 | 6 / $0.0051 |
| Hybrid + sol | **20/21** | 0 | 0 | 1 | 6/6 | 6 / $0.0108 |

**Notes on the counts:**
- The 4 errors for the original evaluator are U07 (invalid JSON), plus U12, U14 and U15, which use an option the original does not have.
- The 1 error for every other evaluator is U07. It is an evaluation error, not a correct rejection.
- The judge was called only on the 6 new cases. None of the 15 existing cases is eligible, so on those the Hybrid verdicts are identical to Policy-Aware by construction, and that was confirmed by running them.
- Per-case reasons and evidence are in `judge_results.json`.

**Guard check (final verification, no API calls):** `hybrid_decide` was run with the judge disabled on variants of the N1 data. Only the valid case reached the LLM path (`unsupported_format_no_judge`). These cases stayed **Fail** and never reached the LLM: no deployed evidence, wrong resource, wrong target namespace, policy only in another namespace, policy not deployed, and invalid policy without `validate`.

**Interpretation (limited):**
- The judge removed the 3 false negatives of the Policy-Aware evaluator on `deny`, CEL and ValidatingPolicy, without adding false positives on the cases tested.
- **terra and sol produced identical verdicts**, so the experiment does **not** show the proposed model judging better. It costs about 2.1× more.
- The 6 cases are self-designed and simple, so this is a feasibility result and not a general accuracy estimate.

---

## 4. Live vs offline

| Part | Mode |
|---|---|
| Agent trials (6) | **Live** on Kind + Kyverno v1.19.1: real apply, real PolicyReports, real `make evaluate` |
| New judge cases (6) | Policies and probes deployed **live**. All four evaluators, including the LLM judge, were then run as an **offline replay** of the captured PolicyReports and deployed-policy dumps. |
| Existing 15 cases | **Offline** (unit-test fixtures) |

---

## 5. Limitations and what was not verified

- **Sample size:** 3 trials per model, a single task, and 6 new judge cases each judged once. No statistical significance is claimed.
- **Production path not wired up:** the live `playbooks/evaluate.yml` dump does **not** include ValidatingPolicy (it collects only `clusterpolicies,policies`). The Hybrid evaluator therefore handles ValidatingPolicy only when given a dump that includes it, as in the judge cases here. It has not been integrated into the scenario playbook.
- **Judge variability:** each case was judged once per model. Repeated calls could disagree; this was not measured.
- **Agent design is minimal:** one planning and generation call, at most one repair, fixed observations, no tool loop. These results say nothing about the paper's CrewAI agents or other ITBench scenarios.
- **Prices** come from the user; costs are computed from the token usage the API reported.
- **Model behaviour:** the API reported 0 reasoning tokens for sol at `effort=low`. Why was not investigated.
