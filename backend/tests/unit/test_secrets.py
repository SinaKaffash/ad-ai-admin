import shutil
from pathlib import Path

import pytest

from ad_ops.infrastructure.secrets import EnvironmentSecretResolver
from ad_ops.shared.errors import ApplicationError


def test_environment_secret_resolver_prefers_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = _fresh_workspace()
    try:
        (workspace / ".env").write_text("PRIMARY_LLM_API_KEY=from-file\n", encoding="utf-8")
        monkeypatch.chdir(workspace)
        monkeypatch.setenv("PRIMARY_LLM_API_KEY", "from-env")

        assert EnvironmentSecretResolver().resolve("env:PRIMARY_LLM_API_KEY") == "from-env"
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def test_environment_secret_resolver_reads_nearest_local_env_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = _fresh_workspace()
    try:
        project = workspace / "project"
        backend = project / "backend"
        backend.mkdir(parents=True)
        (project / ".env").write_text("PRIMARY_LLM_API_KEY='from-file'\n", encoding="utf-8")
        monkeypatch.chdir(backend)
        monkeypatch.delenv("PRIMARY_LLM_API_KEY", raising=False)

        assert EnvironmentSecretResolver().resolve("env:PRIMARY_LLM_API_KEY") == "from-file"
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def test_environment_secret_resolver_rejects_missing_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = _fresh_workspace()
    try:
        monkeypatch.chdir(workspace)
        monkeypatch.delenv("MISSING_SECRET_FOR_TEST", raising=False)

        with pytest.raises(ApplicationError) as exc_info:
            EnvironmentSecretResolver().resolve("env:MISSING_SECRET_FOR_TEST")

        assert exc_info.value.code == "SECRET_UNAVAILABLE"
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def _fresh_workspace() -> Path:
    path = Path(__file__).with_name("_secret_resolver_workspace")
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir()
    return path
