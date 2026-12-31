"""Traits of a Short read from its storyboard: a fixed word list and simple rules, no LLM.

The same storyboard always gives the same traits, so results can be compared over time.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime

from bscode_studio.storyboard.patterns import FREE, PATTERNS, label
from bscode_studio.storyboard.schema import Storyboard, count_words
from bscode_studio.visuals.spec import Engine
from bscode_studio.visuals.styles import keys, name_of

OTHER = "otros"

# Words are written without accents and in lower case; ``*sort`` matches any word ending in it.
# The order matters: a tie between two topics goes to the first one.
TOPICS: dict[str, tuple[str, ...]] = {
    "ia": (
        "ia", "ai", "inteligencia artificial", "artificial intelligence", "inteligenciaartificial",
        "llm", "llms", "claude", "claudecode", "chatgpt", "gpt", "gemini", "codex", "copilot",
        "agente", "agentes", "agent", "agents", "agentic", "rag", "graphrag", "token", "tokens",
        "transformer", "transformers", "modelo de lenguaje", "modelos de lenguaje",
        "machine learning", "deep learning", "red neuronal", "redes neuronales", "skill", "skills",
        "prompt", "prompts", "embedding", "embeddings", "mcp", "computer vision",
        "vision por computadora", "vision por computador", "vision artificial",
    ),
    "algoritmos": (
        "algoritmo", "algoritmos", "algorithm", "algorithms", "*sort", "*sorting", "sorted",
        "insertion", "heap",
        "ordenar", "ordena", "ordenamiento", "busqueda", "busqueda binaria", "grafo", "grafos",
        "arbol", "arboles", "lista enlazada", "listas enlazadas", "pila", "recursion",
        "recursividad", "estructura de datos", "estructuras de datos", "big o", "two pointers",
    ),
    "datos": (
        "sql", "base de datos", "bases de datos", "database", "databases", "postgres",
        "postgresql", "mysql", "sqlite", "etl", "pandas", "kafka", "spark", "airflow", "join",
        "joins", "indice", "indices", "dataset", "datasets", "data engineering",
        "ingenieria de datos", "power bi",
    ),
    "lenguajes": (
        "python", "javascript", "typescript", "rust", "java", "golang", "kotlin", "compilador",
        "compiladores", "compiler", "tipos estaticos", "tipado", "lenguaje de programacion",
        "lenguajes de programacion", "programming language", "programming languages",
    ),
    "hardware": (
        "gpu", "gpus", "cpu", "cpus", "nvidia", "arduino", "raspberry", "raspberry pi", "dlss",
        "ray tracing", "tarjeta grafica", "tarjetas graficas", "chip", "chips", "procesador",
        "procesadores", "zgx", "electronica", "electronics", "memoria ram", "transistor",
    ),
    "juegos": (
        "minecraft", "enderman", "roblox", "videojuego", "videojuegos", "juego", "juegos", "game",
        "games", "gamer", "gamers", "gaming", "unity", "godot", "unreal",
    ),
    "web": (
        "api", "apis", "http", "https", "css", "html", "react", "navegador", "browser", "frontend",
        "backend", "web", "webs", "websocket", "dns", "url",
    ),
    "seguridad": (
        "ciberseguridad", "cybersecurity", "contrasena", "contrasenas", "password", "passwords",
        "hacker", "hackers", "hackeo", "cifrado", "encryption", "bitcoin", "blockchain",
        "criptografia", "phishing", "hash",
    ),
    "herramientas": (
        "git", "github", "docker", "kubernetes", "linux", "bash", "terminal", "vscode", "nube",
        "cloud", "aws", "azure", "devops",
    ),
    "fundamentos": (
        "programa", "programas", "programar", "programacion", "programming", "programador",
        "programadores", "codigo", "code", "coding", "variable", "variables", "ciclo", "ciclos",
        "bucle", "bucles", "funcion", "funciones", "informatica", "computadora", "computadoras",
        "software", "debug", "debugging",
    ),
    OTHER: (),
}  # fmt: skip

TOPIC_LABELS: dict[str, str] = {
    "ia": "inteligencia artificial",
    "algoritmos": "algoritmos",
    "datos": "datos y SQL",
    "lenguajes": "lenguajes de programación",
    "hardware": "hardware",
    "juegos": "videojuegos",
    "web": "web",
    "seguridad": "seguridad",
    "herramientas": "herramientas",
    "fundamentos": "fundamentos de programación",
    OTHER: "otros temas",
}

SHORT_HOOK_WORDS = 6
SHORT_SCRIPT_WORDS, MEDIUM_SCRIPT_WORDS = 88, 100
NEW_STYLE_KINDS = frozenset(
    {
        "keyword",
        "stat",
        "compare",
        "list",
        "terminal",
        "scene",
        "chart",
        "timeline",
        "versus",
        "anatomy",
        "cycle",
        "layers",
        "zoom",
    }
)

VALUES: dict[str, tuple[str, ...]] = {
    "tema": tuple(TOPICS),
    "gancho": ("como", "por_que", "pregunta", "afirmacion"),
    "largo_gancho": ("corto", "largo"),
    "segunda_escena": (
        "concept_flow",
        "code_reveal",
        "array_steps",
        "terminal",
        "keyword",
        "stat",
        "compare",
        "list",
        "scene",
        "chart",
        "timeline",
        "versus",
        "anatomy",
        "cycle",
        "layers",
        "zoom",
        "custom",
    ),
    "guion": ("corto", "medio", "largo"),
    "patron": (*PATTERNS, FREE),
    "estilo": ("cajas", "movimiento"),
    "acabado": ("catalogo", *keys(Engine.claude), *keys(Engine.gemini)),
    "clip": ("sin_clip", *keys(Engine.huggingface)),
    "franja": ("noche", "manana", "tarde"),
}

TRAIT_LABELS: dict[str, str] = {
    "tema": "Tema",
    "gancho": "Gancho",
    "largo_gancho": "Largo del gancho",
    "segunda_escena": "Segunda escena",
    "guion": "Largo del guion",
    "patron": "Formato",
    "estilo": "Estilo visual",
    "acabado": "Estilo de las escenas",
    "clip": "Clips",
    "franja": "Hora de publicación",
}

_SPANISH: dict[tuple[str, str], str] = {
    **{("tema", topic): f"tema: {label}" for topic, label in TOPIC_LABELS.items()},
    ("gancho", "como"): "gancho que empieza con «¿Cómo…?»",
    ("gancho", "por_que"): "gancho que empieza con «¿Por qué…?»",
    ("gancho", "pregunta"): "gancho con otro tipo de pregunta",
    ("gancho", "afirmacion"): "gancho que afirma algo, sin pregunta",
    ("largo_gancho", "corto"): "gancho corto (hasta 6 palabras)",
    ("largo_gancho", "largo"): "gancho largo (7 palabras o más)",
    ("segunda_escena", "concept_flow"): "segunda escena con cajas y flechas",
    ("segunda_escena", "code_reveal"): "segunda escena con código",
    ("segunda_escena", "array_steps"): "segunda escena con números que se mueven",
    ("segunda_escena", "terminal"): "segunda escena con una terminal",
    ("segunda_escena", "keyword"): "segunda escena con una palabra gigante",
    ("segunda_escena", "stat"): "segunda escena con cifras",
    ("segunda_escena", "compare"): "segunda escena con una comparación",
    ("segunda_escena", "list"): "segunda escena con una lista",
    ("segunda_escena", "scene"): "segunda escena con dibujos en un diagrama",
    ("segunda_escena", "chart"): "segunda escena con una gráfica",
    ("segunda_escena", "timeline"): "segunda escena con una línea de tiempo",
    ("segunda_escena", "versus"): "segunda escena con dos dibujos enfrentados",
    ("segunda_escena", "anatomy"): "segunda escena con un dibujo y sus partes",
    ("segunda_escena", "cycle"): "segunda escena con un ciclo que gira",
    ("segunda_escena", "layers"): "segunda escena con capas que se separan",
    ("segunda_escena", "zoom"): "segunda escena que se acerca hasta lo más pequeño",
    ("segunda_escena", "custom"): "segunda escena con una animación propia",
    ("guion", "corto"): "guion corto (hasta 88 palabras)",
    ("guion", "medio"): "guion medio (de 89 a 100 palabras)",
    ("guion", "largo"): "guion largo (más de 100 palabras)",
    ("estilo", "cajas"): "estilo visual anterior",
    ("estilo", "movimiento"): "estilo visual nuevo",
    ("franja", "noche"): "publicado de noche (20:00 a 4:59)",
    ("franja", "manana"): "publicado por la mañana (5:00 a 12:59)",
    ("franja", "tarde"): "publicado por la tarde (13:00 a 19:59)",
}

_ENGLISH: dict[tuple[str, str], str] = {
    ("gancho", "como"): 'a hook that starts with "¿Cómo…?"',
    ("gancho", "por_que"): 'a hook that starts with "¿Por qué…?"',
    ("gancho", "pregunta"): "a hook that is another kind of question",
    ("gancho", "afirmacion"): "a hook that states something, with no question",
    ("largo_gancho", "corto"): "a hook of at most 6 words",
    ("largo_gancho", "largo"): "a hook of 7 words or more",
    ("guion", "corto"): "a narration of at most 88 words",
    ("guion", "medio"): "a narration of 89 to 100 words",
    ("guion", "largo"): "a narration of more than 100 words",
    ("estilo", "cajas"): "the old visual style",
    ("estilo", "movimiento"): "the new visual style",
    ("franja", "noche"): "publishing at night",
    ("franja", "manana"): "publishing in the morning",
    ("franja", "tarde"): "publishing in the afternoon",
}


def _plain(text: str) -> str:
    """Lower case, no accents, punctuation as spaces, one space on each side."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    letters = "".join(c for c in decomposed if not unicodedata.combining(c))
    return f" {' '.join(re.findall(r'[a-z0-9]+', letters))} "


def _hits(plain: str, terms: Iterable[str]) -> int:
    words = plain.split()
    return sum(
        sum(w.endswith(term[1:]) for w in words)
        if term.startswith("*")
        else plain.count(f" {term} ")
        for term in terms
    )


def _best_topic(text: str) -> str | None:
    plain = _plain(text)
    counts = {topic: _hits(plain, terms) for topic, terms in TOPICS.items()}
    best = max(counts, key=lambda topic: counts[topic])  # max keeps the first of a tie
    return best if counts[best] else None


def topic_of(title: str, keywords: Iterable[str] = ()) -> str:
    """Topic named in the title; the keywords only decide when the title names none."""
    return _best_topic(title) or _best_topic(" . ".join(keywords)) or OTHER


def hook_of(text: str) -> str:
    if "?" not in text:
        return "afirmacion"
    plain = _plain(text)
    if plain.startswith(" como "):
        return "como"
    return "por_que" if plain.startswith(" por que ") else "pregunta"


def slot_of(local: datetime) -> str:
    """Part of the day of a publishing time that is already in local time."""
    if 5 <= local.hour < 13:
        return "manana"
    return "tarde" if 13 <= local.hour < 20 else "noche"


def _script_length(words: int) -> str:
    if words <= SHORT_SCRIPT_WORDS:
        return "corto"
    return "medio" if words <= MEDIUM_SCRIPT_WORDS else "largo"


def traits_of(sb: Storyboard, scenes: str = "", clips: str = "") -> dict[str, str]:
    """Every trait of the script; the publishing time is not known until it is live."""
    new_style = any(b.section or b.kind in NEW_STYLE_KINDS for b in sb.beats)
    return {
        "tema": topic_of(sb.title_es, sb.keywords),
        "gancho": hook_of(sb.hook_es),
        "largo_gancho": "corto" if count_words(sb.hook_es) <= SHORT_HOOK_WORDS else "largo",
        "segunda_escena": sb.beats[1].kind,
        "guion": _script_length(sum(count_words(b.narration_es) for b in sb.beats)),
        "patron": sb.pattern or FREE,
        "estilo": "movimiento" if new_style else "cajas",
        "acabado": scenes or "catalogo",
        "clip": clips or "sin_clip",
    }


def describe(trait: str, value: str) -> str:
    """Short Spanish phrase for the panel."""
    if trait == "patron":
        return f"formato: {label(value)}"
    if trait == "acabado":
        if value == "catalogo":
            return "escenas con los dibujos del catálogo"
        return f"escenas en estilo {name_of(value) or value.replace('_', ' ')}"
    if trait == "clip":
        if value == "sin_clip":
            return "sin clips de IA"
        return f"clips de estilo {name_of(value) or value.replace('_', ' ')}"
    return _SPANISH.get((trait, value), value.replace("_", " "))


def describe_en(trait: str, value: str) -> str:
    """The same for the script author, naming the beat kind as the schema does."""
    if trait == "segunda_escena":
        return f"a second scene of kind `{value}`"
    if trait == "patron":
        return "no pattern of the list" if value == FREE else f"the pattern `{value}`"
    if trait == "tema":
        return f"the topic {TOPIC_LABELS.get(value, value)}"
    if trait == "acabado":
        return (
            "scenes with the drawings of the catalogue"
            if value == "catalogo"
            else f"scenes in the style `{value}`"
        )
    if trait == "clip":
        return "no AI clips" if value == "sin_clip" else f"AI clips of the style `{value}`"
    return _ENGLISH.get((trait, value), value.replace("_", " "))
