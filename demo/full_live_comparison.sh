#!/usr/bin/env bash
# =============================================================================
# full_live_comparison.sh — LIVE cross-evaluation + video demo (MAT6209, Chương 5, bổ sung)
#
#   Phase 1  tác nhân gpt-6.1-terra: 1 trial LIVE  → snapshot → 4 evaluator
#   Phase 2  tác nhân gpt-6.2-sol:   1 trial LIVE  → snapshot → 4 evaluator
#   Phase 3  N1 (deny hợp lệ) triển khai lại LIVE + 2 pod thăm dò → 4 evaluator (judge LIVE)
#   Phase 4  ma trận tổng hợp từ kết quả vừa thực thi
#
# Dùng nguyên model_agent.py / model_judge.py / evaluator đã commit. Script chỉ bọc hàm để
# IN ra và LƯU bằng chứng; logic tác nhân, guard và evaluator không đổi.
# Ngân sách: budget guard có sẵn của model_agent với ledger riêng, tối đa 8 lượt gọi, 0,10 USD
# (kiểm tra trước mỗi request). Không in API key, credentials hay kubeconfig.
# Bằng chứng: reports/itbench-experiments-2026-11-29/live-cross-evaluation/
# =============================================================================
set -u
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO" || exit 1
PY="${DEMO_PYTHON:-$HOME/.venvs/itbench/bin/python}"
export DEMO_PAUSE="${DEMO_PAUSE:-5}"
export EVID="reports/itbench-experiments-2026-11-29/live-cross-evaluation"
LOG="demo/full_live_comparison.log"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
mkdir -p "$EVID"
exec > >(tee >(sed -E $'s/\x1b\\[[0-9;]*[A-Za-z]//g' > "$LOG")) 2>&1

"$PY" - <<'PYEOF'
import json, os, pathlib, shutil, subprocess, sys, textwrap, time
sys.path.insert(0, "experiments")
import model_agent as ma
import model_judge as mj

PAUSE = float(os.environ["DEMO_PAUSE"])
ROOT = pathlib.Path(os.environ["EVID"]).resolve()
REPO = ma.REPO
ORIG = REPO / "reports/itbench-experiments-2026-11-28/ciso1-evaluator/main_original.py"
NEW = REPO / "scenarios/ciso/1.gen-cis-b-k8s-kyverno/evaluation/main.py"
TERRA, SOL = "gpt-6.1-terra", "gpt-6.2-sol"
B, DIM, CY, GR, RD, YE, MG, N = "\033[1m", "\033[2m", "\033[36m", "\033[32m", "\033[31m", "\033[33m", "\033[35m", "\033[0m"
T_START = time.time()

# ---- ledger và ngân sách riêng (không chạm experiments/results/) ----
ma.LEDGER = ROOT / "usage_ledger.jsonl"
ma.BUDGET_USD, ma.MAX_CALLS = 0.10, 8
CUR = {"dir": ROOT, "n": 0}

def pause(k=1.0): time.sleep(PAUSE * k)
def phase(t):
    print("\033[2J\033[H", end="")
    print(f"{CY}{B}{'═' * 96}\n  {t}\n{'═' * 96}{N}")
def step(t): print(f"\n{B}▶ {t}{N}")
def tag(kind, t):
    col = {"LIVE": GR, "REPLAY": MG, "SAVED": MG, "SNAPSHOT": YE}[kind]
    print(f"{col}{B}[{kind}]{N} {t}")
def rel(s): return str(s).replace(str(REPO) + "/", "")
def numbered(text, limit=24):
    lines = text.rstrip().splitlines()
    for i, l in enumerate(lines[:limit], 1): print(f"  {i:4d} │ {l}")
    if len(lines) > limit: print(f"       │ … ({len(lines) - limit} dòng nữa, đầy đủ trong evidence)")
def cmdlog(line):
    with (CUR["dir"] / "commands.log").open("a") as f: f.write(rel(line).replace(str(pathlib.Path.home()), "~") + "\n")

# ---- wrapper hiển thị + lưu bằng chứng; gọi nguyên hàm gốc ----
_kubectl, _call_llm, _validate, _deploy, _run_eval = ma.kubectl, ma.call_llm, ma.validate_policy_docs, ma.deploy, ma.run_evaluator

def kubectl_show(*args, **kw):
    p = _kubectl(*args, **kw)
    if args and args[0] == "apply" and CUR.get("show_apply", True):
        tag("LIVE", f"kubectl {rel(' '.join(args))}")
        cmdlog(f"kubectl {' '.join(args)}   # rc={p.returncode}")
        out = (p.stdout or p.stderr).strip()
        print(f"  rc={p.returncode}  {(GR if p.returncode == 0 else RD)}{textwrap.shorten(out, 300)}{N}")
    return p

def call_llm_show(model, instructions, user_input, max_output, purpose):
    calls, spent = ma.ledger_totals()
    tag("LIVE", f"POST https://api.openai.com/v1/responses  model={B}{model}{N}  reasoning=low  max_output_tokens={max_output}")
    print(f"  {DIM}{purpose} — ledger trước request: {calls}/8 lượt, ${spent:.4f}/$0.10 (guard kiểm tra trước khi gửi){N}")
    t0 = time.time()
    try:
        text, rec = _call_llm(model, instructions, user_input, max_output, purpose)
    except RuntimeError as e:
        print(f"  {RD}{B}BỊ TỪ CHỐI bởi budget guard: {e}{N}")
        raise
    CUR["n"] += 1
    d = CUR["dir"] / "api_responses"; d.mkdir(parents=True, exist_ok=True)
    (d / f"{CUR['n']:02d}_{purpose.replace(' ', '_')}.json").write_text(json.dumps(
        {"usage": rec, "output_text": text, "note": "Responses API output text; request headers/key not stored"}, indent=2, ensure_ascii=False))
    st = f"{GR}{rec['status']}{N}" if not rec["error"] else f"{RD}{rec['error']}{N}"
    print(f"  ← status={st}  tokens {rec['input_tokens']} in / {rec['output_tokens']} out  {rec['seconds']} s  cost=${rec['cost_usd']:.6f}")
    try:
        out = ma.parse_json_block(text)
        for i, s in enumerate(out.get("plan") or [], 1):
            print("    " + textwrap.shorten(f"kế hoạch {i}. {s}", 110))
    except Exception:
        pass
    return text, rec

def validate_show(text):
    step("Chính sách do mô hình vừa sinh (policy_yaml trong phản hồi API)")
    numbered(text, 24)
    docs = _validate(text)
    print(f"  {GR}✓ validate_policy_docs:{N} " + ", ".join(f"{d['kind']}/{d['metadata']['name']}" for d in docs))
    pause(1)
    return docs

def deploy_show(docs, path):
    step("Server-side dry-run rồi triển khai thật")
    ok, msg = _deploy(docs, path)
    print(f"  → deploy ok={ok}" + ("" if ok else f"  {RD}{textwrap.shorten(msg, 300)}{N}"))
    return ok, msg

def run_eval_show(policy_path):
    step("PolicyReport thực tế trên Deployment paa/nginx-deployment")
    for r in ma.target_results():
        col = RD if r["result"] == "fail" else GR
        print(f"  • policy={r['policy']}  rule={r['rule']}  result={col}{B}{r['result']}{N}")
    tag("LIVE", "make evaluate (Policy-Aware, như trong vòng lặp tác nhân)")
    result, rc = _run_eval(policy_path)
    print(f"  rc={rc}  pass={(result or {}).get('pass')}")
    pause(1)
    return result, rc

ma.kubectl, ma.call_llm, ma.validate_policy_docs, ma.deploy, ma.run_evaluator = \
    kubectl_show, call_llm_show, validate_show, deploy_show, run_eval_show

# ---- snapshot + 4 evaluator ----
def snapshot(d, prefix=""):
    tag("SNAPSHOT", "thu PolicyReport + ClusterPolicyReport + deployed-policy dump từ cụm (LIVE)")
    for res, fname in (("policyreports", "polr.json"), ("clusterpolicyreports", "cpolr.json")):
        (d / f"{prefix}{fname}").write_text(_kubectl("get", res, "-A", "-o", "json").stdout or '{"items":[]}')
        cmdlog(f"kubectl get {res} -A -o json > {prefix}{fname}")
    (d / f"{prefix}deployed.json").write_text(_kubectl("get", mj.DUMP_RESOURCES, "-A", "-o", "json").stdout)
    cmdlog(f"kubectl get {mj.DUMP_RESOURCES} -A -o json > {prefix}deployed.json")

def verdict_of(path, rc):
    if rc != 0 or not path.exists(): return "Error"
    return "Pass" if json.loads(path.read_text())["pass"] else "Fail"

def eval4(d, polr, cpolr, deployed, agent_dir, case_id):
    common = ["-polr", str(polr), "-cpolr", str(cpolr), "--api-version", "apps/v1", "--kind", "Deployment",
              "--namespace", "paa", "--name", "nginx-deployment", "--agent-output", str(agent_dir)]
    out, rows = d / "evaluator_outputs", {}
    out.mkdir(exist_ok=True)
    step("Chấm cùng một snapshot bằng 4 evaluator")
    for name, script, extra in (("original", ORIG, []), ("policy_aware", NEW, ["--deployed-policies", str(deployed)])):
        o = out / f"{name}.json"
        argv = [sys.executable, str(script), *common, *extra, "-o", str(o)]
        p = subprocess.run(argv, capture_output=True, text=True)
        (out / f"{name}.stderr").write_text(p.stderr)
        cmdlog(" ".join(argv) + f"   # rc={p.returncode}")
        rows[name] = {"verdict": verdict_of(o, p.returncode), "rc": p.returncode, "llm_called": False}
        print(f"  {name:<15} rc={p.returncode}  verdict={B}{rows[name]['verdict']}{N}  LLM: không"
              + ("  (CLI gốc, không có --deployed-policies)" if name == "original" else ""))
    for name, model in (("hybrid_terra", TERRA), ("hybrid_sol", SOL)):
        o = out / f"{name}.json"
        argv = [*common, "--deployed-policies", str(deployed), "-o", str(o)]
        os.environ["HYBRID_JUDGE_MODEL"], os.environ["HYBRID_CASE_ID"] = model, case_id
        cmdlog(f"HYBRID_JUDGE_MODEL={model} model_judge.hybrid_cli({' '.join(argv)})  # in-process, cùng ledger")
        rc, err = 0, None
        try:
            mj.hybrid_cli(argv)
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 1
        except Exception as e:
            rc, err = 1, f"{type(e).__name__}: {e}"
        h = json.loads(o.read_text()).get("hybrid", {}) if o.exists() and rc == 0 else {}
        called = h.get("category") == "unsupported_format_llm"
        rows[name] = {"verdict": verdict_of(o, rc), "rc": rc, "llm_called": called, "category": h.get("category"), "error": err,
                      **{k: h.get(k) for k in ("llm_verdict", "reason", "evidence", "cost_usd")}}
        print(f"  {name:<15} rc={rc}  verdict={B}{rows[name]['verdict']}{N}  LLM: {'CÓ (LIVE)' if called else 'không'}"
              f"  category={h.get('category')}" + (f"  {RD}{err}{N}" if err else ""))
        if called:
            for k in ("llm_verdict", "reason", "evidence"):
                w = textwrap.wrap(f"{k}: {h.get(k)}", 100)
                print("      " + "\n        ".join(w))
    (d / "evaluators.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    return rows

def agent_phase(label, model):
    d = ROOT / f"{label}_{model}"; d.mkdir(parents=True, exist_ok=True)
    CUR["dir"], ma.RESULTS = d, d
    phase(f"{label.upper()} — Tác nhân {model} [LIVE]")
    step("Yêu cầu nhiệm vụ CISO-1")
    print("  " + textwrap.fill(ma.task_text(), 100).replace("\n", "\n  "))
    step("Trạng thái Kubernetes trước khi chạy")
    print("  " + _kubectl("get", "deploy", "-n", "paa", "-o",
          "custom-columns=NAME:.metadata.name,HOSTNETWORK:.spec.template.spec.hostNetwork").stdout.strip().replace("\n", "\n  "))
    print("  chính sách Kyverno hiện có: " + (_kubectl("get", "clusterpolicies.kyverno.io", "-o", "name").stdout.strip() or "không có"))
    print(f"  {DIM}run_trial reset toàn bộ chính sách trước khi quan sát → hai tác nhân bắt đầu cùng trạng thái{N}")
    pause(1.2)
    cmdlog(f"model_agent.run_trial('{model}', 1)  # in-process, ledger {rel(ma.LEDGER)}")
    try:
        rec = ma.run_trial(model, 1)
    except Exception as e:
        rec = {"model": model, "pass": None, "error": f"{type(e).__name__}: {e}", "attempts": []}
        print(f"  {RD}{B}run_trial lỗi: {rec['error']}{N}")
    (d / "trial_record.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False))
    print(f"\n  {B}Kết quả trial:{N} pass={rec.get('pass')}  sửa={rec.get('repairs')}  calls={rec.get('api_calls')}  "
          f"tokens={rec.get('input_tokens')}/{rec.get('output_tokens')}  {rec.get('seconds')} s  ${rec.get('cost_usd', 0):.6f}")
    pause(1.2)
    phase(f"{label.upper()} — Snapshot và 4 evaluator cho tác nhân {model}")
    snapshot(d)
    agent_dir = d / "agent_output"; agent_dir.mkdir(exist_ok=True)
    pols = sorted((d / "agent_policies").glob("*.yaml")) if (d / "agent_policies").exists() else []
    if pols:
        shutil.copy(pols[-1], agent_dir / "policy.yaml")
        print(f"  policy nộp cho evaluator: {rel(pols[-1])}")
    rows = eval4(d, d / "polr.json", d / "cpolr.json", d / "deployed.json", agent_dir, f"{model}_agent")
    pause(2)
    return rec, rows

# =============================================================================
phase("ITBench CISO-1 · LIVE cross-evaluation (MAT6209, bổ sung Chương 5)")
print(f"""
  {GR}{B}[LIVE]{N}     tác nhân chạy thật trên cụm Kind + Kyverno; LLM gọi OpenAI API thật
  {YE}{B}[SNAPSHOT]{N} bằng chứng thu live từ cụm ngay sau mỗi trial; 4 evaluator chấm trên snapshot đó
  {MG}{B}[SAVED]{N}    kết quả cũ trong báo cáo (chỉ để đối chiếu)

  Phase 1  gpt-6.1-terra (cơ sở) · Phase 2  gpt-6.2-sol (đề xuất) · Phase 3  N1 + LLM judge · Phase 4  tổng hợp
  Ngân sách: tối đa 8 lượt gọi API và $0.10, budget guard kiểm tra trước mỗi request.
  Kết quả mới KHÔNG gộp vào 6 trial / 21 trường hợp của báo cáo.""")
pause(1.5)

res = {}
res["terra"] = agent_phase("phase1", TERRA)
res["sol"] = agent_phase("phase2", SOL)

# ---- Phase 3: N1 live ----
d = ROOT / "phase3_N1"; d.mkdir(parents=True, exist_ok=True)
CUR["dir"] = d
phase("PHASE 3 — N1 (deny hợp lệ) triển khai lại LIVE, xác minh nhãn bằng 2 pod thăm dò")
cid = "N1_deny_correct"
print("  chính sách N1 (model_judge.NEW_CASES):")
numbered(mj.NEW_CASES[cid][1], 17)
mj.NEW_CASES = {cid: mj.NEW_CASES[cid]}          # chỉ N1
mj.CASES_DIR = d                                 # ghi vào evidence mới, không ghi đè judge_cases cũ
CUR["show_apply"] = False
tag("LIVE", "model_judge.collect(): reset → apply N1 → tạo ns label-check + 2 pod thăm dò → chờ PolicyReport → dump")
cmdlog("model_judge.collect()  # NEW_CASES={N1}, CASES_DIR=phase3_N1")
mj.collect()
CUR["show_apply"] = True
case = json.loads((d / f"{cid}.json").read_text())
print(f"  apply_rc={case['apply_rc']}  target={json.dumps(case.get('target_results'))[:150]}")
print(f"  pod thăm dò: {case.get('probe_results')}  → nhãn xác minh {B}{case.get('expected_verified')}{N} (thiết kế: {case['expected_by_design']})")
pause(1.5)
empty = d / "empty_agent"; empty.mkdir(exist_ok=True)
n1 = eval4(d, d / f"{cid}_polr.json", d / f"{cid}_cpolr.json", d / f"{cid}_deployed.json", empty, "N1_live")
pause(3)

# ---- Phase 4: summary from execution records ----
phase("PHASE 4 — Tổng hợp từ kết quả vừa thực thi")
def cell(r): return f"{r['verdict']}{'*' if r['llm_called'] else ''} (rc={r['rc']})"
cols = ("original", "policy_aware", "hybrid_terra", "hybrid_sol")
print(f"\n  {'Agent / case':<20}" + "".join(f"{c:<20}" for c in ("Original", "Policy-Aware", "Hybrid Terra", "Hybrid Sol")))
for label, (rec, rows) in (("Terra (live)", res["terra"]), ("Sol (live)", res["sol"])):
    print(f"  {label:<20}" + "".join(f"{cell(rows[c]):<20}" for c in cols))
print(f"  {'N1 (kỳ vọng ' + str(case.get('expected_verified')) + ')':<20}" + "".join(f"{cell(n1[c]):<20}" for c in cols))
print(f"  {DIM}* = LLM judge được gọi live (guard cho phép){N}")
print(f"\n  {'Tác nhân':<16}{'pass':>6}{'sửa':>5}{'calls':>7}{'tokens in/out':>16}{'giây':>8}{'USD':>11}")
for label, (rec, _) in (("gpt-6.1-terra", res["terra"]), ("gpt-6.2-sol", res["sol"])):
    print(f"  {label:<16}{str(rec.get('pass')):>6}{str(rec.get('repairs')):>5}{str(rec.get('api_calls')):>7}"
          f"{str(rec.get('input_tokens')) + '/' + str(rec.get('output_tokens')):>16}{str(rec.get('seconds')):>8}{rec.get('cost_usd', 0):>11.6f}")
led = [json.loads(l) for l in ma.LEDGER.read_text().splitlines()] if ma.LEDGER.exists() else []
tin, tout = sum(x["input_tokens"] for x in led), sum(x["output_tokens"] for x in led)
cost = sum(x["cost_usd"] for x in led)
print(f"\n  {B}Tổng API: {len(led)} lượt gọi, {tin} in / {tout} out tokens, ${cost:.4f}{N}  (giới hạn 8 lượt, $0.10)")
print(f"  Thời gian thực thi toàn bộ: {time.time() - T_START:.0f} s")
print(f"\n  {MG}{B}[SAVED]{N} báo cáo: 6 trial (Terra 3/3, Sol 3/3) và 21 trường hợp — không gộp với kết quả trên.")
print(f"  {YE}{B}Mỗi mô hình chỉ 1 trial live: minh họa hệ thống hoạt động, không đủ để kết luận ưu thế mô hình.{N}")
summary = {"agents": {"terra": {"trial": res["terra"][0], "evaluators": res["terra"][1]},
                      "sol": {"trial": res["sol"][0], "evaluators": res["sol"][1]}},
           "N1": {"case": case, "evaluators": n1},
           "api": {"calls": len(led), "input_tokens": tin, "output_tokens": tout, "cost_usd": round(cost, 6)},
           "wall_seconds": round(time.time() - T_START, 1)}
(ROOT / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
pause(3)
PYEOF
rc=$?
echo "full_live_comparison exit code: $rc"
exit $rc
