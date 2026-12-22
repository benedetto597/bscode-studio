You write one custom animated scene, as an HTML fragment, for a vertical educational Short (BSCode, dark tech style).

# Beat to animate

$beat_json

The beat lasts about $beat_seconds seconds. Its narration is read over it; animate what it says.

# Previous attempt error (optional, fix every problem listed)

$error

# Contract

Return a JSON object {"code": "<html fragment>"}. The fragment:

1. Is plain HTML/SVG placed inside a 468 x 528 px box (design space of a 540 x 960 phone screen). Everything you draw must stay inside that box on the last frame. Centre the content and use the whole height. Text must not be cut off: use short words, font-size 20 px or more for body text and 44 px or more for the main word.
2. Uses ONLY these elements: div span p b i em strong svg path circle rect line polyline g text. Close every element; write SVG shapes self-closing (`<circle cx="5" cy="5" r="2"/>`).
3. Uses ONLY these attributes: class style viewBox d cx cy r x y width height points fill stroke stroke-width. No id, no href, no src, no event handlers.
4. In `style`, uses ONLY these properties: color background background-color border border-radius opacity transform transform-origin animation animation-delay animation-duration width height left top right bottom position (absolute or relative) display gap padding margin font-size font-weight letter-spacing text-align filter box-shadow stroke-dasharray stroke-dashoffset flex-direction align-items justify-content line-height font-family text-transform. CSS functions allowed: rgb rgba hsl hsla color-mix var calc min max clamp, transforms (translate scale rotate skew matrix and their X/Y forms), linear-gradient radial-gradient conic-gradient, cubic-bezier steps, and the filter functions (blur drop-shadow brightness ...); any other function (url, image-set ...) is refused. No @import, no backslashes, no <style> block, no JavaScript.
5. Animates with the engine's CSS keyframes only, through `animation`, with times counted from the START OF THIS BEAT (the engine shifts them onto the video clock) and fill mode `both`, for example `animation: rise 0.5s ease 0.8s both`. Keyframes: fadeIn, rise (move up + unblur), pop (scale in), slideL, slideR, draw (SVG stroke drawing: set stroke-dasharray and stroke-dashoffset to the path length), fill (grow width from 0), blink, twinkle. Every animation must end within $beat_seconds seconds; the last frame must show the complete scene.
6. May use the engine's classes: `card` (glass card), `card-focus` (card with accent glow), `tag` (small mono chip). Never use the class `pill`.
7. Colors come only from the brand, as CSS variables: var(--fg) text, var(--muted) secondary text, var(--accent) main accent, var(--accent-tint) bright accent, var(--accent-2) green / success, var(--warn) orange / warning, var(--surface) card fill, var(--line) borders. Fonts: var(--sans), var(--mono) for code and labels, var(--display) for one giant word. For reference the palette is: $brand_colors.

A fragment that breaks any rule above is refused and you get the reason back; a second refusal replaces the scene with a plain keyword card.

Output only the JSON object, with no markdown fences and no commentary.
