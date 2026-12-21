# Union style: the first motion sample + today's engine, across all of bs-studio

Date: 2026-12-20. Status: approved by Edgar (sample `spikes/2026-12-20-union/` outside the repo: `muestra.mp4` and the panel mockup).

## Intent

Edgar liked the first motion sample ("¿Cómo funciona bitcoin sin un banco?", 19/12) more than the rolled-out style and asked for one union: keep today's engine and its scene kinds, but make everything look like that first sample, and apply the same look to every surface of bs-studio: Shorts, lyrics videos, covers and the panel.

## What makes the first sample's look (the target)

1. Headlines in **Inter Bold**: a white lead-in, the keyword large in blue with a glow, and a closing phrase in **orange serif italic** that finishes the sentence (it never repeats it).
2. **Cards with a colored icon tile**, a bold label and a **serif italic subtitle**, with a colored accent border (orange for the input, white for the neutral, blue with a stronger glow for the key idea).
3. **Converging diagrams**: lines with travelling light dots run from the input cards into one highlighted card (mono kicker above, big blue label).
4. **Numbered section pills** that advance (01 → 02 → 03).
5. Background: grid + blue halo + vignette. **No sparkles.**
6. Closing card: logo, link box in mono, a button that a cursor clicks.

## Decisions

- **Display font:** Inter Bold replaces Anton everywhere (`brand.toml` `display = "Inter"`). Anton is removed from `brand/fonts`, the font faces and the docs. Keyword sizes are recomputed for Inter Bold widths (Inter is about 1.6× wider than Anton).
- **Title card:** lead-in (`pre`) white Inter 700; keyword blue glow; the text after the keyword (`post`) becomes the orange serif line. The `on_screen_text` subline shows only when there is no `post` (today it repeats the question). Kicker and ribbon stay.
- **Keyword kind:** the word in Inter Bold with the blue glow (was Anton).
- **Concept flow:** with a `highlight` and at most 2 cards before and 2 after it, use the **converge layout**: cards before the highlight in a top row (orange accent), the highlighted card as a wide hero in the middle (blue, icon + big label, its `sub` shown as a mono kicker above the label), cards after it in a bottom row (neutral). Lines go from each top card into the hero and from the hero to each bottom card, with the travelling dots. Without a highlight, or when a row would need more than 2 cards, keep today's zigzag with the new card colors (first card orange, focused blue, others neutral).
- **Array steps:** drawn inside a card with a blue accent border. New optional params `title` (≤ 22) and `tagline` (≤ 24) render as an Inter Bold heading plus an orange serif line. The compared pair glows **orange**; a swap moves the two cells along an arc (one over, one under); the `pointer` target turns **green** with its label in a green chip under it.
- **Other kinds (code_reveal, terminal, stat, compare, list):** same card language. The main card has the blue accent border and glow; small labels are mono uppercase kickers; `stat` units are orange serif italic. Highlighted code lines keep the blue bar.
- **CTA:** structure unchanged (logo, brand, handle, repo box, button + cursor). The button keeps **"Seguir" / "Siguiendo ✓"** because the video goes to four platforms; "Suscríbete" is YouTube-only. (Claude's call; Edgar can override.)
- **Sparkles:** removed from Shorts and lyrics.
- **Lyrics:** the "pero la letra es X" line is orange serif italic; no sparkles; the code window card gets the blue accent border and glow; pills as in Shorts.
- **Cover (thumbnail):** keyword blue with glow, the text after it on its own line in orange serif italic, grid + halo background.
- **Authoring prompt:** concept_flow items are always objects with `sub` and `icon`; use `highlight` on the key idea with at most 2 boxes before and 2 after; array_steps gets `title`/`tagline`; 2-4 sections are required; the title_card's text after the emphasis is a short closing phrase (≤ 26 characters). Icons `help-circle` and `list` (Lucide, ISC) are added to the set.
- **Panel (Hoy, Borrador, Publicaciones, Estado):** page `lede` in orange serif italic; each group or section heading gets a colored icon tile (state color) and a short muted serif subtitle; cards get an accent border in their state color with a soft glow; durations in serif italic; hover adds the blue glow. Structure, navigation, HTMX polling and accessibility stay as they are (icons `aria-hidden`, text contrast ≥ 4.5:1; orange `#f0883e` on `#0d1117` is 7.5:1).

## Non-goals

- New scene kinds, new panel pages or navigation changes.
- Re-rendering published or frozen videos (the existing freeze rule applies). Re-rendering open drafts happens only after Edgar approves the result.
- Auto-generating sections, subtitles or icons for old storyboards: old drafts render with what they have (one pill, cards without subtitles).

## Anti-goals

- A second look: every surface must read as the same brand.
- Breaking determinism (frame MD5), the sanitizer allowlist or the accessibility tests.

## Approaches considered

1. **Restyle the current engine (chosen):** most of the first sample already exists in the engine (icons, subtitles, dots, pills, clicking CTA). The gap is fonts, colors, the converge layout, sparkles and the prompt. Small, testable changes.
2. Port the spike HTML as a fixed template: matches the sample exactly but throws away the 10 kinds, timing on spoken words and the sanitizer. Rejected.
3. Two themes with a switch: more code and two looks to maintain, against the anti-goal. Rejected.

## Left to the builder

Exact pixel geometry inside the 448×428 zone, easing and stagger values, icon choice for each panel heading, and the wording of the panel subtitles (short, Spanish, sentence case).
