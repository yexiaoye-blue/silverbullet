"""Check semantic-only retrieval with disposable data on the internal TEI network."""
import json
import os
import secrets
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path


def docker(*args):
    return sp.check_output(["docker", *args], text=True, timeout=45).strip()


def probe(image):
    service = json.loads(docker("compose", "config", "--format", "json"))["services"]["silverbullet"]
    user = f"{os.getuid()}:{os.getgid()}"
    with tempfile.TemporaryDirectory(dir=".") as tmp:
        folder = Path(tmp).resolve()
        flags = ["--user", user, "--memory=256m", "--cpus=1", "-v", f"{folder}:/data",
                 "--cap-drop=ALL", "--security-opt=no-new-privileges", "--entrypoint=/silverbullet"]
        docker("run", "--rm", "--network=none", *flags, image, "setup", "/data",
               "--admin", "probe:" + secrets.token_hex(20), "--space", "Probe", "--space-folder", "spaces/test")
        spaces = json.loads((folder / "spaces.json").read_text())
        next(iter(spaces.values()))["access"] = "read"
        (folder / "spaces.json").write_text(json.dumps(spaces))
        (folder / "server.json").write_text(json.dumps({"search": {"model": "remote-granite-97m-r2"}}))
        notes = folder / "spaces/test"
        notes.mkdir(parents=True, exist_ok=True)
        (notes / "自测报告.md").write_text("支付超时，收银台一直等待交易结果。")
        (notes / "部署方案.md").write_text("使用反向代理自动续期 HTTPS 证书。")
        env = [f"{k}={v}" for k, v in service["environment"].items() if k.startswith("SB_EMBEDDINGS_")]
        if any("\n" in field for field in env):
            raise ValueError("Invalid provider configuration")
        envfile = folder.parent / (folder.name + ".env")
        try:
            envfile.touch(mode=0o600, exist_ok=False)
            envfile.write_text("\n".join(env) + "\n")
            cid = docker("run", "-d", "--rm", "--network=embedding-internal", *flags,
                         "--env-file", str(envfile), image, "/data")
        finally:
            envfile.unlink(missing_ok=True)
        try:
            def search(mode):
                payload = json.dumps({"query": "付款后收银机一直没有反应怎么办", "mode": mode}, ensure_ascii=False)
                raw = docker("exec", cid, "curl", "-fs", "--max-time", "6", "-H",
                             "Content-Type: application/json", "-d", payload, "http://127.0.0.1:3000/.search/query")
                return json.loads(raw)
            for _ in range(20):
                time.sleep(1)
                try:
                    r = search("natural")
                    if r.get("notice") or r.get("partial") or not r.get("items"):
                        continue
                    if r["items"][0]["page"] == "自测报告" and not search("words")["items"]:
                        print("Probe passed: words=0, semantic=自测报告", flush=True)
                        return
                    break
                except (sp.CalledProcessError, json.JSONDecodeError):
                    continue
            raise RuntimeError("Semantic canary failed")
        finally:
            sp.run(["docker", "rm", "--force", cid], stdout=sp.DEVNULL, timeout=40)


if __name__ == "__main__":
    probe(sys.argv[1])
