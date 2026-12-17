#!/usr/bin/env python3
"""Run as the Compose owner from the SilverBullet project directory."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess as sp
import tarfile
import tempfile
import time
from pathlib import Path

from probe import probe

REPO = "yexiaoye-blue/silverbullet"
IMAGE = "ghcr.io/" + REPO
API = "https://api.github.com/repos/" + REPO
TAG = re.compile(r"(\d+)\.(\d+)\.(\d+)-tei\.(\d+)")
COMPOSE = Path("compose.yaml")
STORE = Path("auto/state")


def require(condition, msg):
    if not condition:
        raise RuntimeError(msg)


def run(*cmd, timeout=90):
    p = sp.run(cmd, stdout=sp.PIPE, stderr=sp.PIPE, text=True, timeout=timeout)
    if p.returncode:
        # Avoid logging Compose environment values, signed URLs and service logs.
        raise RuntimeError(f"{' '.join(cmd[:2])} failed ({p.returncode})")
    return p.stdout.strip()


def download(url, dest, limit, seconds, *, binary=False):
    run("curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
        *(["-H", "Accept: application/octet-stream"] if binary else []),
        "--retry", "1", "--connect-timeout", "8", "--max-time", str(seconds),
        "--max-filesize", str(limit), "--output", str(dest), url, timeout=seconds * 2 + 20)
    require(dest.stat().st_size <= limit, "Asset too large")


def checksum(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate(release, manifest):
    tag = release["tag_name"]
    require(TAG.fullmatch(tag) and not release["draft"] and not release["prerelease"], "Not a TEI stable release")
    require(manifest["tag"] == tag and manifest["image"] == IMAGE + ":" + tag, "Wrong image")
    require(all(re.fullmatch("[a-f0-9]{40}", manifest[k]) for k in ("revision", "tree", "source")), "Invalid Git metadata")
    require(re.fullmatch("sha256:[a-f0-9]{64}", manifest["digest"]) and
            re.fullmatch("[a-f0-9]{64}", manifest["sha256"]), "Invalid checksums")
    require(f"Upstream commit: {manifest['source']}" in release["body"], "Source mismatch")
    require(re.fullmatch("https://github.com/" + REPO + "/actions/runs/[0-9]+", manifest["run"]), "Unexpected workflow URL")


def download_image(api_url, path, meta):
    """Reuse partial data by digest. Never pass a signed URL on the command line."""
    expected = meta["digest"]
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", expected), "Missing archive digest")
    cache = STORE / ("parts-" + expected[7:])
    cache.mkdir(exist_ok=True)
    signed = run("curl", "-fsS", "--connect-timeout", "8", "--max-time", "20", "--retry", "1",
                 "--proto", "=https", "-H", "Accept: application/octet-stream", "-o", "/dev/null",
                 "-w", "%{redirect_url}", api_url)
    require(signed.startswith("https://release-assets.githubusercontent.com/") and
            not any(c in signed for c in ('"', '\\', '\n', '\r')), "Unexpected asset redirect")
    size, step = meta["size"], 512 * 1024
    offsets = list(range(0, size, step))

    def part(offset):
        f = cache / str(offset)
        end = min(offset + step, size)
        for _ in range(4):
            have = f.stat().st_size if f.exists() else 0
            if have == end - offset:
                return
            require(have < end - offset, "Invalid partial length")
            result = sp.run(["curl", "-fsS", "--proto", "=https", "--max-time", "80", "--connect-timeout",
                             "8", "--range", f"{offset + have}-{end - 1}", "--max-filesize", str(end-offset-have),
                             "--config", "-", "--write-out", "%{stderr}%{http_code}"],
                            input=f'url = "{signed}"\n'.encode(), capture_output=True, timeout=95)
            if result.stderr.endswith(b"206") and result.stdout and len(result.stdout) <= end-offset-have:
                with f.open("ab") as output:
                    output.write(result.stdout)
            else:
                time.sleep(1)
        require(f.is_file() and f.stat().st_size == end-offset, "Incomplete archive range")

    print("Downloading resumable release archive", size, "bytes")
    with ThreadPoolExecutor(max_workers=12) as pool:
        for count, _ in enumerate(pool.map(part, offsets), 1):
            if count % 12 == 0:
                print("Verified range lengths", count, "/", len(offsets))
    with path.open("wb") as output:
        for offset in offsets:
            output.write((cache / str(offset)).read_bytes())
    shutil.rmtree(cache)


def asset(release, name, path, limit, seconds):
    meta = next(a for a in release["assets"] if a["name"] == name)
    url = f"https://github.com/{REPO}/releases/download/{release['tag_name']}/{name}"
    require(meta["browser_download_url"] == url and 0 < meta["size"] <= limit, "Unexpected release asset")
    require(type(meta["id"]) is int and meta["id"] > 0, "Invalid asset ID")
    try:
        api_url = f"{API}/releases/assets/{meta['id']}"
        if meta["size"] >= 2**20:
            download_image(api_url, path, meta)
        else:
            download(api_url, path, limit, seconds, binary=True)
    except (RuntimeError, sp.TimeoutExpired):
        print("Asset API unavailable, retrying the release URL")
        download(url, path, limit, seconds, binary=True)
    require(path.stat().st_size == meta["size"] and "sha256:" + checksum(path) == meta["digest"], "Release asset checksum mismatch")


def current_image():
    return json.loads(run("docker", "compose", "config", "--format", "json"))["services"]["silverbullet"]["image"]


def decide(current, candidate, approve=None):
    new = tuple(map(int, TAG.fullmatch(candidate).groups()))
    old = tuple(map(int, TAG.fullmatch(current).groups()))
    if new <= old:
        return "skip"
    if old[:2] != new[:2] and approve != candidate:
        return "approval"
    return "deploy"


def obtain(release, m, tmp):
    image = m["image"]
    locked = IMAGE + "@" + m["digest"]
    try:
        run("docker", "pull", "--platform=linux/amd64", locked, timeout=55)
        run("docker", "tag", locked, image)
        print("Pulled pinned GHCR digest")
    except (RuntimeError, sp.TimeoutExpired):
        print("GHCR unavailable, verifying the matching GitHub release archive")
        archive = tmp / "image.tar.gz"
        asset(release, archive.name, archive, 400 * 1024**2, 240)
        require(checksum(archive) == m["sha256"], "Image checksum mismatch")
        with tarfile.open(archive) as tar:
            spec = json.load(tar.extractfile("manifest.json"))
            require(len(spec) == 1 and spec[0]["RepoTags"] == [image], "Unexpected Docker archive tags")
        run("docker", "load", "--input", str(archive), timeout=180)
    info = json.loads(run("docker", "image", "inspect", image))[0]
    labels = info["Config"]["Labels"]
    require(info["Architecture"] == "amd64" and info["Os"] == "linux" and
            labels["org.opencontainers.image.revision"] == m["revision"] and
            labels["org.opencontainers.image.version"] == m["tag"] and
            labels["cn.tcbit.silverbullet.upstream"] == m["source"], "Candidate has incorrect provenance")


def atomic(path, data):
    temp = path.with_suffix(path.suffix + ".new")
    temp.write_bytes(data)
    os.replace(temp, path)


def health(image):
    cid = run("docker", "compose", "ps", "-q", "silverbullet")
    require(cid, "No running container")
    actual = run("docker", "inspect", "-f", "{{.Image}}", cid)
    require(actual == run("docker", "image", "inspect", "-f", "{{.Id}}", image), "Wrong container image")
    endpoint = run("docker", "compose", "port", "silverbullet", "3000")
    require(re.fullmatch(r"127\.0\.0\.1:\d+", endpoint), "Expected a loopback-only port")
    instance = json.loads(run("curl", "-fsS", "--max-time", "6", "http://" + endpoint + "/.instance"))
    if image.startswith(IMAGE + ":"):
        require(instance["version"].startswith(image.split(":")[-1] + "-"), "Wrong server version")
    for _ in range(30):
        logs = run("docker", "logs", "--tail", "250", cid)
        if "Semantic index ready" in logs and "external API" in logs:
            print("Live semantic index ready", instance["version"])
            return
        time.sleep(2)
    raise RuntimeError("Live index did not become ready")


def up(image):
    run("docker", "compose", "up", "-d", "--pull", "never", "--wait", "--wait-timeout", "95",
        "silverbullet", timeout=130)
    health(image)


def switch(old, image, backup):
    previous = COMPOSE.read_bytes()
    pattern = rb"(?m)^    image: " + re.escape(old.encode()) + rb"$"
    candidate, count = re.subn(pattern, b"    image: " + image.encode(), previous)
    require(count == 1, "Unexpected Compose layout, leaving service unchanged")
    backup.mkdir(mode=0o700, parents=True)
    (backup / "compose.yaml").write_bytes(previous)
    marker = STORE / "switching.json"
    atomic(marker, json.dumps({"backup": backup.name, "old": old}).encode())
    try:
        run("docker", "compose", "stop", "-t", "20", "silverbullet")
        archive = backup / "data.tar.gz"
        run("tar", "-czf", str(archive), "data", timeout=300)
        run("tar", "-tzf", str(archive), timeout=180)
        (backup / "SHA256SUMS").write_text(f"{checksum(archive)}  data.tar.gz\n{checksum(backup / 'compose.yaml')}  compose.yaml\n")
        atomic(COMPOSE, candidate)
        run("docker", "compose", "config", "--quiet")
        up(image)
        marker.unlink()
    except BaseException:
        print("Switch failed, restoring previous Compose and image")
        atomic(COMPOSE, previous)
        up(old)
        marker.unlink()
        print("Rollback verified")
        raise


def recover():
    marker = STORE / "switching.json"
    if marker.exists():
        pending = json.loads(marker.read_text())
        require(re.fullmatch("backup-[0-9-]+", pending["backup"]), "Unexpected backup name")
        atomic(COMPOSE, (STORE / pending["backup"] / "compose.yaml").read_bytes())
        up(pending["old"])
        marker.unlink()
        print("Recovered previous service after an interrupted switch")
        return True
    return False


def prune():
    history = sorted(STORE.glob("backup-*"), reverse=True)
    keep = set()
    for path in history:
        text = (path / "compose.yaml").read_text()
        match = re.search(r"(?m)^    image: (\S+)$", text)
        if not match:
            continue
        previous = match[1]
        if len(keep) < 3:
            keep.add(previous)
        if path not in history[:3] and previous not in keep and previous.startswith(IMAGE + ":") and TAG.fullmatch(previous.split(":")[-1]):
            sp.run(["docker", "image", "rm", previous], capture_output=True, timeout=60)
        if path not in history[:7] and (path / "SHA256SUMS").is_file():
            shutil.rmtree(path)


def main(args):
    os.umask(0o077)
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / "lock").open("a") as lock, tempfile.TemporaryDirectory(dir=STORE) as folder:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if recover():
            return
        tmp = Path(folder)
        download(API + "/releases/latest", tmp / "latest", 2**20, 30)
        release = json.loads((tmp / "latest").read_text())
        tag = release["tag_name"]
        require(TAG.fullmatch(tag), "Unknown release format")
        old = current_image()
        if old == "local/silverbullet:3.0.1-0e2ad6c-slim":
            current = "3.0.1-tei.0"
        else:
            require(old.startswith(IMAGE + ":") and TAG.fullmatch(old.split(":")[-1]), "Unexpected installed image")
            current = old.split(":")[-1]
        decision = decide(current, tag, args.approve)
        print(f"{current} -> {tag}: {decision}")
        if decision != "deploy":
            if decision == "approval":
                print("Manual approval required for", tag)
            return
        asset(release, "release.json", tmp / "metadata", 65536, 30)
        m = json.loads((tmp / "metadata").read_text())
        validate(release, m)
        size = int(run("du", "-sb", "data").split()[0])
        require(shutil.disk_usage(".").free > size * 2 + 2 * 1024**3, "Insufficient space for backup and image")
        obtain(release, m, tmp)
        probe(m["image"])
        if args.check:
            print("Preflight only")
            return
        require(current_image() == old, "Installation changed during verification")
        backup = STORE / ("backup-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
        switch(old, m["image"], backup)
        atomic(STORE / "installed.json", json.dumps(m, indent=2).encode())
        print("Installed", m["image"], "backup", backup)
        prune()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="download and verify without switching")
    parser.add_argument("--approve", help="approve this exact release for a major/minor change")
    def terminate(signum, frame):
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGTERM, terminate)
    main(parser.parse_args())
