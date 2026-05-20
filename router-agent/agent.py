import asyncio
import concurrent.futures
import json
import logging
import os
import re
import sys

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
        from google.adk.agents import Agent
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService
        from google.adk.tools import FunctionTool
        from vertexai.preview import reasoning_engines

        vertexai.init()
        os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "1"

        def validate_document(gcs_uri: str, mime_type: str = "application/pdf") -> dict:
            """
            Validate a French administrative document via the FrenchDocumentValidator agent.

            Args:
                gcs_uri:   GCS URI of the document, e.g. gs://bucket/file.pdf
                mime_type: MIME type — application/pdf, image/png, or image/jpeg

            Returns:
                dict with keys: document_type, valid, issues, summary, extracted_data
            """
            agent1 = reasoning_engines.ReasoningEngine(DOC_VALIDATOR_RESOURCE)
            return agent1.validate_document(gcs_uri=gcs_uri, mime_type=mime_type)

        def detect_fraud(documents_json: str) -> dict:
            """
            Detect fraud and cross-document inconsistencies.

            Args:
                documents_json: JSON string — list of validate_document results.

            Returns:
                dict with keys: fraude_detectee, niveau_risque, alertes, resume
            """
            fraude = reasoning_engines.ReasoningEngine(FRAUDE_RESOURCE)
            return fraude.detect_fraud(documents_json=documents_json)

        def evaluate_adhesion(documents_json: str) -> dict:
            """
            Evaluate community adhesion eligibility from pre-validated document data.

            Args:
                documents_json: JSON string — list of validate_document results.

            Returns:
                dict with keys: tous_documents_valides, eligibilite, categories_accordees, resume
            """
            agent2 = reasoning_engines.ReasoningEngine(ADHESION_RESOURCE)
            return agent2.validate_adhesion(documents_json=documents_json)

        global _runner
        _runner = Runner(
            agent=Agent(
                name="adhesion_router",
                model="gemini-2.5-flash",
                instruction=INSTRUCTION,
                tools=[
                    FunctionTool(func=validate_document),
                    FunctionTool(func=detect_fraud),
                    FunctionTool(func=evaluate_adhesion),
                ],
            ),
            app_name="adhesion_router",
            session_service=InMemorySessionService(),
        )
        logger.info(json.dumps({"event": "setup.done"}))


app = App()

# ── Specialist resource names ─────────────────────────────────────────────────

DOC_VALIDATOR_RESOURCE = (
    "projects/927256329380/locations/us-central1/reasoningEngines/7729791593393160192"
)
FRAUDE_RESOURCE = (
    "projects/927256329380/locations/us-central1/reasoningEngines/7975877688852217856"
)
ADHESION_RESOURCE = (
    "projects/927256329380/locations/us-central1/reasoningEngines/5823009732410998784"
)

# ── ADK runner (initialised by App.set_up) ────────────────────────────────────

_runner = None

# ── Router instruction ────────────────────────────────────────────────────────

_PROMPT_FILE = os.path.join(os.path.dirname(__file__), "prompt.txt")
INSTRUCTION = open(_PROMPT_FILE).read()

# ── Query handler ─────────────────────────────────────────────────────────────

@app.query
def route_adhesion(documents: list, user_id: str = "anonymous", categories: list = []) -> dict:
    """
    Orchestrate the full adhesion check pipeline.

    Args:
        documents:  list of {"uri": "gs://...", "mime_type": "..."} dicts
        user_id:    user identifier
        categories: list of adhesion categories to evaluate,
                    e.g. ["etudiant", "jeunes_parents"]. Empty = all.

    Returns:
        dict with keys: tous_documents_valides, eligibilite, categories_accordees, resume
    """
    from google.genai import types

    doc_lines = "\n".join(f"- {d['uri']} ({d['mime_type']})" for d in documents)
    categories_line = (
        f"Catégories à évaluer : {', '.join(categories)}"
        if categories else
        "Catégories à évaluer : toutes (petits_budgets, etudiant, jeunes_parents)"
    )
    message = (
        f"Demande d'adhésion pour l'utilisateur '{user_id}'.\n"
        f"Documents soumis :\n{doc_lines}\n"
        f"{categories_line}"
    )

    async def _run() -> str:
        session = await _runner.session_service.create_session(
            app_name="adhesion_router",
            user_id=user_id,
        )
        content = types.Content(role="user", parts=[types.Part(text=message)])
        final_text = ""
        async for event in _runner.run_async(
            user_id=user_id,
            session_id=session.id,
            new_message=content,
        ):
            # is_final_response() marks the last model turn — that's our JSON output
            if hasattr(event, "is_final_response") and event.is_final_response():
                if event.content:
                    for part in event.content.parts or []:
                        if hasattr(part, "text") and part.text:
                            final_text += part.text
                break
            # fallback: collect all text parts for older ADK versions
            elif hasattr(event, "content") and event.content:
                for part in event.content.parts or []:
                    if hasattr(part, "text") and part.text:
                        final_text += part.text
        return final_text

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        raw = pool.submit(asyncio.run, _run()).result(timeout=300)

    raw = re.sub(r"^```(?:json)?\n?", "", raw, flags=re.MULTILINE)
    raw = re.sub(r"```$",             "", raw, flags=re.MULTILINE).strip()

    if not raw:
        logger.error(json.dumps({"event": "router.empty_response", "user_id": user_id, "message": message}))
        raise ValueError("Router agent returned an empty response — check agent logs for tool call failures")

    result = json.loads(raw)

    if categories:
        result["eligibilite"] = {
            k: v for k, v in result.get("eligibilite", {}).items() if k in categories
        }
        result["categories_accordees"] = [
            c for c in result.get("categories_accordees", []) if c in categories
        ]

    return result
