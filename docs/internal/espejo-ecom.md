# Espejo del release a ECOM, en dos pasos (RED-23)

Procedimiento normativo del espejo al GitLab de ECOM. Los comandos
`/pushGitLabecomTEST` y `/pushGitLabecomPRD` son la cara operativa de este documento;
el mecanismo de ramas, la divergencia de `test` y las fallas conocidas del push siguen
en [`branching.md`](branching.md), que no se duplica acá.

## Por qué está partido en dos

Hasta el Cambio 128, `/pushGitLabecom` empujaba `test` y `main` en **una sola corrida,
con una sola confirmación**. El build de ECOM tarda 5 a 7 minutos: cuando el comando
llegaba al paso de `main`, testing ni había terminado de construir. «`test` primero, se
verifica ahí, recién después `main`» era prosa que el procedimiento no implementaba, y
nada comprobaba que el commit espejado hubiera pasado el CI de GitHub ni que el `main`
local estuviera al día con `origin/main`.

Del otro lado no hay red: el pipeline de ECOM solo construye la imagen y **ArgoCD
despliega `main` en producción de forma automática, sin pase ni aprobación**
(RED-22; la propuesta para que eso cambie está en
[`propuesta-ecom-verify.md`](propuesta-ecom-verify.md)). Mientras ECOM no la acepte, lo
único que verifica un release antes del espejo es el `release-gate` de nuestro lado.

Los dos pasos son **dos sesiones distintas**, con una verificación humana en el medio.
No se encadenan.

## Paso 0 — Mirar el esquema del ambiente antes de espejar (OPS-01)

**Vale para los dos pasos y se hace antes de cada uno.** Un release se espeja contra una
base que ya existe y que puede no corresponderse con las migraciones que el release trae:
un restore encima, una renumeración, una reversa que se cortó. Eso no se ve desde acá y
el síntoma, cuando aparece, es el initContainer en CrashLoop con `1050 Table already
exists` y el esquema a medias —en MySQL y MariaDB el DDL no es transaccional—.

`manage.py verificar_esquema_migraciones --solo-reporte` **solo lee** (`SELECT` sobre
`django_migrations` e `information_schema`) y **termina siempre en 0**, así que se puede
correr contra un ambiente ajeno sin riesgo y sin cortar ningún script.

- **Testing de ECOM:** desde el pod `web-*`, con el código del release ya desplegado —o
  sea, después del paso 1 y antes del paso 2—:

  ```bash
  kubectl exec -it deploy/<web> -- python manage.py verificar_esquema_migraciones --solo-reporte
  ```

- **PRD de ECOM:** no tenemos acceso. Se le **pide a su equipo** que corra esa misma
  línea y mande la salida, junto con el dump previo (H-11). Es parte del paso 2.
- **icore-srv:** `docker compose -f docker-compose.prod.yml exec -T web python manage.py
  verificar_esquema_migraciones --solo-reporte`, antes del deploy.

Qué mirar en la salida:

| Lo que dice | Qué significa |
|---|---|
| `Esquema coherente: …` | Se puede seguir |
| `Migraciones registradas con otro número` | **Frena**: el `migrate` las va a volver a correr. Hay que renombrar esas filas antes (nunca `--fake`) |
| `Tablas que ya existen` | **Frena**: el `migrate` va a morir con `1050`. Viene de un restore o de una renumeración |
| `fila sin archivo que no frena el deploy` | Aviso. Son filas inertes (`silk`, `turnos`, `tramites`, migraciones borradas) que ninguna base se saca de encima |
| `Tablas que existen y que ningún modelo … nombra` | Aviso. Restos de una app retirada o de una reversa cortada; no rompe el deploy |

### Y mirar las dos variables de gevent (RED-45)

Desde el **Cambio 159**, `docker-entrypoint.sh` **aborta el arranque** si el entorno pide
workers gevent o eventlet. Es deliberado: el soporte de gevent de la imagen aplica
`config/gevent_patch.py`, que apaga `validate_thread_sharing` de Django y puede devolver
los datos de una persona en la respuesta de otra, sin error ni log (D-RED-08).

Pero si alguien en ECOM las puso alguna vez para probar contra los 504 del padrón, el
primer deploy con este release deja el pod en CrashLoop. **Se mira antes, no después:**

```bash
kubectl exec -it deploy/<web> -- sh -c 'echo "CMD_ARGS=[${GUNICORN_CMD_ARGS:-}] WORKER_CLASS=[${GUNICORN_WORKER_CLASS:-}]"'
```

| Lo que devuelve | Qué hacer |
|---|---|
| las dos vacías | Seguir. Es lo esperado: ningún manifiesto del repo las define |
| `GUNICORN_CMD_ARGS` con `gevent` o `eventlet` (en cualquier forma: `--worker-class`, `-k`, con o sin `=`) | **Frena**: sacarla del Deployment/ConfigMap antes de espejar |
| `GUNICORN_WORKER_CLASS=gevent` o `=eventlet` | **Frena**: ídem |
| cualquier otro valor (`sync`, `gthread`, `--timeout …`) | Arranca igual; el entrypoint deja un `AVISO` en el log y sigue |

Para **PRD** se le pide a ECOM esa misma línea junto con el `--solo-reporte`, en el paso 2.
En **icore-srv**: `docker compose -f docker-compose.prod.yml exec -T web env | grep GUNICORN`.

### Y confirmar que testing llega a Redis y declara `ENVIRONMENT` (OPS-12)

> **Gate, no sugerencia: no se espeja a `ecom/test` sin la confirmación de que el pod de
> `web` llega a un Redis.** Si no se pudo comprobar, rige el freno del paso 4 (#1532).
> No es «se degrada alguna pantalla»: medido, con
> `ENVIRONMENT=qa` y el Redis inalcanzable el arranque del contenedor **terminaba en exit
> 1** y el pod quedaba en CrashLoopBackOff. El Cambio 165 arregló la causa conocida (ver
> abajo), así que hoy arranca; pero el ambiente queda sirviendo con el caché roto, que es
> justo lo que testing existe para no descubrir en producción.

**Propuesta para el PM: esto hay que preguntárselo a ECOM antes de espejar este release.
No se supone nada del lado de ellos.**

Hasta el **Cambio 165**, `config/settings_production.py` reasignaba `ENVIRONMENT = "prd"`
después de que `settings.py` había derivado todo de la variable real. El efecto en testing
(`ENVIRONMENT=qa`) era que la app **decía** «prd» y corría con caché y channel layer
**locales al proceso**: el límite de intentos contaba por worker, una invalidación de
caché limpiaba uno de varios y los websockets no cruzaban entre pods. Testing no
reproducía lo que iba a pasar en producción, que es para lo que existe.

Desde este release, `qa` usa Redis igual que `prd`. Las dos preguntas para ECOM:

| Pregunta | Por qué importa |
|---|---|
| ¿El ambiente de testing tiene un Redis al que llega el pod, y `REDIS_HOST`/`REDIS_PORT` apuntan a él? | Es el cambio de comportamiento del release. ECOM ya provee Redis para los websockets; lo que hay que confirmar es que las variables están puestas en el Deployment de `web`, no solo en el de websockets |
| ¿Qué valen `ENVIRONMENT` y `DJANGO_SETTINGS_MODULE` en testing y en PRD? (es la pregunta abierta H-09) | Si `ENVIRONMENT` no está declarada, el ambiente queda con los defaults de desarrollo —caché local al proceso— en vez de con «prd» de regalo. Lo avisa `manage.py check --deploy` con `core.W002` |

#### Qué pasa de verdad si el pod no llega a Redis

Esto se midió, porque la primera versión de esta sección decía que «la app arranca igual
porque `django_redis` no se conecta hasta el primer uso», y **era falso**: el primer uso
ocurre durante el propio arranque.

| Momento | Qué pasa |
|---|---|
| Arranque del contenedor | `seed_becas` invalida la clave `programas:becas` al asegurar el programa. Con Redis inalcanzable eso era un `ConnectionError` sin atrapar → **el bootstrap terminaba en exit 1**, el pod en CrashLoopBackOff y el Job de migración de R-13 en `Failed`. **Corregido en el Cambio 165:** esa invalidación es *best-effort*, deja un `WARNING` en el log y el arranque sigue |
| Ya arrancado, sirviendo | **No se puede entrar: el login responde 500.** `django.contrib.auth.login()` emite `user_logged_in`, y el receptor de `conversaciones` registra la presencia del usuario en el caché (`conversaciones/presencia.py:30`, `cache.get`) sin atrapar nada: la excepción sube y el POST de login revienta. O sea que no es «algunas pantallas andan mal» — es que el ambiente queda inaccesible. Después del login, además, cada lectura de caché levanta igual (pantallas de Becas en 500, el límite de intentos deja de contar) y en `prd` las sesiones viven en Redis, así que tampoco habría dónde guardarlas. Eso **no** se tapa a propósito: un ambiente servido con el caché caído es una caída y tiene que verse |
| Websockets | El channel layer también es Redis desde este release: sin él, el chat y los avisos no cruzan entre pods |

Por eso el gate es **antes** de espejar y no «lo vemos cuando falle»: el pod levanta y el
rollout se da por bueno, así que la falta de Redis recién aparece cuando alguien intenta
entrar —y ahí ya está desplegado—.

Si testing **no** llega a un Redis, el release no se espeja hasta resolverlo. Es un cambio
de infraestructura del lado de ECOM, así que lo pide el PM, no el espejo.

La verificación, una vez que ECOM diga que está, se hace desde el pod. **No alcanza con
que el `cache.set/get` devuelva el valor:** con `ENVIRONMENT` sin declarar el backend es
`LocMemCache`, que escribe y lee en memoria del proceso y da verde sin que haya Redis en
ninguna parte. Por eso el comando imprime también qué ambiente y qué backend está usando:

```bash
kubectl exec -it deploy/<web> -- python manage.py shell -c \
  "from django.conf import settings; from django.core.cache import cache; \
   cache.set('ping', 1, 5); \
   print('ENVIRONMENT =', settings.ENVIRONMENT); \
   print('backend     =', settings.CACHES['default']['BACKEND']); \
   print('ping        =', cache.get('ping'))"
```

| Salida | Qué significa |
|---|---|
| `ENVIRONMENT = qa` (o `prd`), `backend = django_redis.cache.RedisCache`, `ping = 1` | **Es lo que se espera.** El pod llega a Redis |
| `backend = …locmem.LocMemCache` | **Verde falso.** `ENVIRONMENT` no está declarada (o vale algo que no es `qa`/`prd`): el caché es local al proceso y esto no probó nada sobre Redis. Es la pregunta H-09; `manage.py check --deploy` lo marca con `core.W002` |
| Una excepción de conexión | El pod **no** llega a Redis. No se espeja |

## Qué viaja y qué no (Cambio 677)

En los repositorios de ECOM no puede quedar ninguna mención a las herramientas internas: ni en
archivos, ni en mensajes o autores de commits, ni en nombres de rama. Vale para el back y la app.

- Cada copia es **un solo commit** sobre la punta de la rama de ECOM, armado con
  `scripts/espejo_ecom.py commit`. El historial de GitHub no viaja y no hace falta forzar.
- El script saca los archivos internos y **frena** si otro archivo, el mensaje o el autor los nombra.
- En el back, `Publish main` hace el mismo control antes de publicar, y un test lo adelanta al PR.
- Nunca se pushea a ECOM un SHA de GitHub (`git push ecom main:test`): llevaría todo el historial.
- Lo que ya estaba en ECOM antes de este cambio queda como está.

## Paso 1 — `/pushGitLabecomTEST`

Espeja el release a `ecom/test`, que despliega `https://datanach.ecomdev.ar/` (testing).

1. `git fetch origin main:main` y `git rev-parse main` → **ese SHA es el release**. El
   `main` local suele estar atrasado respecto del release publicado, y espejar un
   snapshot viejo es el error más fácil de cometer. También `git fetch origin
   development`: el paso 4 compara dos commits de esa rama y el más nuevo puede no
   estar en el repo local.
2. **Correr el `release-gate` para ese SHA y esperar a que termine en verde:**

   ```bash
   gh workflow run release-gate.yml --repo I-CORE-TEC/Chaco-Back \
      --ref development -f sha=<sha-de-main>
   gh run list --repo I-CORE-TEC/Chaco-Back --workflow=release-gate.yml --limit 1
   ```

   Verifica, sobre ese commit: CI verde del PR que lo originó, suite completa,
   migraciones sobre MariaDB, la imagen construida con su manifest de estáticos y un
   smoke HTTP con la imagen levantada. En rojo, **no se espeja**.
3. Revisar si `ecom/test` tiene commits de ellos (clon superficial; receta en
   `branching.md`). Si tocaron `.gitlab-ci.yml`, nuestra copia tiene que quedar byte a
   byte igual: se comparan blobs antes de seguir. Se mira **todo** lo posterior a nuestro
   último commit de alineación (`<alineación>..HEAD`), no una cantidad fija: un arreglo de
   ellos puede haber quedado tapado por varios commits de argocd. Se busca con
   `git log -1 --format=%H --grep='^merge: alinear test con el release '` y, si sale
   vacío, se trae más historia (`git fetch --deepen=50`). Los commits de `argocd` con
   `[ci skip]` en el asunto (los hace `argocd-image-updater`) no cuentan.
4. **Frenos.** La cadena es merge a `development` → release a `main`
   (`publish-main.yml`, automático en cada push a `development`) → `release-gate` en
   verde → espejo de `main` a `ecom/test`. El release y el espejo a testing están
   autorizados y no cuentan como «escritura en sistemas externos». Los frenos son los de
   `CLAUDE.md` («Listo para probar y hecho») y se miran sobre todo lo que va a viajar: lo
   que entró en el release y los releases de `main` todavía no espejados, no solo el
   cambio propio.
   - **Rango.** El release ya espejado sale del asunto del último commit de alineación de
     `ecom/test` («merge: alinear test con el release `<espejado>`»), que no siempre es
     la punta porque `argocd` commitea encima: es el que ubicó el paso 3. Las rutas:
     `git diff --name-status <espejado> <sha>`. Los PR: `git log --oneline
     <dev-espejado>..<dev-actual>`, con los dos `development@` de los asuntos de esos
     releases. Nunca un SHA de `main` contra uno de `development`: `main` es una cadena
     de snapshots con un solo padre. Si no aparece ni con más historia, es un freno.
   - **Qué delata cada freno.** Migraciones: rutas `*/migrations/`. Permisos:
     `core/rbac.py` y `users/migrations/`. Borrado de datos: el contenido de esas
     migraciones; un archivo borrado (`D`) no es un borrado de datos. Lo que las rutas no
     muestran —escrituras en sistemas externos, decisiones del cliente y el resto de los
     permisos y borrados— se mira en los PR del rango (`gh pr view <N>`).
   - **Tres tarjetas en QA.** Cuenta el **tablero** (no el Project de GitHub), proyecto
     **Chaco Back**, y frena con **3 o más** tarjetas en estado QA. No se cuentan las
     automáticas de PR (id `pr-…`, título «PR #N: …»). Decisión del PM del 22/12/2026
     (#1532).
   - **Sin pedir OK** se pushea `test` con el commit de alineación (sin `--force`) solo
     si ningún freno aplica, el `release-gate` está verde, el paso 3 no encontró commits
     de ellos con cambios que no tenemos y el Paso 0 **se hizo para este release** y no
     dio **Frena**. En Redis, todo lo que no sea `RedisCache` con `ping = 1` es un
     **Frena**. Después se informa el SHA, el gate y los PR espejados.
   - Del Paso 0, antes de este espejo van gevent y Redis; el esquema de testing se mira
     después, con el release ya desplegado. Si no se pudieron hacer, cuenta como freno.
   - Un freno que no se puede comprobar con lo que tiene la sesión (el tablero o los PR
     no se pueden consultar) cuenta como freno.
   - Con un freno, se muestra y se frena hasta un «sí» explícito. Hay dos casos que un
     «sí» no reemplaza: commits de ellos con cambios que no tenemos (se traen a
     `development` primero) y un **Frena** del Paso 0 (se resuelve primero).
5. Verificar con `git ls-remote ecom test` y avisar que el deploy de testing tarda 5 a
   7 minutos.
6. **Cerrar la sesión informando el SHA espejado.** Ese SHA es el insumo del paso 2.

## Paso 2 — `/pushGitLabecomPRD`

**Pushear `main` a ECOM es desplegar en producción.** No se corre a continuación del
paso 1: se corre cuando alguien verificó testing.

Recibe el **SHA verificado en testing** y, antes de tocar nada, comprueba:

1. **Que sea lo que se probó.** `git ls-remote ecom test` y `git rev-parse <sha>^{tree}`:
   el árbol del commit que hoy está en `ecom/test` tiene que ser **idéntico** al del SHA
   que se va a llevar a producción. Si no coincide, se probó otra cosa.
2. **Que el `release-gate` de ese SHA esté en verde** (`gh run list --workflow=release-gate.yml`),
   y que sea el del SHA, no el de otra corrida.
3. **Que alguien haya verificado testing**, con qué se probó y cuándo. Si la respuesta es
   «no lo miró nadie», el procedimiento termina acá.
4. **Que el esquema de PRD se haya mirado** (paso 0): la salida de
   `verificar_esquema_migraciones --solo-reporte` que mandó ECOM, sin «Migraciones
   registradas con otro número» ni «Tablas que ya existen». Si el release no trae
   migraciones nuevas esto es informativo; si las trae, es condición.
5. **Segunda confirmación escrita:** el operador tiene que escribir `PRODUCCION` —no
   «sí», no «dale»—. Recién con eso se pushea `main`.
6. Después del push, verificar `git ls-remote ecom main` y avisar que ArgoCD despliega
   solo, en 5 a 7 minutos, y que hay que mirar **Pipelines** del lado de ECOM.

Si el release trae migraciones, antes del paso 2 corresponde el runbook de rollback
(Anexo D de [`processes.md`](processes.md)) y el pedido del dump previo a ECOM.

## La app móvil/PWA: el mismo corte, otro repo

La app (`I-CORE-TEC/Chaco-mobile`) se espeja a
`https://git.ecom.com.ar/externos/relevamiento-becas-des-hum/datanach-app.git` (la URL
vieja, `relevamiento-becas-admin-app.git`, redirige con aviso). Desde el 22/10/2026 es una
PWA y el flujo es PR → rama `test` de GitHub → `ecom/test` (testing,
`https://datanach-app.ecomdev.ar`). Mismo principio que el back, dos comandos y dos
sesiones:

- **`/pushGitLabecomMOBILETEST`:** `origin/test` → `ecom/test`. Mira antes si ECOM puso
  commits propios (`.gitlab-ci.yml`, `argocd`), copia con un commit nuevo, nunca fuerza, e
  informa el SHA y el árbol espejados.
- **`/pushGitLabecomMOBILEPRD`:** `origin/main` → `ecom/main`, que se trata como
  **producción**. Frena si el árbol de `origin/main`, sin los archivos internos, no es idéntico al de `ecom/test`
  (primero hay que pasar `test` → `main` en GitHub y probarlo), y pide `PRODUCCION`.
- `/pushGitLabecomMOBILE` quedó como puntero y no pushea nada.

El `.gitlab-ci.yml` de la app es igual en `test` y `main`: un job `build` que construye el
`Dockerfile` y sube la imagen `<rama>:latest`. Quién la despliega y con qué pase **no
consta en el repo (no verificado)**; por eso `main` se trata como producción. No hay
`release-gate` para la app: lo único que verifica es la prueba humana de testing.

## Lo que ninguno de los dos pasos hace

- No fuerza nunca (ni `--force`, ni `--force-with-lease`, ni borrar y recrear una rama).
- No toca `origin` (GitHub) ni ninguna rama que no sea `test` o `main` de ECOM.
- No edita `.gitlab-ci.yml`: es de ECOM y nuestra copia existe solo para que viaje en el
  release.
