from __future__ import annotations

from typing import Any

from models import ScoreBreakdown


def scoreValidation(
    validationResult: dict[str, Any],
    synthesisRequested: bool,
) -> ScoreBreakdown:
    """
    Calculate a deterministic objective score.

    With synthesis enabled, functional simulation is worth 60 points and the
    synthesis/timing stages are worth 20. With synthesis disabled, simulation
    is worth 80 so a simulation-only run still has a 100-point scale.
    """

    compileScore = 10.0 if validationResult.get("compilePassed") else 0.0
    elaborationScore = 10.0 if validationResult.get("elaborationPassed") else 0.0

    simulationWeight = 60.0 if synthesisRequested else 80.0
    simulationScore = (
        simulationWeight
        if validationResult.get("simulationPassed")
        else 0.0
    )

    synthesisScore = 0.0
    timingScore = 0.0

    if synthesisRequested:
        if validationResult.get("synthesisPassed"):
            synthesisScore = 10.0

        synthesisMetrics = validationResult.get("synthesisMetrics", {})

        if synthesisMetrics.get("timingMet") is True:
            timingScore = 10.0

    totalScore = (
        compileScore
        + elaborationScore
        + simulationScore
        + synthesisScore
        + timingScore
    )

    return ScoreBreakdown(
        compile=compileScore,
        elaboration=elaborationScore,
        simulation=simulationScore,
        synthesis=synthesisScore,
        timing=timingScore,
        total=totalScore,
    )


def scoreCandidate(
    validationResult: dict[str, Any],
    synthesisRequested: bool,
) -> dict[str, Any]:
    """Attach an objective score and transparent breakdown to a validator result."""

    scoredCandidate = dict(validationResult)
    scoreBreakdown = scoreValidation(
        validationResult=validationResult,
        synthesisRequested=synthesisRequested,
    )
    scoredCandidate["objectiveScore"] = scoreBreakdown.total
    scoredCandidate["scoreBreakdown"] = scoreBreakdown.model_dump(mode="json")
    return scoredCandidate
