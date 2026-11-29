// Registra solo los componentes de Kimen que usa la página: cada import trae su clase.
// Los iconos se importan uno a uno antes de montarse; ki-icon no dibuja un nombre sin importar.
import '@kimen/elements/icons/arrow-up-right';
import { defineCustomElement as defineKiBadge } from '@kimen/elements/ki-badge';
import { defineCustomElement as defineKiButton } from '@kimen/elements/ki-button';
import { defineCustomElement as defineKiCodeBlock } from '@kimen/elements/ki-code-block';
import { defineCustomElement as defineKiCopyButton } from '@kimen/elements/ki-copy-button';
import { defineCustomElement as defineKiIcon } from '@kimen/elements/ki-icon';
import { defineCustomElement as defineKiScroller } from '@kimen/elements/ki-scroller';
import { defineCustomElement as defineKiTab } from '@kimen/elements/ki-tab';
import { defineCustomElement as defineKiTabPanel } from '@kimen/elements/ki-tab-panel';
import { defineCustomElement as defineKiTable } from '@kimen/elements/ki-table';
import { defineCustomElement as defineKiTabs } from '@kimen/elements/ki-tabs';
import { defineCustomElement as defineKiTopNav } from '@kimen/elements/ki-top-nav';

for (const define of [
  defineKiBadge,
  defineKiButton,
  defineKiCodeBlock,
  defineKiCopyButton,
  defineKiIcon,
  defineKiScroller,
  defineKiTab,
  defineKiTabPanel,
  defineKiTable,
  defineKiTabs,
  defineKiTopNav,
]) {
  define();
}
