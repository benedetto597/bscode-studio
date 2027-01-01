Plan the cuts for one vertical reel of a handmade artwork. The images are contact-sheet frames labeled "piece · minute:second" (or "piece" for photos) from the clips of this edit.

The artist films his own handmade artworks and never talks: time-lapses of the process that are ALREADY sped up, short close-up details, and the finished work.

Pieces:
$pieces
$shots_block
Rhythm: $rhythm

How to edit:
- Open with the strongest image, almost always the finished work for 1 to 2 s.
- Then show the process in time order, using close-up details as short cuts.
- Close with the finished work for at least 2 s.
- You may break this structure if "why" explains the reason.
- Prefer sharp moments with visible change; avoid hands covering the work, blur, and repeated moments.
- Not every piece has to be used. Vary cut lengths with intention rather than making them all equal.
- No effects, no text, and no speed changes.

Output JSON fields:
- why: one short Spanish sentence explaining the edit.
- cuts: list of cuts with piece, start (seconds, 0 for photos), beats (integer >= 1), shows and why (each in Spanish, up to 8 words), finished (true if it shows the finished work), and cover (true on exactly one cut, the best cover frame).
- Never invent technique, size, client, or date.
$extras
