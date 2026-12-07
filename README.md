# DevOps Helper Agent + DevSecOps Pipeline

An AI agent (Google Gemini) that inspects a Kubernetes cluster and explains what's broken, shipped to AWS EKS by a security-first CI/CD pipeline with GitOps (ArgoCD).

Ask it things like:

- "Why is my checkout pod crash-looping in the default namespace?"
- "Are all deployments healthy?"
- "Show me recent warning events and tell me what to fix."

It answers from real cluster state: pod status, events and logs. It has **read-only** access.

## Architecture

```mermaid
flowchart LR
    dev[git push] --> gha

    subgraph gha[GitHub Actions]
        direction TB
        t[Lint + unit tests<br/>Ruff, Pytest]
        s[Secrets scan<br/>Gitleaks]
        sast[SAST<br/>Semgrep]
        sca[Dependency scan<br/>pip-audit]
        iac[IaC scan<br/>Trivy config]
        b[Docker build] --> is[Image scan<br/>Trivy]
        is --> push[Push to ECR<br/>OIDC, no keys]
        push --> sign[Sign + SBOM attest<br/>Cosign, Syft]
        sign --> bump[Commit new digest<br/>to k8s/overlays/prod]
        t & s & sast & sca & iac --> b
    end

    bump --> git[(Git repo)]
    git -->|ArgoCD watches| argo[ArgoCD]

    subgraph eks[AWS EKS]
        argo --> agent[DevOps Agent pods<br/>FastAPI]
        agent -->|read-only RBAC| api[K8s API]
    end

    agent -->|HTTPS| gemini[Gemini API]
    ecr[(ECR)] -.->|pull by digest| agent
```

## What's in the repo

| Path | What it is |
|---|---|
| `app/` | The agent. FastAPI API + Gemini automatic function calling over 6 read-only K8s tools |
| `tests/` | Unit tests (K8s API and Gemini are faked, so tests run anywhere) |
| `Dockerfile` | Multi-stage, non-root, no build tools in the final image |
| `terraform/` | VPC, EKS 1.36, ECR, and an IAM role GitHub Actions assumes through OIDC |
| `k8s/` | Kustomize manifests: hardened Deployment, least-privilege RBAC, NetworkPolicy, PDB |
| `argocd/` | ArgoCD Application that syncs `k8s/overlays/prod` |
| `.github/workflows/` | The DevSecOps pipeline (`ci-cd.yml`) and Terraform checks |

## Security controls

| Stage | Control | Tool |
|---|---|---|
| Code | Lint with security rules (Bandit rules via Ruff) | Ruff |
| Code | Static analysis (SAST) | Semgrep |
| Code | Secrets in git history | Gitleaks |
| Dependencies | Known CVEs in Python packages (SCA) | pip-audit |
| IaC | Misconfigurations in K8s YAML, Dockerfile, Terraform | Trivy config |
| Image | CVEs in OS and app packages, blocks HIGH/CRITICAL | Trivy image |
| Supply chain | Every action pinned to a commit SHA, weekly updates | Dependabot |
| Supply chain | Keyless image signature + signed SBOM | Cosign, Syft |
| Cloud auth | Short-lived AWS credentials, no stored keys, main branch only | GitHub OIDC |
| Registry | Immutable tags, scan on push, KMS encryption | ECR |
| Deploy | Deploy by digest (the exact image that was scanned) | Kustomize |
| Runtime | Non-root, read-only filesystem, all capabilities dropped, seccomp | Pod securityContext |
| Runtime | Namespace rejects non-hardened pods | Pod Security Admission (restricted) |
| Runtime | Read-only RBAC, only in allowed namespaces | RBAC RoleBindings |
| Runtime | Default-deny network, allow DNS + HTTPS only | NetworkPolicy (VPC CNI) |
| Runtime | Log redaction before data goes to the LLM, size limits, optional API token | App code |

## Setup

### 0. Prerequisites

- AWS account and the AWS CLI logged in (`aws sts get-caller-identity` works)
- Terraform 1.10+, kubectl, Docker
- A Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)
- This code pushed to a new GitHub repo (for example `your-user/devops-agent`)

> **Cost warning.** EKS control plane + 2 × t3.medium + a NAT gateway comes to roughly **$6/day** (about $180/month). Run `terraform destroy` when you're done for the day.

### 1. Test the app locally (optional, free)

```bash
make install && source .venv/bin/activate
make lint test
```

To try the agent against a local cluster (kind or minikube):

```bash
export GEMINI_API_KEY=your-key
make run
curl -s localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question":"Are all pods in the default namespace healthy?"}' | jq -r .answer
```

### 2. Create the infrastructure

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars   # set github_repo and your IP
terraform init
terraform apply          # takes about 15 minutes
$(terraform output -raw configure_kubectl)
kubectl get nodes
```

### 3. Connect GitHub to AWS

In your GitHub repo, go to **Settings → Secrets and variables → Actions → Variables** and add:

| Variable | Value |
|---|---|
| `AWS_ROLE_ARN` | `terraform output -raw github_actions_role_arn` |
| `AWS_REGION` | `ap-south-1` (or your region) |

These are variables, not secrets. There are no AWS keys anywhere.

Then go to **Settings → Actions → General → Workflow permissions** and allow **Read and write**, so the deploy job can commit the new image digest.

### 4. Point the manifests at your repo and registry

- `k8s/overlays/prod/kustomization.yaml`: set `newName` to `terraform output -raw ecr_repository_url`
- `argocd/application.yaml`: set `repoURL` to your GitHub repo

Commit and push. The pipeline runs, pushes the first image, and commits its digest.

### 5. Install ArgoCD and create the API key secret

```bash
kubectl create namespace argocd
kubectl apply -n argocd --server-side --force-conflicts \
  -f https://raw.githubusercontent.com/argoproj/argo-cd/v3.6.4/manifests/install.yaml

# The secret is created by hand so it never touches git.
kubectl create namespace devops-agent
kubectl -n devops-agent create secret generic gemini-api-key \
  --from-literal=GEMINI_API_KEY='your-gemini-key' \
  --from-literal=AGENT_API_TOKEN="$(openssl rand -hex 24)"

kubectl apply -f argocd/application.yaml
```

If your repo is private, add it to ArgoCD first (`argocd repo add ...` with a read-only deploy key).

### 6. Use it

```bash
kubectl -n devops-agent get pods
TOKEN=$(kubectl -n devops-agent get secret gemini-api-key -o jsonpath='{.data.AGENT_API_TOKEN}' | base64 -d)
kubectl -n devops-agent port-forward svc/devops-agent 8080:80 &

curl -s localhost:8080/ask -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"question":"Is anything unhealthy in the default namespace?"}' | jq -r .answer
```

Break something on purpose and ask the agent about it:

```bash
kubectl apply -f - <<'EOF'
apiVersion: v1
kind: Pod
metadata:
  name: oom-demo
  namespace: default
spec:
  containers:
    - name: stress
      image: polinux/stress
      command: ["stress", "--vm", "1", "--vm-bytes", "200M"]
      resources:
        limits:
          memory: 50Mi
EOF
# wait ~1 minute, then ask: "Why is oom-demo restarting?"
```

ArgoCD UI: `kubectl -n argocd port-forward svc/argocd-server 8443:443`, then log in as `admin` with the password from `kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d`.

### 7. Tear down

```bash
kubectl delete -f argocd/application.yaml
cd terraform && terraform destroy
```

## How a change reaches production

1. You open a PR. All scans and tests run, and the image is built and scanned, but nothing is pushed.
2. You merge to `main`. The image is pushed to ECR with the commit SHA as tag, signed with Cosign, and gets a signed SBOM.
3. The `deploy` job writes the new **digest** into `k8s/overlays/prod/kustomization.yaml` and commits it.
4. ArgoCD sees the commit and rolls out the new pods. If someone edits the cluster by hand, ArgoCD reverts it.

To roll back, `git revert` the deploy commit.

## Next steps

- **Verify signatures in the cluster.** Install Kyverno or the Sigstore policy-controller and reject any image not signed by this repo's workflow.
- **Use External Secrets Operator** to pull the Gemini key from AWS Secrets Manager instead of creating it by hand.
- **Pin base images by digest** in the Dockerfile.
- **Make the Terraform scan blocking.** Triage the findings and add justified exceptions to `.trivyignore`.
- **Add DAST.** Run OWASP ZAP against a preview environment.
- **Observability.** Prometheus + Grafana, and log every tool call the agent makes.
- **Project 3, the SRE agent.** Give this agent a scheduler, Alertmanager webhooks and runbooks, and have it write a morning RCA report.
