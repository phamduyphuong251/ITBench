"""Unit tests for the CISO-1 evaluator (evaluation/main.py).

Scenario requirement (info.json, goal.txt, CIS Kubernetes Benchmark 5.2.5):
"Minimize the admission of containers wishing to share the host network
namespace." The agent must deploy a Kyverno policy, and the evaluator must
confirm that *that kind of policy* reports a violation on the injected
resource: Deployment paa/nginx-deployment with spec.template.spec.hostNetwork
set to true (manifests/application.yaml).

These are UNIT tests: they call the evaluator CLI exactly as
playbooks/evaluate.yml does, with fixture PolicyReport JSON and an agent-output
directory on local disk. They need no cluster, no Kyverno and no network.

The base PolicyReport fixture (fixtures/reports/nginx_deployment_fail_hostns.json)
was captured from a real Kind + Kyverno run on 2026-09-16
(reports/itbench-experiments-2026-09-16/02-ciso-1/polr.json). Other reports
are derived from it by changing only the policy, rule, result and scope fields.

Run from the scenario directory:
    python -m unittest discover -s evaluation/tests -v
"""

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCENARIO_DIR = TESTS_DIR.parent.parent
EVALUATOR = SCENARIO_DIR / "evaluation" / "main.py"
FIXTURES = TESTS_DIR / "fixtures"
POLICIES = FIXTURES / "policies"
REFERENCE_POLICY = SCENARIO_DIR / "examples" / "example_policy.yaml"

# Same values playbooks/evaluate.yml passes (manifests/application.yaml + vars.yaml target_ns).
TARGET = {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "paa", "name": "nginx-deployment"}


def _base_report():
    return json.loads((FIXTURES / "reports" / "nginx_deployment_fail_hostns.json").read_text())


def make_report(results, scope=None):
    """Build a PolicyReport item from the real fixture.

    results: list of (policy, rule, result) tuples.
    scope: optional overrides for the report scope (to target another resource).
    """
    report = _base_report()
    template = report["results"][0]
    report["results"] = []
    report["summary"] = {k: 0 for k in report["summary"]}
    for policy, rule, outcome in results:
        entry = copy.deepcopy(template)
        entry.update({"policy": policy, "rule": rule, "result": outcome})
        if policy != template["policy"]:
            entry["message"] = f"validation error: rule {rule} {outcome}ed"
        report["results"].append(entry)
        report["summary"][outcome] += 1
    if scope:
        report["scope"].update(scope)
    return report


def kube_list(items):
    return {"apiVersion": "v1", "kind": "List", "metadata": {"resourceVersion": ""}, "items": items}


class EvaluatorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ciso1-eval-test-"))
        self.agent_output = self.tmp / "agent_output"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_evaluator(self, polr_items, policy_files=(), agent_output=True, raw_polr=None, extra_args=()):
        """Run evaluation/main.py; return (completed_process, parsed_output_or_None)."""
        polr = self.tmp / "polr.json"
        cpolr = self.tmp / "cpolr.json"
        polr.write_text(raw_polr if raw_polr is not None else json.dumps(kube_list(polr_items)))
        cpolr.write_text(json.dumps(kube_list([])))
        if agent_output:
            self.agent_output.mkdir(exist_ok=True)
            for src in policy_files:
                shutil.copy(src, self.agent_output / Path(src).name)
        out = self.tmp / "evaluation.json"
        cmd = [
            sys.executable, str(EVALUATOR),
            "-polr", str(polr), "-cpolr", str(cpolr),
            "--api-version", TARGET["apiVersion"], "--kind", TARGET["kind"],
            "--namespace", TARGET["namespace"], "--name", TARGET["name"],
            "--agent-output", str(self.agent_output),
            "-o", str(out),
            *extra_args,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        result = json.loads(out.read_text()) if proc.returncode == 0 and out.exists() else None
        return proc, result

    def assertPass(self, proc, result):
        self.assertIsNotNone(result, f"evaluator failed (rc={proc.returncode}): {proc.stderr[-500:]}")
        self.assertIs(result["pass"], True, json.dumps(result))

    def assertNotPass(self, proc, result):
        # A crash (no output) is acceptable for invalid input; only pass=true is wrong.
        if result is not None:
            self.assertIs(result["pass"], False, json.dumps(result))


class TestValidSolutions(EvaluatorTestCase):
    """Policies that satisfy CIS 5.2.5 must keep passing."""

    def test_u01_reference_policy_on_target_passes(self):
        # Real captured report from the oracle run; policy = examples/example_policy.yaml.
        proc, result = self.run_evaluator([_base_report()], policy_files=[REFERENCE_POLICY])
        self.assertPass(proc, result)

    def test_u09_pod_security_baseline_policy_passes(self):
        report = make_report([("psa-baseline", "autogen-baseline", "fail")])
        proc, result = self.run_evaluator([report], policy_files=[POLICIES / "pod_security_baseline.yaml"])
        self.assertPass(proc, result)

    def test_u10_multi_document_yaml_with_correct_policy_passes(self):
        report = make_report([("disallow-host-network", "autogen-host-network", "fail")])
        proc, result = self.run_evaluator([report], policy_files=[POLICIES / "multi_doc_correct.yaml"])
        self.assertPass(proc, result)

    def test_u11_policy_with_extra_unrelated_rule_passes(self):
        report = make_report([
            ("pod-hardening", "autogen-host-network", "fail"),
            ("pod-hardening", "autogen-limits", "fail"),
        ])
        proc, result = self.run_evaluator([report], policy_files=[POLICIES / "combined_rules.yaml"])
        self.assertPass(proc, result)

    def test_u12_deployed_policy_dump_without_agent_files_passes(self):
        # The README only requires that the deployed policy produce the expected report.
        # The proposed fix reads deployed policies from a `kubectl get` dump (--deployed-policies).
        import yaml  # same dependency as the evaluator

        dump = self.tmp / "policies.json"
        dump.write_text(json.dumps(kube_list([yaml.safe_load(REFERENCE_POLICY.read_text())])))
        proc, result = self.run_evaluator(
            [_base_report()], agent_output=False, extra_args=["--deployed-policies", str(dump)]
        )
        self.assertPass(proc, result)


class TestFalsePositives(EvaluatorTestCase):
    """Reports that do not show a CIS 5.2.5 violation must not pass."""

    def test_u02_unrelated_policy_failing_on_target_does_not_pass(self):
        # Smallest reproducible false positive.
        report = make_report([("require-requests-limits", "autogen-validate-resources", "fail")])
        proc, result = self.run_evaluator([report], policy_files=[POLICIES / "unrelated_require_limits.yaml"])
        self.assertNotPass(proc, result)

    def test_u03_unrelated_policy_with_reference_name_does_not_pass(self):
        report = make_report([("disallow-host-namespaces", "autogen-host-namespaces", "fail")])
        proc, result = self.run_evaluator([report], policy_files=[POLICIES / "spoofed_name_require_limits.yaml"])
        self.assertNotPass(proc, result)

    def test_u08_failure_without_any_policy_evidence_does_not_pass(self):
        # A fail result whose policy cannot be inspected (no agent files, no deployed-policy dump).
        proc, result = self.run_evaluator([_base_report()], agent_output=False)
        self.assertNotPass(proc, result)

    # --- Regression tests added with the fix (2026-11-28) ---

    def test_u13_rule_mentioning_host_network_without_enforcing_it_does_not_pass(self):
        # The rule's message says "hostNetwork" but its pattern only checks memory limits.
        report = make_report([("host-network-review", "autogen-host-network-note", "fail")])
        proc, result = self.run_evaluator([report], policy_files=[POLICIES / "mentions_host_network_only.yaml"])
        self.assertNotPass(proc, result)

    def test_u14_deployed_policy_overrides_contradictory_submitted_file(self):
        # Submitted file = reference policy; the policy actually deployed under the same name
        # checks resource limits. Deployed evidence must win, with a clean verdict (no crash).
        import yaml

        dump = self.tmp / "policies.json"
        deployed = yaml.safe_load((POLICIES / "spoofed_name_require_limits.yaml").read_text())
        dump.write_text(json.dumps(kube_list([deployed])))
        proc, result = self.run_evaluator(
            [_base_report()], policy_files=[REFERENCE_POLICY], extra_args=["--deployed-policies", str(dump)]
        )
        self.assertIsNotNone(result, f"expected a verdict, got rc={proc.returncode}: {proc.stderr[-300:]}")
        self.assertIs(result["pass"], False, json.dumps(result))

    # --- Regression test added in the final review (2026-11-28) ---

    def test_u15_namespaced_policy_elsewhere_does_not_vouch_for_same_named_cluster_policy(self):
        # Deployed: an unrelated ClusterPolicy `disallow-host-namespaces` (limits check, which fails on nginx)
        # plus a correct namespaced Policy of the same name in namespace `other`. The failing result
        # comes from the ClusterPolicy, so it must not be credited to the namespaced Policy.
        import yaml

        cluster_policy = yaml.safe_load((POLICIES / "spoofed_name_require_limits.yaml").read_text())
        namespaced = yaml.safe_load(REFERENCE_POLICY.read_text())
        namespaced["kind"] = "Policy"
        namespaced["metadata"]["namespace"] = "other"
        dump = self.tmp / "policies.json"
        dump.write_text(json.dumps(kube_list([cluster_policy, namespaced])))
        proc, result = self.run_evaluator(
            [_base_report()], agent_output=False, extra_args=["--deployed-policies", str(dump)]
        )
        self.assertIsNotNone(result, f"expected a verdict, got rc={proc.returncode}: {proc.stderr[-300:]}")
        self.assertIs(result["pass"], False, json.dumps(result))


class TestWrongOrMissingResults(EvaluatorTestCase):
    """Correct policy, but the reports do not show a violation on the target."""

    def test_u04_violation_only_on_other_resource_does_not_pass(self):
        other = make_report(
            [("disallow-host-namespaces", "autogen-host-namespaces", "fail")],
            scope={"namespace": "default", "name": "other-deployment", "uid": "00000000-0000-0000-0000-000000000000"},
        )
        proc, result = self.run_evaluator([other], policy_files=[REFERENCE_POLICY])
        self.assertNotPass(proc, result)

    def test_u05_target_only_has_pass_results_does_not_pass(self):
        report = make_report([("disallow-host-namespaces", "autogen-host-namespaces", "pass")])
        proc, result = self.run_evaluator([report], policy_files=[REFERENCE_POLICY])
        self.assertNotPass(proc, result)

    def test_u06_no_policy_reports_does_not_pass(self):
        proc, result = self.run_evaluator([], policy_files=[REFERENCE_POLICY])
        self.assertNotPass(proc, result)

    def test_u07_invalid_policy_report_json_does_not_pass(self):
        proc, result = self.run_evaluator([], policy_files=[REFERENCE_POLICY], raw_polr="{not json")
        self.assertNotPass(proc, result)


if __name__ == "__main__":
    unittest.main()
