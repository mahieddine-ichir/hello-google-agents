import json
import logging
import os
import sys

from google.adk.agents import Agent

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

# ── Prompt ────────────────────────────────────────────────────────────────────

_PROMPT_FILE = os.path.join(os.path.dirname(__file__), "prompt.txt")
FRAUD_PROMPT = open(_PROMPT_FILE).read()

# ── Tools ─────────────────────────────────────────────────────────────────────

def parse_documents(documents_json: str) -> dict:
    """
    Parse et valide le JSON des documents avant analyse.

    Args:
        documents_json: JSON string — liste de résultats validate_document.

    Returns:
        dict avec 'documents' (list) et 'count' (int).
    """
    try:
        documents = json.loads(documents_json)
        logger.info(json.dumps({"event": "parse.done", "count": len(documents)}))
        return {"documents": documents, "count": len(documents)}
    except json.JSONDecodeError as e:
        logger.error(json.dumps({"event": "parse.error", "error": str(e)}))
        return {"error": f"JSON invalide : {e}", "documents": [], "count": 0}


def format_fraud_result(
    fraude_detectee: bool,
    niveau_risque: str,
    alertes: list[str],
    resume: str,
) -> dict:
    """
    Formate et logue le résultat final de détection de fraude.

    Args:
        fraude_detectee: True si une fraude est détectée.
        niveau_risque: "faible", "moyen" ou "élevé".
        alertes: Liste des alertes identifiées.
        resume: Résumé textuel de l'analyse.

    Returns:
        dict structuré du résultat.
    """
    result = {
        "fraude_detectee": fraude_detectee,
        "niveau_risque":   niveau_risque,
        "alertes":         alertes,
        "resume":          resume,
    }
    logger.info(json.dumps({
        "event":           "fraud.done",
        "fraude_detectee": fraude_detectee,
        "niveau_risque":   niveau_risque,
        "alertes_count":   len(alertes),
    }))
    return result


# ── Agent ─────────────────────────────────────────────────────────────────────

fraud_agent = Agent(
    name="fraud_detection_agent",
    model="gemini-2.5-flash",
    instruction=f"""{FRAUD_PROMPT}

## Comportement attendu

1. Utilise `parse_documents` pour valider et parser le JSON reçu.
2. Analyse les incohérences entre documents (nom, date, adresse, etc.).
3. Utilise `format_fraud_result` pour retourner le résultat structuré.

Réponds UNIQUEMENT via `format_fraud_result` — jamais en texte libre.
""",
    tools=[parse_documents, format_fraud_result],
)