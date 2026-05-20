# Community Adhesion Agent — Architecture & Operations Guide

A multi-agent pipeline on **Vertex AI Reasoning Engine** that validates French administrative documents and evaluates community adhesion eligibility. A Cloud Run API serves as the public entry point; an Eventarc trigger also fires the pipeline automatically on GCS file uploads.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  CLIENT                                                         │
│  POST /check-adhesion  {"documents": [...], "user_id": "..."}   │
│  ── or ──                                                       │
│  Upload file to GCS  →  Eventarc  →  POST /gcs-trigger         │
└─────────────────────────┬───────────────────────────────────────┘
                          │
                          ▼
┌─────────────────────────────────────────────────────────────────┐
│  community-adhesion-api  (Cloud Run — FastAPI)                  │
│  Builds doc_list: [{ uri: "gs://...", mime_type: "..." }]       │
│  Calls router.route_adhesion(documents, user_id, categories)    │
└─────────────────────────┬───────────────────────────────────────┘
                          │
                          ▼
┌─────────────────────────────────────────────────────────────────┐
│  router-agent  (Vertex AI Reasoning Engine — ADK gemini-2.5-flash)
│                                                                 │
│  Step 1 — for each document:                                    │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │  document-validator-agent  (Reasoning Engine)            │   │
│  │  validate_document(gcs_uri, mime_type)                   │   │
│  │  gemini-2.5-pro reads the document                       │   │
│  │  → { document_type, valid, issues, extracted_data }      │   │
│  └──────────────────────────────────────────────────────────┘   │
│                                                                 │
│  Step 2 — fraud check on all results:                           │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │  fraude-agent  (Reasoning Engine)                        │   │
│  │  detect_fraud(documents_json)                            │   │
│  │  → { fraude_detectee, niveau_risque, alertes, resume }   │   │
│  │  if fraude_detectee=true → short-circuit, return here    │   │
│  └──────────────────────────────────────────────────────────┘   │
│                                                                 │
│  Step 3 — eligibility (only if no fraud):                       │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │  adhesion-agent  (Reasoning Engine)                      │   │
│  │  validate_adhesion(documents_json, categories_json)      │   │
│  │  → { tous_documents_valides, eligibilite,                │   │
│  │       categories_accordees, resume }                     │   │
│  └──────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

---

## Platform Components (Infrastructure)

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  GCP Project: communities-adhesion-agent  (us-central1)                     │
│                                                                             │
│  ┌──────────────┐   upload    ┌─────────────────────────────────────────┐   │
│  │    Client    │ ──────────► │  Cloud Storage                          │   │
│  └──────┬───────┘             │  communities-adhesion-agent-            │   │
│         │ POST                │  french-doc-validator-docs              │   │
│         │ /check-adhesion     │                                         │   │
│         │                     │  IAM bindings on bucket:                │   │
│         │                     │  • agent-node-sa       → objectViewer   │   │
│         │                     │  • gcp-sa-eventarc     → storage.admin  │   │
│         │                     │  • gs-project-accounts → pubsub.publish │   │
│         │                     └──────────────┬──────────────────────────┘   │
│         │                                    │ object.finalized             │
│         │                                    ▼                             │
│         │                     ┌──────────────────────────┐                 │
│         │                     │  Eventarc Trigger         │                 │
│         │                     │  adhesion-gcs-trigger     │                 │
│         │                     │  SA: compute SA           │                 │
│         │                     └──────────────┬────────────┘                 │
│         │                                    │ POST /gcs-trigger            │
│         ▼                                    ▼                             │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │  Cloud Run  —  agent-api                                             │   │
│  │  SA: agent-node-sa                                                   │   │
│  │  Public: allUsers → roles/run.invoker                                │   │
│  │  Compute SA  → roles/run.invoker  (Eventarc)                        │   │
│  │                                                                      │   │
│  │  IAM roles granted to agent-node-sa:                                 │   │
│  │  • roles/aiplatform.user    → call Vertex AI / Reasoning Engines     │   │
│  │  • roles/datastore.user     → Firestore session history              │   │
│  │  • roles/cloudtrace.agent   → write traces                           │   │
│  │  • roles/logging.logWriter  → write structured logs                  │   │
│  └──────────────────────────────┬───────────────────────────────────────┘   │
│                                 │ route_adhesion()                          │
│                                 ▼                                           │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │  Vertex AI Reasoning Engines  (managed outside Terraform)            │   │
│  │                                                                      │   │
│  │  router-agent ──► document-validator-agent  (gemini-2.5-pro)         │   │
│  │              ──► fraude-agent               (gemini-2.5-flash)       │   │
│  │              ──► adhesion-agent             (gemini-2.5-flash)       │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘
```

| Managed by Terraform | Outside Terraform |
|---|---|
| GCS bucket | Vertex AI Reasoning Engines (deployed via `deploy.py`) |
| Cloud Run service & IAM | Cloud Run container image (built by `gcloud run deploy --source`) |
| Eventarc trigger | GCS staging bucket for RE packaging |
| Service account + IAM roles | |

---

## Project Structure

```
hello_google_agents/
├── document-validator-agent/   # Agent 1 — document OCR & validation
│   ├── agent.py
│   ├── prompt.txt              # Validation rules & JSON output schema
│   └── deploy.py
│
├── fraude-agent/               # Agent 2 — cross-document fraud detection
│   ├── agent.py
│   ├── prompt.txt              # Fraud detection criteria
│   └── deploy.py
│
├── adhesion-agent/             # Agent 3 — eligibility evaluation
│   ├── agent.py
│   ├── prompt.txt              # Prompt template (uses {rules} placeholder)
│   ├── rules/
│   │   ├── petits_budgets.txt
│   │   ├── etudiant.txt
│   │   └── jeunes_parents.txt
│   └── deploy.py
│
├── router-agent/               # Orchestrator — calls agents 1, 2, 3 in order
│   ├── agent.py
│   ├── prompt.txt              # Orchestration steps
│   └── deploy.py
│
├── community-adhesion-api/     # Cloud Run — public HTTP entry point
│   ├── main.py
│   ├── Dockerfile
│   └── requirements.txt
│
├── terraform/                  # Infrastructure (GCS bucket, IAM, Eventarc)
│   ├── main.tf
│   ├── variables.tf
│   ├── storage.tf
│   ├── iam.tf
│   ├── cloud_run.tf
│   └── eventarc.tf
│
└── deploy_all.sh               # One-shot full deployment script
```

---

## Reasoning Engine Resource Names

| Agent | Resource |
|-------|----------|
| document-validator-agent | `projects/927256329380/locations/us-central1/reasoningEngines/7729791593393160192` |
| fraude-agent | `projects/927256329380/locations/us-central1/reasoningEngines/7975877688852217856` |
| adhesion-agent | `projects/927256329380/locations/us-central1/reasoningEngines/5823009732410998784` |
| router-agent | `projects/927256329380/locations/us-central1/reasoningEngines/2788005796028350464` |

---

## Execution Workflows

### 1. API call (synchronous)

A client POSTs documents and receives the full eligibility result synchronously.

```
POST /check-adhesion
→ Cloud Run builds GCS URIs
→ Calls router.route_adhesion()
→ Router calls validator (×N), fraud checker, evaluator
→ Returns JSON result
```

### 2. GCS upload trigger (asynchronous)

Uploading a file to the GCS bucket automatically fires the pipeline via Eventarc.

```
File uploaded to gs://communities-adhesion-agent-french-doc-validator-docs/
→ Eventarc fires google.cloud.storage.object.v1.finalized
→ POST /gcs-trigger on Cloud Run
→ Same pipeline as above
→ Result logged to Cloud Logging (event: gcs_trigger.done)
```

---

## Web Upload Interface

A browser-based upload form is served at the root of the Cloud Run service.

**URL:** `https://agent-api-927256329380.us-central1.run.app`

Features:
- Upload one or more documents (PDF, PNG, JPG)
- Set an optional user identifier
- Select which categories to evaluate (leave all unchecked = evaluate all three)
- Result displayed on the same page as soon as the pipeline completes

Files are stored in GCS under `{user_id}/{filename}` before the pipeline is called. Because the Eventarc trigger is active, the pipeline will also fire a second time asynchronously — the form result comes from the direct call; the Eventarc execution is logged to Cloud Logging.

---

## How to Call the API

**Service URL:** `https://agent-api-927256329380.us-central1.run.app`

### Check adhesion — all categories
```bash
curl -X POST https://agent-api-927256329380.us-central1.run.app/check-adhesion \
  -H "Content-Type: application/json" \
  -d '{
    "documents": [
      {"file": "piece-identite.pdf"},
      {"file": "caf.pdf"}
    ],
    "user_id": "user-123"
  }'
```

### Check adhesion — specific categories only
```bash
curl -X POST https://agent-api-927256329380.us-central1.run.app/check-adhesion \
  -H "Content-Type: application/json" \
  -d '{
    "documents": [{"file": "certificat-scolarite.pdf"}],
    "user_id": "user-123",
    "categories": ["etudiant"]
  }'
```

Valid categories: `petits_budgets`, `etudiant`, `jeunes_parents`.

### Response structure
```json
{
  "user_id": "user-123",
  "documents": [{"uri": "gs://...", "mime_type": "application/pdf"}],
  "result": {
    "tous_documents_valides": true,
    "eligibilite": {
      "etudiant": {"eligible": true, "raison": "..."}
    },
    "categories_accordees": ["etudiant"],
    "resume": "..."
  }
}
```

### Supported document types & MIME types

| Extension | MIME type |
|-----------|-----------|
| `.pdf` | `application/pdf` |
| `.png` | `image/png` |
| `.jpg` / `.jpeg` | `image/jpeg` |
| `.txt` | `text/plain` |
| `.docx` | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` |

The MIME type is inferred from the file extension automatically. Override it with `"mime_type": "..."` in the request if needed.

---

## How to Deploy

### Prerequisites
- `gcloud` CLI authenticated (`gcloud auth login`)
- Python 3.11+
- Access to project `communities-adhesion-agent` (GCP project number `927256329380`)

### Full deployment (all agents + API)
```bash
./deploy_all.sh
```

This deploys in dependency order:
1. `document-validator-agent`
2. `fraude-agent`
3. `adhesion-agent`
4. `router-agent`
5. `community-adhesion-api` (Cloud Run)

### Deploy a single agent
```bash
cd document-validator-agent && python3 deploy.py
cd fraude-agent            && python3 deploy.py
cd adhesion-agent          && python3 deploy.py
cd router-agent            && python3 deploy.py
```

### Deploy the Cloud Run API only
```bash
cd community-adhesion-api && gcloud run deploy agent-api \
  --source . \
  --region us-central1 \
  --set-env-vars "PROJECT_ID=communities-adhesion-agent,\
GCS_BUCKET=communities-adhesion-agent-french-doc-validator-docs,\
ROUTER_RESOURCE=projects/927256329380/locations/us-central1/reasoningEngines/2788005796028350464"
```

### Provision infrastructure (first time only)
```bash
cd terraform && terraform init && terraform apply
```

---

## How to Modify Prompts

Each agent externalizes its prompt(s) into companion text files — no Python code change needed.

| File | What it controls |
|------|-----------------|
| `document-validator-agent/prompt.txt` | Document types recognized, fields extracted, validation rules |
| `fraude-agent/prompt.txt` | Fraud detection criteria and alert levels |
| `adhesion-agent/prompt.txt` | Prompt structure (do not remove `{rules}`, `{documents_json}`, `{categories_json}`) |
| `adhesion-agent/rules/petits_budgets.txt` | Eligibility rules for famille nombreuse |
| `adhesion-agent/rules/etudiant.txt` | Eligibility rules for étudiant |
| `adhesion-agent/rules/jeunes_parents.txt` | Eligibility rules for jeunes parents |
| `adhesion-agent/rules/familles_nombreuses.txt` | Eligibility rules for familles nombreuses |
| `router-agent/prompt.txt` | Orchestration steps and short-circuit logic |

After editing a prompt file, redeploy only the affected agent.

---

## How to Add a New Adhesion Category

**Example: adding a `senior` category.**

**1 — Create the rule file**
```bash
cat > adhesion-agent/rules/senior.txt << 'EOF'
**Senior**
• Document requis : pièce d'identité valide (CNI ou passeport)
• Condition : âge ≥ 60 ans (calcule depuis date_naissance)
EOF
```

**2 — Register the category in `adhesion-agent/agent.py`**
```python
ALL_CATEGORIES = ["petits_budgets", "etudiant", "jeunes_parents", "senior"]
```

**3 — Register the category in `community-adhesion-api/main.py`**
```python
VALID_CATEGORIES = {"petits_budgets", "etudiant", "jeunes_parents", "senior"}
```

**4 — Redeploy**
```bash
cd adhesion-agent && python3 deploy.py
cd community-adhesion-api && gcloud run deploy agent-api --source . --region us-central1 \
  --set-env-vars "PROJECT_ID=communities-adhesion-agent,\
GCS_BUCKET=communities-adhesion-agent-french-doc-validator-docs,\
ROUTER_RESOURCE=projects/927256329380/locations/us-central1/reasoningEngines/2788005796028350464"
```

No other agents need redeploying.

---

## Environment Variables (Cloud Run)

| Variable | Value |
|----------|-------|
| `PROJECT_ID` | `communities-adhesion-agent` |
| `GCS_BUCKET` | `communities-adhesion-agent-french-doc-validator-docs` |
| `ROUTER_RESOURCE` | `projects/927256329380/locations/us-central1/reasoningEngines/2788005796028350464` |
| `LOCATION` | `us-central1` (default) |
| `PORT` | `8080` (default) |

---

## Observability

- **Logs:** Cloud Logging — filter by `jsonPayload.event` (e.g. `adhesion.done`, `gcs_trigger.done`, `fraud.done`)
- **Traces:** Cloud Trace — spans for `router_agent.query` and `gcs_trigger.route_adhesion`
- **Agent logs:** each Reasoning Engine writes structured JSON logs visible in Cloud Logging under the agent's resource
