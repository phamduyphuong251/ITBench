# Running ITBench on a local laptop

This guide is for machines that cannot host the full SRE observability stack (Prometheus + ClickHouse + OpenSearch + Istio + Chaos Mesh). A Mac with **16 GB RAM** and **Docker Desktop 12 GB** can run:

- SRE **lightweight** mode (Prometheus + Metrics Server + cert-manager + OpenTelemetry Demo)
- CISO scenario `1.gen-cis-b-k8s-kyverno` on Kind

Do **not** run Minikube (SRE) and Kind (CISO) at the same time on 12 GB Docker RAM.

Official hardware notes: [hardware-specification.md](./hardware-specification.md). Full SRE/FinOps flow: [scenarios.md](./scenarios.md). CISO Docker harness: [scenarios/ciso/README.md](../../scenarios/ciso/README.md).

## Prerequisites

- Docker Desktop (about **12 GB** RAM, 6–8 CPUs)
- `helm`, `kubectl`, `uv`, `minikube`, `kind` (Homebrew on macOS)
- Python 3.12+ with the project venv

From the repository root:

```shell
make deps
```

If the repo lives on **ExFAT** (typical USB disk), `uv` cannot create a reliable `.venv` on that volume (`RECORD file doesn't match wheel contents`). Point the project environment at an APFS path:

```shell
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/itbench"
make deps
```

Ansible must use that interpreter. After `make group-vars`, set:

```yaml
# scenarios/sre/inventory/group_vars/all/python.yaml
ansible_python_interpreter: /Users/<you>/.venvs/itbench/bin/python3
```

(`python.yaml` is gitignored.)

## SRE lightweight mode

Full `deploy-tools` installs ClickHouse, OpenSearch, Istio ambient, Chaos Mesh, and Topology Monitor. That stack needs far more than 12 GB and will time out on a laptop.

1. Create a Minikube cluster (Kubernetes **1.34+**; the playbooks reject older versions):

```shell
minikube start --driver=docker --memory=10240 --cpus=6 --nodes=2 --kubernetes-version=v1.34.0
```

2. Generate group vars and enable lightweight:

```shell
cd scenarios/sre
make group-vars
```

Edit `inventory/group_vars/environment/tools.yaml`:

```yaml
tools:
  finops: false
  sre: true
  lightweight: true
```

3. Start a low-complexity scenario that does **not** need Chaos Mesh (example: scenario 20, invalid `product-catalog` image):

```shell
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/itbench"
SCENARIO_NUMBER=20 make start-scenario
```

Prometheus API (kube-prometheus-stack) is under `/prometheus`:

```shell
kubectl -n prometheus port-forward svc/prometheus-kube-prometheus-prometheus 9090:9090
curl -sS 'http://127.0.0.1:9090/prometheus/api/v1/alerts'
```

Ground-truth repair for scenario 20:

```shell
kubectl -n otel-demo rollout undo deployment/product-catalog
```

Stop:

```shell
SCENARIO_NUMBER=20 make stop-scenario
minikube delete
```

### What lightweight skips

Skipped: ClickHouse, OpenSearch, OpenTelemetry collectors, Istio, Chaos Mesh, Topology Monitor, Prometheus remote-write, Istio Gateway instances, data recorders that need ClickHouse/Jaeger.

Kept: Prometheus (kube-prometheus-stack), Kubernetes Metrics Server (`--kubelet-insecure-tls` on Minikube), cert-manager, Gateway API CRDs, the demo app, Ansible fault injection.

You cannot score **NTAM** locally without Topology Monitor. Traces/logs dashboards are unavailable. Scenarios that inject Chaos Mesh will not work.

On Minikube, Metrics Server needs `--kubelet-insecure-tls` because kubelet certificates lack IP SANs. That flag is applied when the cluster provider is `minikube` or `unknown`.

## CISO scenario 1 (Kind + Kyverno)

CISO creates its own Kind cluster. Delete Minikube first.

Kind **v1.28** cannot install current Kyverno CRDs. This repo uses `kindest/node:v1.32.0` in `scenarios/ciso/1.gen-cis-b-k8s-kyverno/tasks/kind_create.yml`.

Local run (no Docker harness), with an empty `kubeconfig` so Kind is created for you:

```shell
export PATH="$HOME/.venvs/itbench/bin:$PATH"
mkdir -p /tmp/agent /tmp/scenario

cat > /tmp/ciso-input.json <<'EOF'
{"kubeconfig_data": "", "shared_workspace": "/tmp/agent", "kubeconfig": ""}
EOF

cd scenarios/ciso/1.gen-cis-b-k8s-kyverno
FOREGROUND=true INPUT_FILE=/tmp/ciso-input.json \
  EXTRA_VARS="-e ansible_python_interpreter=$HOME/.venvs/itbench/bin/python3" \
  make deploy_bundle

FOREGROUND=true INPUT_FILE=/tmp/ciso-input.json \
  EXTRA_VARS="-e ansible_python_interpreter=$HOME/.venvs/itbench/bin/python3" \
  make inject_fault
```

Oracle check (example policy + evaluator):

```shell
kubectl --kubeconfig /tmp/scenario/kubeconfig.caa.yaml \
  apply -f examples/example_policy.yaml
tar -cf /tmp/agent/agent_output.data -C examples example_policy.yaml
make evaluate
```

`make evaluate` prints JSON such as `{"pass": true, "tasks": {...}}`. Tear down with `make destroy_bundle`.

## LLM agents

Baseline agents live in other repositories and need an API key:

- [ITBench-SRE-Agent](https://github.com/itbench-hub/ITBench-SRE-Agent)
- [ITBench-CISO-CAA-Agent](https://github.com/itbench-hub/ITBench-CISO-CAA-Agent)

This repo only deploys the environment, ground truth, and (for CISO) a local evaluator. SRE pass@1 / NTAM scoring in the paper runs on the hosted ITBench platform.
