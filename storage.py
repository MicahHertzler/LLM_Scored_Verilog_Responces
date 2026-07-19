from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


projectRoot = Path(__file__).resolve().parent


def readJson(jsonPath: Path) -> Any:
    """Read UTF-8 JSON from disk."""

    return json.loads(jsonPath.read_text(encoding="utf-8"))


def writeJson(jsonPath: Path, payload: Any) -> None:
    """Write indented UTF-8 JSON, creating parent directories as required."""

    jsonPath.parent.mkdir(parents=True, exist_ok=True)
    jsonPath.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def sanitizeIdentifier(value: str, maxLength: int = 120) -> str:
    """Convert an arbitrary identifier into a safe directory or file component."""

    sanitizedValue = re.sub(r"[^A-Za-z0-9._-]", "_", value)
    sanitizedValue = sanitizedValue.strip("._") or "unnamed"
    return sanitizedValue[:maxLength]


def createGenerationId() -> str:
    """Return a UTC timestamp suitable for generation IDs and result filenames."""

    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def ensureProjectDirectories(rootDirectory: Path = projectRoot) -> None:
    """Create the persistent directories used by the experiment workflow."""

    for directoryName in ("data", "results", "runs"):
        (rootDirectory / directoryName).mkdir(parents=True, exist_ok=True)


def saveGenerationSummary(
    generationId: str,
    problemSpecification: str,
    scoredCandidates: list[dict[str, Any]],
    judgment: dict[str, Any],
    eloResult: dict[str, Any],
    outputPath: Path,
) -> Path:
    """Persist one complete generation record."""

    generationSummary = {
        "generationId": generationId,
        "createdAtUtc": datetime.now(timezone.utc).isoformat(),
        "problemSpecification": problemSpecification,
        "candidates": scoredCandidates,
        "judgment": judgment,
        "elo": eloResult,
    }
    writeJson(outputPath, generationSummary)
    return outputPath
