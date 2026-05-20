"""
AdhesionEvaluator — decorator-based Reasoning Engine.

Uses a lightweight App class that supports the @app.query decorator pattern,
backed by google-genai (the same SDK ADK is built on).
"""

import json
import logging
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
    """
    Decorator-based wrapper for Vertex AI Reasoning Engine.

    Usage:
        app = App()

        @app.query
        def my_handler(arg: str) -> dict:
            ...

    register_operations() exposes the decorated function under its own name
    so Vertex AI can inspect its real signature and parameters.
    """

    def __init__(self):
        self._fn = None

    def query(self, fn):
        """@app.query decorator — registers fn as the query handler."""
        self._fn = fn
        return fn

    def register_operations(self):
        """Tells the Reasoning Engine to expose the decorated function directly."""
        return {"": [self._fn.__name__]}

    def __getattr__(self, name):
        if name == "_fn":
            raise AttributeError(name)
        if self._fn is not None and name == self._fn.__name__:
            return self._fn
        raise AttributeError(name)

    def set_up(self):
        import os
        import vertexai
        vertexai.init()
        os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "1"
        logger.info(json.dumps({"event": "setup.done"}))


app = App()

# ── Prompt ────────────────────────────────────────────────────────────────────

import os as _os

_PROMPT_FILE = _os.path.join(_os.path.dirname(__file__), "prompt.txt")
EVALUATION_PROMPT = open(_PROMPT_FILE).read()

ALL_CATEGORIES = ["petits_budgets", "etudiant", "jeunes_parents", "familles_nombreuses"]
_BASE_DIR  = _os.path.dirname(_os.path.abspath(__file__))
_RULES_DIR = _os.path.join(_BASE_DIR, "rules")

def _load_rules(categories: list) -> str:
    parts = []
    for cat in categories:
        # try rules/ subdir first, fall back to flat layout (RE may unpack flat)
        for path in [
            _os.path.join(_RULES_DIR, f"{cat}.txt"),
            _os.path.join(_BASE_DIR, f"{cat}.txt"),
        ]:
            if _os.path.exists(path):
                parts.append(open(path).read().strip())
                break
        else:
            logger.warning(json.dumps({"event": "rules.missing", "category": cat}))
    return "\n\n".join(parts)

# ── Query handler ─────────────────────────────────────────────────────────────

@app.query
def validate_adhesion(documents_json: str) -> dict:
    """
    Evaluate community adhesion eligibility from pre-validated document data.

    Args:
        documents_json: JSON string — list of validate_document results.

    Returns:
        dict with keys: tous_documents_valides, problemes_documents,
                        eligibilite, categories_accordees, resume
    """
    from vertexai.generative_models import GenerativeModel

    start = time.time()
    rules = _load_rules(ALL_CATEGORIES)

    model = GenerativeModel("gemini-2.5-flash")
    prompt = EVALUATION_PROMPT.format(rules=rules, documents_json=documents_json, categories_json="[]")
    response = model.generate_content(prompt)

    raw = re.sub(r"^```(?:json)?\n?", "", response.text, flags=re.MULTILINE)
    raw = re.sub(r"```$",             "", raw,            flags=re.MULTILINE).strip()
    result = json.loads(raw)

    logger.info(json.dumps({
        "event":                "evaluate.done",
        "categories_accordees": result.get("categories_accordees", []),
        "latency_ms":           round((time.time() - start) * 1000),
    }))
    return result
