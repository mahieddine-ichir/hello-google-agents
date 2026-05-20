import json
import logging
import os
import re
import sys
import time

# ── Logging ───────────────────────────────────────────────────────────────────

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

# ── App — decorator-based Reasoning Engine wrapper ────────────────────────────

class App:
    def __init__(self):
        self._fn = None

    def query(self, fn):
        """@app.query decorator — registers fn as the query handler."""
        self._fn = fn
        return fn

    def register_operations(self):
        return {"": [self._fn.__name__]}

    def __getattr__(self, name):
        if name == "_fn":
            raise AttributeError(name)
        if self._fn is not None and name == self._fn.__name__:
            return self._fn
        raise AttributeError(name)

    def set_up(self):
        import vertexai
        vertexai.init(
            project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
            location=os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"),
        )
        logger.info(json.dumps({"event": "setup.done"}))


app = App()

# ── Prompt ────────────────────────────────────────────────────────────────────

_PROMPT_FILE = os.path.join(os.path.dirname(__file__), "prompt.txt")
VALIDATION_PROMPT = open(_PROMPT_FILE).read()

_ERROR_RESPONSE = {
    "document_type": "inconnu",
    "valid": False,
    "issues": ["Erreur interne de validation"],
    "summary": "Le document n'a pas pu être validé",
    "extracted_data": {k: None for k in [
        "nom", "prenom", "date_naissance", "lieu_naissance", "sexe",
        "nationalite", "adresse", "numero_document", "date_expiration",
        "date_emission", "etablissement", "annee_universitaire",
        "filiere", "niveau_etudes", "numero_allocataire",
        "prestations", "montant_mensuel"
    ]}
}

# ── Helpers ───────────────────────────────────────────────────────────────────

def _call_gemini(model, doc_part):
    """Call Gemini with simple retry on failure."""
    for attempt in range(3):
        try:
            return model.generate_content([doc_part, VALIDATION_PROMPT])
        except Exception as e:
            if attempt == 2:
                raise
            wait = 2 ** attempt
            logger.warning(json.dumps({"event": "gemini.retry", "attempt": attempt + 1, "error": str(e), "wait_s": wait}))
            time.sleep(wait)

# ── Query handler ─────────────────────────────────────────────────────────────

@app.query
def validate_document(gcs_uri: str, mime_type: str = "application/pdf", user_id: str = "anonymous") -> dict:
    """
    Validate a French administrative document.

    Args:
        gcs_uri:   GCS URI of the document, e.g. gs://bucket/file.pdf
        mime_type: MIME type — application/pdf, image/png, or image/jpeg
        user_id:   Optional user identifier for logging

    Returns:
        dict with keys: document_type, valid, issues, summary, extracted_data
    """
    from vertexai.generative_models import GenerativeModel, Part

    if not gcs_uri.startswith("gs://"):
        raise ValueError(f"Invalid GCS URI: {gcs_uri}. Must start with gs://")

    start = time.time()
    logger.info(json.dumps({"event": "validate.start", "user_id": user_id, "gcs_uri": gcs_uri, "mime_type": mime_type}))

    try:
        model = GenerativeModel("gemini-2.5-pro")
        doc_part = Part.from_uri(gcs_uri, mime_type=mime_type)
        response = _call_gemini(model, doc_part)

        usage = response.usage_metadata
        logger.info(json.dumps({
            "event":            "gemini.tokens",
            "prompt_tokens":    usage.prompt_token_count,
            "response_tokens":  usage.candidates_token_count,
            "total_tokens":     usage.total_token_count,
        }))

        raw = re.sub(r"^```(?:json)?\n?", "", response.text, flags=re.MULTILINE)
        raw = re.sub(r"```$",             "", raw,            flags=re.MULTILINE).strip()

        try:
            result = json.loads(raw)
        except json.JSONDecodeError as e:
            logger.error(json.dumps({"event": "json.parse_error", "error": str(e), "raw": raw[:500]}))
            return {**_ERROR_RESPONSE, "issues": ["Réponse du modèle non parseable"]}

    except Exception as e:
        logger.error(json.dumps({"event": "validate.error", "error": str(e), "user_id": user_id}))
        return {**_ERROR_RESPONSE, "issues": [f"Erreur: {str(e)}"]}

    logger.info(json.dumps({
        "event":         "validate.done",
        "user_id":       user_id,
        "document_type": result.get("document_type"),
        "valid":         result.get("valid"),
        "issues_count":  len(result.get("issues", [])),
        "latency_ms":    round((time.time() - start) * 1000),
    }))

    return result
