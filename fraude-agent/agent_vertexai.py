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
FRAUD_PROMPT = open(_PROMPT_FILE).read()

# ── Query handler ─────────────────────────────────────────────────────────────

@app.query
def detect_fraud(documents_json: str) -> dict:
    """
    Detect fraud and inconsistencies across pre-validated documents.

    Args:
        documents_json: JSON string — list of validate_document results.

    Returns:
        dict with keys: fraude_detectee, niveau_risque, alertes, resume
    """
    from vertexai.generative_models import GenerativeModel

    start = time.time()
    model = GenerativeModel("gemini-2.5-flash")
    prompt = FRAUD_PROMPT.format(documents_json=documents_json)
    response = model.generate_content(prompt)

    raw = re.sub(r"^```(?:json)?\n?", "", response.text, flags=re.MULTILINE)
    raw = re.sub(r"```$",             "", raw,            flags=re.MULTILINE).strip()
    result = json.loads(raw)

    logger.info(json.dumps({
        "event":           "fraud.done",
        "fraude_detectee": result.get("fraude_detectee"),
        "niveau_risque":   result.get("niveau_risque"),
        "alertes_count":   len(result.get("alertes", [])),
        "latency_ms":      round((time.time() - start) * 1000),
    }))
    return result
