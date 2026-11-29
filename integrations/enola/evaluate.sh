#!/bin/sh
# Reuse the Compose server and private volumes; execute evaluation in Docker.
set -eu
cd "$(dirname "$0")/../.."
if [ "$#" -lt 2 ]; then
    echo "Usage: REPO_DIR=/absolute/mem0 sh integrations/enola/evaluate.sh IMAGE REPORT.json [evaluation options]" >&2
    exit 2
fi
evaluation_image=$1
evaluation_report=$2
shift 2
case "$evaluation_report" in
    ''|*/*|..|.) echo "REPORT must be a filename inside the data volume" >&2; exit 2 ;;
esac
evaluation_config=${MEM0_CONFIG:-$PWD/integrations/enola/mem0-config.json}
case "$evaluation_config" in /*) ;; *) evaluation_config="$PWD/$evaluation_config" ;; esac
docker run --rm \
    --network "${ENOLA_DOCKER_NETWORK:-enola-mem0_default}" \
    -e OPENAI_API_KEY \
    -v "${REPO_DIR:?Set REPO_DIR to the indexed Mem0 checkout}:/source:ro" \
    -v "$evaluation_config:/config.json:ro" \
    -v "$PWD/integrations/enola:/evaluation:ro" \
    -v "${ENOLA_TOKEN_VOLUME:-enola-mem0_enola-tokens}:/run/enola:ro" \
    -v "${ENOLA_MEMORY_VOLUME:-enola-mem0-ollama-data}:/data" \
    --entrypoint hatch "$evaluation_image" run enola:python /evaluation/evaluate.py \
    --repo /repo --source-root /source --repo-key github.com/mem0ai/mem0 \
    --cases /evaluation/evaluation-mem0.json --output "/data/$evaluation_report" "$@"
