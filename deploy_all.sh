#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"

echo "==> [1/5] document-validator-agent"
cd "$ROOT/document-validator-agent" && python3 deploy.py

echo "==> [2/5] fraude-agent"
cd "$ROOT/fraude-agent" && python3 deploy.py

echo "==> [3/5] adhesion-agent"
cd "$ROOT/adhesion-agent" && python3 deploy.py

echo "==> [4/5] router-agent"
cd "$ROOT/router-agent" && python3 deploy.py

echo "==> [5/5] community-adhesion-api (Cloud Run)"
cd "$ROOT/community-adhesion-api" && gcloud run deploy agent-api \
  --source . \
  --region us-central1 \
  --set-env-vars "PROJECT_ID=communities-adhesion-agent,GCS_BUCKET=communities-adhesion-agent-french-doc-validator-docs,ROUTER_RESOURCE=projects/927256329380/locations/us-central1/reasoningEngines/2788005796028350464"

echo ""
echo "All done."
