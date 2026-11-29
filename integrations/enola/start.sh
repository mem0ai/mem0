#!/bin/sh
# Start resident services, then explicitly prepare the local embedding model.
set -eu
cd "$(dirname "$0")/../.."
docker compose -f integrations/enola/compose.yaml up --build --wait
docker compose -f integrations/enola/compose.yaml run --rm ollama-model
