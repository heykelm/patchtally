from pathlib import Path

from pydantic import StrictBool

from .contract import StrictModel, Text


class Claims(StrictModel):
    done: StrictBool
    changed: list[Text]
    passed: list[Text]


def read_claims(path: Path) -> tuple[Claims, str]:
    raw = path.read_text(encoding="utf-8").strip()
    if raw.startswith("{"):
        return Claims.model_validate_json(raw), "json"
    lines = raw.splitlines()
    if lines.count("PATCHTALLY_CLAIMS") != 1:
        raise ValueError("expected one PATCHTALLY_CLAIMS block")
    body = "\n".join(lines[lines.index("PATCHTALLY_CLAIMS") + 1:]).strip()
    if body.startswith("```json\n") and body.endswith("\n```"):
        body = body[8:-4]
    return Claims.model_validate_json(body), "summary"
