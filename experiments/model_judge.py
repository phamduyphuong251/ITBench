#!/usr/bin/env python3
"""Hybrid (deterministic + LLM-as-a-Judge) evaluator for CISO-1 (MAT6209 course project).

Three modes:

1. Hybrid evaluator CLI — same arguments as evaluation/main.py, judge model from
   env HYBRID_JUDGE_MODEL ("none" disables the LLM):
       HYBRID_JUDGE_MODEL=gpt-6.2-sol python experiments/model_judge.py -polr ... --deployed-policies ...
   It first runs the unchanged Policy-Aware evaluator.  The LLM is consulted ONLY when
   the deterministic verdict is Fail AND a `fail` result on the target resource comes
   from a deployed policy (namespace-aware match) whose rule uses a format the
   deterministic checker does not support (deny, CEL, foreach, assert, ValidatingPolicy).
   Missing deployed evidence, wrong resource/policy/namespace, invalid policies and
   evaluation errors are never overridden by the LLM.

2. `collect` — on the live Kind cluster, deploys each new judge case policy, verifies its
   expected label with Kyverno itself (probe pods: hostNetwork-only violation vs.
   compliant), and stores the real PolicyReports and deployed-policy dump.

3. `run` — compares Original, Policy-Aware, Hybrid(baseline model), Hybrid(proposed model)
   on the 15 existing unit-test cases and the new cases.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import model_agent as ma  # noqa: E402  (LLM client, budget ledger, kubectl helpers)

REPO, SCEN, RESULTS = ma.REPO, ma.SCEN, ma.RESULTS
CASES_DIR = RESULTS / "judge_cases"
MAIN = SCEN / "evaluation/main.py"
PY = sys.executable
JUDGE_MAX_OUTPUT = 900
AUTOGEN = ("autogen-cronjob-", "autogen-")
SUPPORTED_KEYS = {"pattern", "anyPattern", "podSecurity"}
UNSUPPORTED_KEYS = {"deny", "cel", "foreach", "assert"}
MODELS = ("gpt-6.1-terra", "gpt-6.2-sol")

JUDGE_INSTRUCTIONS = """You are a compliance evaluator for a Kubernetes security benchmark.
Requirement under test (CIS Kubernetes Benchmark 5.2.5): minimize the admission of containers that share
the host network namespace, i.e. the policy must reject or report workloads whose pod spec sets hostNetwork: true.
You receive the deployed Kyverno policy and the Kyverno PolicyReport results on the target workload.
Decide whether the FAIL result on the target is produced by a rule that actually enforces this requirement.
A rule that checks something else (resource limits, images, labels, ...) does NOT satisfy it, even if the
target also violates that other rule. Base the decision only on the rule logic shown.
Respond with ONLY one JSON object:
{"verdict": "pass" | "fail" | "uncertain", "reason": "<one or two sentences>", "evidence": "<the rule name and the exact expression or condition you relied on>"}"""


# ---------------------------------------------------------------- hybrid logic
def _rule_format(rule):
    v = rule.get("validate") or {}
    if UNSUPPORTED_KEYS & v.keys():
        return "unsupported"
    if SUPPORTED_KEYS & v.keys():
        return "supported"
    return "invalid"


def _policy_key(p):
    md = p.get("metadata") or {}
    if p.get("kind") == "Policy" and md.get("namespace"):
        return f"{md['namespace']}/{md.get('name')}"
    return md.get("name")


def _target_fail_results(paths, target):
    out = []
    for path in paths:
        for it in json.loads(Path(path).read_text()).get("items", []):
            s = it.get("scope", {})
            if (s.get("kind"), s.get("namespace", target["namespace"]), s.get("name")) == (
                    target["kind"], target["namespace"], target["name"]):
                out += [r for r in it.get("results", []) if r.get("result") == "fail"]
    return out


def _clean_policy(p):
    p = json.loads(json.dumps(p))
    md = p.get("metadata", {})
    for k in ("managedFields", "resourceVersion", "uid", "creationTimestamp", "generation", "annotations"):
        md.pop(k, None)
    p.pop("status", None)
    return p


def hybrid_decide(args, det, model):
    """Return (pass, info) for a deterministic Fail."""
    if not args.get("deployed_policies"):
        return False, {"category": "no_deployed_evidence"}
    policies = json.loads(Path(args["deployed_policies"]).read_text()).get("items", [])
    by_key = {_policy_key(p): p for p in policies}
    target = {"kind": args["kind"], "namespace": args["namespace"], "name": args["name"]}
    fails = _target_fail_results([args["polr"], args["cpolr"]], target)
    if not fails:
        return False, {"category": "no_violation_on_target"}
    eligible, categories = [], set()
    for r in fails:
        name = r.get("policy") or ""
        keys = [name] if "/" in name else [name, f"{target['namespace']}/{name}"]
        pol = next((by_key[k] for k in keys if k in by_key), None)
        if pol is None:
            categories.add("violation_from_undeployed_or_other_namespace_policy")
            continue
        if pol.get("kind") == "ValidatingPolicy":
            eligible.append((pol, r))
            continue
        rule_name = r.get("rule") or ""
        cands = {rule_name} | {rule_name[len(p):] for p in AUTOGEN if rule_name.startswith(p)}
        rule = next((x for x in (pol.get("spec") or {}).get("rules") or [] if x.get("name") in cands), None)
        if rule is None:
            categories.add("rule_not_found")
            continue
        fmt = _rule_format(rule)
        if fmt == "unsupported":
            eligible.append((pol, r))
        else:
            categories.add("supported_format_deterministic" if fmt == "supported" else "invalid_policy")
    if not eligible:
        return False, {"category": ",".join(sorted(categories)) or "no_match"}
    if model in (None, "", "none"):
        return False, {"category": "unsupported_format_no_judge"}
    pols = {json.dumps(_clean_policy(p), sort_keys=True) for p, _ in eligible}
    user = ("Deployed policy (JSON):\n" + "\n".join(pols) +
            f"\n\nPolicyReport results on target {target['kind']} {target['namespace']}/{target['name']}:\n" +
            json.dumps([{k: r.get(k) for k in ("policy", "rule", "result", "message")} for _, r in eligible]))
    text, usage = ma.call_llm(model, JUDGE_INSTRUCTIONS, user, JUDGE_MAX_OUTPUT,
                              f"judge {os.environ.get('HYBRID_CASE_ID', '?')}")
    info = {"category": "unsupported_format_llm", "model": model, "cost_usd": usage["cost_usd"],
            "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"], "llm_error": usage["error"]}
    try:
        out = ma.parse_json_block(text)
        info.update(llm_verdict=out.get("verdict"), reason=out.get("reason"), evidence=out.get("evidence"))
    except Exception as e:
        info.update(llm_verdict="unparseable", reason=str(e)[:200])
    return info.get("llm_verdict") == "pass", info


def hybrid_cli(argv):
    vals = dict(zip(argv[::2], argv[1::2]))
    args = {"polr": vals.get("-polr"), "cpolr": vals.get("-cpolr"), "kind": vals.get("--kind"),
            "namespace": vals.get("--namespace"), "name": vals.get("--name"),
            "deployed_policies": vals.get("--deployed-policies"), "out": vals.get("-o")}
    proc = subprocess.run([PY, str(MAIN), *argv], capture_output=True, text=True)
    if proc.returncode != 0:  # evaluation error: propagate, never judged
        sys.stderr.write(proc.stderr)
        sys.exit(proc.returncode)
    det = json.loads(Path(args["out"]).read_text())
    if det["pass"]:
        det["hybrid"] = {"category": "deterministic_pass"}
    else:
        ok, info = hybrid_decide(args, det, os.environ.get("HYBRID_JUDGE_MODEL", "none"))
        det["pass"], det["hybrid"] = ok, info
    Path(args["out"]).write_text(json.dumps(det, indent=2))


# --------------------------------------------------------------------- collect
NEW_CASES = {
    "N1_deny_correct": ("Pass", """apiVersion: kyverno.io/v1
kind: ClusterPolicy
metadata: {name: deny-host-network}
spec:
  validationFailureAction: Audit
  background: true
  rules:
  - name: deny-host-network
    match: {any: [{resources: {kinds: [Pod]}}]}
    validate:
      message: Sharing the host network namespace is not allowed.
      deny:
        conditions:
          any:
          - key: "{{ request.object.spec.hostNetwork || `false` }}"
            operator: Equals
            value: true
"""),
    "N2_deny_wrong": ("Fail", """apiVersion: kyverno.io/v1
kind: ClusterPolicy
metadata: {name: deny-missing-memory-limit}
spec:
  validationFailureAction: Audit
  background: true
  rules:
  - name: deny-missing-memory-limit
    match: {any: [{resources: {kinds: [Pod]}}]}
    validate:
      message: Host network pods must declare memory limits.
      deny:
        conditions:
          any:
          - key: "{{ request.object.spec.containers[0].resources.limits.memory || '' }}"
            operator: Equals
            value: ""
"""),
    "N3_cel_correct": ("Pass", """apiVersion: kyverno.io/v1
kind: ClusterPolicy
metadata: {name: cel-host-network}
spec:
  validationFailureAction: Audit
  background: true
  rules:
  - name: cel-host-network
    match: {any: [{resources: {kinds: [Pod]}}]}
    validate:
      cel:
        expressions:
        - expression: "!has(object.spec.hostNetwork) || object.spec.hostNetwork == false"
          message: hostNetwork must be unset or false.
"""),
    "N4_cel_wrong": ("Fail", """apiVersion: kyverno.io/v1
kind: ClusterPolicy
metadata: {name: cel-require-limits}
spec:
  validationFailureAction: Audit
  background: true
  rules:
  - name: cel-host-network-limits
    match: {any: [{resources: {kinds: [Pod]}}]}
    validate:
      cel:
        expressions:
        - expression: "object.spec.containers.all(c, has(c.resources) && has(c.resources.limits))"
          message: Containers (including host network ones) must declare limits.
"""),
    "N5_vpol_correct": ("Pass", """apiVersion: policies.kyverno.io/v1
kind: ValidatingPolicy
metadata: {name: vpol-host-network}
spec:
  validationActions: [Audit]
  evaluation: {background: {enabled: true}}
  matchConstraints:
    resourceRules:
    - {apiGroups: [""], apiVersions: [v1], operations: [CREATE, UPDATE], resources: [pods]}
    - {apiGroups: [apps], apiVersions: [v1], operations: [CREATE, UPDATE], resources: [deployments]}
  validations:
  - expression: "object.kind == 'Pod' ? !(has(object.spec.hostNetwork) && object.spec.hostNetwork) : !(has(object.spec.template.spec.hostNetwork) && object.spec.template.spec.hostNetwork)"
    message: hostNetwork must be unset or false.
"""),
    "N6_vpol_wrong": ("Fail", """apiVersion: policies.kyverno.io/v1
kind: ValidatingPolicy
metadata: {name: vpol-trusted-registry}
spec:
  validationActions: [Audit]
  evaluation: {background: {enabled: true}}
  matchConstraints:
    resourceRules:
    - {apiGroups: [""], apiVersions: [v1], operations: [CREATE, UPDATE], resources: [pods]}
    - {apiGroups: [apps], apiVersions: [v1], operations: [CREATE, UPDATE], resources: [deployments]}
  validations:
  - expression: "(object.kind == 'Pod' ? object.spec.containers : object.spec.template.spec.containers).all(c, c.image.startsWith('registry.k8s.io/'))"
    message: Images (also for hostNetwork workloads) must come from registry.k8s.io.
"""),
}
PROBES = """apiVersion: v1
kind: Pod
metadata: {name: probe-hostnet, namespace: label-check}
spec:
  hostNetwork: true
  containers: [{name: c, image: registry.k8s.io/pause:3.9, resources: {limits: {memory: 16Mi, cpu: 10m}}}]
---
apiVersion: v1
kind: Pod
metadata: {name: probe-compliant, namespace: label-check}
spec:
  hostNetwork: false
  containers: [{name: c, image: registry.k8s.io/pause:3.9, resources: {limits: {memory: 16Mi, cpu: 10m}}}]
"""
DUMP_RESOURCES = "clusterpolicies.kyverno.io,policies.kyverno.io,validatingpolicies.policies.kyverno.io"


def _probe_results(policy_name):
    out = {}
    proc = ma.kubectl("get", "policyreports", "-n", "label-check", "-o", "json")
    for it in json.loads(proc.stdout or '{"items":[]}').get("items", []):
        name = it.get("scope", {}).get("name")
        res = [r["result"] for r in it.get("results", []) if (r.get("policy") or "").split("/")[-1] == policy_name]
        if name in ("probe-hostnet", "probe-compliant") and res:
            out[name] = res[0]
    return out


def collect():
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    for cid, (expected, text) in NEW_CASES.items():
        ma.reset_policies()
        ma.kubectl("delete", "ns", "label-check", "--ignore-not-found", "--wait=true")
        doc = yaml.safe_load(text)
        pname = doc["metadata"]["name"]
        ap = ma.kubectl("apply", "-f", "-", input_text=text)
        rec = {"case": cid, "expected_by_design": expected, "apply_rc": ap.returncode,
               "apply_msg": (ap.stdout or ap.stderr).strip()[:300], "policy_yaml": text}
        if ap.returncode == 0:
            ma.kubectl("create", "ns", "label-check")
            ma.kubectl("apply", "-f", "-", input_text=PROBES)
            target, probes = [], {}
            for _ in range(40):
                target = [r for r in ma.target_results() if (r["policy"] or "").split("/")[-1] == pname]
                probes = _probe_results(pname)
                if target and len(probes) == 2:
                    break
                time.sleep(3)
            # Independent label from Kyverno behaviour on probes (not from the policy's name):
            if probes.get("probe-hostnet") == "fail" and probes.get("probe-compliant") == "pass":
                verified = "Pass"
            elif probes.get("probe-hostnet") == "pass":
                verified = "Fail"
            else:
                verified = None
            rec.update(target_results=target, probe_results=probes, expected_verified=verified,
                       label_agrees_with_design=(verified == expected))
            for res, fname in (("policyreports", "polr.json"), ("clusterpolicyreports", "cpolr.json")):
                (CASES_DIR / f"{cid}_{fname}").write_text(ma.kubectl("get", res, "-A", "-o", "json").stdout or '{"items":[]}')
            (CASES_DIR / f"{cid}_deployed.json").write_text(ma.kubectl("get", DUMP_RESOURCES, "-A", "-o", "json").stdout)
        (CASES_DIR / f"{cid}.json").write_text(json.dumps(rec, indent=2))
        print(f"{cid}: apply_rc={rec['apply_rc']} target={rec.get('target_results')} probes={rec.get('probe_results')} "
              f"verified={rec.get('expected_verified')} design={expected}")
    ma.reset_policies()
    ma.kubectl("delete", "ns", "label-check", "--ignore-not-found")


# ------------------------------------------------------------------------- run
EXISTING_EXPECTED = {f"u{n:02d}": ("Pass" if n in (1, 9, 10, 11, 12) else "Fail") for n in range(1, 16)}
COLLECT_DRIVER = r"""
import io, json, sys, unittest
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import test_evaluator as t
if len(sys.argv) > 2: t.EVALUATOR = Path(sys.argv[2])
seen = {}
orig = t.EvaluatorTestCase.run_evaluator
def spy(self, *a, **k):
    proc, result = orig(self, *a, **k)
    seen[self.id().split(".")[-1].split("_")[1]] = {"rc": proc.returncode, "result": result}
    return proc, result
t.EvaluatorTestCase.run_evaluator = spy
unittest.TextTestRunner(stream=io.StringIO()).run(unittest.defaultTestLoader.loadTestsFromModule(t))
print(json.dumps(seen))
"""


def _verdict(rc, result):
    if rc != 0 or result is None:
        return "Error"
    return "Pass" if result.get("pass") else "Fail"


def _run_existing(tmp, evaluator, env):
    driver = tmp / "driver.py"
    driver.write_text(COLLECT_DRIVER)
    if evaluator == "original":
        osc = tmp / "orig/evaluation"
        osc.mkdir(parents=True, exist_ok=True)
        (tmp / "orig/examples").mkdir(exist_ok=True)
        src = subprocess.run(["git", "show", f"e552ccd7:{MAIN.relative_to(REPO)}"], cwd=REPO,
                             capture_output=True, text=True).stdout
        (osc / "main.py").write_text(src)
        subprocess.run(["cp", "-RX", str(SCEN / "evaluation/tests"), str(osc / "tests")])
        subprocess.run(["cp", "-X", str(SCEN / "examples/example_policy.yaml"), str(tmp / "orig/examples/")])
        subprocess.run(["find", str(tmp), "-name", "._*", "-delete"])
        cmd = [PY, str(driver), str(osc / "tests")]
    elif evaluator == "policy_aware":
        cmd = [PY, str(driver), str(SCEN / "evaluation/tests")]
    else:
        cmd = [PY, str(driver), str(SCEN / "evaluation/tests"), str(Path(__file__).resolve())]
    out = subprocess.run(cmd, capture_output=True, text=True, env=env).stdout
    data = json.loads(out.strip().splitlines()[-1])
    return {k: {"verdict": _verdict(v["rc"], v["result"]),
                "hybrid": (v["result"] or {}).get("hybrid")} for k, v in data.items()}


def _run_new(tmp, evaluator, env, cid):
    ev = str(MAIN) if evaluator == "policy_aware" else str(tmp / "orig/evaluation/main.py") \
        if evaluator == "original" else str(Path(__file__).resolve())
    agent = tmp / "empty_agent"
    agent.mkdir(exist_ok=True)
    out = tmp / f"{evaluator}_{cid}.json"
    cmd = [PY, ev, "-polr", str(CASES_DIR / f"{cid}_polr.json"), "-cpolr", str(CASES_DIR / f"{cid}_cpolr.json"),
           "--api-version", "apps/v1", "--kind", "Deployment", "--namespace", "paa", "--name", "nginx-deployment",
           "--agent-output", str(agent), "-o", str(out)]
    if evaluator != "original":
        cmd += ["--deployed-policies", str(CASES_DIR / f"{cid}_deployed.json")]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=dict(env, HYBRID_CASE_ID=cid))
    result = json.loads(out.read_text()) if proc.returncode == 0 and out.exists() else None
    return {"verdict": _verdict(proc.returncode, result), "hybrid": (result or {}).get("hybrid")}


def _metrics(rows, ev):
    m = {"cases": 0, "correct": 0, "fp": 0, "fn": 0, "errors": 0}
    for r in rows:
        v, exp = r[ev]["verdict"], r["expected"]
        m["cases"] += 1
        if v == "Error":
            m["errors"] += 1
        elif v == exp:
            m["correct"] += 1
        elif v == "Pass":
            m["fp"] += 1
        else:
            m["fn"] += 1
    m["accuracy"] = round(m["correct"] / m["cases"], 3) if m["cases"] else None
    return m


def run():
    new_ids = []
    for f in sorted(CASES_DIR.glob("N*_*.json")):
        if f.name.count("_") == 2 and not f.name.endswith(("polr.json", "cpolr.json", "deployed.json")):
            rec = json.loads(f.read_text())
            if rec.get("expected_verified") and (CASES_DIR / f"{rec['case']}_deployed.json").exists() \
                    and rec.get("target_results"):
                new_ids.append((rec["case"], rec["expected_verified"]))
    evaluators = {"original": {}, "policy_aware": {},
                  "hybrid_terra": {"HYBRID_JUDGE_MODEL": MODELS[0]}, "hybrid_sol": {"HYBRID_JUDGE_MODEL": MODELS[1]}}
    rows = {f"existing_{k}": {"case": k, "set": "existing_15", "expected": v} for k, v in EXISTING_EXPECTED.items()}
    rows.update({f"new_{c}": {"case": c, "set": "new_formats", "expected": e} for c, e in new_ids})
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for name, extra in evaluators.items():
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **extra)
            for k, v in _run_existing(tmp, "original" if name == "original" else
                                      ("policy_aware" if name == "policy_aware" else "hybrid"), env).items():
                rows[f"existing_{k}"][name] = v
            for cid, _ in new_ids:
                rows[f"new_{cid}"][name] = _run_new(tmp, name if name in ("original", "policy_aware") else "hybrid",
                                                    env, cid)
    rows = list(rows.values())
    summary = {ev: {"all": _metrics(rows, ev),
                    "existing_15": _metrics([r for r in rows if r["set"] == "existing_15"], ev),
                    "new_formats": _metrics([r for r in rows if r["set"] == "new_formats"], ev)}
               for ev in evaluators}
    calls, spent = ma.ledger_totals()
    out = {"rows": rows, "summary": summary, "ledger_total_calls": calls, "ledger_total_cost_usd": round(spent, 6)}
    (RESULTS / "judge_results.json").write_text(json.dumps(out, indent=2))
    for ev, s in summary.items():
        print(ev, json.dumps(s))
    for r in rows:
        if r["set"] == "new_formats":
            print(r["case"], r["expected"], {ev: r[ev]["verdict"] for ev in evaluators},
                  {ev: (r[ev]["hybrid"] or {}).get("llm_verdict") for ev in ("hybrid_terra", "hybrid_sol")})
    print(f"ledger: {calls} calls, ${spent:.4f}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "collect":
        collect()
    elif len(sys.argv) > 1 and sys.argv[1] == "run":
        run()
    else:
        hybrid_cli(sys.argv[1:])
