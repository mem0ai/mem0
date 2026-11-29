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
COPY integrations/enola /app/integrations/enola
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

# Optional full SDK validation. This larger environment mirrors Mem0's dev
# dependency groups and also includes the Enola extra for the new tests.
FROM test AS sdk-test
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libgeos-dev libpq5 curl \
    && rm -rf /var/lib/apt/lists/*
COPY tests /app/tests
COPY server /app/server
COPY scripts/oss-to-platform-migrate.sh /app/scripts/oss-to-platform-migrate.sh
RUN hatch env create enola-sdk
# Existing SDK tests exercise the normal telemetry-enabled branches. The
# --network none runtime still blocks outbound traffic; Enola fixtures explicitly
# disable telemetry for their real local stores and child CLI processes.
ENV MEM0_TELEMETRY=true
RUN hatch run enola-sdk:python -c \
    'from mem0.vector_stores.pgvector import PSYCOPG_VERSION; assert PSYCOPG_VERSION == 3, "Full SDK tests require the installed psycopg3 driver and system libpq"'
# The broader extras enable Qdrant's optional BM25 encoder. Cache its resources
# at build time so real Mem0 writes do not retry downloads in offline tests.
ENV FASTEMBED_CACHE_PATH=/opt/fastembed-cache
RUN hatch run enola-sdk:python -c \
    'from fastembed import SparseTextEmbedding; list(SparseTextEmbedding(model_name="Qdrant/bm25").embed(["cache readiness"]))'
ENV HF_HUB_OFFLINE=1
RUN --network=none timeout 120 hatch run enola-sdk:python -c \
    'from fastembed import SparseTextEmbedding; list(SparseTextEmbedding(model_name="Qdrant/bm25").embed(["offline readiness"]))'
ENTRYPOINT ["hatch", "run", "enola-sdk:python", "-m", "pytest", "tests", "-ra", "-vv", "-o", "faulthandler_timeout=60", "--durations=20"]
