# Ramas y publicación a main

## Modelo

`development` es la rama de trabajo. `main` es la rama de release generada por
`.github/workflows/publish-main.yml`.

El manifiesto de exclusiones vive en `.gitattributes`, mediante
`export-ignore`. El guard del workflow es la segunda defensa: rechaza un
release que incluya archivos de desarrollo o al que le falten archivos de
runtime requeridos.

## Checklist de cutover (una única vez)

1. Mergear esta rama a `development`. Ese merge trae el workflow a
   `development` y, por ser un push a esa rama, **dispara automáticamente la
   primera publicación** de `main`.
2. Verificar en la pestaña **Actions** que **Publish main** terminó OK y que el
   árbol de `main` quedó limpio. Para este primer run `main` todavía **no** debe
   estar protegida, o el bot no podrá pushear.
3. Cambiar la rama por defecto del repositorio a `development` y re-apuntar los
   PR abiertos.
4. Proteger `main` con un ruleset: restringir actualizaciones y bloquear force
   pushes, con bypass solo para la app GitHub Actions.
5. Verificar en el servidor que `git status` esté limpio antes del primer pull.

Nota: el disparo manual por `workflow_dispatch` (botón **Run workflow**) queda
disponible para republicar a mano; solo aparece una vez que `development` es la
rama por defecto.

## Reglas permanentes

- Un nuevo archivo de desarrollo requiere agregar `export-ignore` y el guard
  correspondiente si es crítico.
- Nunca pushear ni mergear a `main` a mano.
- Un hotfix se resuelve con un PR a `development` y luego se publica.
- Nunca reescribir la historia de `main`: el servidor usa `git pull --ff-only`.

El árbol de `main` queda limpio, pero su historia anterior conserva los
archivos de desarrollo. Esto es aceptado: limpiarla exigiría un force-push y
rompería el pull del servidor.

## Espejo al GitLab de ECOM y su CI/CD

`main` se espeja al GitLab de ECOM (remoto `ecom`) en **dos pasos separados**,
`/pushGitLabecomTEST` y `/pushGitLabecomPRD`: el procedimiento normativo, con lo
que cada uno exige antes de pushear, está en
[`espejo-ecom.md`](espejo-ecom.md) (RED-23, Cambio 128). Acá queda el mecanismo.
Del otro lado **no** es un repo pasivo: tiene CI/CD propio.

- El pipeline vive en **`.gitlab-ci.yml`**, lo mantiene ECOM y nosotros llevamos
  una copia byte a byte igual para que **viaje en el release**. GitLab lee ese
  archivo del commit que recibe: si la rama no lo trae, **no se crea pipeline** y
  la rama se actualiza sin construir imagen. Eso es lo que pasó con el espejo del
  11/08/2026, hecho antes de incorporarlo.
- Qué hace: construye la imagen del `Dockerfile` de la raíz y la sube al registry
  on-prem de ECOM con **el nombre de la rama en la ruta** —
  `…/datanach/<rama>:latest`. Corre solo para `test` y `main`, así que son dos
  imágenes distintas. **ArgoCD** las despliega.
- Los entornos de ECOM son suyos y **se despliegan solos**. Confirmado por su
  equipo de DevOps el 26/08/2026:

  | Rama | Imagen | Entorno |
  |---|---|---|
  | `test` | `…/datanach/test:latest` | **testing** (`https://datanach.ecomdev.ar/`) |
  | `main` | `…/datanach/main:latest` | **PRODUCCIÓN** |

  !!! danger "Pushear `main` a ECOM es desplegar en producción"
      Los dos entornos tienen el CI/CD configurado igual: al publicarse una imagen
      nueva en `main`, **impacta en producción de forma automática**, sin pase, sin
      aprobación y sin ventana. Tarda **5 a 7 minutos** en verse. No hay un entorno
      de QA intermedio: los entornos de ECOM son dos, testing y producción.

  Consecuencia práctica: `test` es el único lugar donde se puede probar antes. Al
  espejar, primero `test`, se verifica ahí, y **recién después** `main` —que ya es
  el ambiente real, con datos y usuarios del organismo—. Nada que ver con
  `icore-srv`, que seguimos desplegando a mano.
- **La rama `test` de ECOM no es nuestra.** Tiene commits propios de su
  automatización (autor `argocd`, `[ci skip]`), así que está divergida de nuestra
  `main`: un push normal se rechaza. **No se fuerza.** Se actualiza haciendo que
  nuestro contenido *descienda* del suyo, con un commit nuevo sobre su punta cuyo
  árbol es idéntico al de `main` y que no lleva nuestro historial (Cambio 677):

  ```powershell
  # Su commit no se puede traer con `git fetch ecom test`: el servidor corta con
  # HTTP 500. Se obtiene con un clon superficial y se opera ahí, sin ensuciar el
  # repo del proyecto.
  git clone --depth=1 --branch test <url-ecom> $tmp
  $punta = git -C $tmp rev-parse HEAD
  $merge = python scripts/espejo_ecom.py commit --repo $tmp --fuente-repo . --fuente <sha> --padre $punta --mensaje "merge: ..."
  if ($LASTEXITCODE -eq 0 -and "$merge" -match '^[0-9a-f]{40}$') { git -C $tmp push origin ${merge}:refs/heads/test } else { throw 'No hay commit para copiar: no se pushea' }
  ```

  Es un avance directo, así que entra sin `--force` y conserva su historial. La
  contra: `test` queda con un commit que `main` no tiene, así que la próxima
  actualización repite la maniobra.
- **`main` de ECOM también puede quedar divergida, por un hotfix aislado.** Pasó el
  15/09/2026: el release traía el constructor completo (Cambio 58) y el PM quiso
  llevar a producción solo dos archivos de texto (Cambio 75). Se armó un commit
  cuyo árbol es el de `ecom/main` más esos archivos y se pusheó como avance directo
  (`305f460`). Es una **excepción**, no el camino normal —la regla sigue siendo
  «`ecom/main` = release»—, y deja la misma contra que `test`: hasta el próximo
  espejo, `ecom/main` no es ancestro de nuestra `main`, así que ese espejo se hace
  con el mismo commit de arriba, sobre la punta de `ecom/main`, nunca forzando.
  Receta del hotfix, sin tocar el checkout: índice temporal con `GIT_INDEX_FILE`,
  `git read-tree <ecom/main>`, `git update-index --cacheinfo 100644,<blob>,<ruta>`
  por archivo, `git write-tree`, `git commit-tree <tree> -p <ecom/main> -m …` y
  `git push ecom <sha>:refs/heads/main`. Antes de pushear, verificar que el diff
  contra `ecom/main` sea exactamente el commit que se quiere llevar.
- Un cambio de **código fuente** se despliega solo. Un cambio de **configuración**
  —variables de entorno, secretos, un CronJob— lo hace su equipo de devops. Por
  eso el SMTP y la sincronización periódica de SIIS dependen de ellos en esos
  entornos.
- Los logs de los pods se ven en **ArgoCD**, con usuario de dominio y VPN.

El `.gitlab-ci.yml` y el `Dockerfile` de la raíz están en la lista de archivos
**requeridos** del guard de `publish-main.yml`: si un release sale sin ellos, el
workflow falla en lugar de publicar una rama que no construye nada.
