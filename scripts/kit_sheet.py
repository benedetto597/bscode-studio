"""Check the 3D kit and draw it: ``python scripts/kit_sheet.py sheet.png [file.json | names...]``.

Without more arguments, the whole kit. Exits with 1 when a model breaks a rule of the kit."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand
from bscode_studio.render.html.capture import _WORLD_ARGS
from bscode_studio.render.html.world_view import stage_world
from bscode_studio.world.kit import bounds
from bscode_studio.world.schema import Model
from bscode_studio.world.timeline import tones

MODELS = Path(__file__).parents[1] / "src/bscode_studio/world/models"
CELL, COLUMNS, PAGE = 240, 6, 12
CROWD = {"people"}  # tiny and plain on purpose: there are hundreds of them


def rules(name: str, model: Model) -> list[str]:
    if name in CROWD:
        return []
    x0, y0, z0, x1, y1, z1 = bounds(model.parts)
    wide, deep = x1 - x0, z1 - z0
    out = []
    if not -0.06 <= y0 <= 0.4:
        out.append(f"stands at y={y0:.2f}: its lowest part must be at 0")
    if max(wide, deep) > 4.4 or y1 > 4.2:
        out.append(f"is {wide:.1f} x {y1:.1f} x {deep:.1f}: it must fit in 4 x 4 x 4")
    if max(wide, deep, y1 - y0) < 1.6:
        out.append("is too small: its longest side should be 2 to 4")
    if abs(x0 + x1) >= 1.4 or abs(z0 + z1) >= 1.4:
        out.append("is off centre: x=0, z=0 must be its middle")
    if {p.tone for p in model.parts if p.finish != "glow"} & {"warn", "green"}:
        out.append("uses warn or green, which carry a meaning")
    if "main" not in {p.tone for p in model.parts}:
        out.append('has no part with tone "main": painting it would change nothing')
    if len(model.parts) < 3:
        out.append("has fewer than 3 parts: give it some detail")
    return [f"{name} {p}" for p in out]


def _page_data(models: dict[str, Model], palette: dict[str, str]) -> dict:
    """One model per second, alone on the table."""
    things, shots, last = [], [], None
    for i, (name, model) in enumerate(models.items()):
        parts = [p.model_dump(exclude_none=True, exclude_defaults=True) for p in model.parts]
        things.append(
            {"id": name, "parts": parts, "at": [0, 0], "turn": 0, "scale": 1, "tone": "blue",
             "count": 1, "spread": 4, "hidden": True}
        )  # fmt: skip
        actions = [{"do": "grow", "who": [name], "t": i, "d": 0.01}]
        if last:
            actions.append({"do": "leave", "who": [last], "t": i, "d": 0.01})
        shots.append(
            {"beat_id": name, "look": [name], "angle": "right", "move": "still", "cut": True,
             "t0": i, "t1": i + 1, "actions": actions}
        )  # fmt: skip
        last = name
    return {"tones": palette, "things": things, "shots": shots, "end": len(things), "dims": []}


def draw(models: dict[str, Model], out: Path) -> None:
    palette = tones(load_brand(DEFAULT_BRAND_DIR / "brand.toml"))
    names = list(models)
    rows = -(-len(names) // COLUMNS)
    page_img = Image.new("RGB", (COLUMNS * CELL, rows * (CELL + 20)), palette["sky"])
    write = ImageDraw.Draw(page_img)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, sync_playwright() as pw:
        root = Path(tmp)
        stage_world(root)
        browser = pw.chromium.launch(args=_WORLD_ARGS)
        page = browser.new_page(viewport={"width": 540, "height": 960})
        for first in range(0, len(names), PAGE):
            chunk = {n: models[n] for n in names[first : first + PAGE]}
            (root / "index.html").write_text(
                "<!doctype html><meta charset=utf-8><style>body{margin:0}</style>"
                '<canvas id="world" data-samples="16"></canvas>'
                '<script type="application/json" id="world-data">'
                + json.dumps(_page_data(chunk, palette))
                + '</script><script src="world/three.min.js"></script>'
                '<script src="world/world.js"></script>',
                encoding="utf-8",
            )
            page.goto((root / "index.html").as_uri())
            page.evaluate("() => window.__startWorld()")
            for i, name in enumerate(chunk):
                page.evaluate("(t) => window.__world.seek(t)", i + 0.9)
                shot = root / "shot.png"
                page.screenshot(path=str(shot))
                with Image.open(shot) as img:
                    cell = img.convert("RGB").crop((30, 180, 510, 660)).resize((CELL, CELL))
                x = ((first + i) % COLUMNS) * CELL
                y = ((first + i) // COLUMNS) * (CELL + 20)
                page_img.paste(cell, (x, y))
                write.text((x + CELL // 2, y + CELL + 9), name, fill=palette["white"], anchor="mm")
        browser.close()
    page_img.save(out)


def main() -> int:
    wanted = sys.argv[2:]
    files = [Path(w) for w in wanted if w.endswith(".json")] or sorted(MODELS.glob("*.json"))
    names = {w for w in wanted if not w.endswith(".json")}
    raw = {k: v for f in files for k, v in json.loads(f.read_text(encoding="utf-8")).items()}
    models = {k: Model.model_validate(v) for k, v in raw.items() if not names or k in names}
    problems = [p for name, model in models.items() for p in rules(name, model)]
    draw(models, Path(sys.argv[1]))
    print(f"{len(models)} models drawn in {sys.argv[1]}")
    print("\n".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
