#!/usr/bin/env bash
# Rehace las capturas de referencia de tests/visual.spec.ts en el contenedor de Playwright, el
# mismo en que corre el CI (Linux, amd64). Trabaja sobre una copia de site/ dentro del contenedor,
# para no mezclar los node_modules de Linux con los de tu sistema, y solo devuelve las capturas.
set -euo pipefail

IMAGE="mcr.microsoft.com/playwright:v1.65.1-noble@sha256:1507cbfc550a63a6b7396791ca4f00df17beb56342d2447b3f106c306f525579"
SITE="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(dirname "$SITE")"

docker run --rm --platform linux/amd64 --ipc=host \
  -v "$REPO/pyproject.toml:/src/pyproject.toml:ro" \
  -v "$SITE:/src/site:ro" \
  -v "$SITE/tests:/out" \
  "$IMAGE" /bin/bash -euo pipefail -c '
    mkdir -p /work/site
    cp /src/pyproject.toml /work/
    tar -C /src/site --exclude=node_modules --exclude=dist --exclude=.astro \
      --exclude=test-results --exclude=playwright-report -cf - . | tar -C /work/site -xf -
    cd /work/site
    npm ci --no-audit --no-fund
    npm run build
    npx playwright test tests/visual.spec.ts --update-snapshots=all
    rm -rf /out/__screenshots__/visual.spec.ts
    mkdir -p /out/__screenshots__
    cp -r tests/__screenshots__/visual.spec.ts /out/__screenshots__/
  '
echo "Capturas actualizadas en $SITE/tests/__screenshots__/visual.spec.ts"
