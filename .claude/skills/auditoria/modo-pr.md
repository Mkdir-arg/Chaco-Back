# Modo B — `/auditoria pr <N>`

Corre antes de mergear **cualquier** PR a `development` y reemplaza al revisor independiente.
Los comandos son de Git Bash, desde cualquier checkout del repo. `<scratchpad>` es el directorio
temporal de la sesión, escrito con barras `/`.

**Las variables no sobreviven entre llamadas a Bash.** Cada bloque de abajo empieza con el
prólogo, con los valores **literales** del PR:

```bash
N=<N>; HEAD_SHA=<headRefOid, 40 hex>
RAIZ=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")  # checkout principal: venv y worktrees
CHECKOUT=$(git rev-parse --show-toplevel)                                   # de acá se leen las rúbricas
MB=$(git merge-base origin/development "$HEAD_SHA"); WT="$RAIZ/.claude/worktrees/pr-$N"
```

## 1. Resolver el PR

```bash
gh pr view <N> --repo I-CORE-TEC/Chaco-Back --json number,state,baseRefName,headRefOid,headRefName,files
git fetch origin development "+pull/<N>/head:refs/remotes/origin/pr/<N>"
```

`state` tiene que ser `OPEN` y `baseRefName`, `development`. Si no, no se audita: decilo y
terminá. Anotá `headRefOid`: es el `HEAD_SHA` del prólogo.

## 2. ¿Ya hay un veredicto?

Igual que el hook: primero los marcadores **de este head**; si no hay, el último de todos.

```bash
gh pr view "$N" --repo I-CORE-TEC/Chaco-Back --json comments --jq '.comments[].body' \
  | grep -oE 'auditoria-chaco veredicto=(APPROVE|CHANGES_NEEDED) sha=[0-9a-f]{40}' > <scratchpad>/marcadores-$N.txt
grep "sha=$HEAD_SHA" <scratchpad>/marcadores-$N.txt | tail -1          # veredicto de este head
tail -1 <scratchpad>/marcadores-$N.txt | sed -E 's/.*veredicto=([A-Z_]+) sha=([0-9a-f]{40})/\1 \2/'   # último: VEREDICTO OLD
```

| Situación | Qué hacer |
|---|---|
| hay un marcador con `sha` = `HEAD_SHA` | este head ya está auditado: informá su veredicto y terminá (paso 9). Se vuelve a auditar solo si lo piden |
| no hay ninguno | auditar (paso 4) |
| el último es `APPROVE` con otro `sha` (`OLD`) | intentar el re-sello (paso 3) |
| el último es `CHANGES_NEEDED` con otro `sha` | auditar (paso 4); el prompt lleva los hallazgos de ese comentario para verificar primero si se resolvieron |

## 3. Re-sello, sin agentes

El juez suele traer `development` al PR o renumerar el Cambio antes de mergear: el SHA cambia,
pero el código propio del PR no. Se compara el diff propio (contra su merge-base) en los dos SHAs,
con `--verbatim`: `--stable` ignora los espacios, y en Python la indentación es código.
Prólogo, más `OLD=<sha del último APPROVE>`:

```bash
git cat-file -e "$OLD^{commit}" 2>/dev/null || git fetch origin "$OLD"
MB_OLD=$(git merge-base origin/development "$OLD")
EXCL=':(exclude)docs/internal/requerimientos*'
P_OLD=$(git diff "$MB_OLD" "$OLD" -- . "$EXCL" | git patch-id --verbatim | cut -d' ' -f1)
P_NEW=$(git diff "$MB" "$HEAD_SHA" -- . "$EXCL" | git patch-id --verbatim | cut -d' ' -f1)
R_OLD=$(git diff "$MB_OLD" "$OLD" -- docs/internal/requerimientos.md docs/internal/requerimientos/ | git patch-id --verbatim | cut -d' ' -f1)
R_NEW=$(git diff "$MB" "$HEAD_SHA" -- docs/internal/requerimientos.md docs/internal/requerimientos/ | git patch-id --verbatim | cut -d' ' -f1)
echo "P_OLD=$P_OLD P_NEW=$P_NEW R_OLD=$R_OLD R_NEW=$R_NEW"
```

- `P_OLD` y `P_NEW` **no vacíos e iguales**, y `R_OLD` = `R_NEW`: el cambio vino solo de la base.
  Publicá la variante «Re-sello» de `plantillas/comentario-pr.md` (paso 7) y terminá.
- Iguales, pero `R_OLD` ≠ `R_NEW`: mirá los dos
  `git diff … -- docs/internal/requerimientos.md docs/internal/requerimientos/`. Si la diferencia es
  solo la renumeración del Cambio (el renombre `N.md`→`M.md` y su H1), re-sellá con la línea
  «salvo el número del Cambio». Si trae contenido nuevo, auditar.
- Distintos, alguno vacío, u `OLD` imposible de traer: auditar (paso 4).

## 4. Preparar el material

```bash
git diff --stat "$MB" "$HEAD_SHA"
git diff "$MB" "$HEAD_SHA" > <scratchpad>/pr-$N.diff
git diff --name-only "$MB" "$HEAD_SHA" > <scratchpad>/pr-$N-archivos.txt
git worktree remove --force "$WT" 2>/dev/null; git worktree prune      # restos de una corrida anterior
git worktree add --detach "$WT" "$HEAD_SHA"
```

En el worktree del head los auditores leen los archivos enteros con las líneas del PR y, ante una
duda concreta, corren un test focalizado con `"$RAIZ/.venv312/Scripts/python.exe"` (Python 3.12 +
Django 5.2, igual al CI). Va en `.claude/worktrees/` (ignorado por git) y no en el scratchpad: en
Windows la ruta del scratchpad es tan larga que el checkout falla con `Filename too long`.

## 5. Lanzar los dos auditores, en un solo mensaje

Dos `Agent(subagent_type="chaco-auditor")` en **el mismo mensaje**, para que corran en paralelo.
El modelo lo fija el agente. Las rúbricas se leen de `CHECKOUT` (el del juez) y el código, de `WT`
(el del head): un PR que toca las rúbricas no se audita con su propia versión. Prompt, con las
rutas ya resueltas:

```
Modo: pr. PR #<N> de I-CORE-TEC/Chaco-Back, head <HEAD_SHA>, base development (merge-base <MB>).
Diff: <scratchpad>/pr-<N>.diff · Archivos: <scratchpad>/pr-<N>-archivos.txt
Código del head: worktree <WT> (citá las líneas de ahí).
Rúbricas, leelas enteras con Read: <ver abajo>.
No repitas lo que corre el CI: leé <CHECKOUT>/.claude/skills/gates-ci/SKILL.md.
[Solo si hubo CHANGES_NEEDED: Hallazgos de la ronda anterior, verificá primero si quedaron resueltos: …]
Devolvé los hallazgos con el formato de tu agente; si no hay, «Sin hallazgos» y qué revisaste.
```

| Auditor | Rúbricas |
|---|---|
| 1 · corrección, seguridad, datos y contratos | `<CHECKOUT>/.claude/skills/auditoria/rubricas/correccion-seguridad.md` |
| 2 · código limpio y rendimiento | `<CHECKOUT>/.claude/skills/auditoria/rubricas/codigo-limpio.md` y `<CHECKOUT>/.claude/skills/auditoria/rubricas/rendimiento.md` |

## 6. Consolidar y decidir

- **Deduplicar.** El mismo problema visto por los dos cuenta una vez y pesa más.
- **Verificar.** Abrí la línea citada de cada `[BLOCKER]` y `[MAJOR]`. Lo que no se sostiene se
  descarta, y el motivo va en tu respuesta al usuario, no en el comentario.
- **Desacuerdos.** Si los dos difieren en la severidad, decidís vos con la tabla «Severidad» de la
  rúbrica.
- **Veredicto.** APPROVE si no hay `[BLOCKER]` ni `[MAJOR]`. Si hay, CHANGES NEEDED.
- **Ciclo acelerado.** Un APPROVE con solo `[MINOR]` se mergea, y los MINOR van al próximo PR del
  carril. Excepción: un MINOR que sea riesgo latente de datos, de seguridad o de arranque en PRD
  sube a `[MAJOR]` y abre una ronda.
- **Regla propuesta.** Va solo si un hallazgo repite un patrón ya registrado. Buscalo con
  `scripts/requerimientos.py --buscar` y en la auditoría anterior.

## 7. Publicar

Volvé a leer `headRefOid`: si cambió mientras auditabas, volvé al paso 2 con el SHA nuevo.
Escribí el comentario en `<scratchpad>/auditoria-pr-<N>.md` con `plantillas/comentario-pr.md`,
con el SHA **literal** en el marcador, y publicalo:

```bash
gh pr comment "$N" --repo I-CORE-TEC/Chaco-Back --body-file <scratchpad>/auditoria-pr-$N.md
gh pr view "$N" --repo I-CORE-TEC/Chaco-Back --json comments --jq '.comments[].body' \
  | grep -oE "auditoria-chaco veredicto=[A-Z_]+ sha=$HEAD_SHA" | tail -1
```

La segunda línea tiene que imprimir el marcador con el veredicto que publicaste.

## 8. Merge, si corresponde

Solo si lo decide el juez o el usuario, y con el CI del head en verde
(`gh pr checks <N> --repo I-CORE-TEC/Chaco-Back`). La skill `gates-ci` dice qué no bloquea el merge
pero igual frena `Publish main`.

```bash
gh pr merge <N> --repo I-CORE-TEC/Chaco-Back --merge --match-head-commit <HEAD_SHA de 40 hex, literal>
```

**El SHA va escrito, no como `$HEAD_SHA`:** el hook `guardia_merge` lee el texto del comando antes
de que el shell lo expanda, y con una variable frena aunque el APPROVE esté publicado. Si frena,
leé el motivo: falta auditar o re-sellar el head actual. No hay bypass.

## 9. Limpiar

Siempre al terminar, también en las salidas tempranas (ya auditado, re-sello, PR que no es de
`development`) y después de un corte:

```bash
git worktree remove --force "$WT" 2>/dev/null; git worktree prune
git update-ref -d "refs/remotes/origin/pr/$N" 2>/dev/null
```
