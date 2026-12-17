"""Exercise rollback against a disposable Docker Compose project on the TEI host."""
import json
import os
from pathlib import Path
import secrets
import tempfile
import subprocess as sp
import update


def drill():
    os.umask(0o077)
    root = Path.cwd()
    original = update.current_image()
    project = "sbrecovery" + secrets.token_hex(4)
    run = update.run
    with tempfile.TemporaryDirectory(dir=root) as d:
        os.chdir(d)
        os.environ["COMPOSE_PROJECT_NAME"] = project
        try:
            Path("data").mkdir()
            run("docker", "run", "--rm", "--network=none", "--user", f"{os.getuid()}:{os.getgid()}",
                "-v", f"{d}/data:/data", "--entrypoint", "/silverbullet", original, "setup", "/data",
                "--admin", "test:" + secrets.token_hex(20), "--space", "Test", "--space-folder", "spaces/test")
            Path("data/server.json").write_text(json.dumps({"search": {"model": "remote-granite-97m-r2"}}))
            data = Path("data/spaces/test/test.md")
            data.parent.mkdir(exist_ok=True, parents=True)
            data.write_text("A private rollback test")
            source = (root / "compose.yaml").read_text()
            source = source.replace("../tei/.env", str(root.parent / "tei/.env"))
            source = source.replace("127.0.0.1:18383:3000", "127.0.0.1::3000")
            source = source.split("      caddy-net:")[0]
            assert "embedding-internal: {}" in source and "18383" not in source
            source += """      default: {}
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:3000/.instance"]
      interval: 2s
      retries: 5
networks:
  embedding-internal:
    external: true
"""
            Path("compose.yaml").write_text(source)
            update.up(original)
            # An absent local image with --pull never must force a real rollback.
            backup = update.STORE / "backup-1"
            try:
                update.switch(original, "local/" + project + ":absent", backup)
            except RuntimeError as e:
                print("Expected failure:", e)
            else:
                raise RuntimeError("Missing image unexpectedly worked")
            assert Path("compose.yaml").read_text() == source and data.read_text() == "A private rollback test"
            assert not (update.STORE / "switching.json").exists()
            sp.run(["sha256sum", "-c", "SHA256SUMS"], cwd=backup, check=True)
            update.health(original)
            print("PASS rollback: previous image healthy, original bytes preserved")
        finally:
            if Path("compose.yaml").is_file():
                run("docker", "compose", "down", "-t", "10")
            os.chdir(root)


if __name__ == "__main__":
    drill()
