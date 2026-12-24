from __future__ import annotations

import time
from pathlib import Path

from bscode_studio.domain.enums import ExampleValidation as V
from bscode_studio.examples.repo import regenerate_index, write_example
from bscode_studio.examples.secrets_scan import scan_secrets
from bscode_studio.examples.validate import validate_example
from bscode_studio.storyboard.schema import ExampleBlock, ExampleFile


def _ex(
    code="print('ok')", language="python", run="python main.py", path="main.py", slug="demo-one"
):
    return ExampleBlock(
        slug=slug,
        language=language,
        files=[ExampleFile(path=path, content=code)],
        readme_en="# Demo\n\nHello.",
        summary_es="Resumen.",
        run_command=run,
    )


def test_python_passes():
    status, log = validate_example(_ex())
    assert status == V.passed
    assert "ok" in log


def test_python_example_may_import_its_own_modules():
    ex = _ex("from blink import LED\nprint('pin', LED)")
    ex.files.append(ExampleFile(path="blink.py", content="LED = 13\n"))
    ex.files.append(ExampleFile(path="blink/blink.ino", content="const int LED = 13;\n"))
    status, log = validate_example(ex)
    assert (status, log.strip()) == (V.passed, "pin 13")


def test_python_runs_away_from_the_user_environment(monkeypatch, tmp_path):
    (tmp_path / "leaked.py").write_text("", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    flags = "import site, sys\nprint(site.ENABLE_USER_SITE, sys.flags.ignore_environment)\n"
    status, log = validate_example(_ex(flags + "import leaked"))
    assert status == V.failed and "False 1" in log
    assert "No module named 'leaked'" in log


def test_python_failure_has_stderr():
    status, log = validate_example(_ex("import sys\nsys.stderr.write('boom')\nraise SystemExit(1)"))
    assert status == V.failed
    assert "boom" in log


def test_python_timeout():
    t = time.monotonic()
    status, log = validate_example(_ex("while True: pass"))
    assert status == V.failed
    assert "timeout" in log.lower()
    assert time.monotonic() - t < 35


def test_sql_pass_and_fail():
    ok = _ex(
        "CREATE TABLE t(a); INSERT INTO t VALUES (1); SELECT * FROM t;",
        "sql",
        "sqlite3 q.sql",
        "q.sql",
    )
    assert validate_example(ok)[0] == V.passed
    bad = _ex("SELEKT nonsense;", "sql", "sqlite3 q.sql", "q.sql")
    assert validate_example(bad)[0] == V.failed


def test_other_unverified():
    assert validate_example(_ex(language="other", run="make"))[0] == V.unverified


def test_unsupported_run_command():
    status, log = validate_example(_ex(run="node main.js"))
    assert status == V.failed
    assert "unsupported run command" in log


def test_entry_must_be_example_file():
    status, _ = validate_example(_ex(run="python ../evil.py"))
    assert status == V.failed


def test_env_is_scrubbed(monkeypatch):
    monkeypatch.setenv("SOME_API_TOKEN", "zzz")
    code = "import os\nprint('LEAK' if 'SOME_API_TOKEN' in os.environ else 'clean')"
    status, log = validate_example(_ex(code))
    assert status == V.passed and "clean" in log


def test_write_example_layout_and_collision(tmp_path: Path):
    ex = _ex()
    a = write_example(ex, tmp_path, 2026)
    assert a == tmp_path / "2026" / "demo-one"
    assert (a / "main.py").read_text() == "print('ok')"
    readme = (a / "README.md").read_text()
    assert "## Resumen" in readme and "Resumen." in readme and "python main.py" in readme
    b = write_example(ex, tmp_path, 2026)
    c = write_example(ex, tmp_path, 2026)
    assert b.name == "demo-one-2" and c.name == "demo-one-3"


def test_regenerate_index_newest_first(tmp_path: Path):
    write_example(_ex(slug="old-one"), tmp_path, 2025)
    write_example(_ex(slug="new-one"), tmp_path, 2026)
    regenerate_index(tmp_path)
    text = (tmp_path / "README.md").read_text()
    assert text.index("new-one") < text.index("old-one")
    assert "2026/new-one" in text and "Demo" in text


def test_scan_flags_secrets(tmp_path: Path):
    (tmp_path / "a.py").write_text("k = '" + "AKIA" + "A" * 16 + "'")
    (tmp_path / "b.pem").write_text("-----BEGIN " + "PRIVATE KEY-----\nxx")
    (tmp_path / "c.py").write_text("print('hello')")
    hits = scan_secrets(tmp_path, None)
    joined = "\n".join(hits)
    assert "a.py" in joined and "b.pem" in joined and "c.py" not in joined
    assert "AAAAAAAA" not in joined


def test_scan_clean(tmp_path: Path):
    (tmp_path / "c.py").write_text("print('hello')")
    assert scan_secrets(tmp_path, None) == []


def test_scan_credential_pattern_is_narrow(tmp_path: Path):
    (tmp_path / "ok.py").write_text("token = next(it)\npassword = input()\n")
    assert scan_secrets(tmp_path, None) == []
    (tmp_path / "bad.py").write_text('api_key = "fake-key-abcdefgh123"\n')
    hits = scan_secrets(tmp_path, None)
    assert len(hits) == 1 and "bad.py" in hits[0]
