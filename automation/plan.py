"""Resolve a stable upstream tag once. Never replace an existing release."""
import json
import os
import re
import subprocess

UPSTREAM = "silverbulletmd/silverbullet"
FORK = "yexiaoye-blue/silverbullet"
REV = 1
IMAGE = "ghcr.io/" + FORK


def gh(path):
    return json.loads(subprocess.check_output(["gh", "api", "repos/" + path]))


def plan():
    release = gh(UPSTREAM + "/releases/latest")
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not re.fullmatch(r"v?\d+\.\d+\.\d+", tag):
        raise ValueError("Upstream latest is not a stable release")
    version = tag.removeprefix("v")
    sha = gh(UPSTREAM + "/commits/" + tag)["sha"]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Invalid commit")
    name = f"{version}-tei.{REV}"
    result = {"version": version, "tag": tag, "source": sha, "release": name,
              "image": IMAGE + ":" + name, "build": "true"}
    existing = gh(FORK + "/releases?per_page=100")
    for old in existing:
        if old["draft"] or old["prerelease"]:
            continue
        ref = old["tag_name"]
        if not re.fullmatch(r"\d+\.\d+\.\d+-tei\.\d+", ref):
            continue
        if tuple(map(int, ref.replace("-tei", "").split("."))) > tuple(map(int, version.split("."))) + (REV,):
            raise ValueError("Refusing to publish an older release")
        if ref.startswith(version + "-tei.") and f"Upstream commit: {sha}" not in old["body"]:
            raise ValueError("Upstream tag moved. Check provenance before rebuilding")
        if ref == name:
            if not {"image.tar.gz", "release.json"} <= {a["name"] for a in old["assets"] if a["state"] == "uploaded" and a["size"]}:
                raise ValueError("Published release is incomplete")
            result["build"] = "false"
    return result


if __name__ == "__main__":
    p = plan()
    print(json.dumps(p))
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            for k, v in p.items():
                print(f"{k}={v}", file=out)
