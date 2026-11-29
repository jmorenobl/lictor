import { expect, test } from '@playwright/test';

// Regresión visual de la página entera: un cambio de Kimen, del tema o de los estilos que altere
// el diseño falla aquí. Las capturas de referencia son de Linux, hechas en el contenedor de
// Playwright, el mismo en que corre el CI: en otro sistema el render cambia y no se comparan.
// Para rehacerlas: `npm run test:visual:update` (ver README).
test.skip(process.platform !== 'linux', 'las capturas de referencia son de Linux');

const cases = [
  { name: 'escritorio-claro', colorScheme: 'light', width: 1440, height: 900 },
  { name: 'escritorio-oscuro', colorScheme: 'dark', width: 1440, height: 900 },
  { name: 'movil-claro', colorScheme: 'light', width: 375, height: 812 },
] as const;

for (const { name, colorScheme, width, height } of cases) {
  test(`la página se ve como el diseño: ${name}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    // Sin movimiento, cada figura animada queda en su fotograma fijo.
    await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
    await page.goto('/');
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot(`${name}.png`, {
      fullPage: true,
      animations: 'disabled',
      caret: 'hide',
      // La versión sale de pyproject.toml: una versión nueva no es un cambio de diseño.
      mask: [
        page.locator('.pl-hero-copy .pl-fine'),
        page.locator('.pl-plate-rows > div:nth-child(2) dd'),
      ],
    });
  });
}
