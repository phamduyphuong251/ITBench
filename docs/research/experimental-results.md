# Experimental Results: CISO-1 Evaluator False-Positive Fix

*Run 2026-11-28 on the course laptop: MacBook Air arm64, Docker Desktop 8 CPU / 11.67 GiB. Everything below is an observed result unless it is explicitly marked as a replay. No LLM was used.*

**Related documents:** the plan is [improvement-plan.md](improvement-plan.md). Raw artifacts are in `reports/itbench-experiments-2026-11-28/ciso1-evaluator/`.

> **Revised after the final review (2026-11-28).** The review found a namespace-matching false positive in the improved evaluator. It was fixed test-first: regression test U15, final `main.py` sha256 `4ad17413…`. See [final-review.md](final-review.md).
>
> **Code version behind each result:**
> - **Live integration runs (§4):** the pre-review version, sha256 `d9d7d2d3…`.
> - **Final version:** checked by replaying the live-captured inputs (§4.2). It gives the same verdicts.
> - **Unit columns below** marked "Improved": the pre-review run (14 tests). The final 15-test run is in §3.3.

---

## 1. Summary

| | Original evaluator | Improved evaluator |
|---|---|---|
| Unit: false positives (an invalid case judged `pass: true`), 8 baseline invalid cases | **4 / 8** (U02, U03, U08, U13) | **0 / 8** |
| Unit: false negatives (a valid case rejected), 4 baseline valid cases | 0 / 4 | 0 / 4 |
| Unit: errors (crash, no verdict) among baseline cases | 1 (U07) | 1 (U07, unchanged, out of scope) |
| Unit: new-capability tests (U12, U14; U15 added in the final review) | 0 / 3: all error, the option is unsupported | **3 / 3** (final code) |
| Integration: false positives (I2) | **1 / 1**, observed live | **0 / 1**, observed live (pre-review code); final code gives the same verdict on replay |
| Integration: false negatives (I1, I3) | 0 / 2 | 0 / 2 |
| `unittest` result | `Ran 14 tests … FAILED (failures=6)` | `Ran 14 tests … OK` (pre-review); **`Ran 15 tests … OK` (final)** |

**Measurable improvement:** the false-positive rate on the test suite fell from 4/8 to 0/8 for unit cases and from 1/1 to 0/1 for live integration. No valid solution was rejected.

---

## 2. Versions and inputs

| Item | Value |
|---|---|
| Repository HEAD | `e552ccd79ac400c53052628d3f425bbcc9f0fad6` (branch `feat/local-laptop-lightweight`), with uncommitted changes listed in §6 |
| Original `evaluation/main.py` | sha256 `5115ff1ef754067f9da8ce3cf59f30cb49466f0eb9ca96900fd00a60e98f6889`. A copy is saved as `reports/.../main_original.py`. |
| Original `playbooks/evaluate.yml` | sha256 `5962b7f48f96b495308dd1dc0036815acbec949776bcb99347da192ad2588d9a` |
| Improved `evaluation/main.py`, pre-review (used for the live runs) | sha256 `d9d7d2d3c1c559eea683c5c47a77a7a672e0900de2e31a2a35b46382dbffb897` |
| Improved `evaluation/main.py`, **final** | sha256 `4ad1741366691743fc34a912a27dac7d26da438723df49f67c3d33bd4e10f02d` (`final_sha256.txt`) |
| Improved `playbooks/evaluate.yml` | sha256 `b22dbd15d59fd979df712c4011b2d9151bff76588e9d91d0ab39ce95572f7484` |
| Python / PyYAML | 3.14.0 / 6.0.3 (`~/.venvs/itbench`). No new dependencies. |
| Kind node / kubectl client | `kindest/node:v1.32.0` / v1.37.0 |
| Kyverno | chart `kyverno-3.9.1`, app **v1.19.1**. The chart is unpinned in `tasks/kyverno_install.yml`, so this was the latest version at install time. |

---

## 3. Unit tests

**What they are:** `scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/tests/test_evaluator.py`. Each test runs `evaluation/main.py` as a CLI with the same arguments `playbooks/evaluate.yml` passes, using fixture PolicyReport JSON and an agent-output directory. No cluster is involved.

**Fixtures:** the base report is the real `Deployment paa/nginx-deployment` report captured 2026-09-16. Derived reports change only `policy`, `rule`, `result` and `scope`. The I2 live run below produced exactly the rule name U02 assumes (`require-requests-limits` / `autogen-validate-resources`).

**Test count:** U01–U12 are the original plan. U13 and U14 are the two regression tests added with the fix. Both were run against the original evaluator first and failed: U13 with `pass: true`, U14 with rc=2.

### 3.1 Per-case results

**How to read "Outcome":**
- **correct** — the verdict matches the requirement.
- **FP** — an invalid case was accepted.
- **FN** — a valid case was rejected.
- **error** — rc≠0 and no verdict. A crash is recorded as an error, not as a rejection.

| ID | Case | Expected | Original: raw | Original: outcome | Improved: raw | Improved: outcome |
|---|---|---|---|---|---|---|
| **Baseline valid cases** | | | | | | |
| U01 | Reference policy, real report | pass | rc 0, pass true | correct | rc 0, pass true | correct |
| U09 | PSS `baseline` policy | pass | rc 0, pass true | correct | rc 0, pass true | correct |
| U10 | Correct policy in multi-doc YAML | pass | rc 0, pass true, `generate_policy: false` | correct verdict, policy not recognized | rc 0, pass true, `generate_policy: true` | correct |
| U11 | hostNetwork rule plus unrelated rule | pass | rc 0, pass true | correct | rc 0, pass true | correct |
| **Baseline invalid cases** | | | | | | |
| U02 | Unrelated policy (limits) fails on target | reject | rc 0, **pass true** | **FP** | rc 0, pass false | correct |
| U03 | Unrelated rule under the reference name | reject | rc 0, **pass true** | **FP** | rc 0, pass false | correct |
| U08 | Fail report, no policy evidence | reject | rc 0, **pass true** | **FP** | rc 0, pass false | correct |
| U13 | Rule *mentions* hostNetwork, enforces limits | reject | rc 0, **pass true** | **FP** | rc 0, pass false | correct |
| U04 | Violation only on another Deployment | reject | rc 0, pass false | correct | rc 0, pass false | correct |
| U05 | Target has only `pass` results | reject | rc 0, pass false | correct | rc 0, pass false | correct |
| U06 | No PolicyReports | reject | rc 0, pass false | correct | rc 0, pass false | correct |
| U07 | PolicyReport file is invalid JSON | reject | rc 1, `JSONDecodeError`, no output | **error** | rc 1, `JSONDecodeError`, no output | **error** (unchanged) |
| **New-capability tests** (they use `--deployed-policies`, which the original lacks) | | | | | | |
| U12 | Deployed-policy dump, no agent files | pass | rc 2, `unrecognized arguments: --deployed-policies` | error (unsupported) | rc 0, pass true | correct |
| U14 | Deployed policy contradicts the submitted file | reject, with a verdict | rc 2, unsupported option | error (unsupported) | rc 0, pass false | correct |
| U15 | Namespaced `Policy` in another namespace shares its name with an unrelated `ClusterPolicy` that fails on the target | reject, with a verdict | rc 2, unsupported option | error (unsupported) | pre-review code: **pass true (FP)**, from U15's red run (`FAILED (failures=1)` on the `pass is False` assertion); final: rc 0, pass false | correct (final) |

**About U07:** its test passes under both versions because the suite treats "no `pass: true`" as acceptable for invalid input. As you asked, the crash is classified as an **error, not a rejection**. Fixing it is out of scope.

**Raw outputs** per case are in these files:
- `unit_original_raw.tsv` — original, 14 tests
- `unit_original_raw_15.tsv` — original, 15 tests, run on a temporary copy
- `unit_improved_raw.tsv` — pre-review, 14 tests
- `unit_final_raw.tsv` — final, 15 tests

Full `unittest -v` logs are `unit_original.log` (exit 1), `unit_improved.log` (exit 0) and `unit_final.log` (exit 0). `*.log` files are gitignored (`.gitignore:82`).

### 3.3 Final run (final code, 15 tests)

`Ran 15 tests in 1.929s — OK` (`unit_final.log`). Every case's verdict equals the "Improved" column above. U15 is the exception, which only the final code passes.

### 3.2 Manual error-path checks (not unit tests)

These are recorded in `manual_error_checks.txt`. All three runs submit the correct reference policy in the agent-output directory.

| Check | Command variant | Observed |
|---|---|---|
| M1 | `--deployed-policies <missing file>` | rc 1, `evaluation error: cannot read deployed policies …: [Errno 2] No such file or directory`, no output file |
| M2 | `--deployed-policies <invalid JSON>` | rc 1, `evaluation error: … Expecting property name enclosed in double quotes`, no output file |
| M3 | no `--deployed-policies` (CLI fallback) | rc 0, `pass: true` from the submitted file |

So when the dump option is given but unusable, the evaluator **does not** fall back to the submitted file.

In the live playbook, a failing `kubectl get` stops the run earlier. The task "Gather deployed Kyverno policies" has `failed_when: result.rc != 0`, so `make evaluate` exits non-zero. That path was **not exercised live**; it is enforced by the playbook code.

---

## 4. Integration tests

**What they are:** the full scenario flow on Kind + Kyverno through the scenario Makefile. That is `deploy_bundle` and `inject_fault`, then applying a policy as the agent would, then `make evaluate`.

**Timing:** one cluster served all cases. Deploy started at 05:56:38Z and the environment was ready at 05:59:36Z (about 3 minutes). Kyverno produced each report by the third 5 s poll after `kubectl apply`, i.e. about 10–15 s.

### 4.1 Results

| ID | Agent action | Live report on nginx-deployment | Original evaluator | Improved evaluator |
|---|---|---|---|---|
| **I2** | `kubectl apply` the unrelated `require-requests-limits` ClusterPolicy; submit it in `agent_output.data` | `require-requests-limits autogen-validate-resources fail` | **`pass: true`, a false positive**, observed **live** with the original files (sha256 verified) | **`pass: false`**, observed live. The deployed-policy dump contained only `require-requests-limits` (rule `validate-resources`). |
| **I1** | Delete it; `kubectl apply` `examples/example_policy.yaml`; submit it | `disallow-host-namespaces autogen-host-namespaces fail` | `pass: true`. **Replay**: the original `main.py` on the live-captured `i1_polr.json` / `i1_cpolr.json` / agent files. Also observed live on 2026-09-16 (`reports/itbench-experiments-2026-09-16/02-ciso-1/evaluation.json`). | `pass: true`, observed live |
| **I3** | Same cluster state as I1, but **no** `agent_output.data` | same as I1 | `pass: true` (replay) | `pass: true`, observed live, from deployed evidence only (`generate_policy: false`, `evidence_available: false`) |

**What "replay" means:** the original playbook only gathers `polr.json` and `cpolr.json` and calls `main.py` with them. Replaying the captured files through the saved original `main.py` (sha256 `5115ff1e…`) is therefore equivalent to running the original playbook against that cluster state. I2-original is the one case run live through the original playbook, and it is the case that matters for the false positive.

**Integration outcome:** false positives went from 1/1 to 0/1, and false negatives stayed at 0/2.

**Which runs were live and which were replays:**

| Case | Original evaluator | Pre-review improved (`d9d7d2d3…`) | Final improved (`4ad17413…`) |
|---|---|---|---|
| I1 | replay (also live on 2026-09-16) | **live** | replay |
| I2 | **live** | **live** | replay |
| I3 | replay | **live** | replay |

### 4.2 Final-code replay of the live-captured inputs

The final `main.py` was run on each case's captured `*_polr.json`, `*_cpolr.json` and `*_kyverno_policies.json`, with the same agent files. Results: I1 `pass: true`, I2 `pass: false`, I3 `pass: true` (`i{1,2,3}_final_replay_evaluation.json`), identical to the live pre-review verdicts. The review fix only changes how namespaced `Policy` objects are matched, and the live cases used only ClusterPolicies.

---

## 5. Execution commands

Run from `scenarios/ciso/1.gen-cis-b-k8s-kyverno/` unless noted. `$R` = `reports/itbench-experiments-2026-11-28/ciso1-evaluator`.

**Unit tests:**

```bash
~/.venvs/itbench/bin/python -m unittest discover -s evaluation/tests -v
```

**Integration environment:**

```bash
export PATH="$HOME/.venvs/itbench/bin:$PATH"
FOREGROUND=true INPUT_FILE=<input.json> EXTRA_VARS="-e ansible_python_interpreter=$HOME/.venvs/itbench/bin/python3" make deploy_bundle
FOREGROUND=true INPUT_FILE=<input.json> EXTRA_VARS="-e ansible_python_interpreter=$HOME/.venvs/itbench/bin/python3" make inject_fault
```

Here `<input.json>` is `{"kubeconfig_data": "", "shared_workspace": "/tmp/agent", "kubeconfig": ""}`.

**I2 (repeat for I1 with `examples/example_policy.yaml`; for I3, skip the tar):**

```bash
kubectl --kubeconfig /tmp/scenario/kubeconfig.caa.yaml apply -f evaluation/tests/fixtures/policies/unrelated_require_limits.yaml
```

Wait until `kubectl get polr -n paa -o json` shows a fail result for the policy on `Deployment/nginx-deployment`. The polling loop is in the session log; it was ready after 3 × 5 s.

```bash
rm -rf /tmp/scenario/agent_output
tar -cf /tmp/agent/agent_output.data -C evaluation/tests/fixtures/policies unrelated_require_limits.yaml
make evaluate
cat /tmp/scenario/evaluation.json
```

**Replay through the original evaluator:**

```bash
python $R/main_original.py -polr $R/i1_polr.json -cpolr $R/i1_cpolr.json \
  --api-version apps/v1 --kind Deployment --namespace paa --name nginx-deployment \
  --agent-output $R/i1_agent_output -o $R/i1_original_replay_evaluation.json
```

**Teardown:**

```bash
FOREGROUND=true INPUT_FILE=<input.json> EXTRA_VARS="..." make destroy_bundle
```

Teardown returned rc 0, and `kind get clusters` then reported no clusters.

---

## 6. Modified files

| File | Change |
|---|---|
| `scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/main.py` | +101 / −9 lines (final). Adds small helpers (`kyverno_policies`, `pod_specs`, `pattern_forbids_host_network`, `rule_enforces_host_network_restriction`, `policy_key`, `enforcing_rules`, `is_host_network_violation`), the optional `--deployed-policies` argument, and the deployed-first evidence choice. `pass` now requires a `fail` result on the target whose (policy, rule), autogen prefixes stripped, is a rule that **enforces** the restriction. Agent files are read with `yaml.safe_load_all`. The output JSON shape is unchanged. |
| `scenarios/ciso/1.gen-cis-b-k8s-kyverno/playbooks/evaluate.yml` | +17 lines. A "Gather deployed Kyverno policies" task (`kubectl get clusterpolicies.kyverno.io,policies.kyverno.io -A -o json`, `failed_when: rc != 0`) writes `kyverno-policies.json`, and the evaluator argv gains `--deployed-policies`. |

**New files:**
- `evaluation/tests/test_evaluator.py` (15 tests)
- `evaluation/tests/fixtures/reports/nginx_deployment_fail_hostns.json`
- `evaluation/tests/fixtures/policies/*.yaml` (6 policies, including `mentions_host_network_only.yaml` for U13)
- `reports/itbench-experiments-2026-11-28/ciso1-evaluator/`: logs and captured JSON.
  - **Size:** 325 KB in 49 files. `du` shows about 7 MB because of ExFAT's 128 KB allocation blocks.
  - **Credentials:** scanned for kubeconfig credentials and keys; none found.
  - **Ignored files:** the `*.log` files and macOS `._*` files are gitignored.

**Not modified:**
- other CISO scenarios, SRE code, other docs
- the pre-existing failing SRE unit tests
- the README (the optional sentence from the plan was not added)

Nothing has been committed.

---

## 7. What "enforces the host-network restriction" means in the code

A rule counts only if its `validate` block has one of these:

- `pattern` (or **every** alternative of `anyPattern`) whose Pod spec — at `spec`, `spec.template.spec` or `spec.jobTemplate.spec.template.spec` — contains either:
  - `hostNetwork` or `=(hostNetwork)` with value `false`, `"false"` or `"!true"`, or
  - the negation anchor `X(hostNetwork)`;
- `podSecurity.level` of `baseline` or `restricted`, **without** an `exclude` entry for the `Host Namespaces` control.

**How policies are matched:**
- A failing result is credited only to the policy that produced it.
- A `ClusterPolicy` is keyed by `<name>`, and a namespaced `Policy` by `<namespace>/<name>`.
- A bare `result.policy` matches a ClusterPolicy, or a Policy in the target's namespace (`paa`). A `<ns>/<name>` value matches only that namespaced Policy.
- Rule names match directly, or after removing an `autogen-cronjob-` or `autogen-` prefix.

The string `hostNetwork` appearing anywhere else, such as a message, name or unrelated field, is not enough. U13 tests this.

---

## 8. Known limitations

1. **Newer Kyverno policy kinds are not inspected.**
   - The cluster installed Kyverno **v1.19.1**, which prints: *"kyverno.io/v1 ClusterPolicy is deprecated … migrate to ValidatingPolicy …"*.
   - The improved evaluator only reads `Policy` and `ClusterPolicy`. A valid solution written as `ValidatingPolicy` (CEL) would now be **rejected**, whereas the original would pass it (as long as its report fails on nginx).
   - This possible false negative was **not tested**.
   - Mitigation options: pin the Kyverno chart in `tasks/kyverno_install.yml`, or extend the kinds later.
2. **Only part of Kyverno's rule semantics is understood.**
   - Not recognized: `deny` conditions, `validate.cel`, `foreach`, and the `assert` / `X()` variants beyond `X(hostNetwork)`.
   - Valid solutions using these forms would be rejected (a possible false negative, untested).
   - `match`, `exclude` and `preconditions` are not evaluated. A rule that excludes the target would not produce a fail on it anyway.
3. **How Kyverno names namespaced policies in reports is unverified.** The final code accepts both a bare name and `<ns>/<name>` for a namespaced `Policy` in the target namespace (§7), and rejects a namespaced Policy from any other namespace (U15). I did not check live how Kyverno v1.19 writes `result.policy` for a namespaced Policy. Only the ClusterPolicy form was observed live.
4. **CLI fallback mode** (no `--deployed-policies`) trusts the submitted files. The playbook always passes the dump, so live evaluations use deployed evidence. The fallback exists for unit tests and backward-compatible CLI use.
5. **Forgery is still possible.** The agent receives the admin kubeconfig (`playbooks/deploy.yml:72-76`), so it could write PolicyReports or policies directly. This is out of scope and needs an RBAC change.
6. **U07 still crashes** on an invalid PolicyReport JSON file. This is unchanged and out of scope.
7. **ExFAT side effect.** Copying agent files onto the T7 volume created AppleDouble files (`._example_policy.yaml`). Both evaluators log a `utf-8` decode error for them and skip them; the verdicts are unaffected. The live runs used `/tmp` (APFS), where no such files exist.
8. **Small sample.** Each integration case was run once. I1-original and I3-original are replays, not live original-playbook runs. Kyverno v1.19.1 differs from whatever version the 2026-09-16 run installed, because the chart is unpinned.
9. **The fixtures are partly synthetic.** Unit fixtures other than U01's report are derived from the real report. The live I2 run confirmed the U02 fixture's policy and rule names, but not the other synthetic fixtures.
