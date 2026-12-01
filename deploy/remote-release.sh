#!/usr/bin/env bash
set -euo pipefail

sha="${1:?Git SHA is required}"
[[ "$sha" =~ ^[a-f0-9]{40}$ ]] || exit 2
root="$HOME/career-agent"
archive="$root/incoming/$sha.tar.gz"
release="$root/releases/$sha"
test -f "$root/.env"
mkdir -p "$root/releases" "$root/authorized"
exec 9>"$root/deploy.lock"
flock 9

compose() {
    local directory="$1"
    shift
    APP_VERSION="${directory##*/}" APP_RELEASE_DIR="$directory" JOB_DATA_DIR="$root/authorized" \
        docker compose --env-file "$root/.env" --project-name career-agent -f "$directory/compose.yaml" "$@"
}

if [[ ! -d "$release" ]]; then
    staging="$(mktemp -d "$root/releases/.incoming.XXXXXX")"
    trap 'rmdir "$staging" 2>/dev/null || true' EXIT
    tar -xzf "$archive" -C "$staging"
    mv "$staging" "$release"
fi

previous="$(readlink "$root/current" || true)"
compose "$release" build api
if ! compose "$release" up -d --no-build --wait --wait-timeout 120; then
    compose "$release" logs --tail 40
    if [[ -n "$previous" && "$previous" != "$release" ]]; then
        compose "$previous" up -d --no-build --wait --wait-timeout 120
    fi
    exit 1
fi
ln -sfn "$release" "$root/current"
