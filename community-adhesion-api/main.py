import json
import logging
import os
import re
import sys
import time
from typing import List

import vertexai
from vertexai.preview import reasoning_engines
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from opentelemetry import trace
from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pydantic import BaseModel

# ── Structured JSON logging ───────────────────────────────────────────────────

class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"severity": record.levelname, "message": record.getMessage()}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)

_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(_JsonFormatter())
logging.root.handlers = [_handler]
logging.root.setLevel(logging.INFO)
logger = logging.getLogger(__name__)

# ── OpenTelemetry → Cloud Trace ───────────────────────────────────────────────

def _setup_tracing():
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter()))
    trace.set_tracer_provider(provider)

_setup_tracing()
tracer = trace.get_tracer(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

PROJECT_ID      = os.environ["PROJECT_ID"]
LOCATION        = os.environ.get("LOCATION", "us-central1")
ROUTER_RESOURCE = os.environ["ROUTER_RESOURCE"]
GCS_BUCKET      = os.environ["GCS_BUCKET"]
PORT            = int(os.environ.get("PORT", "8080"))

MIME_TYPES = {
    "pdf":  "application/pdf",
    "txt":  "text/plain",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "png":  "image/png",
    "jpg":  "image/jpeg",
    "jpeg": "image/jpeg",
}

def infer_mime(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return MIME_TYPES.get(ext, "application/octet-stream")

# ── GCS client ───────────────────────────────────────────────────────────────

from google.cloud import storage as gcs

_gcs_client = None

def _get_gcs_client():
    global _gcs_client
    if _gcs_client is None:
        _gcs_client = gcs.Client()
    return _gcs_client

def _upload_to_gcs(file_bytes: bytes, filename: str, mime_type: str) -> str:
    bucket = _get_gcs_client().bucket(GCS_BUCKET)
    blob = bucket.blob(filename)
    blob.upload_from_string(file_bytes, content_type=mime_type)
    return f"gs://{GCS_BUCKET}/{filename}"

def _delete_from_gcs(filenames: List[str]) -> None:
    bucket = _get_gcs_client().bucket(GCS_BUCKET)
    for name in filenames:
        try:
            bucket.blob(name).delete()
        except Exception as exc:
            logger.warning(json.dumps({"event": "gcs.delete_failed", "file": name, "error": str(exc)}))

# ── Router Agent client ───────────────────────────────────────────────────────

vertexai.init(project=PROJECT_ID, location=LOCATION)
router = reasoning_engines.ReasoningEngine(ROUTER_RESOURCE)
logger.info(json.dumps({"event": "startup", "router_resource": ROUTER_RESOURCE}))

# ── FastAPI app ───────────────────────────────────────────────────────────────

app = FastAPI(title="Community Adhesion API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
FastAPIInstrumentor.instrument_app(app)

class DocumentRef(BaseModel):
    file:      str   # filename within GCS_BUCKET, e.g. "caf.pdf"
    mime_type: str = ""  # inferred from extension when empty

VALID_CATEGORIES = {"petits_budgets", "etudiant", "jeunes_parents", "familles_nombreuses"}

class AdhesionRequest(BaseModel):
    documents:  List[DocumentRef]
    user_id:    str = "anonymous"
    categories: List[str] = []  # empty = evaluate all three

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/check-adhesion")
def check_adhesion(req: AdhesionRequest):
    """
    A2A pipeline via Router Agent.

    Sends document GCS URIs to AdhesionRouterAgent, which orchestrates:
      1. FrenchDocumentValidator (Agent 1) — called once per document
      2. AdhesionEvaluator       (Agent 2) — called once with all validated results

    Categories evaluated: famille_nombreuse, etudiant, jeunes_parents.
    """
    start = time.time()
    doc_list = [
        {"uri": f"gs://{GCS_BUCKET}/{d.file}", "mime_type": d.mime_type or infer_mime(d.file)}
        for d in req.documents
    ]

    logger.info(json.dumps({
        "event":     "adhesion.start",
        "user_id":   req.user_id,
        "doc_count": len(doc_list),
        "documents": [d["uri"] for d in doc_list],
    }))

    unknown = set(req.categories) - VALID_CATEGORIES
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown categories: {sorted(unknown)}. Valid: {sorted(VALID_CATEGORIES)}")

    categories = req.categories or sorted(VALID_CATEGORIES)

    try:
        with tracer.start_as_current_span("router_agent.query") as span:
            span.set_attribute("user_id", req.user_id)
            span.set_attribute("doc_count", len(doc_list))
            result = router.route_adhesion(documents=doc_list, user_id=req.user_id, categories=categories)

        logger.info(json.dumps({
            "event":                "adhesion.done",
            "user_id":              req.user_id,
            "categories_accordees": result.get("categories_accordees", []),
            "tous_valides":         result.get("tous_documents_valides"),
            "latency_ms":           round((time.time() - start) * 1000),
        }))

        return {"user_id": req.user_id, "documents": doc_list, "result": result}

    except json.JSONDecodeError as exc:
        logger.error(json.dumps({"event": "adhesion.parse_error", "error": str(exc)}))
        raise HTTPException(status_code=502, detail=f"Router returned non-JSON: {str(exc)}")
    except Exception as exc:
        logger.error(json.dumps({"event": "adhesion.error", "user_id": req.user_id, "error": str(exc), "latency_ms": round((time.time() - start) * 1000)}))
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/gcs-trigger")
async def gcs_trigger(request: Request):
    """
    Eventarc endpoint — fires when a new file lands in GCS_BUCKET.

    Eventarc delivers a CloudEvent whose JSON body is the GCS StorageObject:
      { "bucket": "...", "name": "file.pdf", "contentType": "application/pdf", ... }
    """
    try:
        body = await request.json()
    except Exception:
        return {"status": "ignored", "reason": "non-JSON body"}

    bucket       = body.get("bucket", GCS_BUCKET)
    name         = body.get("name", "")
    content_type = body.get("contentType") or infer_mime(name)

    if not name:
        logger.warning(json.dumps({"event": "gcs_trigger.ignored", "reason": "no object name"}))
        return {"status": "ignored", "reason": "no object name"}

    uri = f"gs://{bucket}/{name}"
    doc_list = [{"uri": uri, "mime_type": content_type}]

    logger.info(json.dumps({"event": "gcs_trigger.start", "uri": uri, "mime_type": content_type}))
    start = time.time()

    try:
        with tracer.start_as_current_span("gcs_trigger.route_adhesion") as span:
            span.set_attribute("uri", uri)
            result = router.route_adhesion(documents=doc_list, user_id="gcs-trigger")

        logger.info(json.dumps({
            "event":                "gcs_trigger.done",
            "uri":                  uri,
            "categories_accordees": result.get("categories_accordees", []),
            "latency_ms":           round((time.time() - start) * 1000),
        }))
        return {"uri": uri, "result": result}

    except Exception as exc:
        # Return 200 so Eventarc does not retry — log the error instead.
        logger.error(json.dumps({"event": "gcs_trigger.error", "uri": uri, "error": str(exc)}))
        return {"status": "error", "uri": uri, "detail": str(exc)}


_UPLOAD_PAGE = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Adhésion Communautaire</title>
  <style>
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #f0f2f8;
      color: #1e2235;
      min-height: 100vh;
    }

    /* ── Header ── */
    header {
      background: linear-gradient(135deg, #1a237e 0%, #283593 60%, #1565c0 100%);
      color: #fff;
      padding: 2rem 2.5rem;
    }
    header h1 { font-size: 1.5rem; font-weight: 700; letter-spacing: -0.3px; }
    header p  { margin-top: 0.3rem; font-size: 0.9rem; opacity: 0.75; }

    /* ── Layout ── */
    main {
      max-width: 680px;
      margin: 2.5rem auto;
      padding: 0 1.5rem;
    }

    /* ── Card ── */
    .card {
      background: #fff;
      border-radius: 12px;
      padding: 2rem;
      box-shadow: 0 4px 20px rgba(26,35,126,0.08);
      margin-bottom: 1.5rem;
    }
    .card-title {
      font-size: 0.7rem;
      font-weight: 700;
      letter-spacing: 1px;
      text-transform: uppercase;
      color: #7986cb;
      margin-bottom: 1.2rem;
    }

    /* ── Form fields ── */
    .field { margin-bottom: 1.4rem; }
    .field label {
      display: block;
      font-size: 0.85rem;
      font-weight: 600;
      color: #3949ab;
      margin-bottom: 0.4rem;
    }
    .field input[type=text] {
      width: 100%;
      padding: 0.6rem 0.9rem;
      border: 1.5px solid #c5cae9;
      border-radius: 8px;
      font-size: 0.95rem;
      color: #1e2235;
      transition: border-color 0.2s;
      outline: none;
    }
    .field input[type=text]:focus { border-color: #3949ab; box-shadow: 0 0 0 3px rgba(57,73,171,0.12); }

    /* ── Drop zone ── */
    .dropzone {
      border: 2px dashed #c5cae9;
      border-radius: 10px;
      padding: 2rem 1rem;
      text-align: center;
      cursor: pointer;
      transition: border-color 0.2s, background 0.2s;
      position: relative;
      color: #5c6bc0;
    }
    .dropzone:hover, .dropzone.over { border-color: #3949ab; background: #f3f4fd; }
    .dropzone input[type=file] {
      position: absolute; inset: 0; opacity: 0; cursor: pointer; width: 100%; height: 100%;
    }
    .dropzone svg { display: block; margin: 0 auto 0.6rem; }
    .dropzone .dz-label { font-weight: 600; font-size: 0.95rem; }
    .dropzone .dz-sub   { font-size: 0.78rem; opacity: 0.65; margin-top: 0.25rem; }
    .dropzone .dz-files { margin-top: 0.8rem; font-size: 0.82rem; color: #3949ab; font-weight: 600; }

    /* ── Category chips ── */
    .chip-group { display: flex; gap: 0.6rem; flex-wrap: wrap; }
    .chip input[type=checkbox] { display: none; }
    .chip label {
      display: inline-flex; align-items: center; gap: 0.4rem;
      padding: 0.45rem 1rem;
      border: 1.5px solid #c5cae9;
      border-radius: 999px;
      font-size: 0.83rem;
      font-weight: 500;
      color: #5c6bc0;
      cursor: pointer;
      transition: all 0.15s;
      user-select: none;
    }
    .chip input:checked + label {
      background: #3949ab; border-color: #3949ab; color: #fff;
    }
    .chip-hint { font-size: 0.75rem; color: #9fa8da; margin-top: 0.5rem; }

    /* ── Submit ── */
    .submit-row { display: flex; align-items: center; gap: 1rem; margin-top: 1.8rem; }
    button[type=submit] {
      background: linear-gradient(135deg, #3949ab, #1565c0);
      color: #fff;
      border: none;
      border-radius: 8px;
      padding: 0.7rem 2rem;
      font-size: 0.95rem;
      font-weight: 600;
      cursor: pointer;
      transition: opacity 0.2s, transform 0.1s;
      box-shadow: 0 2px 8px rgba(57,73,171,0.3);
    }
    button[type=submit]:hover   { opacity: 0.92; }
    button[type=submit]:active  { transform: scale(0.98); }
    button[type=submit]:disabled { opacity: 0.5; cursor: default; transform: none; }

    /* ── Loader ── */
    .loader { display: none; align-items: center; gap: 0.6rem; color: #5c6bc0; font-size: 0.88rem; }
    .loader.visible { display: flex; }
    .spinner-ring {
      width: 18px; height: 18px;
      border: 2.5px solid #c5cae9;
      border-top-color: #3949ab;
      border-radius: 50%;
      animation: spin 0.7s linear infinite;
    }
    @keyframes spin { to { transform: rotate(360deg); } }

    /* ── Result ── */
    .result-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 1.2rem; }
    .resume-text { font-size: 0.95rem; line-height: 1.6; color: #37474f; margin-bottom: 1.4rem; }

    .categories-grid { display: flex; flex-direction: column; gap: 0.7rem; margin-bottom: 1.4rem; }
    .cat-row {
      display: flex; align-items: center; justify-content: space-between;
      padding: 0.75rem 1rem;
      border-radius: 8px;
      background: #f5f7ff;
      border-left: 4px solid #c5cae9;
    }
    .cat-row.eligible   { border-left-color: #43a047; background: #f1f8f1; }
    .cat-row.ineligible { border-left-color: #e53935; background: #fdf3f3; }
    .cat-name  { font-weight: 600; font-size: 0.88rem; }
    .cat-raison { font-size: 0.8rem; color: #607d8b; margin-top: 0.2rem; }
    .badge {
      font-size: 0.72rem; font-weight: 700; padding: 0.25rem 0.7rem;
      border-radius: 999px; white-space: nowrap;
    }
    .badge.yes { background: #e8f5e9; color: #2e7d32; }
    .badge.no  { background: #ffebee; color: #c62828; }

    .doc-status { font-size: 0.82rem; color: #78909c; margin-bottom: 1.2rem; }
    .doc-status span { font-weight: 600; }

    .fraud-alert {
      background: #fff3e0; border: 1.5px solid #ffb74d; border-radius: 8px;
      padding: 0.9rem 1rem; margin-bottom: 1.2rem; font-size: 0.88rem; color: #e65100;
      font-weight: 600;
    }

    details { margin-top: 1rem; }
    summary { font-size: 0.78rem; color: #9fa8da; cursor: pointer; user-select: none; }
    pre.raw-json {
      margin-top: 0.6rem; white-space: pre-wrap; font-family: monospace;
      font-size: 0.78rem; background: #f5f7ff; border-radius: 6px;
      padding: 0.8rem; border: 1px solid #e3e6f7; max-height: 300px; overflow-y: auto;
    }

    .error-card { background: #ffebee; border: 1.5px solid #ef9a9a; border-radius: 12px;
                  padding: 1.2rem 1.5rem; color: #c62828; font-size: 0.88rem; }
  </style>
</head>
<body>

<header>
  <h1>Vérification d'adhésion communautaire</h1>
  <p>Déposez vos documents pour vérifier votre éligibilité</p>
</header>

<main>
  <div class="card">
    <div class="card-title">Formulaire de demande</div>
    <form id="uploadForm">

      <div class="field">
        <label>Identifiant utilisateur</label>
        <input type="text" name="user_id" value="anonymous" required>
      </div>

      <div class="field">
        <label>Documents justificatifs</label>
        <div class="dropzone" id="dropzone">
          <input type="file" name="files" id="fileInput" multiple accept=".pdf,.png,.jpg,.jpeg" required>
          <svg width="32" height="32" fill="none" stroke="currentColor" stroke-width="1.5" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round"
              d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5"/>
          </svg>
          <div class="dz-label">Cliquez ou déposez vos fichiers</div>
          <div class="dz-sub">PDF, PNG, JPG — plusieurs fichiers acceptés</div>
          <div class="dz-files" id="dzFiles"></div>
        </div>
      </div>

      <div class="field">
        <label>Catégories à évaluer</label>
        <div class="chip-group">
          <div class="chip">
            <input type="checkbox" id="cat1" name="categories" value="petits_budgets">
            <label for="cat1">Petits Budgets</label>
          </div>
          <div class="chip">
            <input type="checkbox" id="cat2" name="categories" value="etudiant">
            <label for="cat2">Étudiant</label>
          </div>
          <div class="chip">
            <input type="checkbox" id="cat3" name="categories" value="jeunes_parents">
            <label for="cat3">Jeunes Parents</label>
          </div>
          <div class="chip">
            <input type="checkbox" id="cat4" name="categories" value="familles_nombreuses">
            <label for="cat4">Familles Nombreuses</label>
          </div>
        </div>
        <div class="chip-hint">Aucune sélection = toutes les catégories</div>
      </div>

      <div class="submit-row">
        <button type="submit" id="submitBtn">Analyser les documents</button>
        <div class="loader" id="loader">
          <div class="spinner-ring"></div>
          <span>Analyse en cours…</span>
        </div>
      </div>

    </form>
  </div>

  <div id="resultArea"></div>
</main>

<script>
  // ── Dropzone file label ──
  document.getElementById("fileInput").addEventListener("change", (e) => {
    const files = Array.from(e.target.files);
    document.getElementById("dzFiles").textContent =
      files.length ? files.map(f => f.name).join(", ") : "";
  });
  const dz = document.getElementById("dropzone");
  dz.addEventListener("dragover",  (e) => { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", ()  => dz.classList.remove("over"));
  dz.addEventListener("drop",      (e) => { e.preventDefault(); dz.classList.remove("over"); });

  // ── Category labels ──
  const CAT_LABELS = {
    petits_budgets:     "Petits Budgets",
    etudiant:           "Étudiant",
    jeunes_parents:     "Jeunes Parents",
    familles_nombreuses:"Familles Nombreuses",
  };

  // ── Result renderer ──
  function renderResult(data) {
    const area = document.getElementById("resultArea");
    if (!data || data.detail) {
      area.innerHTML = `<div class="error-card">Erreur : ${data?.detail || "Réponse inattendue"}</div>`;
      return;
    }
    const r = data.result || {};
    const fraud = r.fraude_detectee;
    const accordees = r.categories_accordees || [];
    const eligibilite = r.eligibilite || {};
    const docs_valides = r.tous_documents_valides;

    let html = `<div class="card">`;
    html += `<div class="card-title">Résultat de l'analyse</div>`;

    // Doc status
    html += `<div class="doc-status">Documents : <span>${docs_valides ? "✓ tous valides" : "⚠ certains invalides"}</span></div>`;

    // Fraud alert
    if (fraud) {
      html += `<div class="fraud-alert">⚠ Fraude détectée — éligibilité non évaluée. ${r.resume || ""}</div>`;
    } else {
      // Resume
      if (r.resume) html += `<div class="resume-text">${r.resume}</div>`;

      // Categories
      if (Object.keys(eligibilite).length) {
        html += `<div class="categories-grid">`;
        for (const [key, val] of Object.entries(eligibilite)) {
          const ok = val.eligible;
          html += `
            <div class="cat-row ${ok ? "eligible" : "ineligible"}">
              <div>
                <div class="cat-name">${CAT_LABELS[key] || key}</div>
                <div class="cat-raison">${val.raison || ""}</div>
              </div>
              <span class="badge ${ok ? "yes" : "no"}">${ok ? "Éligible" : "Non éligible"}</span>
            </div>`;
        }
        html += `</div>`;
      }
    }

    // Raw JSON toggle
    html += `<details><summary>Voir la réponse brute</summary>
      <pre class="raw-json">${JSON.stringify(data, null, 2)}</pre></details>`;
    html += `</div>`;
    area.innerHTML = html;
  }

  // ── Form submit ──
  document.getElementById("uploadForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn    = document.getElementById("submitBtn");
    const loader = document.getElementById("loader");
    document.getElementById("resultArea").innerHTML = "";

    btn.disabled = true;
    loader.classList.add("visible");

    try {
      const resp = await fetch("/upload", { method: "POST", body: new FormData(e.target) });
      const json = await resp.json();
      renderResult(resp.ok ? json : { detail: json.detail || resp.statusText });
    } catch (err) {
      document.getElementById("resultArea").innerHTML =
        `<div class="error-card">Erreur réseau : ${err}</div>`;
    } finally {
      btn.disabled = false;
      loader.classList.remove("visible");
    }
  });
</script>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def upload_page():
    return _UPLOAD_PAGE


@app.post("/upload")
async def upload_documents(
    files:      List[UploadFile] = File(...),
    user_id:    str              = Form("anonymous"),
    categories: List[str]        = Form([]),
):
    unknown = set(categories) - VALID_CATEGORIES
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown categories: {sorted(unknown)}")

    start = time.time()
    doc_list = []

    for f in files:
        content   = await f.read()
        mime_type = f.content_type or infer_mime(f.filename)
        gcs_name  = f"{user_id}/{f.filename}"
        _upload_to_gcs(content, gcs_name, mime_type)
        doc_list.append({"uri": f"gs://{GCS_BUCKET}/{gcs_name}", "mime_type": mime_type})

    logger.info(json.dumps({
        "event":      "upload.done",
        "user_id":    user_id,
        "doc_count":  len(doc_list),
        "documents":  [d["uri"] for d in doc_list],
        "categories": categories,
    }))

    gcs_names = [f"{user_id}/{f.filename}" for f in files]
    cats = categories or sorted(VALID_CATEGORIES)
    try:
        with tracer.start_as_current_span("upload.route_adhesion") as span:
            span.set_attribute("user_id", user_id)
            result = router.route_adhesion(documents=doc_list, user_id=user_id, categories=cats)

        logger.info(json.dumps({
            "event":                "upload.adhesion.done",
            "user_id":              user_id,
            "categories_accordees": result.get("categories_accordees", []),
            "latency_ms":           round((time.time() - start) * 1000),
        }))
        return {"user_id": user_id, "documents": doc_list, "result": result}

    except Exception as exc:
        logger.error(json.dumps({"event": "upload.error", "user_id": user_id, "error": str(exc)}))
        raise HTTPException(status_code=500, detail=str(exc))

    finally:
        _delete_from_gcs(gcs_names)
        logger.info(json.dumps({"event": "upload.cleanup", "deleted": gcs_names}))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT)
