"""Names of the drawn pieces (``render/html/templates/art``) an author may ask for."""

from __future__ import annotations

PIECES = (
    # machines
    "cpu", "gpu", "ram", "disk", "battery", "server", "laptop", "phone",
    # data
    "database", "table", "file", "folder", "queue", "cache", "tree", "stack",
    # network and delivery
    "cloud", "globe", "plug", "package", "container",
    # who
    "user", "users", "bot", "hacker", "bug",
    # security
    "key", "lock", "unlock", "shield",
    # ideas
    "gear", "clock", "hourglass", "gauge", "scale", "magnifier", "lightning", "flame", "coin",
    "trash", "warning", "rocket", "bulb", "calendar", "book",
    # software
    "browser", "terminal", "code", "mail", "chat", "funnel", "branch", "chain", "neural",
)  # fmt: skip

# Pieces with something inside that can fill up or empty.
FILLABLE = ("ram", "disk", "battery", "server", "database", "queue", "cache", "stack", "gauge")

# What authors tend to write instead.
ALIASES = {
    "ai": "neural",
    "alert-triangle": "warning",
    "api": "plug",
    "app": "laptop",
    "box": "package",
    "brain": "neural",
    "chip": "cpu",
    "computer": "laptop",
    "docker": "container",
    "document": "file",
    "git": "branch",
    "git-branch": "branch",
    "internet": "globe",
    "layers": "stack",
    "link": "chain",
    "list": "table",
    "memory": "ram",
    "message": "chat",
    "model": "neural",
    "money": "coin",
    "network": "globe",
    "robot": "bot",
    "search": "magnifier",
    "settings": "gear",
    "web": "browser",
    "website": "browser",
    "zap": "lightning",
}


def piece(name: str | None) -> str | None:
    """The piece called ``name``, following aliases; None when there is no such drawing."""
    if name is None:
        return None
    key = name.strip().lower().replace("_", "-")
    key = ALIASES.get(key, key)
    return key if key in PIECES else None
