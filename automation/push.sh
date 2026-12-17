#!/bin/bash
set -euo pipefail
umask 077
dir=$(mktemp -d)
trap 'rm -f -- "$dir"/{identity,known_hosts,release.json,image.tar.gz,header,meta}; rmdir "$dir"' EXIT
cd "$dir"
printf '%s\n' "$SB_PUSH_KEY" > identity
printf '%s\n' "$SB_HOST_KEY" > known_hosts
unset SB_PUSH_KEY SB_HOST_KEY
gh api "repos/$GH_REPO/releases/latest" >meta
tag=$(jq -er '.tag_name | select(test("^[0-9]+\\.[0-9]+\\.[0-9]+-tei\\.[0-9]+$"))' meta)
test -z "${EXPECTED:-}" || test "$EXPECTED" = "$tag"
command=receive-v1
if [[ -n "${APPROVE:-}" ]]; then
  test "$APPROVE" = "$tag"
  command="receive-v1 approve $tag"
fi
gh release download "$tag" -p release.json -p image.tar.gz
python3 - <<'PY'
import hashlib, json, pathlib
release = json.load(open("meta"))
for name in ["release.json", "image.tar.gz"]:
    asset = next(a for a in release["assets"] if a["name"] == name)
    with open(name, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if asset["digest"] != "sha256:" + digest:
        raise ValueError("GitHub release checksum mismatch")
m = json.load(open("release.json"))
if m["sha256"] != digest or m["tag"] != release["tag_name"] or m["revision"] != release["target_commitish"]:
    raise ValueError("Inconsistent release metadata")
info = {k:release[k] for k in ("tag_name", "draft", "prerelease", "body")}
header = dict(release=info, manifest=m, bytes=pathlib.Path("image.tar.gz").stat().st_size)
pathlib.Path("header").write_text(json.dumps(header, separators=(",", ":")) + "\n")
print("Sending", m["tag"], header["bytes"], "bytes")
PY
unset GH_TOKEN
cat header image.tar.gz | ssh -F /dev/null -T -i identity -o IdentitiesOnly=yes -o BatchMode=yes \
  -o ConnectTimeout=20 -o ConnectionAttempts=3 -o ServerAliveInterval=15 -o ServerAliveCountMax=5 \
  -o StrictHostKeyChecking=yes -o HostKeyAlias=sb-production -o UserKnownHostsFile="$dir/known_hosts" \
  "$SB_PUSH_TARGET" "$command"
