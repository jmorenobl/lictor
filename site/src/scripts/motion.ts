// El botón «Pausar animaciones» (WCAG 2.2.2): cambia data-motion en .pl, que es de lo que
// dependen todas las animaciones de landing.css, y recuerda la elección entre visitas.
// El script en línea de index.astro ya aplicó la elección guardada antes del primer pintado.
import { MOTION_KEY } from './motion-key';

const page = document.querySelector<HTMLElement>('.pl');
const toggle = document.querySelector<HTMLElement & { selected: boolean }>('.pl-motion-toggle');

if (page && toggle) {
  toggle.selected = page.dataset.motion === 'off';
  toggle.addEventListener('ki-change', (event) => {
    const paused = (event as CustomEvent<{ selected: boolean }>).detail.selected;
    page.dataset.motion = paused ? 'off' : 'on';
    try {
      if (paused) localStorage.setItem(MOTION_KEY, 'off');
      else localStorage.removeItem(MOTION_KEY);
    } catch {
      // Sin almacenamiento (modo privado estricto), la pausa dura lo que la visita.
    }
  });
}
