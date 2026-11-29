// Las animaciones en bucle descansan mientras su escenario está fuera de la pantalla. Un escenario
// solo se pausa después de haberse visto, para que ninguno se congele en un primer fotograma vacío.
const stages = document.querySelectorAll<HTMLElement>('[data-loop]');

if (stages.length > 0 && 'IntersectionObserver' in window) {
  const seen = new WeakSet<Element>();
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          seen.add(entry.target);
          entry.target.removeAttribute('data-off');
        } else if (seen.has(entry.target)) {
          entry.target.setAttribute('data-off', '');
        }
      }
    },
    { rootMargin: '160px' },
  );
  for (const stage of stages) {
    observer.observe(stage);
  }
}
