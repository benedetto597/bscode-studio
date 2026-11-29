"""Write examples into the local clone and publish them to the public examples repo."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath

from bscode_studio.examples.secrets_scan import scan_secrets
from bscode_studio.storyboard.schema import ExampleBlock


class ExamplePublishError(Exception):
    pass


def _tail(text: str, n: int = 800) -> str:
    return (text or "").strip()[-n:]


def write_example(ex: ExampleBlock, clone_dir: Path, year: int) -> Path:
    base = clone_dir / str(year)
    folder = base / ex.slug
    n = 2
    while folder.exists():
        folder = base / f"{ex.slug}-{n}"
        n += 1
    folder.mkdir(parents=True)
    root = folder.resolve()
    for f in ex.files:
        win, posix = PureWindowsPath(f.path), PurePosixPath(f.path)
        if win.drive or win.root or posix.is_absolute() or ".." in win.parts or ".." in posix.parts:
            raise ValueError(f"unsafe example path: {f.path!r}")
        target = (folder / f.path).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"unsafe example path: {f.path!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8")
    readme = (
        f"{ex.readme_en.rstrip()}\n\n## Resumen\n\n{ex.summary_es.strip()}\n\n"
        f"## Run\n\n```bash\n{ex.run_command}\n```\n"
    )
    (folder / "README.md").write_text(readme, encoding="utf-8")
    return folder


def _title(folder: Path) -> str:
    try:
        for line in (folder / "README.md").read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                return line[2:].strip()
    except OSError:
        pass
    return folder.name


def regenerate_index(clone_dir: Path) -> None:
    rows: list[tuple[int, float, str, str, str]] = []
    for year_dir in clone_dir.iterdir():
        if not (year_dir.is_dir() and year_dir.name.isdigit()):
            continue
        for folder in year_dir.iterdir():
            if folder.is_dir():
                rows.append(
                    (
                        int(year_dir.name),
                        folder.stat().st_mtime,
                        year_dir.name,
                        folder.name,
                        _title(folder),
                    )
                )
    rows.sort(key=lambda r: (r[0], r[1], r[3]), reverse=True)
    lines = [
        "# BSCode examples",
        "",
        "Small runnable examples that accompany BSCode videos. Newest first.",
        "",
        "| Year | Example | Title |",
        "| --- | --- | --- |",
    ]
    for _, _, year, slug, title in rows:
        lines.append(f"| {year} | [{slug}]({year}/{slug}) | {title} |")
    (clone_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


class ExamplesRepo:
    def __init__(
        self,
        clone_dir: Path,
        repo: str,
        author_name: str | None = None,
        author_email: str | None = None,
        runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        gitleaks: Path | None = None,
    ) -> None:
        self.clone_dir = Path(clone_dir)
        self.repo = repo
        self.author_name = author_name
        self.author_email = author_email
        self.runner = runner
        self.gitleaks = gitleaks

    def _run(self, argv: list[str]) -> subprocess.CompletedProcess:
        return self.runner(argv, capture_output=True, text=True, errors="replace")

    def _git(self, *args: str, identity: bool = False) -> subprocess.CompletedProcess:
        argv = ["git", "-C", str(self.clone_dir)]
        if identity:
            if self.author_name:
                argv += ["-c", f"user.name={self.author_name}"]
            if self.author_email:
                argv += ["-c", f"user.email={self.author_email}"]
        proc = self._run([*argv, *args])
        if proc.returncode != 0:
            raise ExamplePublishError(f"git {args[0]} failed: {_tail(proc.stderr or proc.stdout)}")
        return proc

    def ensure(self) -> None:
        if self._run(["gh", "repo", "view", self.repo]).returncode != 0:
            created = self._run(
                [
                    "gh",
                    "repo",
                    "create",
                    self.repo,
                    "--public",
                    "--license",
                    "mit",
                    "--description",
                    "Runnable examples from BSCode videos",
                ]
            )
            if created.returncode != 0:
                raise ExamplePublishError(f"gh repo create failed: {_tail(created.stderr)}")
        if not (self.clone_dir / ".git").exists():
            self.clone_dir.parent.mkdir(parents=True, exist_ok=True)
            cloned = self._run(["gh", "repo", "clone", self.repo, str(self.clone_dir)])
            if cloned.returncode != 0:
                raise ExamplePublishError(f"gh repo clone failed: {_tail(cloned.stderr)}")
        if self.author_name:
            self._git("config", "user.name", self.author_name)
        if self.author_email:
            self._git("config", "user.email", self.author_email)
        self.reset_to_upstream()

    def reset_to_upstream(self) -> None:
        """The clone is app-owned: discard any local leftovers and match upstream."""
        self._git("fetch")
        self._git("reset", "--hard", "@{u}")
        self._git("clean", "-fd")

    def publish(self, folder: Path, message: str) -> tuple[str, str]:
        hits = scan_secrets(folder, self.gitleaks)
        if hits:
            raise ExamplePublishError("secret scan failed: " + "; ".join(hits))
        rel = folder.resolve().relative_to(self.clone_dir.resolve()).as_posix()
        try:
            self._git("pull", "--rebase", "--autostash")
            regenerate_index(self.clone_dir)
            self._git("add", rel, "README.md")
            self._git("commit", "-m", message, identity=True)
            sha = self._git("rev-parse", "HEAD").stdout.strip()
            self._git("push", "origin", "HEAD")
        except Exception as exc:
            try:
                self.reset_to_upstream()
            except ExamplePublishError:
                pass
            if isinstance(exc, ExamplePublishError):
                raise
            raise ExamplePublishError(str(exc)) from exc
        return sha, f"https://github.com/{self.repo}/tree/main/{rel}"
