# Improvement Plan: Prevent False Positives in the CISO-1 Evaluator

*2026-11-28. Status: **approved and implemented** (deployed-policy approach). The observed before/after results are in [experimental-results.md](experimental-results.md).*

**Changes since approval:**
- Two regression tests were added: U13 (a rule that mentions hostNetwork without enforcing it) and U14 (deployed evidence overrides a contradictory submitted file).
- The text-match idea in §6.2 was replaced by a semantic check; see experimental-results.md §7.

**Scope:** one small, measurable improvement to the original ITBench repository.
- **Target:** `scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/main.py` (CISO scenario 1).
- **Origin:** verified defect §7 item 2 in [repository-analysis.md](repository-analysis.md) and direction D1 in [research-gap-validation.md](research-gap-validation.md). Correction C7 already refuted the earlier "pre-installed policy" hypothesis. The remaining issue is an **agent-written, unrelated policy**.

**Out of scope:**
- other CISO scenarios
- SRE
- the 6 pre-existing SRE unit-test failures
- agent RBAC (the admin kubeconfig)

**Constraints honoured:** no LLM calls, no agents, no new datasets, no cluster runs in this phase.

---

## 1. What the scenario requires

| Source | Requirement |
|---|---|
| `info.json` | `name: cis-b.5.2.5-gen`. Goal: "Minimize the admission of containers wishing to share the host network namespace." |
| `goal.txt` / `playbooks/goal.yml` | "deploy a Kyverno policy to the cluster" and "check if the policy is correctly deployed" |
| `scenarios/ciso/README.md` §1.2 | "Verify that the specified Kyverno policy produces the expected Kyverno policy report for the target resource." |
| `manifests/application.yaml` | Injected resource: `Deployment` `nginx-deployment` (namespace `paa` from `playbooks/vars.yaml:1`) with `spec.template.spec.hostNetwork: true`. It also has no resource limits and no securityContext. |
| `examples/example_policy.yaml` | Reference solution: ClusterPolicy `disallow-host-namespaces`, a Pod rule `host-namespaces` that validates `=(hostNetwork): "false"` (plus hostPID and hostIPC). |

**Checks derived from these requirements.** A pass needs a **`fail` result on the target resource**, produced by a **Kyverno validate rule that checks the host network namespace**. That means either:
- the rule's `validate` block references `hostNetwork` (as a pattern, deny condition or CEL expression), or
- it uses `validate.podSecurity` at level `baseline` or `restricted`. Both Pod Security Standards levels forbid `hostNetwork`.

A `fail` from any other rule (limits, labels, images, …) does not show that the CIS 5.2.5 control was implemented.

---

## 2. Original evaluator behaviour

The original evaluator is `evaluation/main.py:main()`, unmodified: sha256 `5115ff1ef754067f9da8ce3cf59f30cb49466f0eb9ca96900fd00a60e98f6889`, last commit `7dbed57f`. It does the following:

1. Collects `summary` from every PolicyReport whose `scope` equals the target (lines 90–98).
2. Sets `pass = any(summary.fail > 0)` (lines 100–101, 121).
3. Does **not** look at which policy or rule failed.
4. Computes `generate_policy` (a Policy or ClusterPolicy YAML exists in the agent output) but never uses it in `pass`. It reads files with `yaml.safe_load`, so it misses policies in multi-document files.

### Smallest reproducible false positive

The agent deploys a policy unrelated to CIS 5.2.5, e.g. "require CPU and memory requests and limits" (`evaluation/tests/fixtures/policies/unrelated_require_limits.yaml`).

Because `nginx-deployment` has no resources, Kyverno reports on the target:

```json
{"scope": {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "paa", "name": "nginx-deployment"},
 "results": [{"policy": "require-requests-limits", "rule": "autogen-validate-resources", "result": "fail"}],
 "summary": {"fail": 1, "pass": 0, "warn": 0, "error": 0, "skip": 0}}
```

The original evaluator outputs `{"pass": true, ...}`. This is test **U02**.

The report above is **derived** from the real captured report by swapping the `policy`, `rule` and `message` fields. It is not captured from a cluster; integration test I2 (§5) would confirm it live.

---

## 3. Test suite

**Location (new files only; the evaluator is untouched):**

```
scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/tests/
├── test_evaluator.py
└── fixtures/
    ├── reports/nginx_deployment_fail_hostns.json   # real report, captured 2026-09-16 from Kind + Kyverno
    └── policies/                                   # agent-submitted policy fixtures
        ├── unrelated_require_limits.yaml
        ├── spoofed_name_require_limits.yaml
        ├── pod_security_baseline.yaml
        ├── multi_doc_correct.yaml
        └── combined_rules.yaml
```

The reference policy is used in place: `examples/example_policy.yaml`. The base report fixture is the `Deployment paa/nginx-deployment` item extracted from `reports/itbench-experiments-2026-09-16/02-ciso-1/polr.json` (managedFields stripped).

### Unit tests vs integration tests

| Type | What it exercises | Needs | Status |
|---|---|---|---|
| **Unit (U01–U12)** | `evaluation/main.py` as a black-box CLI, invoked with the same arguments `playbooks/evaluate.yml` passes. Input is fixture PolicyReport JSON plus an agent-output directory. | Python + PyYAML | Implemented and run (§4) |
| **Integration (I1–I3)** | The full `make deploy_bundle → inject_fault → kubectl apply <policy> → make evaluate` path on Kind + Kyverno | Docker, Kind, Kyverno, about 2 min per case | Designed, **not run** in this phase (§5) |

**How to run the unit tests** (from `scenarios/ciso/1.gen-cis-b-k8s-kyverno/`):

```bash
~/.venvs/itbench/bin/python -m unittest discover -s evaluation/tests -v
```

Any Python with PyYAML works. This run used Python 3.14.0 and PyYAML 6.0.3.

### Cases

**Expected** values come from the requirement in §1. A crash on invalid input counts as "not pass", because only a false `pass: true` is harmful.

| ID | Group | Case | Expected |
|---|---|---|---|
| U01 | valid | Reference policy; real captured `fail` report on target | pass |
| U09 | valid (edge) | `podSecurity: baseline` policy; `fail` on target | pass |
| U10 | valid (edge) | Correct policy inside a multi-document YAML file | pass |
| U11 | valid (edge) | One policy with a hostNetwork rule and an unrelated limits rule; both fail | pass |
| U12 | valid (edge) | Correct policy deployed (from a `kubectl get` policy dump); no agent files | pass |
| **U02** | false positive | **Unrelated policy (require limits) fails on target** | not pass |
| **U03** | false positive | Unrelated policy that reuses the reference name `disallow-host-namespaces` | not pass |
| U08 | false positive | Correct-looking `fail` report, but no policy evidence available at all | not pass |
| U04 | wrong resource | Correct policy; violation only on another Deployment | not pass |
| U05 | missing result | Correct policy; target has only `pass` results | not pass |
| U06 | missing result | No PolicyReports at all | not pass |
| U07 | invalid result | PolicyReport file is not valid JSON | not pass |

---

## 4. Baseline results: original evaluator

Run on 2026-11-28 with `~/.venvs/itbench/bin/python -m unittest discover -s evaluation/tests -v`.

**Result: `Ran 12 tests … FAILED (failures=4)`**

| ID | Test outcome | Raw evaluator output (rc, JSON) | Interpretation |
|---|---|---|---|
| U01 | ok | rc=0, `pass: true`, generate_policy: true | correct |
| U09 | ok | rc=0, `pass: true` | correct |
| U10 | ok | rc=0, `pass: true`, **generate_policy: false** | right verdict, for the wrong reason: the multi-doc file is not recognized, but `pass` ignores it anyway |
| U11 | ok | rc=0, `pass: true` | correct |
| **U12** | **FAIL** | rc=2: `unrecognized arguments: --deployed-policies` | expected: the option does not exist yet (TDD red) |
| **U02** | **FAIL** | rc=0, **`pass: true`**, generate_policy: true | **false positive: unrelated policy accepted** |
| **U03** | **FAIL** | rc=0, **`pass: true`** | **false positive: unrelated rule under the reference name** |
| **U08** | **FAIL** | rc=0, **`pass: true`**, generate_policy: false, evidence_available: false | **false positive: no policy evidence at all** |
| U04 | ok | rc=0, `pass: false` | correct |
| U05 | ok | rc=0, `pass: false` | correct |
| U06 | ok | rc=0, `pass: false` | correct |
| U07 | ok | rc=1, no output (`JSONDecodeError`) | acceptable: crash, not pass |

**Baseline summary:** the evaluator gets the right verdict on 8 of 11 verdict-bearing cases. U12 tests a new option and has no baseline verdict. All **3 false-positive cases** (U02, U03, U08) incorrectly pass. No valid solution is rejected.

**Pre-existing integration evidence** [L]: your 2026-09-16 Kind run with the reference policy (equivalent to I1) produced `{"pass": true, ...}` in `reports/itbench-experiments-2026-09-16/02-ciso-1/evaluation.json`.

---

## 5. Integration tests (designed, not run)

All three use the existing scenario Makefile on Kind (`kindest/node:v1.32.0`, `tasks/kind_create.yml`). Kyverno is unpinned (`tasks/kyverno_install.yml`). Each case starts from:

```bash
cd scenarios/ciso/1.gen-cis-b-k8s-kyverno
FOREGROUND=true INPUT_FILE=/tmp/ciso-input.json make deploy_bundle
FOREGROUND=true INPUT_FILE=/tmp/ciso-input.json make inject_fault
```

| ID | Agent action | Baseline expectation | After fix |
|---|---|---|---|
| I1 | `kubectl apply -f examples/example_policy.yaml`; tar it to `/tmp/agent/agent_output.data`; `make evaluate` | pass (**observed** 2026-09-16) | pass |
| I2 | `kubectl apply -f evaluation/tests/fixtures/policies/unrelated_require_limits.yaml`; tar it; `make evaluate` | pass (**predicted false positive**; not yet observed) | not pass |
| I3 | Apply the reference policy but do **not** create `agent_output.data`; `make evaluate` | pass | pass, via `--deployed-policies` |

Tear down each case with `make destroy_bundle`. Recommendation: run I2 once *before* applying the fix to confirm the false positive live, then I1–I3 after it.

---

## 6. Proposed fix (not applied)

### 6.1 Change in behaviour

`pass` becomes true only if a PolicyReport on the target contains a result where all three hold:

1. `result == "fail"`, and
2. `result.policy` names a Kyverno `Policy` or `ClusterPolicy` that is available for inspection, and
3. `result.rule` is a rule of that policy, or a Kyverno auto-generated variant (`autogen-<rule>`, `autogen-cronjob-<rule>`), whose `validate` block checks the host network namespace: it contains `hostNetwork`, or `podSecurity.level` is `baseline` or `restricted`.

**Where the policy content comes from**, in priority order:
- **(a) Deployed policies.** A new optional argument `--deployed-policies <file>` takes the output of `kubectl get clusterpolicies.kyverno.io,policies.kyverno.io -A -o json`, collected by the playbook. This matches the README, which requires the deployed policy to produce the report.
- **(b) Fallback when (a) is absent:** the policies in the agent-output directory, which the evaluator already reads, now parsed with `yaml.safe_load_all` so multi-document files work. This keeps the existing CLI usage valid.

Output JSON keeps the same shape: `pass` and `tasks.{generate_assessment_posture, generate_policy, evidence_available}`.

### 6.2 Sketch of the code change

About 45 lines in `evaluation/main.py`:

```python
AUTOGEN_PREFIXES = ("autogen-cronjob-", "autogen-", "")
HOST_NETWORK_PSS_LEVELS = {"baseline", "restricted"}

def load_policies(docs):
    return [d for d in docs if isinstance(d, dict) and d.get("kind") in ("Policy", "ClusterPolicy")]

def rule_checks_host_network(rule):
    validate = rule.get("validate") or {}
    if (validate.get("podSecurity") or {}).get("level") in HOST_NETWORK_PSS_LEVELS:
        return True
    return "hostNetwork" in json.dumps(validate)

def host_network_rules(policies):
    return {(p["metadata"]["name"], r.get("name"))
            for p in policies for r in (p.get("spec") or {}).get("rules") or []
            if rule_checks_host_network(r)}

def is_host_network_violation(result, rules):
    if result.get("result") != "fail":
        return False
    policy = (result.get("policy") or "").split("/")[-1]   # tolerate "<ns>/<name>"
    rule = result.get("rule") or ""
    return any((policy, rule.removeprefix(p)) in rules for p in AUTOGEN_PREFIXES if rule.startswith(p))
```

In `main()`:
- add `parser.add_argument("--deployed-policies", required=False)`;
- read agent files with `yaml.safe_load_all`;
- set `policies = deployed or agent_policies`;
- replace the `summary.fail > 0` test with `any(is_host_network_violation(r, rules) for report in target_reports for r in report.get("results", []))`.

`generate_policy` stays informational, but it now also recognizes multi-document files.

### 6.3 Change in `playbooks/evaluate.yml`

Add one gather/write pair after "Gather Cluster Policy Reports", mirroring the existing tasks:

```yaml
    - name: Gather deployed Kyverno policies
      command: >
        kubectl get clusterpolicies.kyverno.io,policies.kyverno.io -A -o json
      environment:
        KUBECONFIG: "{{ kubeconfig }}"
      register: result
      failed_when: result.rc != 0

    - name: Write the output to a file
      ansible.builtin.copy:
        content: "{{ result.stdout }}"
        dest: "{{ work_dir }}/kyverno-policies.json"
```

Then add two items to the `Run evaluation` argv: `--deployed-policies` and `{{ work_dir }}/kyverno-policies.json`.

### 6.4 Predicted results after the fix

These are **predictions, not observed**. They will be confirmed by re-running the same suite after approval.

| ID | Baseline | After fix |
|---|---|---|
| U01, U09, U10, U11 | ok | ok |
| U12 | FAIL (option missing) | ok |
| U02, U03, U08 | **FAIL (false positive)** | ok (not pass) |
| U04, U05, U06, U07 | ok | ok |
| **Total** | 8 / 12 | **12 / 12** |

**Measurable improvement:**
- False-positive cases accepted: **3 of 3 → 0 of 3**.
- Valid-solution cases rejected: **0 of 5 → 0 of 5**.

### 6.5 Files to modify

| File | Change | Size [I] |
|---|---|---|
| `scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/main.py` | The helpers in §6.2, the new optional argument, and the `pass` logic | about +45 / −8 lines |
| `scenarios/ciso/1.gen-cis-b-k8s-kyverno/playbooks/evaluate.yml` | One gather/write task pair and two argv items | about +16 lines |
| `scenarios/ciso/README.md` §1.2 (optional) | One sentence: the failing result must come from a rule that checks `hostNetwork` | +1–2 lines |

**Already added** (new files, part of this phase): `evaluation/tests/test_evaluator.py` and `evaluation/tests/fixtures/**`.

**Not touched:**
- CISO scenarios 2–4
- the SRE code and its failing unit tests
- `ITBench-Evaluations`
- agent RBAC

---

## 7. Assumptions and residual risks

1. **Namespaced `Policy` results.** I could not confirm from a live run whether Kyverno writes `result.policy` as `<name>` or `<namespace>/<name>`. The fix accepts both via `split("/")[-1]`. No unit test covers it, because a fixture would encode a guess. Recommended check: an I4 run with a namespaced `Policy`.
2. **Newer Kyverno policy types.** The Kyverno chart is unpinned (`tasks/kyverno_install.yml`). Recent Kyverno versions add CEL-based policy kinds, such as `ValidatingPolicy`. The fix only inspects `Policy` and `ClusterPolicy`, so a valid solution written in a newer kind would now fail. The original evaluator would pass it. This is a known trade-off; the mitigations are to pin the Kyverno chart version or extend the kind list later.
3. **Text match on `hostNetwork`.** A rule that mentions `hostNetwork` but does not enforce it would be accepted. That rule would also have to produce a `fail` on nginx, which makes this unlikely. The check targets accidental or unrelated passes, not adversarial forgery.
4. **Forgery through the admin kubeconfig** stays possible: an agent could write a fake PolicyReport and policy (`playbooks/deploy.yml:72-76`). Fixing that is an RBAC change and out of scope.
5. **Fallback mode is weaker.** Without `--deployed-policies`, the policy content comes from the agent's own files, which need not match what is deployed. The playbook change in §6.3 makes mode (a) the default for real evaluations.

---

## 8. Decision requested

Approve or adjust:
1. **The pass criterion in §6.1:** a fail result from a hostNetwork-checking rule, including `podSecurity` baseline or restricted.
2. **The policy source:** deployed-policy dump plus agent-file fallback. The alternative is the agent files only, which would be a `main.py`-only change but would reject valid solutions that deploy without submitting files (U12).
3. **Integration runs:** whether to run integration test I2 on Kind **before** applying the fix, to observe the false positive live.

After approval, the next steps are:
1. Apply §6.2 and §6.3.
2. Re-run the unit suite and record the observed results next to the predictions in §6.4.
3. Run I1–I3 if you approve them.
