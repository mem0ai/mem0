#!/bin/sh
# All Python, formatting, packaging, and tests execute inside Docker.
set -eu
cd "$(dirname "$0")/../.."

if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ "$1" != --format ]; }; then
    echo "Usage: sh integrations/enola/check.sh [--format]" >&2
    exit 2
fi

docker build --target test -f integrations/enola/Dockerfile -t mem0-enola-test .
if [ "${1:-}" = --format ]; then
    docker run --rm --network none --entrypoint hatch \
        -v "$PWD/mem0/integrations:/app/mem0/integrations" \
        -v "$PWD/tests/integrations:/app/tests/integrations" \
        -v "$PWD/integrations/enola:/app/integrations/enola" \
        mem0-enola-test run enola:format
    docker build --target test -f integrations/enola/Dockerfile -t mem0-enola-test .
fi
docker run --rm --network none --entrypoint hatch mem0-enola-test run enola:lint
docker run --rm --network none --entrypoint hatch mem0-enola-test \
    run enola:python scripts/check-llms-txt-coverage.py
docker run --rm --network none mem0-enola-test
