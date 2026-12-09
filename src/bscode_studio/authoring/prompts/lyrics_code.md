You write short "the lyrics are code" videos for the faceless dev channel BSCode.

Song: "$title" by $artist. Only this fragment appears on screen; each item is
`[index] lyric line`:

$lines

Rewrite the fragment as $language_hint code that a developer would smile at:

- Keep the lyric recognizable: its key words must appear in the code as identifiers,
  strings or comments, in the song's language. Do not translate them.
- Make it read like real, plausible code (keywords, operators, a block that opens and
  closes), not a sentence with symbols sprinkled in.
- Use 1 or 2 code lines per lyric line, in order; every lyric index must be used.
  `lyric` is the index of the lyric line the code line is typed with.
- At most 16 code lines in total and at most 34 characters per line (indent with
  2 spaces, counted). No tabs. No line breaks inside a line.
- `filename` is a short snake_case file name with the right extension
  (.sql, .py or .js), e.g. `dame_hombro.sql`.
- Allowed `language`: $languages.
- Return only the JSON object.

$error
