# Métricas diarias de Instagram y Facebook

BSCode Studio lee una vez al día las métricas de las cuentas autorizadas y las guarda en `studio.db`. El dashboard solo lee esas dos tablas. No publica nada, no usa IA y solo hace peticiones de lectura.

Diseño técnico: [superpowers/specs/2026-12-22-metricas-redes-design.md](superpowers/specs/2026-12-22-metricas-redes-design.md).

## Cuentas

| Clave | Red |
|---|---|
| `bscode`, `marca_uno`, `marca_ia`, `personal` | Instagram |
| `bscode_fb` | Página de Facebook |

Se cambian solo por configuración (`.env`). `METRICS_ACCOUNTS` **reemplaza** la lista completa:

```
METRICS_ACCOUNTS={"bscode":"instagram:usuario_ig","marca_uno":"instagram","marca_ia":"instagram","personal":"instagram","bscode_fb":"facebook","otra_fb":"facebook:ID_O_NOMBRE_DE_PAGINA"}
```

- `instagram:usuario` exige que la cuenta autorizada sea ese usuario. Recomendado: evita conectar una cuenta equivocada.
- `facebook` usa `META_PAGE_ID` o `META_PAGE_NAME`.

## Contrato de las tablas

Ubicación: `<BSCODE_DATA_DIR>/studio.db`. Ábrela en solo lectura (`file:/ruta/studio.db?mode=ro`, sin `immutable=1`, porque la base usa WAL).

Lo que Meta no entrega queda `NULL`, nunca `0`. Un `0` es un cero real.

Formato en SQLite: fechas `YYYY-MM-DD`; fecha y hora `YYYY-MM-DD HH:MM:SS.ffffff` en **UTC sin zona**.

### `social_metrics`

Clave primaria: `account_key`, `network`, `metric_date`.

| Columna | Tipo | Notas |
|---|---|---|
| `account_key` | texto | clave de la tabla de cuentas |
| `network` | texto | `instagram` o `facebook` |
| `metric_date` | fecha | día que describen los valores (hora de `TIMEZONE`) |
| `followers` | entero, NULL | primera lectura hecha al día siguiente; no se sobrescribe |
| `media_count` | entero, NULL | igual que `followers`; en Facebook siempre NULL |
| `reach` | entero, NULL | IG `reach`; FB `page_total_media_view_unique` |
| `views` | entero, NULL | IG `views`; FB `page_media_view` |
| `interactions` | entero, NULL | IG `total_interactions`; FB `page_post_engagements` |
| `fetched_at` | fecha y hora | última escritura de la fila |

Cada ejecución vuelve a pedir los últimos 3 días, porque Meta puede entregar datos con hasta 48 h de retraso. Las filas de hace 2 y 3 días pueden tener `followers` NULL si ese día no hubo lectura.

### `social_posts`

Clave primaria: `network`, `external_id`. Los valores son **acumulados** a la fecha de `fetched_at`, no diarios. Se actualizan las últimas `METRICS_POSTS_LIMIT` publicaciones (30 por defecto); las más antiguas conservan su último valor.

| Columna | Tipo | Notas |
|---|---|---|
| `account_key`, `network`, `external_id` | texto | |
| `permalink` | texto, NULL | |
| `caption_short` | texto, NULL | primeros 140 caracteres, en una línea |
| `media_type` | texto, NULL | IG: `REELS`, `VIDEO`, `IMAGE`, `CAROUSEL_ALBUM`. FB: `REELS`, `PHOTO`, `VIDEO`, `ALBUM`, `LINK`… según Meta |
| `published_at` | fecha y hora, NULL | |
| `reach`, `views` | entero, NULL | |
| `likes`, `comments` | entero, NULL | en publicaciones de Facebook, `likes` son todas las reacciones |
| `saves` | entero, NULL | solo Instagram |
| `shares` | entero, NULL | |
| `fetched_at` | fecha y hora | |

## Uso

Corre solo dentro del lote nocturno (tarea «BSCode Studio Batch», 02:00). A mano, desde la raíz del repo (para que lea `.env`):

```powershell
.\.venv\Scripts\bscode-studio.exe metrics collect
```

```powershell
.\.venv\Scripts\bscode-studio.exe metrics collect --account marca_uno
```

Estados: `ok`, `partial` (faltó una parte), `not_connected`, `reconnect` (volver a autorizar), `error`. Código de salida 1 si hay `partial`, `reconnect` o `error`. Repetirlo no duplica filas. Una cuenta que falla no detiene a las demás ni al lote.

Los tokens quedan en `<BSCODE_DATA_DIR>/secrets/metrics_<clave>.json`, nunca en la base, los registros ni el repo. El de Instagram dura 60 días y se renueva solo cada 7; si el equipo pasa más de 60 días sin ejecutar el lote, hay que volver a conectar.

## Pasos manuales, en orden

**0. Antes de conectar nada:** quita de Meta el perfil de la otra persona. Después revisa en *Estado* que la conexión de publicación siga bien.

**1. Código y base**
1. Copia de seguridad de `studio.db` en `bscode-data\backups\`.
2. Fusiona la rama a `main`. Desde ese momento, el siguiente lote o reinicio del panel aplica la migración `0003` (solo crea las dos tablas).

**2. Cuentas de Instagram** (las 4)
1. En la app: *Configuración → Tipo de cuenta y herramientas → Cambiar a cuenta profesional* (Creador o Empresa). No hace falta página de Facebook.
2. Déjalas **públicas** (la guía de creación de la app lo exige para añadirlas).

**3. App de Meta** ([developers.facebook.com/apps](https://developers.facebook.com/apps), tu app actual)
1. Añade el producto *Instagram → API setup with Instagram login* (la app debe ser de tipo *Business*).
2. Copia el **Instagram app ID** y el **Instagram app secret**: son distintos de los de Meta.
3. En *Business login settings → OAuth redirect URIs* añade `https://<equipo>.<tailnet>.ts.net/auth/metrics/instagram/callback`.
4. Para Facebook: en *Facebook Login → Valid OAuth Redirect URIs* añade `https://<equipo>.<tailnet>.ts.net/auth/metrics/facebook/callback`, y habilita en la app los permisos `pages_show_list`, `pages_read_engagement`, `read_insights` y `pages_manage_engagement`.

**4. Rol de cada cuenta en la app**
1. *App roles → Roles → Add people*: añade cada cuenta de Instagram como **Instagram Tester**.
2. Acepta la invitación entrando con **esa** cuenta: Instagram web → *Configuración → Apps y sitios web → Invitaciones de prueba*.

Las cuentas de arte, que están en otro Meta, se añaden igual en esta app. Según la documentación, *Standard Access* (sin App Review) basta para cuentas propias o que administras y que están añadidas a la app.

**5. `.env`** (en la raíz del repo principal)

```
IG_APP_ID=
IG_APP_SECRET=
IG_REDIRECT_URI=https://<equipo>.<tailnet>.ts.net/auth/metrics/instagram/callback
META_METRICS_REDIRECT_URI=https://<equipo>.<tailnet>.ts.net/auth/metrics/facebook/callback
```

**6. Reinicia el panel**

```powershell
.\scripts\restart-panel.ps1
```

**7. Autoriza cada cuenta**, abriendo el panel por su dirección `https://…ts.net`: *Estado → Métricas → Conectar*, una por una (`bscode`, `marca_uno`, `marca_ia`, `personal`, `bscode_fb`). Instagram pide las credenciales cada vez: entra con la cuenta de esa fila y comprueba el usuario que queda mostrado. Si te equivocas, *Desconectar* y repite. En Facebook, deja marcada la misma página que ya usas para publicar.

**8. Primera lectura**

```powershell
.\.venv\Scripts\bscode-studio.exe metrics collect
```

Si conectaste la cuenta equivocada y ya hubo una lectura, borra sus filas (`account_key`) antes de seguir.

## Límites de Meta

- Página de Facebook: *Page Insights* solo existe con **100 o más «Me gusta»**. Debajo de eso, `reach`, `views` e `interactions` quedan NULL.
- Instagram: con menos de 100 seguidores faltan métricas (p. ej. `follower_count` y demografía). Aquí `followers` sale del perfil, así que sí se guarda.
- Los datos pueden tardar hasta 48 h.
- `META_GRAPH_VERSION=v23.0` está disponible hasta el 8 de octubre de 2027.

## Sin confirmar

Nada se probó contra Meta. La documentación oficial no confirma esto; revísalo tras la primera lectura:

| Punto | Si falla |
|---|---|
| Nombre del rol «Instagram Tester» y ruta para aceptar la invitación | busca el equivalente en el panel de la app |
| *Standard Access* con cuentas de otro portfolio comercial | Meta pediría App Review |
| Corte del día: Instagram por medianoche local, Facebook por medianoche del Pacífico | valores desplazados un día |
| `caption` y `media_product_type` figuran como «solo Facebook Login» | `caption_short` NULL y los Reels salen como `VIDEO` |
| Lectura de `/{página}/video_reels` (la guía la documenta; la referencia dice que no se puede leer) | sin Reels de Facebook (`partial`) |
| `post_impressions_unique` en Reels (retirada en Page Insights) | `reach` NULL en Reels |
| `pages_manage_engagement` (permiso de escritura que Meta exige para insights de Reels; aquí solo se lee) | si no quieres concederlo, quítalo de `FB_SCOPES`: los Reels quedan sin métricas |
| Comentarios y reacciones sin `pages_read_user_content` | `likes`/`comments` NULL en publicaciones de Facebook |

## Documentación oficial

- [Instagram API with Instagram Login](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login)
- [Business Login for Instagram](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/business-login)
- [Crear la app de Instagram](https://developers.facebook.com/docs/instagram-platform/create-an-instagram-app)
- [Visión general (niveles de acceso)](https://developers.facebook.com/docs/instagram-platform/overview)
- [Insights de usuario](https://developers.facebook.com/docs/instagram-platform/api-reference/instagram-user/insights)
- [Insights de publicaciones](https://developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights)
- [Page Insights](https://developers.facebook.com/docs/graph-api/reference/insights) y [métricas retiradas](https://developers.facebook.com/docs/platforminsights/page/deprecated-metrics)
- [Publicaciones de página](https://developers.facebook.com/docs/graph-api/reference/page/published_posts)
- [Reels de página](https://developers.facebook.com/docs/video-api/guides/reels-publishing) e [insights de video](https://developers.facebook.com/docs/graph-api/reference/video/video_insights)
- [Roles de la app](https://developers.facebook.com/docs/development/build-and-test/app-roles)
- [Versiones](https://developers.facebook.com/docs/graph-api/changelog)
