import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

// axe con las reglas de WCAG 2.2 AA, en los dos esquemas de color y en escritorio y móvil.
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

const cases = [
  { name: 'claro, escritorio', colorScheme: 'light', width: 1440, height: 900 },
  { name: 'oscuro, escritorio', colorScheme: 'dark', width: 1440, height: 900 },
  { name: 'claro, móvil', colorScheme: 'light', width: 375, height: 812 },
  { name: 'oscuro, móvil', colorScheme: 'dark', width: 375, height: 812 },
] as const;

for (const { name, colorScheme, width, height } of cases) {
  test(`cumple WCAG 2.2 AA: ${name}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    // Sin movimiento, cada figura animada se queda en su fotograma fijo: axe mide colores estables.
    await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
    await page.goto('/');
    await page.evaluate(() => document.fonts.ready);

    const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze();
    const summary = violations.map(
      (violation) =>
        `${violation.id} (${violation.impact}): ${violation.help}\n` +
        violation.nodes
          .slice(0, 5)
          .map((node) => `  ${node.target.join(' ')}: ${node.failureSummary ?? ''}`)
          .join('\n'),
    );
    expect(summary).toEqual([]);
  });
}

test('el enlace para saltar al contenido aparece con el teclado y lleva al contenido', async ({
  page,
}) => {
  await page.goto('/');
  await page.keyboard.press('Tab');
  const skip = page.getByRole('link', { name: 'Saltar al contenido' });
  await expect(skip).toBeFocused();
  await expect(skip).toBeInViewport();
  await skip.press('Enter');
  await expect(page).toHaveURL(/#contenido$/);
});

// Una región que desborda tiene que poder recibir el foco para desplazarla con el teclado
// (WCAG 2.1.1); una que cabe no debe añadir una parada vacía al recorrido con Tab.
const STAGES = ['Línea de montaje de Lictor', 'Las seis puertas en serie'];

test('en móvil las figuras que se desplazan se alcanzan con el teclado', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto('/');
  for (const name of STAGES) {
    const region = page.getByRole('region', { name });
    await expect(region, name).toHaveAttribute('tabindex', '0');
    await region.focus();
    await expect(region, name).toBeFocused();
    await region.press('ArrowRight');
    await expect
      .poll(() => region.evaluate((element) => element.scrollLeft), { message: name })
      .toBeGreaterThan(0);
  }
});

test('en escritorio esas figuras caben y no añaden paradas de teclado', async ({ page }) => {
  await page.goto('/');
  for (const name of STAGES) {
    await expect(page.getByRole('region', { name }), name).not.toHaveAttribute('tabindex', '0');
  }
});

test('cada fila de atajos dice a qué columna pertenece al lector de pantalla', async ({ page }) => {
  await page.goto('/');
  const first = page.locator('.pl-row').first();
  await expect(first.locator('.pl-row-a')).toHaveText(
    /^Lo que hace un agente sin vigilancia: Edita los tests/,
  );
  await expect(first.locator('.pl-row-b p')).toHaveText(
    /^El control que lo corta: Sello SHA-256\./,
  );
  await expect(first.locator('.pl-sr').first()).not.toBeInViewport();
});

test('la página 404 cumple WCAG 2.2 AA', async ({ page }) => {
  await page.goto('/no-existe');
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  expect(violations.map((violation) => violation.id)).toEqual([]);
});
