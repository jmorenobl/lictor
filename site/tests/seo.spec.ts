import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

const pyproject = readFileSync(new URL('../../pyproject.toml', import.meta.url), 'utf8');
const version = pyproject.match(/^version\s*=\s*"([^"]+)"/m)?.[1];

test('describe Lictor con datos estructurados de schema.org', async ({ page }) => {
  await page.goto('/');
  const raw = await page.locator('script[type="application/ld+json"]').textContent();
  const data = JSON.parse(raw ?? '{}') as { '@graph': Record<string, unknown>[] };
  const app = data['@graph'].find((node) => node['@type'] === 'SoftwareApplication');
  expect(app).toMatchObject({
    name: 'Lictor',
    softwareVersion: version,
    applicationCategory: 'DeveloperApplication',
    operatingSystem: 'Linux, macOS',
    downloadUrl: 'https://pypi.org/p/lictor',
  });
  expect(data['@graph'].some((node) => node['@type'] === 'WebSite')).toBe(true);
});

test('la imagen para redes declara tamaño y texto alternativo', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('meta[property="og:image:width"]')).toHaveAttribute('content', '1200');
  await expect(page.locator('meta[property="og:image:height"]')).toHaveAttribute('content', '630');
  await expect(page.locator('meta[property="og:image:alt"]')).toHaveAttribute('content', /Lictor/);
  await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveAttribute(
    'href',
    '/apple-touch-icon.png',
  );
  const icon = await page.request.get('/apple-touch-icon.png');
  expect(icon.status()).toBe(200);
  expect(icon.headers()['content-type']).toContain('image/png');
});

test('robots.txt deja rastrear y apunta al sitemap, que lista la portada', async ({ request }) => {
  const robots = await (await request.get('/robots.txt')).text();
  expect(robots).toContain('Allow: /');
  expect(robots).toContain('Sitemap: https://lictor.dev/sitemap-index.xml');

  const index = await (await request.get('/sitemap-index.xml')).text();
  expect(index).toContain('https://lictor.dev/sitemap-0.xml');
  const sitemap = await (await request.get('/sitemap-0.xml')).text();
  expect(sitemap).toContain('<loc>https://lictor.dev/</loc>');
  expect(sitemap).not.toContain('404');
});

test('una ruta que no existe da la 404 propia, fuera de los buscadores', async ({ page }) => {
  const response = await page.goto('/no-existe');
  expect(response?.status()).toBe(404);
  await expect(page).toHaveTitle('Página no encontrada · Lictor');
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'noindex');
  await expect(page.locator('link[rel="canonical"]')).toHaveCount(0);
  await page.getByRole('link', { name: 'Volver a la portada' }).click();
  await expect(page).toHaveURL(/\/$/);
});

test('desde la 404, la navegación vuelve a las secciones de la portada', async ({ page }) => {
  await page.goto('/no-existe');
  await expect(page.locator('ki-top-nav').getByRole('link', { name: 'Puertas' })).toHaveAttribute(
    'href',
    '/#puertas',
  );
});
