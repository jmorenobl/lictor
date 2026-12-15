import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';

function espera(t, escenario) {
  const due = process.env.LICTOR_DUE;
  if (due === undefined || due.split(' ').includes(escenario)) return false;
  t.skip(`lictor: espera a ${escenario}: el dominio no importa los adaptadores`);
  return true;
}

describe('reglas/capas.test.mjs', () => {
  test('el dominio no importa los adaptadores', (t) => {
    if (espera(t, 'PED-001')) return;
    const rotos = readdirSync('dominio').filter((f) =>
      /from\s+['"][^'"]*\/adaptadores/.test(readFileSync(`dominio/${f}`, 'utf8')));
    const regla = 'Regla: el dominio no importa los adaptadores; recibe un puerto.';
    assert.deepEqual(rotos, [], `${regla} Lo importan: ${rotos.join(', ')}`);
  });
});
