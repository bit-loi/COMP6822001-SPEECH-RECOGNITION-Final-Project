"""Hard constraint: the backend is classical ML only (no LLM, no cloud AI SDK)."""

import re
from pathlib import Path

import pytest

from main import app

BACKEND_DIR = Path(__file__).resolve().parent.parent
SOURCE_DIRS = ("routers", "services", "models")
FORBIDDEN_PACKAGES = (
    "google-generativeai",
    "google-genai",
    "openai",
    "anthropic",
    "langchain",
    "transformers",
    "torch",
    "tensorflow",
)
FORBIDDEN_IMPORT = re.compile(
    r"^\s*(from|import)\s+(google\.generativeai|google\.genai|openai|anthropic|"
    r"langchain|transformers|torch|tensorflow)\b",
    re.MULTILINE,
)


def _source_files():
    files = [BACKEND_DIR / "main.py"]
    for name in SOURCE_DIRS:
        files.extend((BACKEND_DIR / name).rglob("*.py"))
    return files


@pytest.mark.parametrize("package", FORBIDDEN_PACKAGES)
def test_requirements_have_no_llm_or_deep_learning_package(package):
    requirements = (BACKEND_DIR / "requirements.txt").read_text(encoding="utf-8")
    names = {
        re.split(r"[\[=<>~! ]", line.strip(), maxsplit=1)[0].lower()
        for line in requirements.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert package not in names


def test_source_does_not_import_llm_or_deep_learning_sdks():
    offenders = [
        str(path.relative_to(BACKEND_DIR))
        for path in _source_files()
        if FORBIDDEN_IMPORT.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


@pytest.mark.parametrize(
    "prefix", ["/api/agent", "/api/voice/process", "/api/voice/enhance", "/projects"]
)
def test_removed_llm_routes_are_not_registered(prefix):
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not any(path.startswith(prefix) for path in paths)
