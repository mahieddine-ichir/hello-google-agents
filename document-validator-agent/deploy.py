import vertexai
from vertexai.preview import reasoning_engines
from agent import app

PROJECT_ID  = "communities-adhesion-agent"
LOCATION    = "us-central1"
STAGING_GCS = "gs://communities-adhesion-agent-re-staging"

EXISTING_RESOURCE = "projects/927256329380/locations/us-central1/reasoningEngines/7729791593393160192"

vertexai.init(project=PROJECT_ID, location=LOCATION, staging_bucket=STAGING_GCS)

requirements = [
    "google-cloud-aiplatform[reasoningengine,langchain]>=1.77.0",
    "google-adk>=1.0.0",  # ← bump version
]

if EXISTING_RESOURCE:
    print(f"Updating existing agent: {EXISTING_RESOURCE}")
    remote_agent = reasoning_engines.ReasoningEngine(EXISTING_RESOURCE)
    remote_agent.update(
        reasoning_engine=app,
        requirements=requirements,
        extra_packages=["./agent.py", "./prompt.txt"],
        display_name="french-document-validator",  # ← added
    )
else:
    print("Creating new agent...")
    remote_agent = reasoning_engines.ReasoningEngine.create(
        app,
        requirements=requirements,
        extra_packages=["./agent.py", "./prompt.txt"],
        display_name="french-document-validator",
        description="Validates French administrative documents (CNI, passeport, scolarité, CAF)",
    )
    print(f"Set EXISTING_RESOURCE = \"{remote_agent.resource_name}\" in deploy.py for future updates.")

print(f"\nDeployed! AGENT_RESOURCE={remote_agent.resource_name}")