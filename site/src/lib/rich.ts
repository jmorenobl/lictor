/**
 * Texto con un marcado mínimo, para escribir el contenido como datos legibles:
 * `código` se convierte en <code> y **negrita** en <strong>. Todo lo demás se escapa.
 */

const ESCAPES: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

export function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (char) => ESCAPES[char] ?? char);
}

/** Convierte el marcado mínimo en HTML seguro para `set:html`. */
export function rich(text: string): string {
  return escapeHtml(text)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
}
