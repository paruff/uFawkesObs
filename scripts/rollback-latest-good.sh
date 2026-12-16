#!/usr/bin/env bash
# Roll the deploy host's checkout back to the deploy-previous-good tag (the
# release that was deploy-latest-good before the current promotion).
# Runs ON the host (cfr-rollback.yml pipes it over ssh). Read-only from git's
# perspective: fetch + checkout, never a push or revert (#182).
# Exit 0 = rolled back or already there; 3 = no deploy-previous-good tag.
set -euo pipefail

cd "${REPO_DIR:?REPO_DIR must be set}"
git fetch --tags --force origin

if ! git rev-parse -q --verify refs/tags/deploy-previous-good > /dev/null; then
  echo "No deploy-previous-good tag: no earlier verified deploy to return to." >&2
  exit 3
fi

# Already on the previous good revision: rolling back again would loop on a
# still-firing alert without changing anything.
if [ "$(git rev-parse HEAD)" = "$(git rev-parse 'deploy-previous-good^{commit}')" ]; then
  echo "Already at deploy-previous-good; nothing to do."
  exit 0
fi

git checkout --detach deploy-previous-good
./scripts/check-env.sh
docker compose --profile core up -d --force-recreate
./scripts/wait-healthy.sh

DORA_SERVICE="ufawkesobs" DORA_ENVIRONMENT="production" DORA_STATUS="success" \
  DORA_COMMIT_SHA="$(git rev-parse HEAD)" ./scripts/send-dora-deployment-event.sh
