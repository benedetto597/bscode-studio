# Métricas diarias de Instagram, Facebook y YouTube

BSCode Studio lee una vez al día las métricas de las cuentas autorizadas y las guarda en `studio.db`. El dashboard solo lee esas tablas. No publica nada, no usa IA y solo hace peticiones de lectura.

Diseño técnico: [superpowers/specs/2026-12-22-metricas-redes-design.md](superpowers/specs/2026-12-22-metricas-redes-design.md).

## Cuentas

Se eligen solo por configuración (`.env`). `METRICS_ACCOUNTS` **reemplaza** la lista completa:

```
METRICS_ACCOUNTS={"marca":"instagram_page:Mi Página","marca_fb":"facebook:Mi Página","otra":"instagram:usuario_ig"}
```

| Valor | Qué lee | Cómo se autoriza |
|---|---|---|
| `instagram_page:<página>` | el Instagram enlazado a esa página | una vez, con el Facebook que administra las páginas |
| `facebook:<página>` | la página | la misma autorización |
| `instagram:<usuario>` | un Instagram sin página | entrando con esa cuenta |

- `<página>` es el nombre o el identificador. Sin ella se usa `META_PAGE_ID` o `META_PAGE_NAME`.
- Usa `instagram_page` siempre que puedas: no necesita claves de Instagram ni roles de prueba, no caduca a los 60 días y sigue funcionando si cambias el nombre de usuario.

### YouTube

El canal al que ya publicas se lee solo con `ENABLE_YOUTUBE=true` (clave `bscode_yt`). No va en `METRICS_ACCOUNTS` y usa el permiso de publicar, que ya existe.

Las horas de reproducción, las vistas válidas de Shorts y las vistas por día salen de YouTube Analytics, que pide un permiso aparte y de solo lectura. Es opcional y se da una vez:

1. En el proyecto de Google Cloud del canal, activa *YouTube Analytics API* (gratis).
2. Ejecuta esto y elige el canal, no la cuenta personal:

```powershell
.\.venv\Scripts\bscode-studio.exe auth youtube-metrics
```

El permiso queda en `secrets/youtube_metrics_token.json`, separado del de publicar para que un fallo aquí no detenga las subidas.

## Contrato de las tablas

Ubicación: `<BSCODE_DATA_DIR>/studio.db`. Ábrela en solo lectura (`file:/ruta/studio.db?mode=ro`, sin `immutable=1`, porque la base usa WAL).

Lo que la red no entrega queda `NULL`, nunca `0`. Un `0` es un cero real.

Formato en SQLite: fechas `YYYY-MM-DD`; fecha y hora `YYYY-MM-DD HH:MM:SS.ffffff` en **UTC sin zona**.

### `social_metrics`

Clave primaria: `account_key`, `network`, `metric_date`.

| Columna | Tipo | Notas |
|---|---|---|
| `account_key` | texto | clave de la tabla de cuentas |
| `network` | texto | `instagram`, `facebook` o `youtube` |
| `metric_date` | fecha | día que describen los valores (hora de `TIMEZONE`) |
| `followers` | entero, NULL | primera lectura hecha al día siguiente; no se sobrescribe |
| `media_count` | entero, NULL | igual que `followers`; en Facebook siempre NULL |
| `reach` | entero, NULL | IG `reach`; FB `page_total_media_view_unique` |
| `views` | entero, NULL | IG `views`; FB `page_media_view` |
| `interactions` | entero, NULL | IG `total_interactions`; FB `page_post_engagements` |
| `fetched_at` | fecha y hora | última escritura de la fila |

Cada ejecución vuelve a pedir los últimos 3 días, porque Meta puede entregar datos con hasta 48 h de retraso. Las filas de hace 2 y 3 días pueden tener `followers` NULL si ese día no hubo lectura.

En YouTube, `reach` queda NULL, y `views` e `interactions` se rellenan para 28 días solo con YouTube Analytics.

### `youtube_progress`

Clave primaria: `account_key`, `metric_date`. Lo que mira el Programa de socios de YouTube, contado hasta ese día. La cifra oficial es la de YouTube Studio → Ingresos.

| Columna | Tipo | Notas |
|---|---|---|
| `uploads_90d` | entero, NULL | videos públicos y completos de los últimos 90 días |
| `shorts_views_90d` | entero, NULL | `engagedViews` de Shorts en 90 días; NULL sin YouTube Analytics |
| `watch_minutes_365d` | entero, NULL | minutos vistos en 365 días, sin los del feed de Shorts; NULL sin YouTube Analytics |
| `fetched_at` | fecha y hora | |

### `short_results`

Clave primaria: `external_id` (id del video en YouTube). Una fila por Short, con valores **acumulados** a la fecha de `fetched_at`. Se leen los Shorts de los últimos 365 días que estén entre las últimas `METRICS_POSTS_LIMIT` publicaciones; los demás conservan su último valor, y un dato que falta nunca borra uno bueno. La usa el aprendizaje del estudio: [aprendizaje.md](aprendizaje.md). Solo se rellena con YouTube Analytics.

| Columna | Tipo | Notas |
|---|---|---|
| `account_key`, `external_id` | texto | |
| `feed_views` | entero, NULL | veces que salió en el feed de Shorts; NULL si nunca salió |
| `feed_engaged_views` | entero, NULL | de esas, las que se quedaron (`engagedViews`) |
| `feed_watched_pct` | decimal, NULL | porcentaje medio visto por quien se quedó; pasa de 100 si se repite; NULL si nadie se quedó |
| `views`, `engaged_views`, `watched_pct` | entero, entero, decimal, NULL | lo mismo sumando todos los orígenes (feed, búsqueda, canal…) |
| `retention` | JSON, NULL | curva de retención: lista de decimales repartidos por igual del principio al final (`audienceWatchRatio`) |
| `fetched_at` | fecha y hora | |

### `social_posts`

Clave primaria: `network`, `external_id`. Los valores son **acumulados** a la fecha de `fetched_at`, no diarios. Se actualizan las últimas `METRICS_POSTS_LIMIT` publicaciones (30 por defecto); las más antiguas conservan su último valor.

| Columna | Tipo | Notas |
|---|---|---|
| `account_key`, `network`, `external_id` | texto | |
| `permalink` | texto, NULL | |
| `caption_short` | texto, NULL | primeros 140 caracteres, en una línea |
| `media_type` | texto, NULL | IG: `REELS`, `VIDEO`, `IMAGE`, `CAROUSEL_ALBUM`. FB: `REELS`, `PHOTO`, `VIDEO`, `ALBUM`, `LINK`… según Meta. YouTube: `SHORT` (hasta 3 minutos) o `VIDEO` |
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

Los tokens quedan en `<BSCODE_DATA_DIR>/secrets/metrics_<clave>.json`, nunca en la base, los registros ni el repo. El de una página no caduca, pero Meta corta el acceso a los datos 90 días después de la última autorización: vuelve a pulsar *Conectar* antes. El de `instagram:<usuario>` dura 60 días y se renueva solo cada 7; si el equipo pasa más de 60 días sin ejecutar el lote, hay que volver a conectar.

Cada lectura guarda el último estado por cuenta (`at`, `status` y `detail`, recortado a 300 caracteres) en `<BSCODE_DATA_DIR>/metrics_status.json`, conservando el resto de cuentas cuando solo se lee una. Si una cuenta terminó en `error` o `partial`, *Estado → Métricas* muestra ese fallo hasta la siguiente lectura correcta; en YouTube, un resultado `reconnect` marca la fila para volver a autorizarlo desde el PC (`bscode-studio auth youtube`).

En *Estado → Métricas*, cada cuenta conectada de Meta muestra la fecha límite de renovación (90 días desde la conexión para páginas, o la expiración actual en cuentas con acceso propio de Instagram). Cuando faltan 14 días o menos para que venza cualquier acceso de Meta (publicación o métricas), el panel avisa tanto en *Estado* como en la parte superior de *Hoy* con la fecha más próxima.

## Poner en marcha

**1. Código y base:** copia `studio.db` a `bscode-data\backups\` y fusiona la rama a `main`. El siguiente lote o reinicio del panel aplica la migración `0003`, que solo crea las dos tablas.

**2. Cuentas:** cada Instagram debe ser profesional (Creador o Empresa) y estar enlazado a su página. Quien autoriza debe administrar todas las páginas.

**3. App de Meta** ([developers.facebook.com/apps](https://developers.facebook.com/apps))
1. En *Facebook Login → Valid OAuth Redirect URIs* añade `https://<equipo>.<tailnet>.ts.net/auth/metrics/facebook/callback`.
2. Habilita `pages_show_list`, `pages_read_engagement`, `read_insights`, `instagram_basic`, `instagram_manage_insights` y `business_management`.

**4. `.env`** (raíz del repo principal): `METRICS_ACCOUNTS` y

```
META_METRICS_REDIRECT_URI=https://<equipo>.<tailnet>.ts.net/auth/metrics/facebook/callback
```

**5. Reinicia el panel**

```powershell
.\scripts\restart-panel.ps1
```

**6. Autoriza:** abre el panel por su dirección `https://…ts.net` y pulsa *Estado → Métricas → Conectar* en cualquier fila. Deja marcadas **todas** las páginas y sus Instagram: una autorización conecta todas las filas, y quitar la página de publicar puede cortar la publicación.

**7. Primera lectura**

```powershell
.\.venv\Scripts\bscode-studio.exe metrics collect
```

### Un Instagram sin página (`instagram:<usuario>`)

1. La cuenta debe ser profesional y **pública**.
2. En la app añade *Instagram → API setup with Instagram login*, copia su **Instagram app ID** y su **Instagram app secret** a `IG_APP_ID` e `IG_APP_SECRET`, y registra `https://<equipo>.<tailnet>.ts.net/auth/metrics/instagram/callback` (también en `IG_REDIRECT_URI`).
3. En *App roles* añade la cuenta como **Instagram Tester** y acepta la invitación desde Instagram web → *Configuración → Apps y sitios web*.
4. Pulsa *Conectar* en su fila y entra con esa cuenta.

Si conectaste la cuenta equivocada y ya hubo una lectura, borra sus filas (`account_key`) antes de seguir.

## Límites de Meta

- Página de Facebook: la documentación pide 100 «Me gusta» para *Page Insights*, aunque en la primera lectura llegaron con menos.
- Instagram: con menos de 100 seguidores faltan métricas (p. ej. `follower_count` y demografía). Aquí `followers` sale del perfil, así que sí se guarda.
- Los datos pueden tardar hasta 48 h.
- `META_GRAPH_VERSION=v23.0` está disponible hasta el 8 de octubre de 2027.

## Comprobado con Meta

Primera lectura real el 2026-12-24: cuatro Instagram y cuatro páginas, todas `ok`, con *Standard Access* y páginas de varios portafolios.

- El token de la página basta para leer su Instagram.
- Los Reels de Facebook traen `views` y `likes` sin `pages_manage_engagement`; `reach` y `shares` quedan NULL.
- Meta entrega métricas de página incluso con menos de 100 seguidores.
- `likes` y `comments` de las publicaciones de Facebook quedan NULL: piden `pages_read_user_content`, que no se solicita.
- Las publicaciones de Instagram anteriores a que la cuenta fuera profesional no tienen `reach` ni `views`.

Sigue sin comprobar:

| Punto | Si falla |
|---|---|
| Corte del día: Instagram por medianoche local, Facebook por medianoche del Pacífico | valores desplazados un día |
| Rol «Instagram Tester» para un Instagram sin página | busca el equivalente en el panel de la app |
| Qué responde Meta al vencer los 90 días de acceso a datos | la cuenta no pasa sola a *Reconectar* |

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
