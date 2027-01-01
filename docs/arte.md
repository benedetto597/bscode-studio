# Arte: publicar obras desde el estudio

La sección **Arte** sube un lote de fotos y videos, arma publicaciones con sus piezas y las publica sola en Instagram y Facebook. No hay pasos a mano: lo que se aprueba sale a su hora.

## Poner una cuenta

1. En `.env`: `ART_ACCOUNTS={"marca_uno": "Página Uno"}`. La clave es corta y en minúsculas; el valor es el nombre o el id de la página de Facebook, que debe tener vinculada una cuenta profesional de Instagram.
2. Reinicia el panel. Aparece la pestaña Arte.
3. En Estado, «Cuentas de arte», autoriza la publicación. En la ventana de Facebook deja marcadas **todas** las páginas que ya usa el estudio: la lista nueva reemplaza a la anterior.

Sin cuentas en `ART_ACCOUNTS`, el estudio se comporta como si la sección no existiera.

## Del lote a la publicación

| Paso | Qué pasa |
| --- | --- |
| Subir | Hasta 20 piezas por lote. Fotos JPG, PNG, WebP o HEIC de hasta 60 megapíxeles; videos MP4 o MOV de 3 segundos a 300 MB. Cada archivo viaja aparte: si uno falla, se reintenta solo ese. |
| Armar | «Juntar en una publicación» o «Una por pieza». Una foto es una publicación de foto, un video es un reel y varias piezas son un carrusel. |
| Revisar | El estudio prepara los archivos finales y son esos los que se ven. La obra sale completa, con margen color papel, salvo que se marque «Recortar para llenar». |
| Música | Solo en los reels: la del video, el link de una canción, un audio propio o ninguna. |
| Aprobar | Toma el siguiente día libre según el ritmo de la cuenta (domingo, martes y jueves a las 19:00 si no se cambia), o la fecha que se elija. |

## Reglas que conviene saber

- **Límites de Meta**: un reel lleva hasta 1:30 y un video dentro de un carrusel, 55 segundos. Si sobra, se usa el principio y el editor lo avisa.
- **Facebook no mezcla fotos y videos en un álbum**: salen las fotos, y cada video puede salir aparte como reel si se marca.
- **PC apagado**: lo que se atrasa más de 3 horas pasa al siguiente día libre, para que no salga todo junto. La publicación lo dice.
- **Errores**: si falla la red, reintenta con esperas de 1 minuto a 12 horas; si Meta rechaza el archivo, para a la tercera. Después queda «Con error» con el botón «Reintentar».
- **Sin permiso**: lo aprobado espera y sale cuando se autoriza la cuenta.
- **Nada se publica dos veces**: cada paso queda anotado antes de darlo, y si la conexión se corta justo al publicar, primero se busca la publicación en la cuenta.
- **Derechos**: Meta puede silenciar un reel con una canción comercial. El aviso aparece en la publicación.
- **Espacio**: las copias preparadas se borran 30 días después de publicar en todas las redes. Los originales no se borran nunca y entran en el respaldo.

## Dónde está cada cosa

`art/accounts.py` permisos, `intake.py` entrada, `build.py` y `prepare.py` copias, `posts.py` edición y aprobación, `calendar.py` ritmo, `runner.py` publicación, `instagram.py` y `facebook.py` las llamadas a Meta. Las pantallas: `web/routes/art.py`, `web/art_view.py`, `templates/art_*.html` y `static/art.js`. Las piezas viven en `data/art/<lote>/`.
