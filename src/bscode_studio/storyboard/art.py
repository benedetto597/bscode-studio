"""Names of the drawn pieces (``render/html/templates/art``) an author may ask for."""

from __future__ import annotations

# By theme: an author looks for the drawing of an idea, not for a name in a long list.
GROUPS: dict[str, tuple[str, ...]] = {
    "computers": (
        "cpu", "gpu", "ram", "disk", "server", "laptop", "desktop", "monitor", "phone", "tablet",
        "watch", "tv", "battery", "plug", "power-button", "keyboard", "printer", "usb", "sd-card",
        "motherboard", "transistor", "circuit", "wafer", "chip-face", "fan", "heatsink",
        "thermometer", "camera", "microphone", "speaker", "headphones", "drone", "vr-headset",
    ),
    "data": (
        "database", "table", "dataset", "file", "folder", "queue", "cache", "stack", "tree",
        "graph", "heap", "grid", "index", "bars", "pie", "tank", "shelf", "library", "notebook",
        "clipboard", "layers3",
    ),
    "networks": (
        "globe", "cloud", "router", "antenna", "satellite", "cable", "wifi", "signal",
        "switchboard", "bridge", "pipe", "tap", "mailbox", "mail", "chat", "megaphone",
    ),
    "delivery": (
        "package", "container", "conveyor", "crane", "truck", "warehouse", "cart", "gift",
        "rocket",
    ),
    "AI": (
        "neural", "brain", "bot", "robot-arm", "token", "prompt", "wand", "eye", "chain",
    ),
    "code": (
        "code", "terminal", "browser", "window-error", "cursor", "function", "variable", "loop",
        "branch", "merge", "script", "bug", "puzzle", "recipe", "blueprint", "gear", "wrench",
        "toolbox", "test-tube", "funnel",
    ),
    "security": (
        "lock", "unlock", "key", "shield", "fingerprint", "mask", "hacker", "wall", "door",
        "virus", "alarm", "siren", "bomb", "warning", "trash",
    ),
    "videogames": (
        "gamepad", "joystick", "console", "cartridge", "arcade", "dice", "sword", "heart",
        "ghost", "trophy", "medal", "crown", "map", "flag", "target",
    ),
    "digital art": (
        "palette", "brush", "pencil", "easel", "frame", "cube", "mesh", "pixels", "curve", "film",
        "clapper", "music", "lens", "magnet",
    ),
    "time and money": (
        "clock", "hourglass", "stopwatch", "calendar", "gauge", "scale", "coin", "cash", "card",
        "wallet", "bank",
    ),
    "places": (
        "house", "store", "building", "factory", "city", "road", "traffic-light", "signpost",
        "car", "balloon", "ladder", "mountain", "iceberg",
    ),
    "science": (
        "atom", "dna", "flask", "microscope", "telescope", "magnifier", "planet", "moon", "sun",
        "star", "astronaut",
    ),
    "life": (
        "user", "users", "crowd", "hand", "bulb", "lightning", "flame", "book", "compass",
        "plant", "leaf", "drop", "wave", "snail", "rabbit", "cat", "duck", "coffee", "pizza",
    ),
}  # fmt: skip
PIECES = tuple(name for names in GROUPS.values() for name in names)

# Pieces with something inside that can fill up or empty.
FILLABLE = (
    "ram", "disk", "battery", "server", "database", "queue", "cache", "stack", "gauge", "tank",
    "thermometer", "wifi", "signal",
)  # fmt: skip

# What authors tend to write instead. Saved scripts use them too: none may change its drawing.
ALIASES = {
    "3d": "cube",
    "ai": "neural",
    "alert-triangle": "warning",
    "api": "plug",
    "app": "laptop",
    "art": "palette",
    "audio": "speaker",
    "barcode": "index",
    "bell": "alarm",
    "box": "package",
    "chart": "bars",
    "chip": "cpu",
    "computer": "laptop",
    "controller": "gamepad",
    "credit-card": "card",
    "docker": "container",
    "document": "file",
    "filter": "funnel",
    "fire": "flame",
    "firewall": "wall",
    "game": "gamepad",
    "git": "branch",
    "git-branch": "branch",
    "image": "frame",
    "internet": "globe",
    "layers": "stack",
    "link": "chain",
    "list": "table",
    "load-balancer": "switchboard",
    "malware": "virus",
    "map-pin": "map",
    "memory": "ram",
    "message": "chat",
    "model": "neural",
    "money": "coin",
    "network": "globe",
    "notification": "alarm",
    "paint": "palette",
    "password": "key",
    "pc": "desktop",
    "people": "crowd",
    "picture": "frame",
    "robot": "bot",
    "screen": "monitor",
    "search": "magnifier",
    "settings": "gear",
    "shop": "store",
    "sound": "speaker",
    "speed": "gauge",
    "sprite": "pixels",
    "temperature": "thermometer",
    "test": "test-tube",
    "time": "clock",
    "timer": "stopwatch",
    "tools": "toolbox",
    "video": "film",
    "vr": "vr-headset",
    "water": "drop",
    "web": "browser",
    "website": "browser",
    "world": "planet",
    "zap": "lightning",
}


def piece(name: str | None) -> str | None:
    """The piece called ``name``, following aliases; None when there is no such drawing."""
    if name is None:
        return None
    key = name.strip().lower().replace("_", "-").replace(" ", "-")
    key = ALIASES.get(key, key)
    return key if key in PIECES else None


def catalog() -> str:
    """The pieces by theme, one line each, for an author."""
    return "\n".join(f"     {theme}: {', '.join(names)}." for theme, names in GROUPS.items())
