# La web de Lictor

La página de [lictor.dev](https://lictor.dev): una landing estática hecha con
[Astro](https://astro.build) y los componentes web de [Kimen](https://kimen.dev). GitHub Pages la
publica desde este directorio con el workflow `.github/workflows/web.yml`.

No forma parte del paquete de Python: `uv build` solo empaqueta `src/lictor`, y nada de aquí
entra en los controles de `lictor check`.

## Trabajar en ella

Necesitas Node 22.23.4 o superior (Astro lo exige).

```bash
cd site
npm ci
npm run dev           # http://localhost:4321, con recarga en caliente
npm run build         # astro check y astro build, como el CI; deja la web en site/dist/
npm run preview       # sirve site/dist/ tal como quedará publicada
npm run format        # Prettier, con prettier-plugin-astro; el CI ejecuta format:check
```

La versión que muestra la página sale de `pyproject.toml` al construir (`astro.config.mjs`), así
que no hay que tocarla al publicar una versión de Lictor.

### Cambiar un texto

Los textos, las tablas y los bloques de código están en `src/data/contenido.ts`, no en el
marcado. Admiten un marcado mínimo: `código` entre comillas invertidas y **negrita** entre dobles
asteriscos; `rich()` (`src/lib/rich.ts`) lo convierte en HTML y escapa todo lo demás. Los bloques
de código son cadenas literales y se muestran tal cual, con su sangría.

## Cómo está hecha

| Ruta                                | Qué contiene                                                      |
| :---------------------------------- | :---------------------------------------------------------------- |
| `src/pages/index.astro`             | La landing, con una sección por componente                        |
| `src/pages/404.astro`               | La página de error, fuera de buscadores y del sitemap             |
| `src/components/`                   | Cabecera, las siete secciones, el pie y el símbolo de Lictor      |
| `src/components/figuras/`           | Las siete figuras SVG animadas                                    |
| `src/data/contenido.ts`             | Todo el contenido de la landing                                   |
| `src/data/schema.ts`                | Los datos estructurados de schema.org (JSON-LD)                   |
| `src/layouts/Base.astro`            | El documento: metadatos, hojas de Kimen, fuentes, tema y scripts  |
| `src/analytics.ts`                  | La configuración de Umami, que el layout y los tests comparten    |
| `src/styles/kimen-theme-planta.css` | **Planta**, el tema de Kimen de la web                            |
| `src/styles/landing.css`            | Importa, en el orden de la cascada, las hojas de `landing/`       |
| `src/styles/landing/`               | Una hoja por sección, las piezas de las figuras y sus animaciones |
| `src/scripts/`                      | Registro de Kimen, pausa fuera de pantalla y botón de pausa       |
| `public/`                           | `CNAME`, `robots.txt`, iconos e imagen para redes (`og.png`)      |
| `scripts/`                          | Generación de imágenes y de las capturas de referencia            |

### Kimen y el tema Planta

La página usa diez componentes de Kimen: `ki-top-nav`, `ki-button`, `ki-copy-button`,
`ki-code-block`, `ki-tabs`, `ki-tab`, `ki-tab-panel`, `ki-table`, `ki-badge` y `ki-scroller`. Cada
uno carga su hoja de tokens (`@kimen/tokens/css/ki-<etiqueta>`) sobre el núcleo
(`@kimen/tokens/css/core`).

`ki-scroller` envuelve las dos figuras anchas (la línea de montaje y las puertas): en pantallas
estrechas se desplazan en horizontal, y el componente les da nombre de región y las añade al orden
del teclado solo mientras desbordan.

El tema Planta se activa con `data-ki-theme="planta"` en `<html>` y reasigna los tokens de Kimen:
neutros gris verdoso, el amarillo de señalización como color de marca, radios pequeños y Barlow
Condensed para los titulares. Resuelve claro y oscuro con `light-dark()`, y la página sigue la
preferencia del sistema.

Las tres fuentes (Instrument Sans, Barlow Condensed y JetBrains Mono) se sirven desde la propia
web. La única petición fuera de ella es la analítica: el script de [Umami](https://umami.is)
(`src/analytics.ts`), sin cookies ni datos personales, que solo cuenta visitas en
`lictor.dev` (`data-domains`). Los tests lo sirven vacío (`tests/fixtures.ts`), y `smoke.spec.ts` no admite ningún otro origen.

### Estilos y colores

`landing.css` solo importa las hojas de `src/styles/landing/`, una por sección más las piezas
comunes de las figuras y sus animaciones. El orden de los `@import` es el de la cascada: cambiarlo
puede cambiar qué regla gana.

Los colores viven en un solo sitio, la paleta de `.pl` al principio de `landing/base.css`: lo
que Kimen ya nombra sale de sus tokens, y lo demás (las lámparas y el panel de estado, sin
equivalente semántico en Kimen) son tonos propios con nombre. Ninguna otra regla escribe un color.

### Enlaces que abren otra pestaña

Llevan `OtraPestana.astro`: una flecha (`ki-icon` con `arrow-up-right`) y el texto «(se abre en
otra pestaña)» para lector de pantalla. En un `ki-button`, la flecha va en su slot `end`.

### Animaciones

Las figuras son SVG animados con CSS, y todas dependen de `data-motion="on"` en `.pl`:

- **Reducir movimiento.** Con `prefers-reduced-motion: reduce` no se mueve nada, y cada figura se
  queda en un fotograma fijo.
- **Pausa (WCAG 2.2.2).** El botón «Pausar animaciones», bajo la línea de montaje del hero, las
  para todas y lo recuerda entre visitas (`localStorage`). Un script en línea aplica la pausa
  guardada antes del primer pintado.
- **Fuera de pantalla.** `loops.ts` pausa los bucles que no se ven.

### SEO

La portada lleva URL canónica, Open Graph (con tamaño y texto alternativo de la imagen), tarjeta
de Twitter y datos estructurados `SoftwareApplication` y `WebSite` con la versión de
`pyproject.toml`. `@astrojs/sitemap` genera `sitemap-index.xml`, que `robots.txt` anuncia. La 404
lleva `noindex` y queda fuera del sitemap.

### Imágenes

`public/og.png` (la cabecera de la portada a 1200 × 630, en claro y sin la línea de la versión,
para que no envejezca) y `public/apple-touch-icon.png` (el símbolo a 180 × 180) salen de la propia
web. Se rehacen cuando cambia lo que se ve arriba:

```bash
npm run build && npm run images
```

## Pruebas

Son de extremo a extremo, con [Playwright](https://playwright.dev), contra la web construida
(`astro preview` sobre `dist/`): prueban lo mismo que se publica. El CI las ejecuta en cada pull
request, antes de publicar.

```bash
npm run build                     # las pruebas usan dist/
npx playwright install chromium   # solo la primera vez
npm test
```

- **`smoke.spec.ts`:** carga sin errores ni más peticiones fuera de la web que la de Umami, que
  solo cuenta en `lictor.dev`; los componentes de Kimen se registran; la versión es la de
  `pyproject.toml`; metadatos y ficheros públicos; enlaces de la navegación y externos; pestañas y
  botón de copiar.
- **`accessibility.spec.ts`:** axe con WCAG 2.2 AA en claro y oscuro, en escritorio y móvil, y en
  la 404; el enlace para saltar al contenido; las figuras desplazables con el teclado; las
  columnas de la tabla de atajos para lector de pantalla.
- **`motion.spec.ts`:** «reducir movimiento», la pausa fuera de pantalla y el botón «Pausar
  animaciones», que se recuerda al volver.
- **`responsive.spec.ts`:** ningún desbordamiento horizontal de 320 a 1920 px y el menú móvil.
- **`seo.spec.ts`:** JSON-LD, imagen para redes, `robots.txt`, sitemap y la 404.
- **`visual.spec.ts`:** regresión visual de la página entera, en escritorio claro y oscuro y en
  móvil.

### La regresión visual

Las capturas de referencia (`tests/__screenshots__/`) son de Linux, hechas en el contenedor de
Playwright, el mismo en que corre el CI: en macOS o Windows el render cambia, así que allí esas
pruebas se saltan. La versión de Lictor se tapa en las capturas, para que publicar una versión no
cuente como un cambio de diseño.

Cuando un cambio de diseño es intencionado, se rehacen con Docker (o Colima):

```bash
npm run test:visual:update
```

Revisa las capturas nuevas antes del commit: son lo que el CI dará por bueno a partir de entonces.

## Publicación en GitHub Pages

`web.yml` comprueba el formato, construye y prueba la web en cada pull request que toca `site/`,
y la publica en cada push a `master` que toca `site/`, `pyproject.toml` o el propio workflow.
También se puede lanzar a mano desde la pestaña Actions.

Para que funcione, hace falta una vez:

1. **Activar Pages con GitHub Actions.** En _Settings → Pages → Build and deployment_, elegir
   _Source: GitHub Actions_.
2. **Configurar el DNS de `lictor.dev`** en el proveedor del dominio:
   - Registros `A` del dominio raíz a `185.199.108.153`, `185.199.109.153`, `185.199.110.153` y
     `185.199.111.153`.
   - Registros `AAAA` a `2606:50c0:8000::153`, `2606:50c0:8001::153`, `2606:50c0:8002::153` y
     `2606:50c0:8003::153`.
   - Un `CNAME` de `www` a `jmorenobl.github.io`, para que `www.lictor.dev` redirija al dominio
     raíz.
3. **Poner el dominio en Pages.** En _Settings → Pages → Custom domain_, escribir `lictor.dev`
   y, cuando GitHub compruebe el DNS, marcar _Enforce HTTPS_. Con un workflow, el fichero
   `public/CNAME` no basta: el dominio se fija en esa pantalla.
4. **Verificar el dominio** (recomendado), en _Settings → Pages_ de la cuenta, para que nadie más
   pueda usar `lictor.dev` en otro repositorio de GitHub.
