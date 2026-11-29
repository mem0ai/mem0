# Enola snapshot import

Import Enola architecture evidence into an existing Mem0 OSS `Memory` instance.
See [the integration guide](../../docs/integrations/enola.mdx) for usage.

From the repository root, using the project's Python environment:

```sh
hatch env create enola
hatch run enola:lint
hatch run enola:test
ENOLA_INTEGRATION_TESTS=1 hatch run enola:test
hatch build -t wheel
ENOLA_WHEEL_TESTS=1 hatch run enola:test
```

Unit tests cover artifact validation, identities, updates, scoped pruning, and
failure handling. Opt-in tests use real Enola and Mem0/Qdrant with the model
provider stubbed. No integration-specific services or model downloads are needed.
