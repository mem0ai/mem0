# Build from the Mem0 repository root. No host Python environment is used.
FROM python:3.12.12-slim-bookworm AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends git libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
# Bootstrap the environment manager; project dependencies are managed by Hatch.
# Hatch <1.16.5 calls an interpreter-discovery API removed in virtualenv 21.
# Pin the compatible pair so a dependency update cannot reintroduce that failure.
RUN python -m pip install --no-cache-dir hatch==1.16.5 virtualenv==21.0.0 \
    && python -m pip check
ENV ENOLA_NO_UPDATE_CHECK=1 ENOLA_NO_PROMPTS=1 MEM0_TELEMETRY=false \
    PYTHONDONTWRITEBYTECODE=1 MEM0_DIR=/data/mem0
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY mem0 ./mem0
COPY integrations/enola/service.py /app/integrations/enola/service.py
RUN hatch env create enola
ENTRYPOINT ["hatch", "run", "enola:python", "-m", "mem0.integrations.enola"]

# The SDK under test is this checkout, not a published mem0ai release. The Enola
# executable comes from the optional extra, just as it will for SDK consumers.
FROM runtime AS test
RUN hatch build -t wheel
COPY tests/integrations /app/tests/integrations
COPY tests/__init__.py /app/tests/__init__.py
COPY scripts/check-llms-txt-coverage.py /app/scripts/check-llms-txt-coverage.py
COPY scripts/llms-txt-ignore.txt /app/scripts/llms-txt-ignore.txt
COPY docs /app/docs
ENV ENOLA_INTEGRATION_TESTS=1 ENOLA_WHEEL_TESTS=1
ENTRYPOINT ["hatch", "run", "enola:test", "-v"]
