"""Resources shipped in the package (schemas, prompts, lock files). Imports nothing heavy, so pass 2 and its
tools never need PyAV."""

import json
from importlib import resources


def resource(*parts: str):
    return resources.files("fleet_worker").joinpath(*parts)


def load_schema(version: str) -> dict:
    return json.loads(resource("schemas", f"{version}.json").read_text(encoding="utf-8"))


def prompt_path(version: str):
    return resource("prompts", f"{version}.txt")


def load_prompt(version: str) -> str:
    """The prompt text without its leading `# ` comment lines (the version and sources header)."""
    lines = prompt_path(version).read_text(encoding="utf-8").splitlines()
    while lines and lines[0].startswith("# "):
        lines.pop(0)
    return "\n".join(lines).strip() + "\n"


def load_model_lock(name: str = "models.lock") -> dict[str, str]:
    """A lock file: model name -> the full sha256 digest Ollama reports for it (Q155). pass 2 has its own lock
    (pass2/models.lock, Task 8), so pinning its model never makes pass 1 workers refuse to start."""
    return json.loads(resource(*name.split("/")).read_text(encoding="utf-8"))
