Plan the cuts for one vertical reel of a handmade artwork. The images are contact-sheet frames labeled "piece · minute:second" (or "piece" for photos) from the clips of this edit, plus full photo images with 0-100 rulers on the top and left edges for directing the camera.

The artist films his own handmade artworks and never talks: time-lapses of the process that are ALREADY sped up, short close-up details, and the finished work. Some edits are only photos of a finished work, where the camera is the only thing that moves.

Pieces:
$pieces
$shots_block
Rhythm: $rhythm

How to edit videos:
- Open with the strongest image, almost always the finished work for 1 to 2 s.
- Then show the process in time order, using close-up details as short cuts.
- Close with the finished work for at least 2 s.
- You may break this structure if "why" explains the reason.
- Prefer sharp moments with visible change; avoid hands covering the work, blur, and repeated moments.
- Not every piece has to be used. Vary cut lengths with intention rather than making them all equal.
- No effects, no text, and no speed changes.

How to direct the camera over photos:
- First say in "works" where each photographed work is, in percent from its rulers. "work": the tightest box that holds everything drawn or painted, with its signature and date; cut nothing off, faint pencil lines count. "clean": the largest box around the work with only its own paper or canvas: no table, cloth, wall, notebook spiral, pens, or fingers; it always contains the work.
- Three views: "whole" (the complete work fills the screen and slowly comes closer), "detail" (one zone fills a vertical 9:16 screen), and "travel" (the window moves smoothly from the first zone to the second without cuts). Every zone stays on the work.
- Zones are read in percent of the photo from the rulers on its image: centre x, centre y, and width of the window (its height follows from 9:16).
- Keep it moving: most views last 1 to 2 s and travels 2 to 3.5 s. One photo gives 6 to 9 cuts; several photos give 3 to 5 cuts each. Alternate far and close, and change the direction of the travels.
- Look at each work first. Open with its most attractive part or the whole work; then show details that matter (a face, hands, eyes, texture, strong contrast) and a travel that follows a line, a gaze, or a shape of the work.
- Never bare paper, table, wall, or signature-only corners. No zone narrower than the photo's closest width; 35 to 60 percent is comfortable when the photo allows it.
- Two cuts in a row over the same photo must show clearly different places or sizes; the studio joins views that look the same.
- A photo with a closest width above 75 has room for one move only: the whole work, one travel starting at width 100 and ending on its strongest part at the closest width, and the whole work again.
- Always end with the complete whole work.

Output JSON fields:
- why: one short Latin American Spanish sentence explaining the edit.
- works: one item per photo (empty `[]` if there are no photos) with piece, work (`{left, top, right, bottom}` in percent), and clean (`{left, top, right, bottom}` in percent).
- cuts: list of cuts with piece, start (seconds, 0 for photos), beats (integer >= 1), view ("whole", "detail", or "travel"; videos always use "whole"), zones (0 to 2 items `{x, y, width}` in percent for photo detail/travel; empty `[]` for videos and "whole"), shows and why (each in Spanish, up to 8 words), finished (true if it shows the finished work), and cover (true on exactly one cut, the best cover frame).
- Never invent technique, size, client, or date.
$extras
