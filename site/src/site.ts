/** Lo que la web muestra de Lictor y sale del propio repositorio al construir. */

declare const __LICTOR_VERSION__: string;

/** La versión de `pyproject.toml`, que `astro.config.mjs` lee al construir. */
export const version: string = __LICTOR_VERSION__;

export const siteUrl = 'https://lictor.dev';
