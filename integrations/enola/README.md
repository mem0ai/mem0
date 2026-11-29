# Code linked memories with Mem0 and Enola

This integration lives in the Mem0 Python SDK at `mem0.integrations.enola`.
The `enola` optional extra installs the Enola executable and MCP client; it adds
no dependency to a normal Mem0 installation. From this repository checkout:

```sh
hatch env create enola
hatch run enola:python -m mem0.integrations.enola --help
```

After this change is merged and released, users can install it with
`pip install 'mem0ai[enola]'`. Existing published Mem0 releases do not include it.

Store notes in Mem0 with Enola symbol identities and code versions. Retrieve them
by meaning or by their relationship to code, then check whether the code changed.
A rewritten symbol prompts review; it does not prove a note false. Unchanged code
does not prove the note true.

The default backend is a resident Enola server over MCP Streamable HTTP. Enola
owns graph traversal, interface dispatch and stamp checks. Mem0 owns memory text
and embeddings. A scoped SQLite anchor index maps symbols to memory IDs. The
adapter does not copy the entire graph into Mem0 or regenerate it on each HTTP
query. A CLI/artifact backend remains available for standalone use.

## Start with Docker Compose

From the repository root:

```sh
export REPO_DIR=/absolute/path/to/payments

sh integrations/enola/start.sh
```

No API key or host Ollama installation is required. The first start downloads
the embedding model; subsequent starts reuse its Docker volume.
The script starts the resident services with Compose, then runs the model
preparation job. Plain `compose up` starts Ollama but does not pull its model.

This starts these services:

- `ollama` runs the local embedding server, without publishing a host port.
- `ollama-model` downloads and warms `nomic-embed-text:v1.5`, checks its 768
  dimensions, and exits successfully. Model startup stays outside application reads.
- `bootstrap` creates a private bearer token and indexes the repository once.
- `enola` serves that graph from memory, with read-only access to the repository.
- `indexer` checks for repository changes every five seconds. It invokes
  `enola --generate` without `--force`, retaining the unchanged-tree check and
  extraction cache. The HTTP server reloads completed snapshots independently.

No service port is published to the host. The token is shared through a Docker
volume and is not printed or baked into an image. Snapshot files normally go into
`.enola/` in the mounted repository; add that directory to its `.gitignore`. Use a
regular Git clone. A linked worktree also needs its common Git directory available
at the path referenced by `.git` for Git provenance to work.

Save a note about a real function at `billing.py:1`:

```sh
docker compose -f integrations/enola/compose.yaml run --rm adapter \
  --repo /repo --repo-key github.com/acme/payments --user-id alice \
  --config /config.json remember --at billing.py:1 'Retry returns two attempts.'
```

Use the same global arguments with these commands:

```text
recall 'What should I know about retries?' --top-k 10
recall-code --at billing.py:1 --direction both --max-depth 2 --limit 100
validate --limit 100
index-status
```

`repo-key` is a stable, application-chosen identity including the organization or
fork; a basename is insufficient. User and repository scope are applied to every
memory query and checked on records fetched by ID. These filters supplement the
store's access controls. Qdrant storage, history, the anchor index and the write
ledger persist in the `memory-data` volume, named `enola-mem0-ollama-data` by
default. Ollama uses the separate `enola_memories_nomic_v15` collection. Previous
OpenAI data in `enola-mem0-data` is retained; it is not silently mixed, migrated,
or re-embedded. `ENOLA_MEMORY_VOLUME` selects a different data volume. Local Qdrant supports one adapter
process using its storage path at a time; use a supported server backend for
concurrent clients. Share the same anchor-index/write-ledger database between
writers. Separate ledgers cannot guarantee duplicate prevention or index coverage.

The CLI emits one JSON document on stdout and diagnostics on stderr. Failed
operations exit nonzero. `needs_review` is a successful check result, not a process
failure. This integration supports one repository per served graph.

## Model and embedding requirements

`remember` uses `infer=False`: Mem0 stores the exact note, bypassing LLM fact
extraction. Saving notes and semantic `recall` still require embeddings. The default
configuration uses local Ollama embeddings through its OpenAI-compatible API.
The `openai` provider name selects the wire protocol; requests go only to
`http://ollama:11434/v1`, using a dummy local key. The initialized LLM client has
an unavailable loopback endpoint, so accidental inference fails instead of
calling a cloud service. No chat model is downloaded. No models or API keys are
needed for `graph`; running just that adapter command does not depend on Ollama.

Ollama is pinned to `ollama/ollama:0.40.19`; the model is
`nomic-embed-text:v1.5` with 768 dimensions. The CPU Docker setup is portable but
is not guaranteed to match cloud embedding latency. The model is warmed once
and kept loaded for 24 hours after use. Benchmark on the target hardware.

For an existing OpenAI store, select `mem0-config-openai.json` and set
`ENOLA_MEMORY_VOLUME=enola-mem0-data`; that optional configuration still requires
`OPENAI_API_KEY`. For metadata-only access to that old store, select
`mem0-config-openai-metadata-only.json` instead. Changing models requires a
separate vector collection and index/ledger, or an explicit re-embedding migration.

`recall-code`, `validate`, index maintenance and reconciliation use metadata only.
For an existing default Qdrant store, they can run with no embedding server by setting:

```sh
export MEM0_CONFIG=./mem0-config-metadata-only.json
export MEM0_METADATA_ONLY=1
```

That explicit configuration opens the same collection with dummy client keys and
unavailable loopback model endpoints. It makes no embedding or LLM requests for
metadata operations. The metadata-only flag rejects `remember` and semantic
`recall` before any backend request or pending write is created. It is
not a fake memory store. Keep collection settings and embedding dimensions aligned
with the store when adapting the file to a different configuration.

## Inspect the graph without memory configuration

```sh
docker compose -f integrations/enola/compose.yaml run --rm adapter \
  --repo /repo graph --at billing.py:1 --direction both --max-depth 2
```

`incoming` follows callers; `outgoing` follows callees. `both` is the union of
those two directional walks, not an alternating walk through siblings. Repeat
`--at` for multiple exact symbol locations. The default relation kind is `calls`;
repeat `--relation` to include other extracted kinds. Selecting `imports` from a
symbol does not implicitly select its module.

The HTTP backend calls Enola's native `traverse`, retrieves fact metadata through
paginated `query_facts`, and resolves missing symbol IDs with `locate(names=...)`.
The name lookup is joined on the exact repository, canonical name, and file;
suffix matches and declarations in other files are never substituted. Non-symbol
facts without IDs remain unresolved. Nodes include locations,
body versions and graph distances. Native graph names can represent overloads or
several fact kinds; the output retains declaration/conflation and
`through_interface` information. HTTP edges mapped onto declaration IDs carry
`precision: graph_name`. A possible interface dispatch is not a definite call.
Unresolved nodes remain visible as unresolved references rather than invented
fact identities.

The CLI backend reads validated artifacts and follows resolved `target_id`
references. It unions duplicate records' locations and edges and counts historical
facts without IDs. It does not reproduce the HTTP engine's interface dispatch or
name-family expansion. Its `via` fields describe traversal steps; HTTP native walk
metadata is returned in `stats.walks` instead. The common memory behaviour is tested
against both backends; these precision differences remain explicit.

`stats.truncated` reports node limits. The CLI backend also reports unseen
neighbors beyond its hop limit; HTTP returns the native traversal statistics and
leaves `depth_limited` unknown. Graph limits do not guarantee complete extraction;
read the snapshot quality signals and unresolved-reference information.

## Indexed code recall and continuation

Every confirmed save or reconciled write updates the anchor index transactionally.
`recall-code` queries that index for graph identities and same-repository/body-hash
move candidates, fetches only those memory IDs from Mem0, and batch-checks stamps
with Enola. Changed or ambiguous code retains its review warnings; candidates are
never accepted as verified moves merely because their hashes match.

Target notes rank first, then one-hop and two-hop notes. The response includes
`graph_matches`, `graph_distance`, index status and a `next_cursor`. To continue:

```text
recall-code --at billing.py:1 --max-depth 2 --limit 100 --cursor <next_cursor>
```

Keep the query unchanged. A changed snapshot or index revision invalidates the
cursor and requires restarting. Limits bound indexed candidates checked per page;
unrelated same-body candidates can be rejected by Enola, so a page with no notes
can still have a continuation cursor. `memory_scan.truncated` and graph truncation
are separate. Deleted remote IDs are reported in `missing_memories`; malformed
anchors are reported as unverified.

An existing Mem0 store with a new ledger starts with an incomplete index. Rebuild
it explicitly before code recall:

```text
index-status
reindex --limit 10000
```

Reindexing either reads the entire scoped store within the supplied bound or
refuses to replace the index partially. Increase the bound if it is exceeded. It
uses Mem0's OSS `get_all` API, whose interface has no continuation cursor; the
normal indexed recall path provides its own keyset pagination. Scope counts,
unverified records and pending writes remain visible in `index-status`. Writes or
metadata edits made outside this adapter can use targeted `sync` notifications.
Use `reindex` when changed IDs are unknown; this integration does not subscribe
to external Mem0 mutations automatically.

## Freshness guards, named anchors, and compatibility

These saves require the desired indexed version before doing any memory write:

```text
remember --symbol billing.retry --expected-snapshot-id <operator-issued-id> 'Retries must be idempotent.'
remember --at billing.py:1 --expected-commit <full-sha> 'Retries must be idempotent.'
```

`expected_commit` requires both the exact SHA and a clean indexed tree. It checks
committed content, not whether subsequent uncommitted filesystem edits have been
indexed. For those, obtain the expected snapshot ID from the indexing job. Passing
an old receipt's own ID back to the server does not establish source freshness.
Without either option, existing saves retain their original request pattern.

`--symbol` uses a batched `locate(names=...)` lookup. Ambiguous names report the
candidate IDs, files, and lines. Qualify the name or pass `--symbol-id <id>`; for
overloads sharing one ID, use `--at` to pick the declaration. Repeat flags for
multiple anchors. The Python API accepts `symbols`, `symbol_ids`,
`expected_snapshot_id`, and `expected_commit` as keyword arguments to `remember`.

Run `--repo /repo check-server` through the adapter CLI, or call
`backend.check_compatibility()` at application startup. The preflight checks the
live server's required tools and input fields and reports its version. Successful
results are cached per backend instance; `force=True` refreshes the cache after
deployments. Discovery is explicit and adds no requests to normal recall.

## Reconcile external updates without a full scan

After a direct Mem0 mutation, notify the affected scope:

```python
memory.update(memory_id, "Updated note")
notes.sync([memory_id])

memory.delete(memory_id)
notes.sync([memory_id])
```

The CLI equivalent is `sync --memory-id <id>`, with repeated flags for a batch of
up to 1000 IDs. It fetches current records by ID and atomically updates or removes
their local index entries. A failed batch rolls back; repeat notifications are
safe. Scope changes remove the old scope's entry without exposing another user's
memory. Index revisions invalidate old recall cursors. Sync neither sends
embeddings nor queries the graph or the entire memory store.

For asynchronous writes, deliver IDs and their user/repository scope through a
durable event queue, and acknowledge only after sync succeeds. Delete events
must retain the original scope. The worker reads current records, so it does not
replay stale event payloads. A new index still requires a complete initial
rebuild if memories already exist. Unknown mutations require a scheduled
`reindex`; automatically discovering arbitrary external changes requires a
change feed or a scan. Neither is added to normal recall.

## Snapshot freshness and write recovery

HTTP `refresh` reads served provenance; it never indexes. Responses identify their
snapshot and generation time. Stamp and graph queries check receipt identity
before and after their work and abort when a reload is observed. They do
not pin a server snapshot across multiple calls. A server reload can require a
retry. "Current" means current relative to that served snapshot, not a promise
that every filesystem edit has already been indexed. Indexer failures and the
server's reload delay can leave a previous snapshot in service; inspect logs and
provenance. Configure `ENOLA_INDEX_INTERVAL` for the polling cadence.
When anchoring a note after a local edit, wait for indexing and verify that the
returned symbol is the one you intend; an unchanged served receipt alone does not
prove the server has indexed that edit.

The write key combines user, repository, exact note text and symbol versions.
Line shifts and unrelated graph changes do not duplicate a note. A pending ledger
record is persisted before the Mem0 write. After a lost response, a matching visible
memory is reconciled without retransmission. Inspect or resolve uncertainty with:

```text
index-status
reconcile <write-key>
```

Only after independently confirming that a pending write did not occur, use:

```text
reconcile <write-key> --confirm-absent
```

This clears the pending marker; it does not resend. Retry the save explicitly if
appropriate. Pending writes prevent claiming complete indexed recall. Existing
three-column ledgers are upgraded in place; uncertain legacy writes remain
uncertain until reconciled. Recall, validation and reindexing never rewrite or
delete memory text. Operator decisions remain necessary for content changes.

## Python API and standalone CLI backend

Application code in the runtime image can use the synchronous API:

```python
from mem0 import Memory
from mem0.integrations.enola import HttpEnola
from mem0.integrations.enola import CodeMemory

enola = HttpEnola("/repo", "http://enola:7341/mcp", token)
adapter = CodeMemory(
    Memory.from_config(config),
    enola,
    user_id="alice",
    repo_key="github.com/acme/payments",
    ledger="/data/writes.sqlite",
)
adapter.remember("Retry returns two attempts.", locations=["billing.py:1"])
notes = adapter.recall_code(["billing.py:1"])
```

Async applications should run this synchronous API in a worker thread. The MCP
client opens a short authenticated session for each tool call; the fixed-graph
server retains and shares the graph. No LLM drives these tool calls.

For a standalone backend, select `--backend cli`, mount the repository, and omit
HTTP credentials. For example, after building the runtime image:

```sh
docker run --rm --network none \
  --mount "type=bind,src=$REPO_DIR,dst=/repo" \
  enola-mem0 --backend cli --repo /repo graph --at billing.py:1
```

The Python equivalent is `Enola('/repo')` from `mem0.integrations.enola`. This backend generates
with `--force` to discover the configured output directory, validates receipt
format, counts and hashes, then uses `locate --facts`. It checks whole-symbol
versions rather than cited-line versions. A broken `ENOLA_PATH` is authoritative;
it never falls back silently or installs a binary at runtime. Subprocesses use
argument arrays, timeouts and `ENOLA_NO_UPDATE_CHECK=1`/`ENOLA_NO_PROMPTS=1`.
Configured external providers retain their own network behaviour.

## Docker verification

From the Mem0 repository root:

```sh
sh integrations/enola/check.sh --format
```

This formats the new Python files inside Docker, rebuilds the image, runs lint
and documentation coverage, and runs the unit, integration, and wheel tests with
external networking disabled. Omit `--format` for a read-only style check.
To build and run just the tests:

```sh
docker build --target test -f integrations/enola/Dockerfile -t mem0-enola-test .
docker run --rm --network none mem0-enola-test
```

This installs the SDK from the checkout with Hatch, including its optional
`enola` dependencies. The tests exercise real Mem0, local Qdrant, and the pinned
Enola executable over both CLI and a resident HTTP server. An in-process HTTP
embedding stub keeps tests offline; unexpected inference requests fail. These
tests check integration behavior, not semantic retrieval quality.

To format the new files, then check lint and documentation coverage, all inside
Docker (the format command updates files in this checkout):

```sh
docker run --rm --network none --entrypoint hatch \
  -v "$PWD/mem0/integrations:/app/mem0/integrations" \
  -v "$PWD/tests/integrations:/app/tests/integrations" \
  -v "$PWD/integrations/enola:/app/integrations/enola" \
  mem0-enola-test run enola:format
docker run --rm --network none --entrypoint hatch mem0-enola-test run enola:lint
docker run --rm --network none --entrypoint hatch mem0-enola-test \
  run enola:python scripts/check-llms-txt-coverage.py
```

Rebuild the image after formatting before running lint and tests. The Docker
build bootstraps Hatch 1.16.5 and virtualenv 21.0.0 with pip, checks their installed
dependencies, and uses Hatch to manage the project dependencies.

Compatibility target: this Mem0 checkout, Python 3.12, `enola-cli==0.5.4`, and
`mcp==1.26.0`. No source-built Enola binary or separately published adapter is
required. The tests are opt-in outside Docker via `ENOLA_INTEGRATION_TESTS=1`.
Importing Mem0 does not start Enola or enable code-linked memory automatically.

## Real-repository quality and performance evaluation

The opt-in evaluator uses the actual Mem0 repository, real Mem0/Qdrant, and your
configured embedding provider. It seeds two explicitly judged notes against
`Memory.add` and `Memory.search`, resolves locations from Python declarations,
and evaluates graph and semantic queries. This is a small starting dataset,
not a comprehensive retrieval-quality claim. Add team-specific judgments and a
representative note corpus before using the results for a production decision.

Keep the previously passing Docker image before rebuilding:

```sh
docker tag mem0-enola-test mem0-enola-before
sh integrations/enola/check.sh --format
```

Start the Compose server with `REPO_DIR` pointing at the Mem0 checkout. The
default embedding configuration uses the local Ollama service without credentials:

```sh
export REPO_DIR=/absolute/path/to/mem0
docker compose -f integrations/enola/compose.yaml up --build --wait
docker compose -f integrations/enola/compose.yaml run --rm ollama-model
sh integrations/enola/evaluate.sh mem0-enola-before evaluation-before.json --seed
sh integrations/enola/evaluate.sh mem0-enola-test evaluation-after.json \
  --baseline /data/evaluation-before.json
```

`evaluate.sh` mounts the same evaluator into both images, so the baseline uses
the old SDK rather than accidentally importing candidate source. Both runs use
the same server, private token volume, corpus, scope, and saved memory-ID
manifest. Seeding is explicit and writes only to the `enola-evaluation` user
scope. Normal timed runs only read. Reports persist in `enola-mem0-ollama-data` and are
also printed as JSON. Do not run concurrent local-Qdrant clients on that volume.
Set `ENOLA_DOCKER_NETWORK` or `ENOLA_TOKEN_VOLUME` when using different Compose
names. `MEM0_CONFIG` may select another working provider configuration.

Reports include cold-read latency, warm p50/p95, per-query backend call counts,
precision@k (relevant hits divided by k), recall@k, reciprocal rank, and saved
anchor statuses. Preflight startup cost is reported separately. The comparison
rejects changed workloads, snapshots, corpora, scopes, or embedding profiles.
It exits nonzero for increased cold/p50/p95 latency, extra backend calls, reduced
relevance, or incorrect refactoring status. The default measured latency
regression allowance is zero; `--max-regression-percent` can set an explicit
allowance. Repeat measurements on a stable, otherwise idle environment: a zero
threshold is sensitive to scheduling and network noise, and is not a universal
proof of zero overhead. Startup preflight is opt-in and is not hidden in reads.

To evaluate refactoring, keep the seeded notes and manifest, then change a
disposable clone and let Enola reindex. Do not reseed: that would replace the
versions being checked. Adjust each note's `expected_status` in a copied dataset
(`current` for line shifts, `moved` for a verified move, `rewritten` for a body
change), update target paths after moves, and pass `--cases /evaluation/<file>`.
Run without `--baseline` because the snapshot/workload changed. The report
checks the original saved notes against the refactored real source. Never
perform these mutations in a working repository with unrelated changes.
`--skip-semantic` isolates graph retrieval, but seeding still requires embeddings.

## Live Ollama smoke test

After `start.sh` finishes, build and format the test image with
`sh integrations/enola/check.sh --format`, then run:

```sh
docker run --rm --network enola-mem0_default --entrypoint hatch \
  -e ENOLA_OLLAMA_TESTS=1 mem0-enola-test run enola:python -m pytest \
  tests/integrations/enola/test_ollama_provider.py -v
```

This uses real Ollama embeddings, Mem0, Qdrant, and Enola in a temporary test
repository and memory store. It verifies saves, semantic recall, and code checks
with no OpenAI credential, rejects LLM inference, and verifies metadata recall
does not request embeddings. It is skipped by the standard offline suite. This
single-note smoke test checks wiring, not retrieval quality across a corpus.

## Full SDK test suite

The focused `check.sh` run does not establish that all Mem0 SDK tests pass. To
run the whole `tests/` tree in Docker, with Mem0's broader development dependency
groups and the Enola extra managed by Hatch:

```sh
docker build --target sdk-test -f integrations/enola/Dockerfile \
  -t mem0-enola-sdk-test .
docker run --rm --network none mem0-enola-sdk-test
```

This is a larger image than the focused test image. The run must finish with
exit code zero and no failed tests or collection errors. Review skipped tests;
provider/service-specific skips do not establish coverage of those integrations.
The live Ollama test remains opt-in and is run separately as described above.
The default image validates Python 3.12, not the full supported Python matrix.
If dependency setup or existing tests fail, investigate them rather than treating
the focused Enola results as a passing full SDK run.

The broader dependencies enable Qdrant's optional FastEmbed BM25 encoder. Its
resources are downloaded during the image build and verified in a networkless
build step. Test execution uses the cached resources with Hugging Face offline
mode, avoiding model-download retries during real Mem0 writes. Provider unit
tests retain their normal mocks. Verbose test names, 60-second diagnostic stack
dumps, and the 20 slowest tests make long waits visible; a stack dump does not
terminate the test or count as a test failure.

The full-suite image includes the migration shell script, curl, and system libpq
for psycopg3. It verifies the selected driver during the build. Existing SDK
tests run with their default telemetry-enabled branches; outbound traffic is
still blocked by `--network none`. Enola's real local-store fixtures disable
telemetry within their own scope, including child CLI processes, and restore
the SDK defaults afterwards. The normal application image keeps telemetry off.
