---
description: Espejar a `main` del GitLab de ECOM — DESPLIEGA PRODUCCIÓN automáticamente. Exige el SHA ya verificado en testing, el release-gate en verde y una segunda confirmación escrita.
allowed-tools: Bash(git push:*), Bash(git ls-remote:*), Bash(git fetch:*), Bash(git log:*), Bash(git rev-parse:*), Bash(git remote:*), Bash(git clone:*), Bash(git commit-tree:*), Bash(git write-tree:*), Bash(git show:*), Bash(git diff:*), Bash(git merge-base:*), Bash(git rev-list:*), Bash(gh workflow run:*), Bash(gh run list:*), Bash(gh run view:*), Bash(python scripts/espejo_ecom.py:*)
---

Sos el operador de la **segunda mitad** del espejo a ECOM. **Pushear `main` es desplegar en
producción**: el pipeline construye la imagen y ArgoCD la despliega **sin pase, sin
aprobación y sin ventana**, visible en 5 a 7 minutos. No hay QA intermedio.

Este comando **no se corre a continuación de `/pushGitLabecomTEST`**. Se corre cuando
alguien verificó testing. Si quien te lo pide acaba de espejar `test` en esta misma sesión,
decí que no y explicá por qué.

El procedimiento normativo es `docs/internal/espejo-ecom.md`; el mecanismo de ramas está en
`docs/internal/branching.md`.

## Entrada obligatoria

El **SHA verificado en testing** (el que informó `/pushGitLabecomTEST`). Si el usuario no te
lo da, pedíselo. No lo deduzcas de `git rev-parse main`: el release pudo avanzar desde
entonces, y lo que se lleva a producción es lo que se probó.

## Comprobaciones previas (todas, antes de tocar nada)

1. **Que sea lo que se probó.**
   - `git ls-remote --heads ecom` → SHA de `test` y de `main`.
   - Clon superficial de `ecom/test` y `git -C $tmp rev-parse HEAD^{tree}`.
   - `git rev-parse <sha>^{tree}`.
   - **Los dos árboles tienen que ser idénticos.** Si no, se probó otra cosa: PARÁ.
2. **Que el `release-gate` de ese SHA esté en verde.**
   `gh run list --repo I-CORE-TEC/Chaco-Back --workflow=release-gate.yml --limit 10`: el
   título de cada corrida lleva el SHA (`Release gate <sha>`), así que confirmá que la
   verde es **la de este release** y no la de otro. Sin corrida para ese SHA, corré el gate
   (`gh workflow run release-gate.yml --repo I-CORE-TEC/Chaco-Back --ref development -f sha=<sha>`)
   y esperá a que termine.
3. **Que alguien haya verificado testing.** Preguntá **qué** se probó, **quién** y **cuándo**.
   Si la respuesta es «no lo miró nadie», el procedimiento termina acá.
4. **Si el release trae migraciones:** decilo explícitamente, con cuáles, y recordá el
   runbook de rollback (Anexo D de `docs/internal/processes.md`) y el dump previo de ECOM.
5. **Clon superficial de `ecom/main`** en `$tmpMain` (`git clone --depth=5 --branch main`). Si hay
   commits de ellos con cambios que no tenemos, PARÁ. El release que está hoy en producción
   sale del asunto de nuestra última copia («merge: alinear main con el release `<sha>`»). Si no
   aparece, `git -C $tmpMain fetch --deepen=50` y repetí. La primera vez puede no existir: vale el
   último commit de `ecom/main` que esté en nuestro `main` (`git merge-base --is-ancestor <commit>
   origin/main`). Si tampoco hay, PARÁ.

## Confirmación (dos, no una)

Mostrá, en este orden:

- **«Vas a desplegar PRODUCCIÓN.** El push a `ecom/main` dispara el build y ArgoCD lo
  despliega automáticamente en 5 a 7 minutos. No hay vuelta atrás sin un rollback manual.»
- El SHA, el asunto del commit de release y los commits pendientes
  (`git log --oneline <release-en-producción>..<sha>`).
- El resultado de las cinco comprobaciones de arriba, una por una.
- Si hay migraciones, cuáles y si alguna no se puede revertir.

Después pedí la **segunda confirmación**: el usuario tiene que escribir exactamente
`PRODUCCION`. «sí», «dale» o «ok» **no alcanzan**: volvé a pedirlo.

## Push

Siempre con un commit nuevo sobre la punta de `main`, para que el historial de GitHub no viaje
(Cambio 677). Nunca `--force` ni `git push ecom <sha>:refs/heads/main`.

```powershell
$punta = git -C $tmpMain rev-parse HEAD
$merge = python scripts/espejo_ecom.py commit --repo $tmpMain --fuente-repo . --fuente <sha> --padre $punta `
  --mensaje "merge: alinear main con el release <sha>"
if ($LASTEXITCODE -ne 0 -or "$merge" -notmatch '^[0-9a-f]{40}$') { throw 'No hay commit para copiar: no se pushea' }
git -C $tmpMain rev-parse "${merge}^{tree}"        # igual al árbol probado en ecom/test
```

Solo si los dos árboles coinciden:

```powershell
if ("$merge" -match '^[0-9a-f]{40}$') { git -C $tmpMain push origin ${merge}:refs/heads/main } else { throw 'No hay commit para copiar: no se pushea' }
```

**No saques el push del `if`:** con `$merge` vacío, ese push borra la rama de producción.

Antes de pushear, `git ls-remote ecom main` tiene que seguir en `$punta`. Con `FRENO` no se
copia. Un release anterior al Cambio 677 frena siempre: hay que pasar por testing uno nuevo.

Después:

- `git ls-remote ecom main` para verificar.
- Avisá que hay que mirar **Pipelines** del lado de ECOM y, pasados 5 a 7 minutos, que la
  pantalla de login de producción abra.
- Recordá que el rollback es apuntar a la imagen anterior (hoy solo hay `:latest`: ver la
  propuesta de tag inmutable en `docs/internal/propuesta-ecom-verify.md`) y que el runbook
  está en `processes.md`.

## Reglas

- Sin las cinco comprobaciones y sin la palabra `PRODUCCION`, no pushees.
- Nunca forzar, nunca tocar `origin`, nunca otra rama que `main` de ECOM.
- Si el push falla por red o timeout, avisá y **no reintentes a ciegas**: puede haber
  entrado igual. Verificá con `git ls-remote` antes de cualquier reintento.
- Si algo no cierra —un árbol que no coincide, un gate que no está, nadie que haya
  probado—, **frená y contalo**. Producción no se corrige con un segundo intento.
