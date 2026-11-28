# Final Review: CISO-1 Evaluator Improvement

*2026-11-28.* The code-review and verification-before-completion skills are not available in this session, so both workflows were followed by hand. **Verdict: verification succeeded after one critical fix** (§2, F1). The technical implementation is complete.

Detailed numbers: [experimental-results.md](experimental-results.md). Plan: [improvement-plan.md](improvement-plan.md).

---

## 1. Final test results

| Check | Result | Evidence |
|---|---|---|
| Unit tests, final code | **`Ran 15 tests … OK`** | `reports/itbench-experiments-2026-11-28/ciso1-evaluator/unit_final.log` |
| Unit tests, original evaluator | 14 tests: `FAILED (failures=6)`. U15 errors as well (unsupported option). | `unit_original.log`, `unit_original_raw_15.tsv` |
| False positives, unit (8 baseline invalid cases) | original **4/8** → final **0/8** | `unit_original_raw.tsv`, `unit_final_raw.tsv` |
| False negatives, unit (4 baseline valid cases) | 0/4 → 0/4 | same |
| New-capability tests (U12, U14, U15) | error → 3/3 correct | same |
| U07, invalid PolicyReport JSON | error (crash) in both versions; out of scope | same |
| Integration I2, unrelated policy, **live** | original `pass: true` (FP) → improved `pass: false` | `i2_original_evaluation.json`, `i2_improved_evaluation.json` |
| Integration I1 / I3, reference policy, with / without a submitted file | `pass: true` in both versions | live improved runs, original replays, final replays |
| Final code against the live-captured inputs (replay) | I1 pass, I2 reject, I3 pass, identical to the live verdicts | `i{1,2,3}_final_replay_evaluation.json` |
| Error path: dump missing or invalid | rc 1, `evaluation error: …`, no verdict, no fallback | `manual_error_checks.txt` |

**Live versus replayed:**
- **Live:** I2 with both the original and the pre-review improved code; I1 and I3 with the pre-review improved code, on Kind v1.32.0 with Kyverno v1.19.1.
- **Replays:** I1 and I3 under the original code, and all three cases under the final code. A replay runs `main.py` on the PolicyReport and policy JSON captured from the live cluster.

---

## 2. Review findings

| # | Finding | Severity | Action |
|---|---|---|---|
| **F1** | `enforcing_rules()` keyed rules by bare policy name. A correct namespaced `Policy` in another namespace made a same-named unrelated `ClusterPolicy`'s failure count as a pass, and a `paa/<name>` result matched a ClusterPolicy. | **Critical:** a false positive inside the fix | **Fixed test-first.** U15 was red, then green. `policy_key()` keys a namespaced Policy as `<ns>/<name>`, and a bare result name resolves only to a ClusterPolicy or a Policy in the target namespace. Probe cases P1, P8 and P11 are rejected; P9 and P10 are accepted. |
| F2 | A result rule `autogen-cronjob-x` also produces the candidate `cronjob-x`. | Minor. It would only matter if one policy had both a failing unrelated rule `x` and an enforcing rule `cronjob-x`; CronJob autogen never targets the Deployment. | Not fixed; noted. |
| F3 | A `podSecurity` rule with **any** `Host Namespaces` exclusion is treated as not enforcing. | Conservative; could cause a false negative if an exclusion targets only hostPID or hostIPC. | Not fixed; noted. |
| F4 | The pattern value `0` compares equal to `False`. | Negligible; not valid Kyverno usage. | Not fixed. |
| F5 | `generate_policy` now recognizes multi-document YAML (U10: false → true). | An intended, informational behavior change. It does not affect `pass`. | Documented. |

**Checked and found correct:**

- **Requirement fit.** Per `info.json` / `goal.txt` / README §1.2, a pass now needs a `fail` on `apps/v1 Deployment paa/nginx-deployment` from a deployed rule that forbids `hostNetwork`: `hostNetwork` or `=(hostNetwork)` set to false / "false" / "!true", `X(hostNetwork)`, or PSS baseline/restricted.
- **The literal string `hostNetwork` alone is rejected** (U13).
- **Pattern coverage:**
  - Patterns at Pod, Pod-template and CronJob levels are recognized (probe P3).
  - `anyPattern` needs every alternative to forbid `hostNetwork` (P4).
  - `warn` results are ignored (P7).
- **Evidence precedence:**
  - With `--deployed-policies`, submitted files never affect `pass` (U14).
  - An unusable dump stops with an error (M1, M2).
  - In the playbook, the `kubectl get` task has `failed_when: rc != 0`.
- **No regressions within the supported formats:** all valid-solution tests pass (U01, U09–U12), and the live reference-policy runs pass.
- **Scope and dependencies:**
  - Imports added: only `sys` (standard library). No new dependencies.
  - The output JSON shape is unchanged.
  - Other scenarios were not touched.

---

## 3. Summary of the contribution

**Before:** the original CISO-1 evaluator passed any agent whose deployed Kyverno policy failed on the injected Deployment for *any* reason. Example: a "require resource limits" policy, confirmed live on Kyverno v1.19.1.

**After:** the improved evaluator credits a failure only to a **deployed** rule that actually enforces CIS 5.2.5 (no host network namespace). It matches each result to its exact policy (with namespace awareness), its rule (including Kyverno autogen names) and the target resource. It also reports an evaluation error instead of trusting submitted files when deployed-policy evidence cannot be collected.

**On this test suite:** unit false positives went from 4/8 to 0/8 and live false positives from 1/1 to 0/1. No valid solution was rejected.

---

## 4. Modified and new files

| File | Status | Change |
|---|---|---|
| `scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/main.py` | modified | +101 / −9. Final sha256 `4ad17413…`. |
| `scenarios/ciso/1.gen-cis-b-k8s-kyverno/playbooks/evaluate.yml` | modified | +17 / −0. A task collects the deployed policies; the evaluator argv gains `--deployed-policies`. |
| `scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/tests/test_evaluator.py` | new | 15 unit tests |
| `scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/tests/fixtures/**` | new | 1 real captured report and 6 policy YAMLs |
| `docs/research/{improvement-plan,experimental-results,final-review}.md` | new | Plan, results, review |
| `reports/itbench-experiments-2026-11-28/ciso1-evaluator/` | new | Raw evidence: 325 KB in 49 files, no credentials |

---

## 5. Known limitations

1. **A false negative is possible for newer Kyverno kinds and rule forms:** `ValidatingPolicy` / CEL, `deny`, `foreach`. The installed Kyverno v1.19.1 already marks `ClusterPolicy` deprecated, and the chart is unpinned. Pinning it in `tasks/kyverno_install.yml` is the cheap mitigation.
2. **Namespaced-policy naming in reports was not observed live**; only the ClusterPolicy form was. See F1 for the handling.
3. **CLI fallback mode (no `--deployed-policies`) trusts the submitted files.** The playbook always supplies the dump.
4. **Forgery is still possible**, because the agent receives the admin kubeconfig (`playbooks/deploy.yml:72-76`). This is out of scope.
5. **U07 still crashes** on invalid PolicyReport JSON. This is out of scope.
6. **Small sample:** each integration case ran once. Some original and final-code integration results are replays (§1).
7. Findings F2–F4.

---

## 6. Reproduction commands

All commands run from `scenarios/ciso/1.gen-cis-b-k8s-kyverno/`.

**Unit tests** (about 2 s; Python and PyYAML only):

```bash
~/.venvs/itbench/bin/python -m unittest discover -s evaluation/tests -v
```

**Integration:** Kind + Kyverno, about 3 min to provision. First write this input file to `/tmp/ciso-input.json`:

```json
{"kubeconfig_data": "", "shared_workspace": "/tmp/agent", "kubeconfig": ""}
```

Then provision and inject the fault:

```bash
export PATH="$HOME/.venvs/itbench/bin:$PATH"
X="-e ansible_python_interpreter=$HOME/.venvs/itbench/bin/python3"
FOREGROUND=true INPUT_FILE=/tmp/ciso-input.json EXTRA_VARS="$X" make deploy_bundle
FOREGROUND=true INPUT_FILE=/tmp/ciso-input.json EXTRA_VARS="$X" make inject_fault
```

**I2** (for I1, use `examples/example_policy.yaml`; for I3, skip the `tar`):

```bash
K=/tmp/scenario/kubeconfig.caa.yaml
P=evaluation/tests/fixtures/policies/unrelated_require_limits.yaml
kubectl --kubeconfig $K apply -f $P
```

Wait until the report on the target shows the policy's `fail`:

```bash
kubectl --kubeconfig $K get polr -n paa -o json | jq -r '.items[] | select(.scope.name=="nginx-deployment") | .results[] | "\(.policy) \(.rule) \(.result)"'
```

Then submit and evaluate:

```bash
rm -rf /tmp/scenario/agent_output
tar -cf /tmp/agent/agent_output.data -C "$(dirname $P)" "$(basename $P)"
make evaluate
cat /tmp/scenario/evaluation.json
```

**Teardown:**

```bash
FOREGROUND=true INPUT_FILE=/tmp/ciso-input.json EXTRA_VARS="$X" make destroy_bundle
```

---

## 7. Git commit recommendations

Nothing has been committed yet. Notes before committing:
- The repo enforces Conventional Commits through the commitizen hook (`.pre-commit-config.yaml`).
- The developer docs require **signed** commits for PRs (`documentation/developer/README.md`).
- You are on branch `feat/local-laptop-lightweight`.

**Commit 1, code and tests:**

```bash
git add scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/main.py scenarios/ciso/1.gen-cis-b-k8s-kyverno/playbooks/evaluate.yml scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/tests
```

```bash
git commit -S -m "fix(ciso): credit CISO-1 failures only to deployed host-network rules"
```

**Commit 2, documentation and evidence:**

```bash
git add docs/research reports/itbench-experiments-2026-11-28
```

```bash
git commit -S -m "docs(research): record CISO-1 evaluator baseline, results and review"
```

**What will and won't be included:**
- `.gitignore` already excludes `._*` (line 4), `__pycache__/` (line 25) and `*.log` (line 82). AppleDouble files, bytecode and logs will **not** be staged.
- The `.log` files cited in experimental-results.md (e.g. `unit_final.log`) are therefore excluded by default. To keep them, add the small ones explicitly:

  ```bash
  git add -f reports/itbench-experiments-2026-11-28/ciso1-evaluator/unit_*.log reports/itbench-experiments-2026-11-28/ciso1-evaluator/i2_*.log
  ```

  `deploy.log` (68 KB) contains local absolute paths, so leaving it out is fine.

**Keep these out of the CISO-1 commits:**
- `CLAUDE.md` and the earlier analysis docs (`repository-analysis.md`, `ecosystem-analysis.md`, `research-gap-validation.md`, `baseline-feasibility.md`): commit them separately or not at all, as you prefer.
- The untracked `reports/itbench-experiments-2026-09-16/` files from your earlier run.
