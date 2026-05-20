"""
Deploy AdhesionEvaluator as a Vertex AI Reasoning Engine (plain class interface).

Usage:
    cd adhesion-agent
    python deploy.py

Paste the printed resource name into router-agent/agent.py as ADHESION_RESOURCE,
then redeploy there.
"""

import vertexai
from vertexai.preview import reasoning_engines
from agent import app

PROJECT_ID  = "communities-adhesion-agent"
LOCATION    = "us-central1"
STAGING_GCS = "gs://communities-adhesion-agent-re-staging"

# Paste resource name here after first deploy to update in-place.
EXISTING_RESOURCE = "projects/927256329380/locations/us-central1/reasoningEngines/5823009732410998784"

vertexai.init(project=PROJECT_ID, location=LOCATION, staging_bucket=STAGING_GCS)
print("Starting AbkApp deployment to Vertex AI...")

requirements = [
    "google-cloud-aiplatform[reasoningengine,langchain]>=1.77.0",
    "google-adk>=1.0.0",
]

if EXISTING_RESOURCE:
    print(f"Updating existing agent: {EXISTING_RESOURCE}")
    remote = reasoning_engines.ReasoningEngine(EXISTING_RESOURCE)
    remote.update(
        reasoning_engine=app,
        requirements=requirements,
        extra_packages=[
            "agent.py",
            "prompt.txt",
            "rules/petits_budgets.txt",
            "rules/etudiant.txt",
            "rules/jeunes_parents.txt",
            "rules/familles_nombreuses.txt",
        ],
    )
else:
    print("Creating new Reasoning Engine for AdhesionEvaluator...")
    remote = reasoning_engines.ReasoningEngine.create(
        app,
        requirements=requirements,
        extra_packages=[
            "agent.py",
            "prompt.txt",
            "rules/petits_budgets.txt",
            "rules/etudiant.txt",
            "rules/jeunes_parents.txt",
            "rules/familles_nombreuses.txt",
        ],
        display_name="adhesion-evaluator",
        description=(
            "Specialist: evaluates French community adhesion eligibility "
            "(famille nombreuse, étudiant, jeunes parents) from pre-validated document data."
        ),
    )
    print(f'\nSet EXISTING_RESOURCE = "{remote.resource_name}" in deploy.py for future updates.')

print(f"\n✅ Deployed: ADHESION_RESOURCE={remote.resource_name}")
print("→ Paste this into router-agent/agent.py as ADHESION_RESOURCE")
