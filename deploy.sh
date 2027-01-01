#!/usr/bin/env bash
# Deploy the latest main on the VPS, with automatic rollback if the new version is unhealthy.
#
# Run by CI over SSH. The CI key may run ONLY this script (forced command in authorized_keys),
# so it cannot open a shell on the shared server.
#
# Everything is inside main() so bash reads the whole script before `git reset` can rewrite it.
set -euo pipefail

main() {
    local app_dir health_url previous target
    app_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    health_url="http://127.0.0.1:8070/health"
    cd "$app_dir"

    exec 9>/tmp/clinic-booking-deploy.lock
    flock -n 9 || { echo "Another deploy is running."; exit 1; }

    previous="$(git rev-parse HEAD)"
    git fetch --quiet origin main
    target="$(git rev-parse origin/main)"
    echo "Deploying ${target:0:7} (currently ${previous:0:7})"

    git reset --quiet --hard "$target"
    if build_and_check "$health_url"; then
        docker image prune -f --filter "label=com.docker.compose.project=clinic-booking" >/dev/null || true
        echo "Deploy OK: ${target:0:7} is live."
        return 0
    fi

    echo "New version failed its health check. Rolling back to ${previous:0:7}." >&2
    docker compose logs --tail 50 web >&2 || true
    git reset --quiet --hard "$previous"
    if build_and_check "$health_url"; then
        echo "Rollback OK: ${previous:0:7} is live again." >&2
    else
        echo "ROLLBACK FAILED - manual attention needed." >&2
    fi
    exit 1
}

build_and_check() {
    local url="$1"
    docker compose up -d --build --remove-orphans
    for _ in $(seq 1 30); do
        if curl -fsS --max-time 3 "$url" >/dev/null 2>&1; then
            return 0
        fi
        sleep 2
    done
    return 1
}

main "$@"
