import { expect, test } from '@playwright/test';

test('con «reducir movimiento» no se anima nada', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  const running = await page.evaluate(() => document.getAnimations().length);
  expect(running).toBe(0);
});

test('sin preferencia, las líneas de montaje se animan', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/');
  const running = await page.evaluate(() => document.getAnimations().length);
  expect(running).toBeGreaterThan(0);
});

test('una animación en bucle se pausa al salir de la pantalla y vuelve al entrar', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/');
  const hero = page.locator('.pl-hero [data-loop]');
  await expect(hero).not.toHaveAttribute('data-off');

  await page.locator('#empezar').scrollIntoViewIfNeeded();
  await expect(hero).toHaveAttribute('data-off', '');

  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
  await expect(hero).not.toHaveAttribute('data-off');
});

test('el botón «Pausar animaciones» lo para todo y se recuerda al volver', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/');
  const toggle = page.getByRole('button', { name: 'Pausar animaciones' });
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');

  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBe(0);

  await page.reload();
  await expect(page.locator('.pl')).toHaveAttribute('data-motion', 'off');
  await expect(page.getByRole('button', { name: 'Pausar animaciones' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  expect(await page.evaluate(() => document.getAnimations().length)).toBe(0);

  await page.getByRole('button', { name: 'Pausar animaciones' }).click();
  await expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBeGreaterThan(0);
});

test('con «reducir movimiento» el botón de pausa no se muestra', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Pausar animaciones' })).toBeHidden();
});
