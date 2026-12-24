# Aprender de los Shorts publicados

El estudio mira cómo le fue a cada Short en el feed de YouTube y usa eso para elegir la siguiente idea, pedir el guion y ordenar lo que espera tu voz. Se recalcula solo con cada lectura nocturna. Son pistas con su nivel de confianza, no promesas.

Se ve en **Publicaciones → Qué funciona** (`/aprendizaje`) y, en cada borrador, en **Por qué este borrador**.

## Qué mide

- **Se quedan:** de cada 100 veces que el Short sale en el feed, cuántas personas no lo pasan de largo.
- **Ven de media:** qué parte del Short ven las que se quedan.

Solo cuenta el feed. Quien llega desde la búsqueda o el canal ya eligió el video y se queda más: mezclarlo premiaría el origen, no el Short. Las vistas totales nunca son un objetivo.

Un Short cuenta cuando lleva 48 horas publicado y tiene 20 vistas en el feed. Con menos de 5 Shorts no se aprende nada y todo funciona como antes. No entran las canciones, el arte de terminal ni los videos importados.

## Qué compara

Tema, tipo y largo del gancho, segunda escena, largo del guion, estilo visual y franja de publicación. Se leen del guion con reglas fijas, sin IA (`learning/traits.py`). El tema sale de las palabras del título; si no reconoce ninguna, es «otros».

Todo se ajusta a la vez con una regresión bayesiana pequeña (`learning/model.py`): cada efecto parte de cero y solo se aleja lo que permiten las vistas, así que un Short con pocas vistas pesa poco y una hora de publicación no se disfraza de tema.

| Confianza | Probabilidad de que la diferencia sea real | Shorts con ese rasgo | Shorts en total |
|---|---|---|---|
| alta | 95 % o más | 6 | 20 |
| media | 90 % o más | 4 | 5 |
| baja | 70 % o más | 3 | 5 |

Por debajo de «baja» no se dice ni se usa nada.

## En qué influye

1. **Idea.** Un tema que retuvo mejor suma hasta 12 puntos a la nota del radar, y uno que retuvo peor los resta. Las que no tienen un tema reconocible van al final, tengan la nota que tengan, y en una noche no se repite asunto. Tus ideas entran siempre primero, de la más antigua a la más nueva.
2. **Guion.** Quien lo escribe recibe las pistas con su confianza. Tu nota y las reglas del guion siempre ganan.
3. **Probar cosas nuevas.** Al menos uno de cada tres borradores del lote es una prueba: toma el tema con menos guiones hechos y un rasgo poco usado (por ejemplo, abrir con código). Se cambia con `EXPLORE_SHARE` (de 0 a 1).
4. **Por grabar.** Primero lo que más se parece a lo que retuvo mejor; cada tercer lugar es para algo que nunca se ha publicado.
5. **Hora.** Junto a la hora de YouTube sale una pista. La hora propuesta no cambia: la eliges tú.

Cada borrador guarda un evento `learning` con su papel (`explotar`, `explorar` o `pedido`), los motivos y lo que se le pidió al autor. Regenerarlo no cambia su papel. Si algo de esto falla, queda en el registro y el borrador se escribe como siempre.

## Límites

- Son asociaciones, no causas: si todo lo de la tarde se publicó el mismo día, el día y la hora no se pueden separar.
- Lo que nunca se ha publicado no se puede juzgar; por eso existen las pruebas.
- Instagram y Facebook no dan un dato comparable, así que no entran.
