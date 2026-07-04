"""Tests for repo-root .env loading."""

from __future__ import annotations

import os

from j2py import dotenv


def test_load_repo_dotenv_populates_unset_variables(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("J2PY_DOTENV_PROBE", raising=False)
    dotenv._LOADED = False
    (tmp_path / ".env").write_text(
        "J2PY_DOTENV_PROBE=from-file\nEXISTING=from-file\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("EXISTING", "from-shell")

    dotenv.load_repo_dotenv(repo_root=tmp_path)

    assert os.environ["J2PY_DOTENV_PROBE"] == "from-file"
    assert os.environ["EXISTING"] == "from-shell"
    dotenv._LOADED = False


def test_load_repo_dotenv_falls_back_to_j2py_corpus_root(tmp_path, monkeypatch) -> None:
    checkout = tmp_path / "worktree"
    main = tmp_path / "main"
    checkout.mkdir()
    main.mkdir()
    (main / ".env").write_text("J2PY_DOTENV_PROBE=from-main\n", encoding="utf-8")
    monkeypatch.delenv("J2PY_DOTENV_PROBE", raising=False)
    monkeypatch.setenv("J2PY_CORPUS_ROOT", str(main))
    dotenv._LOADED = False

    dotenv.load_repo_dotenv(repo_root=checkout)

    assert os.environ["J2PY_DOTENV_PROBE"] == "from-main"
    dotenv._LOADED = False


def test_load_repo_dotenv_supported_syntax_subset(tmp_path, monkeypatch) -> None:
    dotenv._LOADED = False
    for key in [
        "COMMENTED",
        "EXPORTED",
        "SINGLE_QUOTED",
        "DOUBLE_QUOTED",
        "CRLF_VALUE",
    ]:
        monkeypatch.delenv(key, raising=False)
    (tmp_path / ".env").write_bytes(
        b"\r\n".join(
            [
                b"# comment",
                b"COMMENTED=kept",
                b"export EXPORTED=from-export",
                b"SINGLE_QUOTED='single value'",
                b'DOUBLE_QUOTED="double value"',
                b"CRLF_VALUE=windows",
            ]
        )
        + b"\r\n",
    )

    dotenv.load_repo_dotenv(repo_root=tmp_path)

    assert os.environ["COMMENTED"] == "kept"
    assert os.environ["EXPORTED"] == "from-export"
    assert os.environ["SINGLE_QUOTED"] == "single value"
    assert os.environ["DOUBLE_QUOTED"] == "double value"
    assert os.environ["CRLF_VALUE"] == "windows"
    dotenv._LOADED = False
