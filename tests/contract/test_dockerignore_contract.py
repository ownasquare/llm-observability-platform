from __future__ import annotations

from pathlib import Path


def test_docker_context_excludes_environment_and_private_key_files() -> None:
    patterns = {
        line.strip()
        for line in Path(".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }

    assert {
        ".env",
        ".env.*",
        "**/.env",
        "**/.env.*",
        "**/*.key",
        "**/*.pem",
        ".aws",
        "**/.aws",
        ".ssh",
        "**/.ssh",
    } <= patterns
    assert "!.env.example" in patterns
