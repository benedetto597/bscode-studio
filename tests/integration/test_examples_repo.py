from __future__ import annotations

import subprocess

import pytest

from bscode_studio.examples.repo import ExamplePublishError, ExamplesRepo, write_example
from bscode_studio.storyboard.schema import ExampleBlock, ExampleFile


def _git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


class FakeRunner:
    """Real git, fake gh. Never touches the network."""

    def __init__(self, view_rc=0):
        self.gh_calls: list[list[str]] = []
        self.view_rc = view_rc

    def __call__(self, argv, **kw):
        if argv[0] == "gh":
            self.gh_calls.append(list(argv))
            rc = self.view_rc if argv[1:3] == ["repo", "view"] else 0
            return subprocess.CompletedProcess(argv, rc, "", "")
        return subprocess.run(argv, **kw)


@pytest.fixture
def origin(tmp_path):
    bare = tmp_path / "origin.git"
    _git("init", "--bare", "-b", "main", str(bare))
    seed = tmp_path / "seed"
    _git("clone", str(bare), str(seed))
    (seed / "LICENSE").write_text("MIT")
    _git("add", "LICENSE", cwd=seed)
    _git("-c", "user.name=s", "-c", "user.email=s@x.test", "commit", "-m", "init", cwd=seed)
    _git("push", "origin", "HEAD:main", cwd=seed)
    return bare


def _example(code="print('ok')"):
    return ExampleBlock(
        slug="demo-one",
        language="python",
        files=[ExampleFile(path="main.py", content=code)],
        readme_en="# Demo\n\nHi.",
        summary_es="Resumen.",
        run_command="python main.py",
    )


def _repo(tmp_path, origin, runner):
    clone = tmp_path / "clone"
    _git("clone", str(origin), str(clone))
    repo = ExamplesRepo(
        clone, "owner/examples", "Test Author", "test@users.noreply.test", runner=runner
    )
    return repo, clone


def test_publish_commits_with_identity_and_pushes(tmp_path, origin):
    repo, clone = _repo(tmp_path, origin, FakeRunner())
    folder = write_example(_example(), clone, 2026)
    sha, url = repo.publish(folder, "feat: demo-one")
    assert url == "https://github.com/owner/examples/tree/main/2026/demo-one"
    assert _git("rev-parse", "main", cwd=origin).stdout.strip() == sha
    author = _git("log", "-1", "--format=%an <%ae>", cwd=origin).stdout.strip()
    assert author == "Test Author <test@users.noreply.test>"
    assert _git("show", "main:2026/demo-one/main.py", cwd=origin).stdout == "print('ok')"


def test_publish_push_failure(tmp_path, origin):
    repo, clone = _repo(tmp_path, origin, FakeRunner())
    folder = write_example(_example(), clone, 2026)
    _git("remote", "set-url", "origin", str(tmp_path / "missing.git"), cwd=clone)
    with pytest.raises(ExamplePublishError):
        repo.publish(folder, "x")


def test_publish_secret_blocks_before_commit(tmp_path, origin):
    repo, clone = _repo(tmp_path, origin, FakeRunner())
    folder = write_example(_example("k = '" + "AKIA" + "B" * 16 + "'"), clone, 2026)
    before = _git("rev-parse", "HEAD", cwd=clone).stdout
    with pytest.raises(ExamplePublishError, match="main.py"):
        repo.publish(folder, "x")
    assert _git("rev-parse", "HEAD", cwd=clone).stdout == before


def test_ensure_creates_when_missing_and_clones(tmp_path, origin):
    runner = FakeRunner(view_rc=1)
    clone = tmp_path / "newclone"

    def runner2(argv, **kw):
        if argv[:3] == ["gh", "repo", "clone"]:
            runner.gh_calls.append(list(argv))
            _git("clone", str(origin), str(clone))
            return subprocess.CompletedProcess(argv, 0, "", "")
        return runner(argv, **kw)

    ExamplesRepo(clone, "owner/examples", "A", "a@x.test", runner=runner2).ensure()
    kinds = [c[1:3] for c in runner.gh_calls]
    assert ["repo", "create"] in kinds and ["repo", "clone"] in kinds
    create = next(c for c in runner.gh_calls if c[1:3] == ["repo", "create"])
    assert "--public" in create and "--license" in create
    assert _git("config", "user.name", cwd=clone).stdout.strip() == "A"


def test_failed_push_is_recoverable_and_does_not_poison_other_drafts(tmp_path, origin):
    marker = (tmp_path / "rejected-once").as_posix()
    hook = origin / "hooks" / "pre-receive"
    script = [
        "#!/bin/sh",
        f'if [ ! -f "{marker}" ]; then touch "{marker}"; echo no >&2; exit 1; fi',
        "",
    ]
    hook.write_text("\n".join(script))
    hook.chmod(0o755)
    repo, clone = _repo(tmp_path, origin, FakeRunner())

    folder = write_example(_example(), clone, 2026)
    with pytest.raises(ExamplePublishError):
        repo.publish(folder, "add demo-one")
    # the failed commit is rolled back to upstream, nothing local is left behind
    assert (
        _git("rev-parse", "HEAD", cwd=clone).stdout == _git("rev-parse", "@{u}", cwd=clone).stdout
    )
    assert _git("status", "--porcelain", cwd=clone).stdout.strip() == ""

    repo.reset_to_upstream()
    folder = write_example(_example(), clone, 2026)
    sha, _ = repo.publish(folder, "add demo-one")
    assert _git("rev-parse", "main", cwd=origin).stdout.strip() == sha

    other = _example().model_copy(update={"slug": "demo-two"})
    repo.reset_to_upstream()
    sha2, _ = repo.publish(write_example(other, clone, 2026), "add demo-two")
    assert _git("rev-parse", "main", cwd=origin).stdout.strip() == sha2


def test_scan_ignores_directory_gitleaks_and_survives_oserror(tmp_path):
    from pathlib import Path

    from bscode_studio.examples.secrets_scan import scan_secrets

    (tmp_path / "a.py").write_text("print(1)")
    assert scan_secrets(tmp_path, Path(".")) == []  # a directory is not a binary
    fake = tmp_path / "gitleaks.exe"
    fake.write_text("not an executable")
    fake.chmod(0o644)
    assert scan_secrets(tmp_path, fake) == []  # OSError -> warning, not a block
