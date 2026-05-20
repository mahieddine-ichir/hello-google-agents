uv run --with google-genai python3 -c '
from google import genai
client = genai.Client(vertexai=True, project="communities-adhesion-agent", location="us-central1")
for m in client.models.list(): print(m.name)
'
