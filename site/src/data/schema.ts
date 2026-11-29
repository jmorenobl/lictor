/** Datos estructurados de schema.org (JSON-LD) para que los buscadores entiendan qué es Lictor. */
import { siteUrl, version } from '../site';
import { pypiUrl, repoUrl } from './contenido';

export function softwareJsonLd(description: string): Record<string, unknown> {
  const home = `${siteUrl}/`;
  return {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': 'WebSite',
        '@id': `${home}#web`,
        url: home,
        name: 'Lictor',
        inLanguage: 'es',
        description,
      },
      {
        '@type': 'SoftwareApplication',
        '@id': `${home}#lictor`,
        name: 'Lictor',
        description,
        url: home,
        image: `${siteUrl}/og.png`,
        applicationCategory: 'DeveloperApplication',
        operatingSystem: 'Linux, macOS',
        softwareVersion: version,
        softwareRequirements: 'Python 3.12 o superior, uv y git',
        downloadUrl: pypiUrl,
        license: `${repoUrl}/blob/master/LICENSE`,
        inLanguage: 'es',
        isAccessibleForFree: true,
        offers: { '@type': 'Offer', price: '0', priceCurrency: 'EUR' },
        author: { '@type': 'Person', name: 'Jorge MB', url: 'https://github.com/jmorenobl' },
        sameAs: [repoUrl, pypiUrl],
      },
    ],
  };
}
