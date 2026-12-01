from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from muster.config import Settings
from muster.connector_store import SecretError, ensure_dev_secret_key


@pytest.mark.parametrize("env_name", ["dev", "local"])
def test_dev_secret_key_generates_persists_and_never_logs_key(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, env_name: str,
) -> None:
    key_file = tmp_path / ".muster_secret_key"
    cfg = Settings(env=env_name, secret_key="")

    with caplog.at_level(logging.INFO, logger="muster.connector_store"):
        changed = ensure_dev_secret_key(cfg, key_file)

    assert changed is True
    assert key_file.exists()
    persisted = key_file.read_text(encoding="utf-8").strip()
    assert cfg.secret_key == persisted
    Fernet(cfg.secret_key.encode())
    assert str(key_file) in caplog.text
    assert persisted not in caplog.text


def test_dev_secret_key_reloads_existing_key(tmp_path: Path) -> None:
    key_file = tmp_path / ".muster_secret_key"
    first = Settings(env="dev", secret_key="")
    assert ensure_dev_secret_key(first, key_file) is True

    second = Settings(env="dev", secret_key="")
    assert ensure_dev_secret_key(second, key_file) is True
    assert second.secret_key == first.secret_key


def test_explicit_secret_key_takes_precedence(tmp_path: Path) -> None:
    key_file = tmp_path / ".muster_secret_key"
    explicit = Fernet.generate_key().decode()
    cfg = Settings(env="dev", secret_key=explicit)

    assert ensure_dev_secret_key(cfg, key_file) is False
    assert cfg.secret_key == explicit
    assert not key_file.exists()


@pytest.mark.parametrize("env_name", ["production", "staging"])
def test_non_dev_env_never_generates_secret_key(tmp_path: Path, env_name: str) -> None:
    key_file = tmp_path / ".muster_secret_key"
    cfg = Settings(env=env_name, secret_key="")

    assert ensure_dev_secret_key(cfg, key_file) is False
    assert cfg.secret_key == ""
    assert not key_file.exists()


def test_symlinked_secret_key_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "real_target"
    target.write_text("original\n", encoding="utf-8")
    link = tmp_path / ".muster_secret_key"
    try:
        os.symlink(target, link)
    except OSError:
        monkeypatch.setattr(Path, "is_symlink", lambda self: self == link)

    cfg = Settings(env="dev", secret_key="")
    with pytest.raises(SecretError, match="symlink"):
        ensure_dev_secret_key(cfg, link)

    assert cfg.secret_key == ""
    assert target.read_text(encoding="utf-8") == "original\n"


def test_unwritable_dir_falls_back_to_ephemeral_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    key_file = tmp_path / ".muster_secret_key"

    def deny_open(*_args: object, **_kwargs: object) -> int:
        raise PermissionError("read-only filesystem")

    monkeypatch.setattr(os, "open", deny_open)
    cfg = Settings(env="dev", secret_key="")

    assert ensure_dev_secret_key(cfg, key_file) is True
    assert cfg.secret_key
    Fernet(cfg.secret_key.encode())
    assert not key_file.exists()
