import json
import os
import sys

import vertexai
from vertexai.preview import reasoning_engines

from agent import fraud_agent

# ── Configuration ─────────────────────────────────────────────────────────────

PROJECT_ID     = os.environ.get("GOOGLE_CLOUD_PROJECT", "communities-adhesion-agent")
LOCATION       = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
STAGING_BUCKET = os.environ.get("STAGING_BUCKET",        "gs://communities-adhesion-agent-re-staging")
EXISTING_RESOURCE = os.environ.get("REASONING_ENGINE_RESOURCE", "projects/927256329380/locations/us-central1/reasoningEngines/7975877688852217856")

REQUIREMENTS = [
    "google-adk>=0.1.0",
    "google-cloud-aiplatform[reasoningengine]>=1.75.0",
]
EXTRA_PACKAGES = ["agent.py", "prompt.txt"]

vertexai.init(
    project=PROJECT_ID,
    location=LOCATION,
    staging_bucket=STAGING_BUCKET,
)

# ── Deploy ────────────────────────────────────────────────────────────────────

def deploy():
    app = reasoning_engines.AdkApp(
        agent=fraud_agent,
        enable_tracing=True,
    )
    if EXISTING_RESOURCE:
            print(f"🔄 Mise à jour de l'agent existant : {EXISTING_RESOURCE}")
            remote = reasoning_engines.ReasoningEngine(EXISTING_RESOURCE)
            remote.update(
                reasoning_engine=app,
                requirements=REQUIREMENTS,
                extra_packages=EXTRA_PACKAGES,
                display_name="Fraud Detection Agent",
            )
            print(f"✅ Mis à jour : {remote.resource_name}")

            return remote
    else:
        print("⏳ Création d'un nouvel agent...")
        remote = reasoning_engines.ReasoningEngine.create(
            app,
            requirements=REQUIREMENTS,
            display_name="Fraud Detection Agent",
            description="Détection de fraude sur documents pré-validés",
            extra_packages=EXTRA_PACKAGES,
            gcs_dir_name=STAGING_BUCKET,
        )
        print(f"✅ Créé : {remote.resource_name}")
        print(f"\n💡 Pour les prochains déploiements, exporte :")
        print(f"   export REASONING_ENGINE_RESOURCE={remote.resource_name}")

        return remote

# ── Test local ────────────────────────────────────────────────────────────────

def test_local():
    from google.adk.runners import InMemoryRunner
    from google.adk.sessions import InMemorySessionService
    from google.genai.types import Content, Part

    sample = [
        {
            "document_type": "CNI",
            "status": "valide",
            "nom": "Dupont",
            "prenom": "Jean",
            "date_naissance": "1985-03-12",
        },
        {
            "document_type": "Justificatif de domicile",
            "status": "valide",
            "nom": "Martin",           # ← incohérence volontaire
            "adresse": "12 rue de la Paix, Paris",
        },
    ]

    session_service = InMemorySessionService()
    runner = InMemoryRunner(
        agent=fraud_agent,
        session_service=session_service,
    )
    session = session_service.create_session(
        app_name=fraud_agent.name,
        user_id="test-user",
    )

    print("🧪 Test local en cours...")

    events = runner.run(
        user_id="test-user",
        session_id=session.id,
        new_message=Content(parts=[Part(text=json.dumps(sample))]),
    )

    for event in events:
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.text:
                    print(f"Agent : {part.text}")


# ── Query remote ──────────────────────────────────────────────────────────────

def query_remote(resource_name: str, documents_json: str):
    remote = reasoning_engines.ReasoningEngine(resource_name)

    # 1. Créer une session
    session = remote.create_session(user_id="prod-user")
    session_id = session["id"] if isinstance(session, dict) else session.id
    print(f"Session créée : {session_id}")

    # 2. Exécuter la query via le client d'exécution
    response = remote.execution_api_client.query_reasoning_engine(
        request={
            "name": resource_name,
            "input": {
                "user_id":    "prod-user",
                "session_id": session_id,
                "message":    documents_json,
            },
        }
    )
    print(response)

    # 3. Nettoyage session (optionnel)
    remote.delete_session(user_id="prod-user", session_id=session_id)

    # Voir toutes les méthodes disponibles
    # methods = [m for m in dir(remote) if not m.startswith("_")]
    # print("Méthodes disponibles :")
    # for m in methods:
    #     print(f"  - {m}")

    # ✅ AdkApp enregistre stream_query, pas query
    # for event in remote.stream_query(
    #     user_id="prod-user",
    #     message=documents_json,
    # ): print(event)

# ── List ──────────────────────────────────────────────────────────────────────

def list_deployments():
    engines = reasoning_engines.ReasoningEngine.list()
    if not engines:
        print("Aucun agent déployé.")
        return
    for e in engines:
        print(f"  {e.display_name:40s}  {e.resource_name}")


# ── Delete ────────────────────────────────────────────────────────────────────

def delete(resource_name: str):
    reasoning_engines.ReasoningEngine(resource_name).delete()
    print(f"🗑️  Supprimé : {resource_name}")


# ── Entrypoint ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "help"

    if command == "test":
        test_local()

    elif command == "deploy":
        remote = deploy()
        print(f"\n👉 Pour requêter :")
        print(f"   python deploy.py query {remote.resource_name} '<json>'")

    elif command == "query":
        if len(sys.argv) < 4:
            print("Usage: python deploy.py query <resource_name> '<json>'")
            sys.exit(1)
        query_remote(sys.argv[2], sys.argv[3])

    elif command == "list":
        list_deployments()

    elif command == "delete":
        if len(sys.argv) < 3:
            print("Usage: python deploy.py delete <resource_name>")
            sys.exit(1)
        delete(sys.argv[2])

    else:
        print("""
Usage:
  python deploy.py test                             # test local
  python deploy.py deploy                           # déployer sur Vertex AI
  python deploy.py list                             # lister les déploiements
  python deploy.py query <resource_name> '<json>'  # interroger
  python deploy.py delete <resource_name>           # supprimer
        """)