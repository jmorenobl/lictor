import { readFileSync } from 'node:fs';
import { expect, test } from './fixtures';
import { analytics } from '../src/analytics';

const KIMEN_TAGS = [
  'ki-badge',
  'ki-button',
  'ki-code-block',
  'ki-copy-button',
  'ki-scroller',
  'ki-tab',
  'ki-tab-panel',
  'ki-table',
  'ki-tabs',
  'ki-top-nav',
];

const pyproject = readFileSync(new URL('../../pyproject.toml', import.meta.url), 'utf8');
const version = pyproject.match(/^version\s*=\s*"([^"]+)"/m)?.[1];

test('carga sin errores y sin pedir nada fuera de la propia web y de Umami', async ({
  page,
  baseURL,
}) => {
  const problems: string[] = [];
  const origins = new Set<string>();
  page.on('console', (message) => {
    if (message.type() === 'error') problems.push(`consola: ${message.text()}`);
  });
  page.on('pageerror', (error) => problems.push(`excepción: ${error.message}`));
  page.on('requestfailed', (request) => problems.push(`falló: ${request.url()}`));
  page.on('response', (response) => {
    if (response.status() >= 400) problems.push(`${response.status()}: ${response.url()}`);
  });
  page.on('request', (request) => origins.add(new URL(request.url()).origin));

  await page.goto('/');
  await page.waitForLoadState('networkidle');

  expect(problems).toEqual([]);
  expect([...origins].sort()).toEqual(
    [new URL(baseURL ?? '').origin, new URL(analytics.script).origin].sort(),
  );
});

test('Umami solo cuenta en el dominio publicado', async ({ page }) => {
  await page.goto('/');

  const umami = page.locator(`script[src="${analytics.script}"]`);
  await expect(umami).toHaveAttribute('data-website-id', analytics.websiteId);
  await expect(umami).toHaveAttribute('data-domains', 'lictor.dev');
  await expect(umami).toHaveAttribute('defer', '');
});

test('registra los componentes de Kimen que usa', async ({ page }) => {
  await page.goto('/');
  const undefinedTags = await page.evaluate(
    (tags) => tags.filter((tag) => customElements.get(tag) === undefined),
    KIMEN_TAGS,
  );
  expect(undefinedTags).toEqual([]);
  await expect(page.locator(':not(:defined)')).toHaveCount(0);
});

test('muestra la versión de pyproject.toml', async ({ page }) => {
  expect(version).toBeTruthy();
  await page.goto('/');
  await expect(page.locator('.pl-hero')).toContainText(`Versión ${version}, en fase experimental`);
  await expect(page.locator('.pl-plate')).toContainText(`${version}, experimental`);
});

test('tiene los metadatos para buscadores y redes', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveTitle('Lictor: el agente propone, Lictor dispone');
  await expect(page.locator('html')).toHaveAttribute('lang', 'es');
  await expect(page.locator('html')).toHaveAttribute('data-ki-theme', 'planta');
  await expect(page.locator('link[rel=canonical]')).toHaveAttribute('href', 'https://lictor.dev/');
  await expect(page.locator('meta[name=description]')).toHaveAttribute('content', /Gherkin/);
  await expect(page.locator('meta[property="og:image"]')).toHaveAttribute(
    'content',
    'https://lictor.dev/og.png',
  );
  for (const path of ['/favicon.svg', '/og.png', '/CNAME', '/robots.txt']) {
    const response = await page.request.get(path);
    expect(response.status(), path).toBe(200);
  }
});

test('cada enlace de la navegación lleva a una sección', async ({ page }) => {
  await page.goto('/');
  const targets = await page
    .locator('ki-top-nav > a[href^="#"]')
    .evaluateAll((links) => links.map((link) => link.getAttribute('href') ?? ''));
  expect(targets).toEqual(['#top', '#recorrido', '#puertas', '#resultado', '#limites', '#empezar']);
  for (const target of targets) {
    await expect(page.locator(target)).toHaveCount(1);
  }
});

test('los enlaces externos se abren aparte y sin acceso a esta página', async ({ page }) => {
  await page.goto('/');
  const unsafe = await page
    .locator('a[target=_blank]')
    .evaluateAll((links) =>
      links
        .filter((link) => !/\bnoopener\b/.test(link.getAttribute('rel') ?? ''))
        .map((link) => link.getAttribute('href')),
    );
  expect(unsafe).toEqual([]);
  await expect(page.getByRole('link', { name: 'Mars Gotta' })).toHaveAttribute(
    'href',
    'https://marsgotta.com',
  );
});

test('cada enlace que abre otra pestaña lo avisa, con flecha y con texto', async ({ page }) => {
  await page.goto('/');
  // Solo los enlaces de la página: los <a> que ki-button pinta en su shadow DOM toman su texto
  // del slot, y el selector de Playwright los alcanzaría también.
  const silent = await page.evaluate(() =>
    [...document.querySelectorAll('a[target=_blank], ki-button[target=_blank]')]
      .filter(
        (link) =>
          !link.textContent?.includes('(se abre en otra pestaña)') ||
          !link.querySelector('ki-icon[name="arrow-up-right"]'),
      )
      .map((link) => link.getAttribute('href')),
  );
  expect(silent).toEqual([]);
  await expect(
    page.getByRole('link', { name: 'Paquete en PyPI (se abre en otra pestaña)' }),
  ).toBeVisible();
});

test('las pestañas del resultado cambian de panel', async ({ page }) => {
  await page.goto('/');
  const tabs = page.locator('ki-tabs');
  await expect(tabs.getByRole('tabpanel')).toContainText('Entorno de verificación listo.');

  await tabs.getByRole('tab', { name: 'Informe' }).click();
  await expect(tabs.getByRole('tabpanel')).toContainText('.lictor/report.md, escenarios');

  await tabs.getByRole('tab', { name: 'Códigos de salida' }).click();
  await expect(tabs.getByRole('tabpanel')).toContainText('RATE_LIMITED');
});

test('el botón de copiar copia la orden de instalación', async ({ page, context, baseURL }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: baseURL });
  await page.goto('/');
  await page.locator('.pl-hero ki-copy-button').click();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toBe('uv tool install lictor');
});
