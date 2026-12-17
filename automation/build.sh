#!/usr/bin/env bash
set -euo pipefail
root=$PWD
mkdir -p out
git init -q source
cd source
git fetch --depth=1 --no-tags https://github.com/silverbulletmd/silverbullet.git "refs/tags/$TAG:refs/tags/$TAG"
test "$(git rev-parse "$TAG^{commit}")" = "$SOURCE"
git checkout -q --detach "$SOURCE"
for patch in "$root"/automation/patches/*.patch; do
  git apply --check "$patch"
  git apply --index "$patch"
done
git diff --cached --check
git write-tree > "$root/out/tree"
test -s server-search/tests/remote_embeddings.rs
git -c user.name=CI -c user.email=ci@localhost tag -a "$RELEASE" -m "$RELEASE"
npm ci
npm run build
npx --no-install vitest run plug-api/ui/search_admin client/dashboard/components/SpaceSearchSection.test.ts
cargo test --locked -p silverbullet-server-search
cargo build --release --locked --target x86_64-unknown-linux-musl -p silverbullet --no-default-features
mkdir "$root/context"
cp target/x86_64-unknown-linux-musl/release/silverbullet "$root/context/silverbullet-amd64"
cp Dockerfile docker-entrypoint.sh "$root/context/"
docker build --platform linux/amd64 --build-arg TARGETARCH=amd64 \
  --label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" \
  --label "org.opencontainers.image.revision=$GITHUB_SHA" \
  --label "org.opencontainers.image.version=$RELEASE" \
  --label "cn.tcbit.silverbullet.upstream=$SOURCE" \
  -t "$IMAGE" "$root/context"
docker run --rm --network none --entrypoint /silverbullet "$IMAGE" --version | grep -F "$VERSION"
docker run -d --name smoke --memory 384m -p 127.0.0.1:18383:3000 "$IMAGE"
trap 'docker rm -f smoke >/dev/null' EXIT
curl -fsS --retry 12 --retry-all-errors --retry-delay 2 http://127.0.0.1:18383/.instance -o /dev/null
docker save "$IMAGE" | gzip -1 > "$root/out/image.tar.gz"
