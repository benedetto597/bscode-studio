# Maqueta 3D escrita por Claude y catálogo ampliado

Fecha: 2026-12-31. Estado: aprobado en conversación (diseño base + ampliación pedida por Edgar,
con un Short de referencia que muestra una maqueta sobre una mesa).

## Para qué

1. **Borradores con IA:** Claude entra como motor. No genera fotos ni video: escribe código. Lo que
   mejor explica con código es una **maqueta 3D continua**: un solo mundo que dura todo el video,
   donde la cámara vuela y las piezas caen, se abren, se conectan y se llenan al ritmo de la voz.
2. **Flujo normal:** muchas más ilustraciones, acciones y escenas para que los dibujos no se repitan.
3. **Ideas:** los patrones de los Shorts que estallaron también guían los temas.

La marca manda siempre: azul dominante, fondo oscuro, naranja solo para lo que falla o es lento,
verde solo para lo que funciona. Ni Claude ni nadie puede escribir un color: elige un *tono*.

## Enfoques considerados

| Enfoque | A favor | En contra |
| --- | --- | --- |
| Claude escribe JavaScript de three.js libre | Máxima libertad | Ejecuta código de un modelo; colores, encuadre y determinismo sin control |
| Claude escribe SVG animado por escena | Reusa el saneador | Plano, sin continuidad entre escenas |
| **Claude escribe una maqueta como datos (elegido)** | Se valida, no ejecuta código ajeno, la marca y el encuadre los pone el estudio | Hay que construir el motor y el kit |

Para no perder libertad, una pieza puede ser del **kit** o **propia**, hecha de formas básicas.
Se descarta Blender: exige instalarlo y tarda minutos por segundo de video en una gráfica integrada.
Una prueba con three.js en Chromium (32 muestras por fotograma) dio 0,24 s por fotograma a 540×960.

## Maqueta (`bscode_studio/world/`)

- **Mundo:** `things` (qué hay sobre la mesa) y `shots` (una toma por escena del guion).
- **Cosa:** `id`, `model` del kit o `parts` propias, `at` `[x, z]`, `turn`, `scale`, `tone`, `label`
  corta, `count` para multitudes, `hidden` si entra después.
- **Toma:** `beat_id`, `look` (ids que deben verse), `angle`, `move` y `actions`.
- **Acción:** `do`, `who`, `to`, y cuándo: `word` (palabra de esa narración) o `at` (0 a 1).
- **Encuadre automático:** la cámara calcula la distancia para que lo mirado quepa en la zona libre,
  encima de los subtítulos y debajo del título. Claude no pone coordenadas de cámara.
- **Imagen:** cada fotograma promedia varias muestras con la luz, el cielo y el lente movidos:
  sombras suaves, sombra de contacto, desenfoque de miniatura y bordes limpios. Es función pura del
  tiempo, como el resto del motor HTML.
- **Dónde se dibuja:** en un `<canvas>` detrás de las escenas del mismo documento. Escenas que
  necesitan leerse (código, terminal, gráfico, arreglo, cierre) van encima del mundo atenuado; las demás
  muestran solo su título sobre la maqueta.
- **Seguridad:** sin red, sin código de modelos, nombres y números validados con límites.

## Claude como motor

1. Escribe la maqueta con el guion completo, el kit y las reglas de composición.
2. El estudio la valida; los errores vuelven una vez.
3. Se dibujan imágenes de cada toma y Claude las mira junto a la narración: tapado, fuera de cuadro,
   confuso o que no explica lo dicho. Puede corregir una vez.
4. Las imágenes quedan como miniaturas del panel y como respaldo si la maqueta no se puede dibujar.

Con varios motores marcados manda la maqueta; Gemini y Hugging Face entran si Claude falla.
En el panel, cada escena se puede rehacer con una indicación, quitar o reemplazar, como hoy.

## Imágenes y clips de Gemini y Hugging Face

- La descripción parte de lo que se narra: objeto concreto, estado inicial y qué cambia. Se rechazan
  comodines (cubo, esfera, red brillante) si el guion no los nombra, y repetir objeto en el video.
- Un estilo común por video y una redacción por motor: Gemini entiende frases; FLUX, etiquetas.
- Los clips pasan por la misma corrección de color y posición que las imágenes.
- Claude revisa la imagen y tres momentos del clip: letras, colores ajenos, objeto fuera de lugar.
  Un reintento; si no, imagen fija o el dibujo normal.

## Catálogo del flujo normal

- De 54 a 150 ilustraciones o más, agrupadas por tema: IA, código, datos, redes, hardware, seguridad,
  videojuegos, arte digital, vida diaria, tiempo y dinero, ciencia y espacio.
- Acciones nuevas: `morph`, `swap`, `multiply`, `break`, `scan`, `count`, `drop`, `orbit`.
- Escenas nuevas: `anatomy` (ilustración grande con partes señaladas), `cycle` (rueda que gira),
  `layers` (capas que se separan) y `zoom` (de lo grande a lo diminuto).
- El autor ve las piezas usadas en los últimos videos y evita repetirlas.
- Los borradores guardados no cambian.

## Ideas

- Una lista cerrada de patrones de gancho y desarrollo (`authoring/patterns.py`), redactada como
  reglas propias, sin copiar a nadie. Cada idea dice qué patrón usa y se alternan.
- El estudio privado con cifras y enlaces queda fuera de este repositorio.

## Fuera de alcance

Higgsfield (de pago), logos de tecnologías, personas reales, música nueva, cambiar borradores viejos.

## Cómo se sabe que quedó bien

- Un borrador real de punta a punta con maqueta, revisado fotograma a fotograma.
- Prueba automática de color: ninguna pieza ni maqueta puede traer un color propio.
- Un fallo de Claude, de la gráfica o de la maqueta nunca deja al borrador sin video.
