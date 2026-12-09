# ADR-0022: `.git/config` se vigila por claves, y lo de otras ramas no es de Lictor

## Estado
Aceptada (2026-11-28), en la 0.25.0. Sale de la fricción S22 de un proyecto real
(`.audits/qa/0-25-0/fricciones.md`), revisada por Fable (`revision-fable.md`, B1 e I1). Decisión F2
de Jorge, en su opción (a′). La enmienda de la 0.31.0 (al final) cambia qué ficheros de control se
vigilan.

## Contexto
`IntegritySnapshot` y el ancla de reanudación comparaban `.git/config` entero, como bytes. Pero ese
fichero es común al checkout y a todos los worktrees, y lo escriben cosas que no son Lictor ni el
agente: la extensión de git de un editor añade `branch.<rama>.vscode-merge-base` segundos después de
crear una rama (justo cuando Lictor crea la suya), y la persona prepara sus ramas (`git switch -c`,
`git push -u`) mientras un run va en su worktree. Cada una de esas escrituras fallaba la
verificación en curso en `L0-estado`, deshacía en silencio lo que había escrito la persona, negaba
una reanudación, y el mensaje solo decía «`.git/config`».

## Decisión
1. **Lictor vigila las entradas de `.git/config`, no sus bytes** (`domain/git_config.py`). Una
   clave es inerte si está en la sección de una rama que no es la vigilada, o en la de la vigilada
   pero no es una que git lea de ella (`remote`, `pushRemote`, `merge`, `mergeOptions`, `rebase`,
   `description`: `mergeOptions` alcanza a `merge --ff-only`). Todo lo demás se vigila como antes:
   `core.*`, `remote.*`, `include.*`, filtros, ganchos.
2. **Un cambio solo de claves inertes no es manipulación ni se restaura**: lo que lo escribió lo
   conserva. Un cambio de una clave vigilada restaura el fichero entero, como antes, y se nombra por
   sus claves (`.git/config (core.hookspath)`, hasta cinco y cuántas más). Una clave sin `=`
   (verdadera) y una vacía (falsa) son valores distintos.
3. **La misma regla en el ancla**: la huella hashea las entradas vigiladas por clave, cada clave
   con sus valores en su orden, no los bytes. Un comentario o mover una sección no cambian la
   huella; el formato del ancla pasa a `3`.
4. **Las entradas las lee git, no Lictor**: `git config --file <copia> --no-includes --list -z`,
   sobre una copia, fuera del repositorio y sin configuración global ni del sistema, así que nada
   del repositorio corre al leerlas. Un fichero que git no lee como configuración cuenta como
   cambiado entero.

## Consecuencias
- Un editor con git abierto y las ramas propias de la persona dejan de romper verificaciones y
  reanudaciones.
- Una clave nueva que git lea de una rama, si git la añade, no estará en la lista hasta que se añada:
  se dice de menos solo para la rama vigilada, cuyas claves conocidas siguen vigiladas.
- **Límite conocido:** las claves que git sí lee de la sección de *otra* rama (`remote`, `merge`,
  `mergeOptions`, `rebase`) no se vigilan. Un agente que escribiera por ruta absoluta
  `branch.<rama de la persona>.remote` cambiaría lo que trae el siguiente `git pull` de la
  persona en su checkout, y Lictor no lo deshace. Vigilar también la rama del checkout volvería a
  romper un `git push -u` de la persona durante un run, que es S22; queda para el aislamiento del
  incremento 4, como el resto de lo que el agente alcanza por ruta absoluta (revisión de Fable de
  la PR #80, I4).
- La comprobación del ancla ejecuta `git config` (antes no ejecutaba ningún git): solo sobre una
  copia, fuera del repositorio.

## Cómo se comprueba
- La tabla de `test_git_config.py`; en `test_git_cli.py`, que una clave inerte ni cuenta ni se
  deshace, que una vigilada se nombra y cambia el ancla, y que un fichero ilegible cuenta entero.
- `test_v0_25_0_git_config.py`: con el agente simulado, una clave de editor no falla el intento y
  `core.hooksPath` sí, nombrada.

## Amendment for 0.31.0 (2026-12-08): `info/exclude` belongs to whoever writes it

**Status.** Accepted (2026-12-09), after Fable review.

**Context.** In a real project (N10) an agent of the person's created its worktree inside the
repository, and the tool excluded it in `.git/info/exclude` while the controls ran on HEAD. The
start contract saw a changed control file (`head_tampered`), the run stopped with 10 before
spending anything, and, being stopped in `preflight`, it was finished: it had to be started again
with `--new`. Worse than the 10, `restore` undid the line the tool wrote, so its worktrees showed
up as untracked in the person's checkout, where a `git add -A` would take them in as gitlinks.
That is S22 again: what isn't Lictor's was treated as Lictor's.

Nothing Lictor verifies reads that file. Verification runs in a clean clone made without a
template, and the agent works in an export of HEAD with no `.git`. Its last reader that decided
anything was `capture`, whose `add -A` ran with the repository's `GIT_DIR`, so a pattern there
could keep a new file of the agent out of the candidate: no false green (the candidate is what is
verified), but a result that depends on the machine, which F59 had already closed for a global
`core.excludesFile`. `status()` reads it too, for untracked files only, which reach nothing
verified.

**Decision.**

1. **`capture` reads nothing of the repository or the user to decide what a new file is.** It
   lists the untracked files with `ls-files --others`, by the tree's `.gitignore` files and the
   profile's patterns only (no `--exclude-standard`, which is what reads `info/exclude` and
   `core.excludesFile`), adds them as listed (`add -f`, literal pathspecs from a NUL-separated
   file), and adds the tracked changes with `add -u`. A nested repository is still a gitlink.
2. **`info/exclude` is not a control file** (`guarded_control_file` in `domain/git_config.py`):
   `_control_paths` leaves it out, so neither `pin`, `restore` nor the anchor's fingerprint see it,
   and what wrote it keeps it. The name is matched whole: `info/exclude.tmp` and the rest of
   `info/` (`attributes`, which changes what `add` captures; `grafts`, the history;
   `sparse-checkout`) stay guarded.
3. **The anchor's format goes to `4`**: almost every repository has `info/exclude` (`git init`
   writes it), so its fingerprint changes, and an older anchor is told as another version's, not
   as tampering.
4. A change of `info/exclude` during a run is not a change for Lictor: nothing says it.

**Rejected.** Guarding it by content (only additions, as inert keys): an addition is exactly what
hides a file, and with `capture` independent of it no pattern matters. Leaving it out of the
fingerprint without changing `capture`: a real reader would stay out of every guard. `capture`
with a temporary `GIT_DIR` and the repository's objects: it would also close `info/attributes`
and the config, but change `core.filemode` and `core.autocrlf` of the candidate, wider than N10.
Only improving the message: it would still undo what isn't Lictor's.

**How it is checked.** `test_git_config.py` (the table of `guarded_control_file`); in
`test_git_cli.py`, that `capture` ignores `info/exclude`, still leaves out what a `.gitignore` or
the profile ignores and takes names with `*`, a leading `-` or a newline literally, and that
`info/exclude` is neither guarded nor restored in a normal checkout and a linked worktree while
`info/attributes` is; `test_rules.py`, that a format-3 anchor is another version's.
`test_v0_31_0_info_exclude.py`: with the simulated agent, a control that appends to
`.git/info/exclude` on HEAD and in every attempt leaves the run at 0 and the line in place, and
the same control on `info/attributes` stops the run with 10 before any call.
