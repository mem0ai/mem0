"""Docker-only service lifecycle: bootstrap, index, serve, and authenticated health."""

import json
import os
import secrets
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

from mem0.integrations.enola import Enola


def prepare_ollama():
    """Pull and warm the pinned embedding model once, outside application reads."""
    model = "nomic-embed-text:v1.5"

    def post(path, payload, timeout):
        request = Request(
            "http://ollama:11434" + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)

    with urlopen("http://ollama:11434/api/tags", timeout=10) as response:
        installed = json.load(response).get("models", [])
    if not any(item.get("name") == model or item.get("model") == model for item in installed):
        result = post("/api/pull", {"model": model, "stream": False}, 1800)
        if result.get("status") != "success":
            raise RuntimeError(f"Ollama model download failed: {result}")
    result = post(
        "/v1/embeddings",
        {"model": model, "input": ["Enola embedding readiness"], "dimensions": 768, "encoding_format": "float"},
        120,
    )
    vectors = result.get("data") or []
    if len(vectors) != 1 or len(vectors[0].get("embedding", [])) != 768:
        raise RuntimeError("Ollama returned unexpected embedding dimensions; expected 768.")
    print(f"Ollama ready: {model}, 768 dimensions. No inference model is required.")


def main():
    command = sys.argv[1]
    if command == "prepare-ollama":
        prepare_ollama()
        return
    repo = os.environ.get("ENOLA_REPO", "/repo")
    token_file = Path(os.environ.get("ENOLA_TOKEN_FILE", "/run/enola/token"))
    if command == "health":
        from mem0.integrations.enola import HttpEnola

        HttpEnola(repo, "http://127.0.0.1:7341/mcp", token_file.read_text(), timeout=5).refresh()
        return
    os.chdir(repo)
    enola = Enola(repo)
    if command == "bootstrap":
        token_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(descriptor, "w") as stream:
                stream.write(secrets.token_hex(32) + "\n")
        token_file.chmod(0o600)
        result = enola.run("--generate", str(enola.repo))
        print(result.stderr, file=sys.stderr)
    elif command == "serve":
        os.execve(
            enola.executable,
            [
                enola.executable,
                "serve",
                "--http",
                "0.0.0.0:7341",
                "--root",
                str(enola.repo),
                "--token-file",
                str(token_file),
                str(enola.repo),
            ],
            enola.env,
        )
    elif command == "index":
        interval = float(os.environ.get("ENOLA_INDEX_INTERVAL", "5"))
        if interval < 1:
            raise ValueError("ENOLA_INDEX_INTERVAL must be at least one second")
        while True:
            try:
                # No --force. Enola's unchanged-tree check and extraction cache
                # decide when a new snapshot needs to be built.
                result = enola.run("--generate", str(enola.repo))
                print(result.stderr, file=sys.stderr, flush=True)
            except Exception as error:
                print(f"Index refresh failed; served snapshot may be stale: {error}", file=sys.stderr, flush=True)
            time.sleep(interval)
    else:
        raise ValueError("Choose bootstrap, serve, index or health")


if __name__ == "__main__":
    main()
