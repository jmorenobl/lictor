// @ts-check
import { readFileSync } from 'node:fs';
import sitemap from '@astrojs/sitemap';
import { defineConfig } from 'astro/config';

// La web dice la versión que publica el repositorio: la de `pyproject.toml`, un nivel por encima.
const pyproject = readFileSync(new URL('../pyproject.toml', import.meta.url), 'utf8');
const version = pyproject.match(/^version\s*=\s*"([^"]+)"/m)?.[1];
if (!version) {
  throw new Error('No se encontró la versión en pyproject.toml');
}

export default defineConfig({
  // GitHub Pages sirve la web en el dominio propio, en la raíz: sin `base`.
  site: 'https://lictor.dev',
  trailingSlash: 'ignore',
  // sitemap-index.xml con cada página publicable; la 404 no lo es.
  integrations: [sitemap({ filter: (page) => !page.includes('/404') })],
  build: {
    format: 'directory',
  },
  vite: {
    define: {
      __LICTOR_VERSION__: JSON.stringify(version),
    },
  },
});
