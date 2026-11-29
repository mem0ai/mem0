"""Docker-only service lifecycle: bootstrap, index, serve, and authenticated health."""

import os
import secrets
import sys
import time
from pathlib import Path

from mem0.integrations.enola import Enola


def main():
    command = sys.argv[1]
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
