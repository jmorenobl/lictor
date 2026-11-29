/**
 * Umami, la analítica de la web: sin cookies y sin datos personales. Solo cuenta en el dominio
 * publicado (`data-domains`), así que ni `npm run dev`, ni la vista previa, ni el CI suman visitas.
 * Va aparte de `site.ts`, que lee la versión al construir, para que los tests puedan importarlo.
 */
export const analytics = {
  script: 'https://umami.aibuildr.tech/script.js',
  websiteId: '03988c50-e988-4be1-a8f6-f19df665d911',
  domains: 'lictor.dev',
};
