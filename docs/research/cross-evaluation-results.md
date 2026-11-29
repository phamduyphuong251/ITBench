# Cross-evaluation: one LIVE demo trial (supplementary control)

*2026-11-29. This is an **offline replay** of a **single** gpt-6.2-sol trial from the LIVE demo (`demo/itbench_live_demo.mp4`, take 2). It is **not** one of the 6 agent trials in the report, and it adds no new agent run.*

- No API call, no Kubernetes, and no code change.
- Evidence: `reports/itbench-experiments-2026-11-29/cross-eval-live-sol/`.

## Why only one trial

The 6 report trials cannot be replayed. Their saved data lacks the full PolicyReports (`-polr`/`-cpolr`) and the deployed-policy dump. Only a 4-field `target_results` per trial was kept.

## Provenance of the inputs

The inputs were copied from `/tmp/scenario/` and checked to come from LIVE take 2:

| Input | Evidence that it belongs to take 2 |
|---|---|
| `agent_output/policy.yaml` | It is byte-identical to `demo/live_run/agent_policies/gpt-6.2-sol_t1_a0.yaml` (SHA-256 `5886a53f…`). It was written at 20:58:03, which is within the take-2 run (20:57:14–21:00:31). |
| `polr.json` | Written at 20:58:37 by the same `make evaluate`. It contains 30 reports, all from `disallow-host-network`, and carries take 2's unique message "…is prohibited. Omit spec.hostNetwork…". The target `Deployment paa/nginx-deployment` has result `fail`, rule `autogen-disallow-host-network`. |
| `kyverno-policies.json` (deployed-policy dump) | Written at 20:58:39. It holds one ClusterPolicy, `disallow-host-network`, created at 13:58:03Z (20:58:03 local). |
| `cpolr.json` | The file's mtime is 20:02 because Ansible `copy` did not rewrite unchanged content. `live_evaluate.log` confirms the source: "Gather Cluster Policy Reports" ran in this run, and "Write the output to a file" reported `ok`. The content is an empty list, so the cluster had no ClusterPolicyReports. |
| `live_policy_aware_evaluation.json` | This is the Policy-Aware verdict recorded during the LIVE run (`pass: true`). |

## Commands

The exact commands are in `commands.log`. Each evaluator received only the options it supports:

- **Original** (`main_original.py`, the saved evidence copy): `-polr -cpolr --api-version --kind --namespace --name --agent-output -o`. It has no `--deployed-policies` option.
- **Policy-Aware** (`evaluation/main.py`): the same options plus `--deployed-policies`.
- **Hybrid** (`experiments/model_judge.py`): the same options as Policy-Aware, with `HYBRID_JUDGE_MODEL=none` and `OPENAI_API_KEY` unset.

## Results

| Evaluator | Mode | rc | Verdict |
|---|---|---|---|
| Policy-Aware (recorded during LIVE run) | LIVE | 0 | **Pass** |
| Original | offline replay | 0 | **Pass** |
| Policy-Aware | offline replay | 0 | **Pass** (matches the LIVE verdict) |
| Hybrid, judge off | offline replay | 0 | **Pass** (`category: deterministic_pass`, LLM not reached) |

All four verdicts agree. The policy uses `pattern`, which the deterministic evaluator supports. Hybrid therefore never needs the LLM, and the judge-off result is what Hybrid with either judge model would return.

## Limitations

- **One trial only.** The policy is correct and uses a supported format, so this replay cannot show any difference between the evaluators. Their differences appear only on wrong or unsupported-format policies, which are covered by the 21-case comparison in the report.
- **Replay reproduces, it does not re-observe.** The replay reads the PolicyReports captured during the live run. It does not observe the cluster again.
- **Not part of the report.** This result is not merged into the report's 6-trial or 21-case figures.
