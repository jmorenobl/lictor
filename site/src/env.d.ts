// Las hojas de @kimen/tokens se exportan sin extensión (`@kimen/tokens/css/core`), así que
// TypeScript no las reconoce como CSS y `noUncheckedSideEffectImports` las rechaza.
declare module '@kimen/tokens/css/*';
