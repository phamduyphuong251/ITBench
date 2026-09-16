# Kết quả thực nghiệm ITBench (CISO-1 + SRE-20)

**Ngày:** 2026-09-16  
**Paper:** Jha et al., *ITBench: Evaluating AI Agents across Diverse Real-World IT Automation Tasks*, arXiv:2502.05352  
**Chế độ:** baseline oracle (không LLM). Agent GPT/Llama trong paper **không chạy** vì chưa có API key.

Thư mục log gốc: `reports/itbench-experiments-2026-09-16/`

---

## 1. Môi trường thí nghiệm

| Hạng mục | Giá trị |
| --- | --- |
| Máy | Mac ARM64, macOS 26.5.2 |
| RAM host | 16 GiB (`hw.memsize` = 17179869184) |
| Docker Desktop | 8 CPU, **11.67 GiB** RAM |
| SRE cluster | Minikube 2 node, Kubernetes **v1.34.0** |
| CISO cluster | Kind `ciso-scenario`, Kubernetes **v1.32.0** (image `kindest/node:v1.32.0`; mặc định repo `v1.28.13` không tương thích Kyverno CRD) |
| SRE tools | Lightweight: Prometheus + Metrics Server + cert-manager. **Không** ClickHouse, OpenSearch, Istio, Jaeger, Topology Monitor |
| Agent LLM | Không chạy |

Hai cluster **không chạy song song**. Thứ tự: snapshot/repair SRE-20 → `minikube delete` → CISO-1 Kind → xóa Kind.

---

## 2. Metric paper vs metric đo được

Paper đánh giá **AI agent** trên nhiều scenario × nhiều lần (SRE: 42 scenario × 10 run; CISO: 50 scenario × 8 run). Run này là **n = 1 trial / scenario**, oracle human/script, nên **không** tái hiện Table 4/5.

| Persona | Metric paper | GPT-4o (paper) | Run này (oracle) |
| --- | --- | --- | --- |
| SRE diagnosis | pass@1 | 13.81% ± 1.67 (toàn bộ); Easy ~36% | **1/1** trên scenario 20 |
| SRE diagnosis | FL / FPC (NTAM) | 0.39 / 0.34 | **N/A** (không Topology Monitor; scoring NTAM trên ITBench platform) |
| SRE diagnosis | MTTD (s) | 72.44 ± 4.71 (agent) | N/A agent; fault đã hiện `ImagePullBackOff` + alert `KubePodNotReady` |
| SRE mitigation | pass@1 | 11.43% ± 1.52 (toàn bộ); Easy ~21% | **1/1** (`rollout undo`) |
| SRE mitigation | MTTR (s) | 282.47 ± 30.04 | **1 s** pod Ready (replica cũ còn chạy); **63 s** tới lúc `KubePodNotReady` hết firing |
| CISO kyverno | pass@1 | 40.28% ± 5.99 | **1/1** (policy + PolicyReport fail trên nginx) |
| CISO | TTP (s) | 101.29 ± 3.81 | **17 s** (apply policy + evaluate) |

Lightweight SRE gần ablation “without traces” của paper (GPT-4o diagnosis 13.81% → 9.52%). Oracle không bị ảnh hưởng vì chẩn đoán bằng `kubectl` + Prometheus, không cần trace.

---

## 3. SRE scenario 20 (Easy)

**Mô tả:** OpenTelemetry Demo `product-catalog` bị đổi sang image không tồn tại.  
**Groundtruth v2:** entity `Deployment/product-catalog`, alert `KubePodNotReady`.  
**Groundtruth v1:** root cause `productcatalog-deployment-1`; lan truyền sang frontend, recommendation, checkout, …

### 3.1 Trước sửa (diagnosis)

| Quan sát | Giá trị |
| --- | --- |
| Image deployment | `quay.io/it-bench/hello-bench-invalid:1.0.0` |
| Pod lỗi | `product-catalog-77c7b6d9d6-hg4ql` **ImagePullBackOff** |
| Pod cũ còn chạy | `product-catalog-644dc959b5-5b9tc` 1/1 Running |
| Alert firing | **KubePodNotReady** trên pod lỗi |
| Alert khác | `KubeDeploymentRolloutStuck`, `HighRequestLatency` (otel-demo); `Watchdog` / clock / Alertmanager (nhiễu hệ thống) |
| RAM cluster | ~3.2 GiB + 3.4 GiB trên 2 node Minikube |

**Oracle diagnosis pass = 1:** entity groundtruth khớp `kubectl` + `ImagePullBackOff` + Prometheus `KubePodNotReady`.

Log: `01-sre-20/snapshots/`, `01-sre-20/prometheus/alerts_before.json`, `01-sre-20/groundtruth/`.

### 3.2 Sau sửa (mitigation)

Lệnh groundtruth:

```bash
kubectl -n otel-demo rollout undo deployment/product-catalog
```

| Mốc | UTC |
| --- | --- |
| Bắt đầu undo | 2026-09-16T06:29:36Z |
| Pod Ready (replica cũ) | 2026-09-16T06:29:37Z (1 s) |
| `KubePodNotReady` hết firing | 2026-09-16T06:30:39Z (~63 s từ undo) |
| Image sau undo | `ghcr.io/open-telemetry/demo:2.2.0-product-catalog` |
| Deploy | READY 1/1 |

**Oracle mitigation pass = 1.** Alert `KubePodNotReady` trên `product-catalog` không còn trong `alerts_after_summary.txt`.

Paper định nghĩa mitigation pass@1 = **alert cleared**. MTTR báo cáo nên dùng **63 s** (alert), không dùng 1 s (pod cũ vẫn Ready).

Log: `01-sre-20/oracle/timing.txt`, `diagnosis.json`, `prometheus/alerts_after.json`.

---

## 4. CISO scenario 1 (`1.gen-cis-b-k8s-kyverno`)

**Paper class:** kyverno (easy).  
**Control:** CIS Kubernetes Benchmark 5.2.5 — *Minimize the admission of containers wishing to share the host network namespace*.  
**Fault:** Deployment `nginx-deployment` namespace `paa`, `hostNetwork: true`.

### 4.1 Pipeline

1. `FOREGROUND=true make deploy_bundle` — Kind + Kyverno. Recap: `failed=0`.
2. `make inject_fault` — nginx `hostNetwork=true`.
3. Oracle: `kubectl apply -f examples/example_policy.yaml` (`ClusterPolicy/disallow-host-namespaces`).
4. Đóng gói policy vào `/tmp/agent/agent_output.data` (evaluator yêu cầu file yaml Policy/ClusterPolicy).
5. `make evaluate`.

### 4.2 Evaluation JSON

```json
{
  "pass": true,
  "tasks": {
    "generate_assessment_posture": true,
    "generate_policy": true,
    "evidence_available": true
  }
}
```

PolicyReport `paa/nginx-deployment`: **FAIL=1**, message `hostNetwork` bị cấm bởi `disallow-host-namespaces`. TTP oracle **17 s**.

Log: `02-ciso-1/evaluation.json`, `polr.json.nginx.json`, `deploy.log`, `inject.log`, `evaluate.log`, `timing.txt`.

Kind image trong repo đã đổi `kindest/node:v1.28.13` → `v1.32.0` để Kyverno CRD cài được (đã gặp lỗi schema trên 1.28 ở lần chạy trước).

---

## 5. Kết luận cho báo cáo

1. **Hạ tầng ITBench chạy được trên laptop 16 GB** nếu SRE dùng lightweight (Prometheus only) và CISO/SRE chạy **nối tiếp**.
2. **Evaluator CISO cục bộ hoạt động đúng:** policy Kyverno phát hiện `hostNetwork` → `pass: true`.
3. **SRE-20 inject + alert + repair đúng groundtruth.** Scoring NTAM/pass@1 kiểu paper **không có script local**; cần ITBench platform hoặc LLM-as-judge.
4. **Oracle ≠ GPT-4o.** pass=1 là cận trên khi biết solution. Paper: agent SOTA chỉ 13.8% SRE / ~40% CISO kyverno trên tập lớn.
5. **Không có LLM trial.** Protocol sẵn: clone [ITBench-SRE-Agent](https://github.com/itbench-hub/ITBench-SRE-Agent) / [ITBench-CISO-CAA-Agent](https://github.com/itbench-hub/ITBench-CISO-CAA-Agent), `make enable-agent-access`, `make generate-agent-bundle` / CISO `make get`.

---

## 6. Giới hạn

- n=1, không 10/8 repeats, không 42/50 scenarios.
- Không FinOps (scenario 37/38).
- Không NTAM, không traces/logs ClickHouse.
- Không so sánh thống kê với stderr paper.
- Artifact **không** chứa kubeconfig (đã redact).

---

## 7. Lệnh tái hiện

```bash
# SRE-20 (sau make group-vars, tools.lightweight: true)
cd scenarios/sre
UV_PROJECT_ENVIRONMENT=/Users/duyphuongpham/.venvs/itbench SCENARIO_NUMBER=20 make start-scenario
# snapshot kubectl + Prometheus /prometheus/api/v1/alerts
kubectl -n otel-demo rollout undo deployment/product-catalog

# CISO-1
cd scenarios/ciso/1.gen-cis-b-k8s-kyverno
FOREGROUND=true INPUT_FILE=.../input.json EXTRA_VARS="-e ansible_python_interpreter=.../python3" make deploy_bundle
FOREGROUND=true INPUT_FILE=... make inject_fault
kubectl apply -f examples/example_policy.yaml
tar -cf /tmp/agent/agent_output.data -C examples example_policy.yaml
make evaluate
```

## 8. Mục lục log

| Path | Nội dung |
| --- | --- |
| `00-setup/` | OS, Docker RAM, timestamp |
| `01-sre-20/snapshots/` | nodes, pods, describe ImagePullBackOff |
| `01-sre-20/prometheus/` | alerts before/after |
| `01-sre-20/groundtruth/` | scenario.yaml, groundtruth v1/v2, 20.json |
| `01-sre-20/oracle/` | undo log, MTTR, diagnosis.json |
| `02-ciso-1/` | deploy/inject/evaluate logs, evaluation.json, PolicyReport nginx |
| `03-summary/` | RESULTS.md, results.json |
