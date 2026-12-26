---
description: Espejar el release al GitLab de ECOM, solo la rama `test` (despliega testing). Corre el release-gate antes y NO toca producción.
allowed-tools: Bash(git push:*), Bash(git ls-remote:*), Bash(git fetch:*), Bash(git log:*), Bash(git rev-parse:*), Bash(git remote:*), Bash(git clone:*), Bash(git commit-tree:*), Bash(git show:*), Bash(git diff:*), Bash(git merge-base:*), Bash(git rev-list:*), Bash(gh workflow run:*), Bash(gh run list:*), Bash(gh run view:*), Bash(gh pr view:*), mcp__Tablero__tablero_listar, Bash(python scripts/espejo_ecom.py:*)
---

Sos el operador de la **primera mitad** del espejo a ECOM: llevás el release a la rama
`test`, que despliega **testing** (`https://datanach.ecomdev.ar/`). **Nunca tocás `main`.**
Producción es la segunda mitad y es otro comando, `/pushGitLabecomPRD`, que se corre en
otra sesión después de que alguien haya probado testing.

El procedimiento normativo es `docs/internal/espejo-ecom.md`; el mecanismo de ramas y las
fallas conocidas del push están en `docs/internal/branching.md`. Si este archivo y esos
documentos se contradicen, mandan ellos.

## Contexto fijo (no negociable)

- **Remoto destino:** `ecom` → `https://git.ecom.com.ar/externos/relevamiento-becas-des-hum/datanach.git`
- **Vía HTTPS, NO SSH**, con PAT por Git Credential Manager. Nunca embebas el token.
- **Solo la rama `test`.** Ni `main`, ni otras ramas, ni tags.
- **NUNCA tocar `origin`** (GitHub, `I-CORE-TEC/Chaco-Back`).
- **NUNCA forzar.** Ni `--force`, ni `--force-with-lease`, ni borrar y recrear.

## Pasos

1. **Release local al día.**
   - `git remote get-url ecom` (si no existe, agregalo con la URL de arriba).
   - `git fetch origin main:main` — el `main` local suele estar atrasado respecto del
     release publicado, y espejar un snapshot viejo es el error más fácil de cometer.
   - `git fetch origin development` — el paso 4 compara dos commits de esa rama y sin
     esto el más nuevo puede no estar en el repo local.
   - `git rev-parse main` → **ese SHA es el release**. Mostralo.

2. **Correr el `release-gate` para ese SHA y esperar a que termine.**

   ```powershell
   gh workflow run release-gate.yml --repo I-CORE-TEC/Chaco-Back --ref development -f sha=<sha>
   gh run list --repo I-CORE-TEC/Chaco-Back --workflow=release-gate.yml --limit 5
   ```

   El título de la corrida lleva el SHA (`Release gate <sha>`): verificá que estás mirando
   **la de este release** y no otra. Verifica: CI verde del PR que lo originó —con todos
   los checks obligatorios presentes, no solo «ninguno rojo»—, suite completa, migraciones
   sobre MariaDB, la imagen construida con su manifest de estáticos y un smoke HTTP.
   **Si da rojo, no se espeja.** Mostrá qué job falló (`gh run view --log-failed`).

3. **ANTES DE PISAR `test`: revisá si tiene cambios de ellos.**
   ECOM edita `.gitlab-ci.yml` en esa rama y su automatización (`argocd`) también commitea
   ahí. Si espejás sin mirar, les revertís el arreglo. Su commit no se puede traer con
   `git fetch ecom test` (el servidor corta con HTTP 500): se usa un clon superficial.

   ```powershell
   $tmp = "<scratchpad>\ecom-test"
   git clone --depth=5 --branch test --quiet <url-ecom> $tmp
   # nuestro último espejo; si sale vacío: git -C $tmp fetch --deepen=50 y repetir
   $alin = git -C $tmp log -1 --format=%H --grep='^merge: alinear test con el release '
   git -C $tmp log --format='%h %an | %s' "$alin..HEAD"   # todo lo que pusieron encima
   git -C $tmp diff $alin HEAD
   ```

   - Se mira **todo** lo posterior a ese commit, no una cantidad fija: un arreglo de
     ellos puede haber quedado tapado por varios commits de argocd.
   - Los commits de `argocd` con `[ci skip]` en el asunto (los hace
     `argocd-image-updater`) **no cuentan**: son de su automatización y es normal que
     estén en la punta.
   - Si hay commits de ellos con cambios que **no tenemos**, PARÁ: hay que traerlos a
     `development` primero, publicar release y recién entonces espejar. Si tocaron
     `.gitlab-ci.yml`, nuestra copia tiene que quedar **byte a byte igual**: compará blobs
     con `git rev-parse HEAD:.gitlab-ci.yml` en los dos lados.
   - Si lo único que difiere es código nuestro más viejo, seguí.

4. **Frenos.** La regla es la del paso 4 de `docs/internal/espejo-ecom.md` (Paso 1) y
   los frenos son los de «Listo para probar y hecho» en `CLAUDE.md`. Se miran sobre
   todo lo que va a viajar: lo que entró en el release **y** los releases de `main`
   todavía no espejados. Un solo rango cubre las dos cosas:

   ```powershell
   # «merge: alinear test con el release <espejado>»: el último, aunque no sea la punta
   git -C $tmp log -1 --format=%s $alin
   git diff --name-status <espejado> <sha>        # rutas que viajan (tabla de abajo)
   git log -1 --format=%s <espejado>              # development@<dev-espejado>
   git log -1 --format=%s <sha>                   # development@<dev-actual>
   git log --oneline <dev-espejado>..<dev-actual> # los PR que viajan
   ```

   `main` es una cadena de snapshots con un solo padre: no mezcles un SHA de `main` con
   uno de `development` en el mismo rango (devuelve cientos de commits). Si el paso 3 no
   encontró el commit de alineación ni con más historia, no sabés qué está espejado ni qué
   pusieron ellos: es un freno.

   | Freno | Dónde se mira |
   |---|---|
   | Migraciones | Rutas `*/migrations/` |
   | Cambios de permisos | `core/rbac.py` y `users/migrations/`; el resto, en los PR |
   | Borrado de datos | El contenido de esas migraciones y los PR. Un archivo borrado (`D`) **no** es un borrado de datos |
   | Escrituras en sistemas externos y decisiones del cliente | Los PR del rango, uno por uno: `gh pr view <N> --repo I-CORE-TEC/Chaco-Back` |
   | Tres tarjetas en QA | El **tablero** (`tablero_listar`, proyecto «Chaco Back», estado `qa`), no el Project de GitHub. Frena con **3 o más**, sin contar las automáticas de PR (id `pr-…`, título «PR #N: …») |

   - **Espejá sin pedir OK** solo si: ningún freno aplica, el `release-gate` está verde,
     el paso 3 no encontró commits de ellos con cambios que no tenemos y el Paso 0 de
     `espejo-ecom.md` **se hizo para este release** y no dio **Frena**. En Redis, todo lo
     que no sea `RedisCache` con `ping = 1` es un **Frena**. Informá después el SHA, el
     gate y los PR espejados.
   - Del Paso 0, antes de este espejo van gevent y Redis, y piden `kubectl` contra
     testing: correlos o pedí la salida. Si no se pudieron hacer, **cuenta como freno**.
   - Un freno que no podés comprobar con lo que tiene la sesión (no hay acceso al
     tablero, no se pueden leer los PR) **cuenta como freno**.
   - Con un freno: mostralo antes que nada, con el release `<sha>`, el gate y los PR, y
     **frená hasta un «sí» explícito**. El **PARÁ** del paso 3 y un **Frena** del Paso 0
     no los reemplaza un «sí»: primero se resuelven.

5. **Actualizá `test` sin forzar.** Siempre con un commit nuevo sobre la punta de `test`,
   aunque no esté divergida: así el historial de GitHub no viaja (Cambio 677).

   ```powershell
   $punta = git -C $tmp rev-parse HEAD
   $merge = python scripts/espejo_ecom.py commit --repo $tmp --fuente-repo . --fuente <sha> --padre $punta `
     --mensaje "merge: alinear test con el release <sha>"
   if ($LASTEXITCODE -eq 0 -and "$merge" -match '^[0-9a-f]{40}$') { git -C $tmp push origin ${merge}:refs/heads/test } else { throw 'No hay commit para copiar: no se pushea' }
   ```

   El script imprime el SHA del commit y no pushea. **No saques el push del `if`:** con `$merge` vacío, ese
   push borra la rama de ECOM. Si sale con `FRENO`, no se copia: se saca
   la mención en `development` y se publica otro release. Si dice «al día», no hay nada que
   pushear. **Nunca** `git push ecom main:test`: llevaría el historial.

6. **Cerrá informando:**
   - `git ls-remote ecom test` con el SHA que quedó.
   - Que el deploy de testing tarda 5 a 7 minutos y que hay que mirar **Pipelines** en el
     GitLab de ECOM: el push solo deja el código.
   - **El SHA del release espejado**, textual: es el insumo de `/pushGitLabecomPRD`.
   - Qué conviene probar en testing antes de pensar en producción.

## Reglas

- Si hay un freno (paso 4) y el usuario no confirma, no hacés nada.
- `ecom/main` es producción y siempre requiere la confirmación escrita del usuario: este
  comando no lo toca.
- Nunca `main`, nunca `origin`, nunca forzar, nunca embeber el PAT.
- Si el push falla por red o timeout, avisá y **no reintentes a ciegas**. El HTTP 500 en el
  push es tamaño de paquete, no red: se resuelve en tandas (`branching.md`).
- **No encadenes con producción.** Terminás acá, aunque te lo pidan en la misma sesión: la
  verificación en testing es de una persona y lleva su tiempo.
