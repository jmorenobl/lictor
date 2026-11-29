import { expect, test } from '@playwright/test';

for (const width of [320, 375, 768, 1024, 1440, 1920]) {
  test(`no se desborda en horizontal a ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/');
    await page.evaluate(() => document.fonts.ready);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBe(0);
  });
}

test('en móvil la navegación se pliega y su menú lleva a cada sección', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto('/');

  const toggle = page.getByRole('button', { name: 'Abrir navegación' });
  await expect(toggle).toBeVisible();
  await expect(page.getByRole('link', { name: 'Puertas' })).toBeHidden();

  // Plegada, ki-top-nav presenta los enlaces como elementos de un menú.
  await toggle.click();
  const item = page.getByRole('menuitem', { name: 'Puertas' });
  await expect(item).toBeVisible();
  await item.click();
  await expect(page).toHaveURL(/#puertas$/);
  await expect(page.locator('#puertas')).toBeInViewport();
});

test('en escritorio la navegación muestra todos los enlaces', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Abrir navegación' })).toBeHidden();
  for (const name of ['Cómo funciona', 'Puertas', 'Resultado', 'Límites', 'Empezar']) {
    await expect(page.locator('ki-top-nav').getByRole('link', { name })).toBeVisible();
  }
});
