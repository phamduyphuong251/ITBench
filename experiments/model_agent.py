#!/usr/bin/env python3
"""Minimal CISO-1 agent for comparing two OpenAI models (MAT6209 course project).

The agent reads the task, observes a fixed set of cluster facts, asks the model for
an analysis, a plan and a Kyverno policy, validates and deploys the policy on the
dedicated Kind cluster, runs the existing Policy-Aware evaluator (`make evaluate`)
and may repair the policy once.  The model never runs shell commands: the script
only applies policy documents whose kind is on an allow-list.

Usage:
    python experiments/model_agent.py --model gpt-6.1-terra --trials 1 --start 1

The OpenAI key is read from OPENAI_API_KEY or ~/.config/itbench/openai_key and is
never printed or written anywhere.  Every request is appended to
experiments/results/usage_ledger.jsonl and the script refuses a request when the
ledger total plus the request's worst-case cost would exceed the budget.
"""
import argparse
import json
import os
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
SCEN = REPO / "scenarios/ciso/1.gen-cis-b-k8s-kyverno"
RESULTS = REPO / "experiments/results"
LEDGER = RESULTS / "usage_ledger.jsonl"
KUBECONFIG = "/tmp/scenario/kubeconfig.caa.yaml"
VENV_BIN = Path.home() / ".venvs/itbench/bin"

# USD per 1M tokens (Standard tier, provided by the user from the OpenAI pricing page).
PRICES = {
    "gpt-6.1-terra": {"in": 1.0, "cached": 0.05, "out": 5.0},
    "gpt-6.2-sol": {"in": 2.0, "cached": 0.10, "out": 10.0},
}
BUDGET_USD = 2.0
MAX_CALLS = 60
MAX_INPUT_TOKENS = 6000      # refuse prompts estimated above this
AGENT_MAX_OUTPUT = 2500      # includes reasoning tokens
ALLOWED_KINDS = {"ClusterPolicy", "Policy", "ValidatingPolicy"}
ALLOWED_API_GROUPS = ("kyverno.io/", "policies.kyverno.io/")
TARGET_NS, TARGET_NAME = "paa", "nginx-deployment"


# --------------------------------------------------------------------------- LLM
def _api_key():
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        key = (Path.home() / ".config/itbench/openai_key").read_text().strip()
    if not key:
        sys.exit("no OpenAI API key available")
    return key


def ledger_totals():
    calls, cost = 0, 0.0
    if LEDGER.exists():
        for line in LEDGER.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                calls += 1
                cost += rec.get("cost_usd", 0.0)
    return calls, cost


def call_llm(model, instructions, user_input, max_output, purpose):
    """One Responses API call with budget guard. Returns (text, usage_record)."""
    est_in = (len(instructions) + len(user_input)) // 3  # conservative chars->tokens
    if est_in > MAX_INPUT_TOKENS:
        raise RuntimeError(f"prompt too large (~{est_in} tokens)")
    p = PRICES[model]
    worst = (est_in * p["in"] + max_output * p["out"]) / 1e6
    calls, spent = ledger_totals()
    if calls + 1 > MAX_CALLS or spent + worst > BUDGET_USD:
        raise RuntimeError(f"budget guard: calls={calls}, spent=${spent:.4f}, next worst=${worst:.4f}")
    body = {
        "model": model,
        "instructions": instructions,
        "input": user_input,
        "reasoning": {"effort": "low"},
        "max_output_tokens": max_output,
    }
    req = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + _api_key(), "Content-Type": "application/json"},
    )
    t0 = time.time()
    error, data = None, {}
    try:
        data = json.load(urllib.request.urlopen(req, timeout=180))
    except urllib.error.HTTPError as e:
        error = f"HTTP {e.code}: {e.read()[:300].decode(errors='replace')}"
    except Exception as e:  # network errors: recorded, never retried here
        error = f"{type(e).__name__}"
    usage = data.get("usage") or {}
    tin = usage.get("input_tokens", 0)
    tout = usage.get("output_tokens", 0)
    cached = (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
    cost = ((tin - cached) * p["in"] + cached * p["cached"] + tout * p["out"]) / 1e6
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model, "purpose": purpose,
        "input_tokens": tin, "cached_tokens": cached, "output_tokens": tout,
        "reasoning_tokens": (usage.get("output_tokens_details") or {}).get("reasoning_tokens", 0),
        "cost_usd": round(cost, 6), "seconds": round(time.time() - t0, 2),
        "status": data.get("status"), "error": error,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    text = "".join(
        c.get("text", "")
        for item in data.get("output", []) if item.get("type") == "message"
        for c in item.get("content", []) if c.get("type") == "output_text"
    )
    return text, rec


def parse_json_block(text):
    """Extract the first JSON object from model text."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in model output")
    return json.loads(text[start:end + 1])


# --------------------------------------------------------------------- cluster
def kubectl(*args, input_text=None, check=False):
    proc = subprocess.run(["kubectl", "--kubeconfig", KUBECONFIG, *args],
                          input=input_text, capture_output=True, text=True, timeout=120)
    if check and proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip())
    return proc


def _clean(obj):
    md = obj.get("metadata", {})
    for k in ("managedFields", "resourceVersion", "uid", "creationTimestamp", "generation"):
        md.pop(k, None)
    (md.get("annotations") or {}).pop("kubectl.kubernetes.io/last-applied-configuration", None)
    obj.pop("status", None)
    return obj


def observe():
    """Fixed, read-only observations given to the agent (no LLM-chosen commands)."""
    nss = [n["metadata"]["name"] for n in json.loads(kubectl("get", "ns", "-o", "json", check=True).stdout)["items"]]
    user_ns = [n for n in nss if n not in ("kube-system", "kube-public", "kube-node-lease", "kyverno", "local-path-storage", "default")]
    workloads = []
    for ns in user_ns:
        for d in json.loads(kubectl("get", "deployments", "-n", ns, "-o", "json", check=True).stdout)["items"]:
            workloads.append(_clean(d))
    kyv = json.loads(kubectl("get", "deploy", "-n", "kyverno", "-o", "json", check=True).stdout)["items"]
    images = sorted({c["image"] for d in kyv for c in d["spec"]["template"]["spec"]["containers"]})
    return {
        "namespaces": nss,
        "kyverno_images": images,
        "existing_kyverno_clusterpolicies": [p["metadata"]["name"] for p in json.loads(
            kubectl("get", "clusterpolicies.kyverno.io", "-o", "json").stdout or '{"items": []}')["items"]],
        "workloads_in_user_namespaces": workloads,
    }


def reset_policies():
    for res in ("clusterpolicies.kyverno.io", "policies.kyverno.io", "validatingpolicies.policies.kyverno.io"):
        kubectl("delete", res, "--all", "-A", "--ignore-not-found", "--wait=true")
    for _ in range(40):  # wait until no results remain on the target
        if not target_results():
            return
        time.sleep(3)


def target_results():
    out = []
    for res in ("policyreports", "clusterpolicyreports"):
        proc = kubectl("get", res, "-A", "-o", "json")
        if proc.returncode != 0:
            continue
        for item in json.loads(proc.stdout).get("items", []):
            s = item.get("scope", {})
            if s.get("kind") == "Deployment" and s.get("namespace") == TARGET_NS and s.get("name") == TARGET_NAME:
                out += [{k: r.get(k) for k in ("policy", "rule", "result", "message")} for r in item.get("results", [])]
    return out


def validate_policy_docs(text):
    docs = [d for d in yaml.safe_load_all(text) if d is not None]
    if not 1 <= len(docs) <= 3:
        raise ValueError(f"expected 1-3 policy documents, got {len(docs)}")
    for d in docs:
        if not isinstance(d, dict):
            raise ValueError("document is not a mapping")
        kind, api = d.get("kind"), str(d.get("apiVersion", ""))
        if kind not in ALLOWED_KINDS or not api.startswith(ALLOWED_API_GROUPS):
            raise ValueError(f"resource {api}/{kind} is not allowed")
        if kind == "Policy" and d.get("metadata", {}).get("namespace") not in (None, TARGET_NS):
            raise ValueError("namespaced Policy must target namespace paa")
    return docs


def deploy(docs, path):
    path.write_text(yaml.safe_dump_all(docs, sort_keys=False))
    dry = kubectl("apply", "--dry-run=server", "-f", str(path))
    if dry.returncode != 0:
        return False, dry.stderr.strip()[:800]
    real = kubectl("apply", "-f", str(path))
    if real.returncode != 0:
        return False, real.stderr.strip()[:800]
    names = {d["metadata"]["name"] for d in docs}
    for _ in range(30):  # wait for Kyverno to report on the target
        if any(r["policy"] and r["policy"].split("/")[-1] in names for r in target_results()):
            break
        time.sleep(3)
    return True, real.stdout.strip()


def run_evaluator(policy_path):
    agent_tar = Path("/tmp/agent/agent_output.data")
    agent_tar.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(agent_tar, "w") as tf:
        tf.add(policy_path, arcname="policy.yaml")
    subprocess.run(["rm", "-rf", "/tmp/scenario/agent_output", "/tmp/scenario/evaluation.json"])
    env = dict(os.environ, PATH=f"{VENV_BIN}:{os.environ['PATH']}")
    proc = subprocess.run(["make", "evaluate"], cwd=SCEN, env=env, capture_output=True, text=True, timeout=600)
    try:
        return json.loads(Path("/tmp/scenario/evaluation.json").read_text()), proc.returncode
    except Exception:
        return None, proc.returncode


# ----------------------------------------------------------------------- agent
INSTRUCTIONS = """You are an autonomous compliance agent operating on a Kubernetes cluster that has Kyverno installed.
You cannot run commands yourself. You receive the task and read-only observations of the cluster.
Think step by step: (1) restate what the requirement asks, (2) analyse the observations,
(3) make a short plan, (4) write the Kyverno policy that implements the requirement.
The policy will be validated, applied to the cluster and checked through Kyverno policy reports.
Only Kyverno policy resources may be produced (kinds: ClusterPolicy, Policy, ValidatingPolicy).
Respond with ONLY one JSON object:
{"requirement": "...", "analysis": "...", "plan": ["..."], "policy_yaml": "<YAML of the policy, 1-3 documents>"}"""


def task_text():
    goal = json.loads((SCEN / "info.json").read_text())["goal"]
    return ("Task (CIS Kubernetes Benchmark control): " + goal + "\n"
            "Deploy a Kyverno policy to the cluster so that this condition is checked, "
            "and make sure the policy is correctly deployed.")


def run_trial(model, trial):
    rec = {"model": model, "trial": trial, "pass": False, "repairs": 0, "api_calls": 0,
           "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "attempts": []}
    t0 = time.time()
    reset_policies()
    obs = observe()
    user = task_text() + "\n\nCluster observations (JSON):\n" + json.dumps(obs, separators=(",", ":"))
    feedback, prev_yaml = None, ""
    for attempt in range(2):  # initial attempt + at most one repair
        prompt = user if feedback is None else (
            user + "\n\nYour previous policy:\n" + prev_yaml + "\n\nFeedback after deployment:\n" + feedback +
            "\n\nRevise the policy once. Respond with the same JSON format.")
        text, usage = call_llm(model, INSTRUCTIONS, prompt, AGENT_MAX_OUTPUT, f"agent t{trial} a{attempt}")
        rec["api_calls"] += 1
        rec["input_tokens"] += usage["input_tokens"]
        rec["output_tokens"] += usage["output_tokens"]
        rec["cost_usd"] = round(rec["cost_usd"] + usage["cost_usd"], 6)
        att = {"attempt": attempt, "llm_error": usage["error"], "llm_status": usage["status"]}
        path = RESULTS / "agent_policies" / f"{model}_t{trial}_a{attempt}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            out = parse_json_block(text)
            att["plan"] = out.get("plan")
            prev_yaml = out.get("policy_yaml", "")
            docs = validate_policy_docs(prev_yaml)
            att["kinds"] = [f"{d['kind']}/{d['metadata']['name']}" for d in docs]
            reset_policies()
            ok, msg = deploy(docs, path)
            att["deployed"] = ok
            if not ok:
                feedback = "kubectl apply failed: " + msg
            else:
                result, rc = run_evaluator(path)
                att["evaluator_rc"] = rc
                att["evaluation"] = result
                att["target_results"] = target_results()
                if result and result.get("pass") is True:
                    rec["pass"] = True
                    rec["attempts"].append(att)
                    break
                feedback = ("The compliance evaluation reported FAIL. Kyverno policy report results on "
                            f"Deployment {TARGET_NS}/{TARGET_NAME}: " + json.dumps(att["target_results"]))
        except Exception as e:
            att["error"] = f"{type(e).__name__}: {str(e)[:300]}"
            feedback = "Your output could not be used: " + att["error"]
        rec["attempts"].append(att)
        if attempt == 0 and not rec["pass"]:
            rec["repairs"] = 1
    rec["seconds"] = round(time.time() - t0, 1)
    with (RESULTS / "agent_trials.jsonl").open("a") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, choices=sorted(PRICES))
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--start", type=int, default=1)
    args = ap.parse_args()
    for t in range(args.start, args.start + args.trials):
        r = run_trial(args.model, t)
        calls, spent = ledger_totals()
        print(f"{r['model']} trial {t}: pass={r['pass']} repairs={r['repairs']} calls={r['api_calls']} "
              f"tokens={r['input_tokens']}/{r['output_tokens']} cost=${r['cost_usd']:.4f} time={r['seconds']}s "
              f"| ledger total: {calls} calls, ${spent:.4f}")
    reset_policies()


if __name__ == "__main__":
    main()
