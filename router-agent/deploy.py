import vertexai
from vertexai.preview import reasoning_engines
from agent import app

PROJECT_ID  = "communities-adhesion-agent"
LOCATION    = "us-central1"
STAGING_GCS = "gs://communities-adhesion-agent-re-staging"

EXISTING_RESOURCE = "projects/927256329380/locations/us-central1/reasoningEngines/2788005796028350464"

vertexai.init(project=PROJECT_ID, location=LOCATION, staging_bucket=STAGING_GCS)

requirements = [
    "google-cloud-aiplatform[reasoningengine,langchain]>=1.77.0",
    "google-adk>=1.0.0",
]

if EXISTING_RESOURCE:
    print(f"Updating existing router: {EXISTING_RESOURCE}")
    remote = reasoning_engines.ReasoningEngine(EXISTING_RESOURCE)
    remote.update(
        reasoning_engine=app,
        requirements=requirements,
        extra_packages=["agent.py", "prompt.txt"],
        display_name="adhesion-router-agent",
    )
else:
    print("Creating new router agent...")
    remote = reasoning_engines.ReasoningEngine.create(
        app,
        requirements=requirements,
        extra_packages=["agent.py", "prompt.txt"],
        display_name="adhesion-router-agent",
        description=(
            "A2A router: orchestrates FrenchDocumentValidator (Agent 1) and "
            "AdhesionEvaluator (Agent 2) for community adhesion checks."
        ),
    )
    print(f'Set EXISTING_RESOURCE = "{remote.resource_name}" in deploy.py for future updates.')

print(f"\nDeployed! ROUTER_RESOURCE={remote.resource_name}")
