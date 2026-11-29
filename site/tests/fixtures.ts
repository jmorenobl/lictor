import { expect, test as base } from '@playwright/test';
import { analytics } from '../src/analytics';

/**
 * Las pruebas de la web, con Umami servido vacío en cada contexto: ninguna llega a su servidor,
 * así que no dependen de él ni pueden sumar visitas, aunque `data-domains` ya las descartaría.
 */
export const test = base.extend({
  context: async ({ context }, use) => {
    await context.route(analytics.script, (route) =>
      route.fulfill({ contentType: 'text/javascript', body: '' }),
    );
    await use(context);
  },
});

export { expect };
