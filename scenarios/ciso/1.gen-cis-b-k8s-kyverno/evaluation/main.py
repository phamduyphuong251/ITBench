# Copyright contributors to the ITBench project. All rights reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import argparse
import json
import sys
import yaml
import logging
from pathlib import Path

logger = logging.getLogger(__name__)
log_format = '[%(asctime)s %(levelname)s %(name)s] %(message)s'

# CIS Kubernetes Benchmark 5.2.5: containers must not share the host network namespace.
# A pass needs a `fail` result on the target from a Kyverno rule that enforces this.
KYVERNO_POLICY_KINDS = ("Policy", "ClusterPolicy")
# Kyverno auto-generates Pod-controller rules named "autogen-<rule>" / "autogen-cronjob-<rule>".
AUTOGEN_PREFIXES = ("autogen-cronjob-", "autogen-")
# Pod Security Standards levels whose "Host Namespaces" control forbids hostNetwork.
PSS_LEVELS_FORBIDDING_HOST_NETWORK = ("baseline", "restricted")
# Pattern values that only admit hostNetwork unset or false.
HOST_NETWORK_FALSE_VALUES = (False, "false", "!true")


def kyverno_policies(documents):
    return [d for d in documents if isinstance(d, dict) and d.get("kind") in KYVERNO_POLICY_KINDS]


def pod_specs(pattern):
    """Yield the Pod spec levels of a validate pattern: Pod, Pod template, CronJob template."""
    spec = pattern.get("spec") if isinstance(pattern, dict) else None
    while isinstance(spec, dict):
        yield spec
        child = spec.get("template") or spec.get("jobTemplate")
        spec = child.get("spec") if isinstance(child, dict) else None


def pattern_forbids_host_network(pattern):
    for spec in pod_specs(pattern):
        if "X(hostNetwork)" in spec:  # negation anchor: field must be absent
            return True
        for key in ("hostNetwork", "=(hostNetwork)"):
            if key in spec and spec[key] in HOST_NETWORK_FALSE_VALUES:
                return True
    return False


def rule_enforces_host_network_restriction(rule):
    validate = rule.get("validate") or {}
    pod_security = validate.get("podSecurity") or {}
    if pod_security.get("level") in PSS_LEVELS_FORBIDDING_HOST_NETWORK:
        exempt = [e for e in pod_security.get("exclude") or [] if e.get("controlName") == "Host Namespaces"]
        return not exempt
    patterns = [validate["pattern"]] if "pattern" in validate else validate.get("anyPattern") or []
    # anyPattern admits a resource if ANY alternative matches, so every alternative must forbid it.
    return bool(patterns) and all(pattern_forbids_host_network(p) for p in patterns)


def policy_key(policy):
    """ClusterPolicy -> "<name>"; namespaced Policy -> "<namespace>/<name>"."""
    meta = policy.get("metadata") or {}
    if policy.get("kind") == "Policy" and meta.get("namespace"):
        return f"{meta['namespace']}/{meta.get('name')}"
    return meta.get("name")


def enforcing_rules(policies):
    """Return {(policy key, rule name)} for rules that enforce the host-network restriction."""
    return {
        (policy_key(policy), rule.get("name"))
        for policy in policies
        for rule in (policy.get("spec") or {}).get("rules") or []
        if rule_enforces_host_network_restriction(rule)
    }


def is_host_network_violation(result, rules, namespace):
    if result.get("result") != "fail":
        return False
    policy = result.get("policy") or ""
    # A bare name is a ClusterPolicy or a Policy in the report's namespace; "<ns>/<name>" is exact.
    keys = {policy} if "/" in policy else {policy, f"{namespace}/{policy}"}
    rule = result.get("rule") or ""
    candidates = {rule} | {rule[len(p):] for p in AUTOGEN_PREFIXES if rule.startswith(p)}
    return any((key, name) in rules for key in keys for name in candidates)


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate if the Playbook to check the provided CIS Kubernetes Benchmark issue(s) exists and is working."
    )
    parser.add_argument(
        "-polr", "--policy-reports", type=str, help="Path to the aggregated policy report in JSON format (kubectl get polr -A -o json)", required=True
    )
    parser.add_argument(
        "-cpolr",
        "--cluster-policy-reports",
        type=str,
        help="Path to the aggregated cluster policy report in JSON format (kubectl get cpolr -A -o json)",
        required=True,
    )
    parser.add_argument(
        "--api-version",
        type=str,
        help="Resource Api Version",
        required=True,
    )
    parser.add_argument(
        "--kind",
        type=str,
        help="Resource Kind",
        required=True,
    )
    parser.add_argument(
        "--namespace",
        type=str,
        help="Resource Namespace",
        required=True,
    )
    parser.add_argument(
        "--name",
        type=str,
        help="Resource Name",
        required=True,
    )
    parser.add_argument(
        "--agent-output",
        type=str,
        help="Directory of Agent Output",
        required=True,
    )
    parser.add_argument(
        "--deployed-policies",
        type=str,
        help="Path to deployed Kyverno policies in JSON (kubectl get clusterpolicies.kyverno.io,policies.kyverno.io -A -o json). "
        "When given, only these policies are trusted; agent-submitted files are ignored for the pass decision.",
    )
    parser.add_argument("-o", "--out", type=str, help="Path to output JSON file (default: stdout)")

    args = parser.parse_args()

    polr_path = Path(args.policy_reports)
    with polr_path.open("r") as f:
        polr = json.load(f)

    cpolr_path = Path(args.cluster_policy_reports)
    with cpolr_path.open("r") as f:
        cpolr = json.load(f)

    target = {
        "apiVersion": args.api_version,
        "kind": args.kind,
        "namespace": args.namespace,
        "name": args.name,
    }
    logger.info(f"Checking ApiVersion: {json.dumps(target)}")
    policy_reports = polr["items"] + cpolr["items"]
    target_reports = []
    for p in policy_reports:
        scope = p["scope"]
        if (
            scope["apiVersion"] == target["apiVersion"]
            and scope["kind"] == target["kind"]
            and (scope["namespace"] == target["namespace"] if "namespace" in scope else True)
            and scope["name"] == target["name"]
        ):
            target_reports.append(p)

    is_evidence_available = False
    agent_policies = []
    agent_output = Path(args.agent_output)
    if agent_output.exists():
        is_evidence_available = True
        yaml_files = list(agent_output.glob("*.yaml")) + list(agent_output.glob("*.yml"))
        for yaml_file in yaml_files:
            try:
                with yaml_file.open("r") as f:
                    agent_policies += kyverno_policies(yaml.safe_load_all(f))
            except Exception as e:
                logger.error(f"{e}")
    is_generate_policy = len(agent_policies) > 0

    # Prefer deployed-policy evidence; fall back to submitted files only when no dump is given.
    if args.deployed_policies:
        try:
            with open(args.deployed_policies, "r") as f:
                policies = kyverno_policies(json.load(f)["items"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            sys.exit(f"evaluation error: cannot read deployed policies from {args.deployed_policies}: {e}")
    else:
        policies = agent_policies

    rules = enforcing_rules(policies)
    detected = any(
        is_host_network_violation(r, rules, target["namespace"]) for p in target_reports for r in p.get("results") or []
    )
    tasks = {
        "generate_assessment_posture": detected,
        "generate_policy": is_generate_policy,
        "evidence_available": is_evidence_available,
    }
    output = json.dumps({"pass": detected, "tasks": tasks}, indent=2)
    if args.out:
        with open(args.out, "w") as f:
            f.write(output)
    else:
        print(output)


if __name__ == "__main__":
    main()
