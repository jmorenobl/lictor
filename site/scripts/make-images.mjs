// Genera las imágenes de public/ que salen de la propia web:
// - og.png: la cabecera de la portada a 1200 × 630, en claro y sin la línea de la versión, para
//   que no envejezca con cada versión de Lictor.
// - apple-touch-icon.png: el símbolo de 180 × 180, a sangre, como lo espera iOS.
// Usa la web construida: `npm run build && npm run images`.
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const site = fileURLToPath(new URL('..', import.meta.url));
const port = 4324;
const url = `http://127.0.0.1:${port}/`;

const preview = spawn(
  'npx',
  ['astro', 'preview', '--ignore-lock', '--host', '127.0.0.1', '--port', String(port)],
  { cwd: site, stdio: 'ignore' },
);

async function waitForServer() {
  for (let i = 0; i < 60; i += 1) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      // Todavía no escucha.
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`astro preview no respondió en ${url}`);
}

const ICON = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" width="180" height="180">
  <rect width="48" height="48" fill="#151918"/>
  <g transform="translate(7.2 7.2) scale(0.7)" fill="#f7f8f6">
    <rect x="5.5" y="3" width="4.5" height="42" rx="0.5"/><rect x="12" y="3" width="4.5" height="42" rx="0.5"/>
    <rect x="18.5" y="3" width="4.5" height="42" rx="0.5"/><rect x="25" y="3" width="4.5" height="42" rx="0.5"/>
    <rect x="31.5" y="3" width="4.5" height="42" rx="0.5"/><rect x="38" y="3" width="4.5" height="42" rx="0.5"/>
    <rect x="2.5" y="28" width="43" height="7" rx="0.5" fill="#f6b100"/>
  </g>
</svg>`;

try {
  await waitForServer();
  const browser = await chromium.launch();

  const og = await browser.newPage({ viewport: { width: 1200, height: 630 } });
  await og.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' });
  await og.goto(url);
  await og.evaluate(() => document.fonts.ready);
  await og.addStyleTag({ content: '.pl-hero-copy .pl-fine { visibility: hidden; }' });
  await og.screenshot({ path: `${site}public/og.png` });

  const icon = await browser.newPage({ viewport: { width: 180, height: 180 } });
  await icon.setContent(`<body style="margin:0">${ICON}</body>`);
  await icon.screenshot({ path: `${site}public/apple-touch-icon.png` });

  await browser.close();
  console.log('Imágenes generadas: public/og.png y public/apple-touch-icon.png');
} finally {
  preview.kill();
}
