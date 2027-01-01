# Estilos por motor en «Borrador con IA»

Estado: propuesto el 2026-12-31, espera el visto bueno de Edgar. Rama `feat/estilos-por-motor`.

## Para qué

Que cada motor haga lo que mejor le sale, que los videos no se parezcan entre sí y que se pueda medir qué estilo funciona. Se elige al crear el borrador y se puede cambiar después.

## Estilos

| Motor | Estilo | Qué es |
|---|---|---|
| Claude | `maqueta_3d` | Lo que ya existe |
| Claude | `ilustracion_2d` | Un mural plano con piezas propias del video; la cámara lo recorre |
| Claude | `mixto` | Cada escena en 3D, 2D o catálogo |
| Gemini | `objeto_3d` | Lo que ya existe |
| Gemini | `plana` | Ilustración plana, formas grandes sin sombra |
| Gemini | `isometrico` | Un lugar completo en miniatura, no un objeto: si no, sale igual que `objeto_3d` |
| Gemini | `papel` | Capas de papel recortado |
| Hugging Face | `camara` | La cámara se mueve y el objeto se queda quieto |
| Hugging Face | `accion` | El objeto hace un solo cambio simple (lo que ya existe) |
| Hugging Face | `ambiente` | Vaivén corto que se repite |

Cada motor tiene además `auto`, marcado por defecto. Un estilo vale para todo el video.

Gemini decide cómo se ve y Hugging Face cómo se mueve: con los dos marcados se combinan. Si la imagen la dibuja FLUX (porque Gemini falló), usa el mismo estilo; con Hugging Face solo, `objeto_3d`.

## Decisiones

1. **Guardado.** En el evento `ai_visuals`, junto a los motores: `styles` (lo pedido) y, al resolverse, el estilo concreto. Sin migración. Un evento sin `styles` es un borrador anterior: `maqueta_3d`, `objeto_3d` y `accion`, como hasta hoy.
2. **Automático.** Claude: una llamada corta después del guion elige el estilo y, en Mixto, cómo se ve cada escena. Gemini y Hugging Face: se elige en la llamada que ya describe las imágenes. El código quita antes de la lista el estilo del último video (en Gemini, los dos últimos). Al resolverse se queda fijo: regenerar y duplicar lo conservan.
3. **Mixto.** Abre y cierra en 3D; al menos dos escenas 3D y una que no lo sea; las demás van encima de la maqueta atenuada, como ya van el código y la despedida. En la primera entrega elige entre 3D y catálogo; el 2D entra en la tercera.
4. **Cambiar el estilo.** Rehace solo las escenas: conserva el guion, los textos y la voz si ya está grabada. «Regenerar», aparte, sigue escribiendo un guion nuevo. Si el estilo nuevo falla, el video se queda como estaba. En Mixto, «Cambiar» permite además elegir 3D, 2D o catálogo para una escena.
5. **Ilustración 2D como datos.** JSON validado: cosas con piezas (formas básicas y trazos numéricos), tonos con nombre en vez de colores, planos de cámara y las mismas acciones atadas a palabras del 3D. La dibuja un `flat.js` propio. Reutiliza los tiempos, la revisión de cuadros con problemas medidos y el cambio por escena de `world/`.
6. **Clips.** Cada estilo pide un movimiento distinto y simple. Si Claude rechaza un clip de `camara`, el estudio mueve la imagen por código: no se deforma ni gasta cuota. En los otros dos queda la imagen fija, como ahora. **Cambio del 2027-01-01, tras probar clips reales:** `camara` ya no pide clip, siempre la mueve el estudio; `ambiente` lo pide y, si no queda bien, el estudio hace el vaivén; `accion` sigue igual. Al motor de video solo le llega un cuadrado con el objeto.
7. **Respaldo.** El de hoy: Claude, luego los otros motores marcados, luego la escena normal. En Mixto, si falla el 2D o el 3D, esas escenas usan el catálogo.
8. **Panel.** Al marcar un motor aparece «Estilo: Automático»; al abrirlo, tarjetas de dos columnas con miniatura vertical, nombre y una línea. Las miniaturas salen de las muestras reales y van en el paquete.
9. **Aprendizaje.** Rasgo nuevo «Estilo visual» con lo que de verdad salió, no lo que se pidió. Entra en las pistas cuando haya datos suficientes, como los demás rasgos.
10. **Costo.** Cada borrador guarda en un evento su tiempo, los tokens de Claude, las imágenes de Gemini y los clips de Hugging Face.

## Alternativas descartadas

- **SVG saneado para el 2D**: ya hay un saneador, pero Claude escribiría cada animación, los colores habría que vigilarlos y no se podría medir qué queda tapado. Con datos, la paleta y el movimiento son nuestros.
- **Que el guionista elija el estilo mientras escribe**: ahorra una llamada, pero cambiar de estilo obligaría a escribir otro guion.
- **Mixto con imágenes de Gemini**: mezclaría tres acabados y gastaría cuota en cada video.

## Entregas

1. Selector, guardado, cambio de estilo, costo, rasgo de aprendizaje y Mixto (3D y catálogo).
2. Estilos de Gemini y Hugging Face.
3. Ilustración 2D, y su entrada en Mixto.

Gemini implementa el panel, el guardado y los prompts con pruebas ya escritas; Claude, el director de Mixto, `flat.js` y las revisiones.

## Pruebas

Un borrador real por estilo sobre una copia de los datos, nunca en el panel de Edgar. Los de Gemini llevan una sola imagen: cada una gasta cerca del 3 % de la cuota semanal. Si se acaba la cuota diaria de Hugging Face, esa muestra espera al día siguiente.

## Fuera de alcance

Higgsfield, regenerar borradores guardados, estilos distintos por escena en Gemini y Hugging Face.
