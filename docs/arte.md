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
| Propuestas | Al subir un lote, Claude mira las piezas y propone de una a tres formas de repartirlas, con textos y motivos. Se elige una con «Usar esta propuesta». |
| Armar | O sin propuesta, en «Armarla yo»: «Juntar en una publicación», «Una por pieza», «Hacer un reel editado» o, con solo fotos marcadas, «Hacer un reel con movimiento». El texto y los hashtags llegan escritos. Una foto es una publicación de foto, un video es un reel y varias piezas son un carrusel. |
| Revisar | El estudio prepara los archivos finales y son esos los que se ven. La obra sale completa, con margen color papel, salvo que se marque «Recortar para llenar». En un reel, las fotos las encuadra la cámara. |
| Música | Solo en los reels: la del video, el link de una canción, un audio propio o ninguna. |
| Aprobar | De una en una, o «Aprobar la lista» en la página del lote, para las fotos y carruseles que ya están. Los reels se aprueban en su página, después de oírlos. Toma el siguiente día libre según el ritmo de la cuenta (domingo, martes y jueves a las 19:00 si no se cambia), o la fecha que se elija. |

## Propuestas de un lote

- Claude recibe una hoja con miniaturas y cuadros de los videos, la nota del lote y los resultados de las publicaciones anteriores de la cuenta. Nunca decide fechas ni publica.
- «Basado en» dice si el motivo viene de los datos de la cuenta, y de cuántas publicaciones, o de un criterio general.
- Los textos no pueden inventar técnica, medidas ni año: si la nota del lote no los dice, el estudio quita la frase y lo avisa. Para que aparezcan, van en la nota.
- Las piezas casi iguales o que no aportan no se usan, y la propuesta dice por qué.
- Cambiar de propuesta reemplaza las publicaciones que salieron de la anterior. Si alguna tiene cambios propios, primero pregunta. Cuando ya hay una aprobada en el lote, ninguna se reemplaza: solo se reparten las piezas libres.
- Si Claude no responde, queda «Una por pieza», con un texto sencillo sacado de la nota, y se puede volver a pedir.

## Textos sugeridos

- Ninguna publicación empieza en blanco. Si las piezas son las de una propuesta, usa ese texto; si no, Claude mira las piezas y lo escribe (en el ensayo del 2027-01-01, de 11 a 28 segundos y entre 11 000 y 22 000 tokens).
- Lo que se escribe mientras tanto gana: el texto sugerido nunca lo reemplaza.
- Si el panel se reinicia a medias, el editor ofrece «Sugerir texto».

## Eliminar un lote

- «Eliminar lote» está al final de su página, y «Eliminar» en la lista de lotes. Antes de borrar dice cuántas piezas y publicaciones se van, y cuáles ya no saldrán.
- Borra del panel los originales, las copias, los textos y lo programado, y no se puede deshacer. Lo ya publicado sigue en Instagram y Facebook.
- Mientras algo del lote se está publicando, no deja: hay que esperar a que termine.

## Reel editado

1. Se marcan los clips y las fotos de una obra y se pulsa «Hacer un reel editado», o se usa una propuesta que lo incluya.
2. Se pone la canción: el link se puede pegar en la misma página del lote. Hasta entonces dice «Falta la canción».
3. Claude mira cuadros de los clips y elige los momentos y su orden. El estudio encuentra el pulso de la canción y pone cada corte en un golpe; lo normal es un reel de 15 a 30 segundos. Si la canción no tiene un pulso claro, corta por tiempo y lo avisa.
4. En «Tramos» se alarga, acorta, mueve o quita cada uno. «Otra versión» le pide a Claude otra selección, con una indicación si se quiere; las versiones anteriores se pueden volver a usar.

La obra no se altera: no hay filtros, ni velocidad cambiada, ni nada generado. Hacen falta al menos 9 segundos de material.

### Foto con movimiento

Un reel editado puede ser solo de fotos (de 1 a 10). La cámara se mueve sobre la foto y nada más cambia: sin filtros, sin recortes de la obra ni partes generadas.

| Encuadre | Qué hace | Dura |
| --- | --- | --- |
| Obra completa | El dibujo entero llena la pantalla, acercándose muy despacio (6 %) | 1 a 4 s |
| Detalle | Una zona a pantalla completa, con un acercamiento corto | 0,8 a 2,5 s |
| Recorrido | La ventana viaja de una zona a otra, sin cortes | 2 a 5 s |

- Claude elige los encuadres mirando cada foto con una regla de 0 a 100 en los bordes. Con una foto el reel dura de 9 a 15 segundos; con varias, hasta 30.
- Claude también marca dónde está la obra y el papel limpio que la rodea. La cámara no sale de ahí: no se ve la mesa ni hay márgenes. Donde el papel se acaba, sigue su propio color, difuminado; la obra no se toca.
- Si Claude no responde o no marca una foto, el estudio busca la hoja por su cuenta (0,3 segundos por foto). Primero cabe la obra entera; por eso, en una hoja torcida o una libreta sobre fondo oscuro puede asomar una franja de mesa. Si no distingue una hoja, o la obra llena toda la foto, usa la foto entera.
- Siempre termina con la obra completa. Si Claude no lo hace, el estudio la añade; si se cambia el orden en «Tramos», manda ese orden.
- Un encuadre nunca usa menos de 400 píxeles reales de ancho, y nunca pasa de 0,45 pantallas por segundo. Una foto muy pequeña sale solo completa, y el editor lo avisa.
- Los detalles que caen sobre papel, mesa o pared se descartan, y dos encuadres seguidos que mostrarían casi lo mismo se unen en uno.
- Sin Claude: obra completa, recorrido entre las dos zonas de la obra con más detalle y obra completa.
- Las fotos dentro de un edit con videos también se mueven.

**Cuánto tarda y gasta** (ensayo del 2027-01-01, 5 videos y 3 fotos): una propuesta, de 25 a 28 segundos y unos 13 500 tokens de Claude; elegir los momentos de un edit, 19 segundos y unos 18 700 tokens.

### Mover los trazos

En la página de un reel con fotos, «Mover los trazos» hace que la obra cobre vida: el cabello ondea, un corazón late, una estrella parpadea, el humo sube. Se mueven los trazos del propio dibujo; nada se genera ni se vuelve a dibujar.

- Claude mira la obra y marca hasta 8 piezas, y lo que debe quedarse quieto junto a ellas. El estudio descarta las que no se pueden mover sin dañar el papel y limita cuánto se dobla cada una. Después Claude compara tres cuadros con la foto y suaviza o quita lo que salió mal.
- Nunca se mueven caras, manos, cuerpos, firmas, fechas ni renglones. Fuera de las piezas, la foto queda igual píxel por píxel, y el reel empieza y termina con la obra como es. La foto original no se modifica.
- Tarda 1 o 2 minutos y se puede salir de la página. La cámara, los tramos y la canción no cambian; si el ritmo es claro, los latidos lo siguen.
- «Dejar quieta la obra» vuelve al reel anterior. Las marcas se guardan: moverla otra vez no le pregunta nada a Claude. «Ajustar» apaga una pieza o cambia la fuerza (suave, normal o fuerte).
- Con varias fotos se mueven hasta 3, las que más tiempo salen. Si no hay nada que mover o Claude no responde, el reel queda como estaba y la página lo dice.
- No hay movimientos en 3D (un planeta que gira sobre sí mismo) ni se aplica a los videos.

## Reglas que conviene saber

- **Límites de Meta**: un reel lleva hasta 1:30 y un video dentro de un carrusel, 55 segundos. Si sobra, se usa el principio y el editor lo avisa.
- **Facebook no mezcla fotos y videos en un álbum**: salen las fotos, y cada video puede salir aparte como reel si se marca.
- **PC apagado**: lo que se atrasa más de 3 horas pasa al siguiente día libre, para que no salga todo junto. La publicación lo dice.
- **Errores**: si falla la red, reintenta con esperas de 1 minuto a 12 horas; si Meta rechaza el archivo, para a la tercera. Después queda «Con error» con el botón «Reintentar».
- **Sin permiso**: lo aprobado espera y sale cuando se autoriza la cuenta.
- **Nada se publica dos veces**: cada paso queda anotado antes de darlo, y si la conexión se corta justo al publicar, primero se busca la publicación en la cuenta.
- **Derechos**: Meta puede silenciar un reel con una canción comercial. El aviso aparece en la publicación.
- **Espacio**: las copias preparadas se borran 30 días después de publicar en todas las redes. Los originales se quedan hasta que se elimine el lote, y entran en el respaldo.

## Dónde está cada cosa

`art/accounts.py` permisos, `intake.py` entrada, `build.py` y `prepare.py` copias, `posts.py` edición y aprobación, `look.py` los cuadros que ve Claude y `ask.py` la llamada, `propose.py` y `texts.py` las propuestas y sus textos, `plans.py` guardarlas y usarlas, `beats.py` el pulso de la canción, `cuts.py` y `edit.py` el reel editado, `framing.py` la cámara sobre las fotos, `paper.py` la hoja cuando Claude no la marca, `motion.py` el movimiento de los trazos, `life.py` y `life_ask.py` lo que Claude marca y revisa, `calendar.py` ritmo, `runner.py` publicación, `instagram.py` y `facebook.py` las llamadas a Meta. Las pantallas: `web/routes/art.py`, `web/art_view.py`, `web/art_proposals_view.py`, `templates/art_*.html` y `static/art.js`. Las piezas viven en `data/art/<lote>/`.
