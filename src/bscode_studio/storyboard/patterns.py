"""Ways of telling an idea: how it opens, how it advances and which scenes suit it.

A closed list, so that every script says which one it follows, they take turns and the channel can
learn which ones keep people watching."""

from __future__ import annotations

from dataclasses import dataclass

FREE = "libre"  # scripts that follow none, and those written before there was a list


@dataclass(frozen=True)
class Pattern:
    label: str  # Spanish, for the panel
    example: str  # Spanish, how such a hook sounds
    recipe: str  # English, for the author
    scenes: tuple[str, ...]  # beat kinds that suit it


PATTERNS: dict[str, Pattern] = {
    "inventar": Pattern(
        "inventarlo paso a paso",
        "Así inventas una base de datos sin querer",
        "The viewer invents the thing. Start with the most naive version, let it fail in a concrete"
        " way, add the one piece that solves it, and repeat. The last beat shows all the pieces"
        " together: that is the real thing.",
        ("scene", "layers"),
    ),
    "transformar": Pattern(
        "de una cosa a otra",
        "Cómo una línea de texto se convierte en un juego",
        "Follow one object from what it is at first to what it ends up being, without leaving it:"
        " each beat is one change it goes through.",
        ("scene", "timeline"),
    ),
    "contra_pronostico": Pattern(
        "gana el que parece peor",
        "Por qué el procesador más lento termina antes",
        "Set up a race that the viewer believes is already decided, show the opposite result, and"
        " only then explain the hidden reason with one everyday comparison.",
        ("versus", "chart"),
    ),
    "invisible": Pattern(
        "lo que pasa sin que lo veas",
        "No hay nada detrás de ti en este juego",
        "Start with something the viewer does every day, reveal what the system does behind it at"
        " that very moment, and close with a way to check it themselves.",
        ("zoom", "scene"),
    ),
    "imposible": Pattern(
        "no debería funcionar",
        "¿Cómo cabía un mundo entero en 32 KB?",
        "State the limit with its figure, show why the obvious way does not fit, and reveal the"
        " trick that made it fit.",
        ("chart", "scene"),
    ),
    "trucos": Pattern(
        "varios trucos contados",
        "3 trampas para que tu juego no se congele",
        "Say how many there are in the hook. One beat for each trick, from the simplest to the most"
        " surprising, and each one ends with what it saves.",
        ("scene", "versus"),
    ),
    "escala": Pattern(
        "algo enorme al mismo tiempo",
        "Cómo le llega el mismo video a un millón de personas",
        "One case first, then multiply it until the simple way breaks, then the piece that holds"
        " the load. The big number appears once, alone.",
        ("scene", "zoom"),
    ),
    "confusion": Pattern(
        "dos cosas que se confunden",
        "Cifrar no es lo mismo que codificar",
        "Name the two things people mix up, give each one its own object, put the same case through"
        " both and let the difference show. End with one sentence that tells them apart.",
        ("versus", "anatomy"),
    ),
    "literal": Pattern(
        "una frase imposible que es literal",
        "Este robot aprendió a caminar dentro de una computadora",
        "The hook is a sentence that sounds like a metaphor. The rest proves, step by step, that it"
        " is literally true.",
        ("scene", "cycle"),
    ),
    "decision": Pattern(
        "qué usar según tu tamaño",
        "Lo único que necesitas para tus primeros 100 usuarios",
        "Order the options by the size of the problem. For each size: what is enough and the sign"
        " that it is time to move on. Never the most powerful one by default.",
        ("timeline", "versus"),
    ),
    "por_dentro": Pattern(
        "el objeto por dentro",
        "Qué hay dentro de un chip de memoria",
        "Open one object and go through its parts in the order in which something passes through"
        " them. Close it again at the end, now that every part has a name.",
        ("anatomy", "layers", "zoom"),
    ),
}


def pattern_key(name: object) -> str | None:
    """The pattern called ``name``; None when there is no such one."""
    key = str(name).strip().lower().replace("-", "_").replace(" ", "_") if name else ""
    return key if key in PATTERNS else None


def label(key: str) -> str:
    return PATTERNS[key].label if key in PATTERNS else "sin un formato de la lista"


def catalog() -> str:
    """Every pattern, one line each, for an author."""
    return "\n".join(
        f'- `{key}` (a hook like "{p.example}"). {p.recipe} Suits: {", ".join(p.scenes)}.'
        for key, p in PATTERNS.items()
    )
