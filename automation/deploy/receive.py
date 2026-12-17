#!/usr/bin/env python3
"""One SSH invocation receives one versioned Docker image on standard input."""
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import tarfile
import tempfile

from probe import probe
import update as u

MAX_BYTES = 400 * 1024**2
STATE = u.STORE


def receive(stream, path):
    line = stream.readline(16385)
    u.require(len(line) <= 16384 and line.endswith(b"\n"), "Bad header")
    header = json.loads(line)
    m = header["manifest"]
    size = header["bytes"]
    u.require(type(size) is int and 0 < size <= MAX_BYTES, "Invalid image size")
    u.validate(header["release"], m)
    with path.open("xb") as f:
        remaining = size
        while remaining:
            block = stream.read(min(remaining, 1024**2))
            u.require(block, "Short image")
            f.write(block)
            remaining -= len(block)
    u.require(not stream.read(1) and u.checksum(path) == m["sha256"], "Image checksum mismatch")
    print(f"Verified {size} bytes, SHA256 {m['sha256']}")
    with tarfile.open(path, "r|gz") as tar:
        seen = False
        total = 0
        for item in tar:
            total += item.size
            u.require(total <= 2 * 1024**3, "Image archive too large")
            if item.name.removeprefix("./") == "manifest.json":
                u.require(not seen and item.isfile() and item.size <= 65536, "Bad Docker manifest")
                entries = json.load(tar.extractfile(item))
                u.require(len(entries) == 1 and entries[0]["RepoTags"] == [m["image"]], "Wrong image tags")
                seen = True
    u.require(seen, "Missing Docker manifest")
    return m


def install(path, m, approve):
    old = u.current_image()
    if old == "local/silverbullet:3.0.1-0e2ad6c-slim":
        current = "3.0.1-tei.0"
    else:
        u.require(old.startswith(u.IMAGE + ":") and u.TAG.fullmatch(old.split(":")[-1]), "Unexpected current image")
        current = old.split(":")[-1]
    tag = m["tag"]
    decision = u.decide(current, tag, approve)
    if decision == "approval":
        print("Manual approval required for", tag)
        return
    same = current == tag
    u.require(same or decision == "deploy", "Downgrade blocked")
    state = STATE / "installed.json"
    if same and state.exists():
        u.require(json.loads(state.read_text())["sha256"] == m["sha256"], "Changed release archive")
    image = m["image"]
    # A duplicate delivery checks the running version without restarting it.
    if not same:
        u.run("docker", "load", "-i", str(path), timeout=180)
        print("Loaded candidate", image)
    info = json.loads(u.run("docker", "image", "inspect", image))[0]
    labels = info["Config"]["Labels"]
    u.require(info["Architecture"] == "amd64" and info["Os"] == "linux" and
              labels["org.opencontainers.image.revision"] == m["revision"] and
              labels["org.opencontainers.image.version"] == tag and
              labels["cn.tcbit.silverbullet.upstream"] == m["source"], "Unexpected provenance")
    probe(image)
    u.require(u.current_image() == old, "Compose changed during preflight")
    if same:
        u.health(image)
        print("Already installed, checks passed without restart")
        return
    backup = STATE / ("backup-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    u.switch(old, image, backup)
    u.atomic(state, json.dumps(m, indent=2).encode())
    print("Installed", tag)
    u.prune()


def main():
    os.umask(0o077)
    command = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    match = re.fullmatch(r"receive-v1(?: approve (\d+\.\d+\.\d+-tei\.\d+))?", command)
    if not match:
        sys.exit("Only SilverBullet image delivery is permitted")
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "lock").open("a") as lock, tempfile.TemporaryDirectory(dir=STATE) as folder:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if u.recover():
            sys.exit("Recovered previous switch. Retry delivery")
        size = int(u.run("du", "-sb", "data").split()[0])
        u.require(shutil.disk_usage(".").free > size * 2 + 2 * 1024**3, "Not enough free space")
        archive = Path(folder) / "image.tar.gz"
        m = receive(sys.stdin.buffer, archive)
        install(archive, m, match.group(1))


if __name__ == "__main__":
    def terminate(signum, frame):
        raise SystemExit(128 + signum)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, terminate)
    main()
