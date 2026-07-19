from __future__ import annotations

import math
from itertools import combinations
from pathlib import Path
from typing import Any

from storage import readJson, writeJson


def expectedEloScore(ratingA: float, ratingB: float) -> float:
    """Return the expected result for A under the standard Elo formula."""

    return 1.0 / (1.0 + math.pow(10.0, (ratingB - ratingA) / 400.0))


def determinePairwiseOutcome(
    candidateA: dict[str, Any],
    candidateB: dict[str, Any],
    judgePositions: dict[str, int],
) -> float:
    """Return 1.0, 0.5, or 0.0 for candidate A against candidate B."""

    scoreA = float(candidateA.get("objectiveScore", 0.0))
    scoreB = float(candidateB.get("objectiveScore", 0.0))

    if scoreA > scoreB:
        return 1.0

    if scoreA < scoreB:
        return 0.0

    candidateIdA = str(candidateA.get("candidateId", ""))
    candidateIdB = str(candidateB.get("candidateId", ""))
    positionA = judgePositions.get(candidateIdA, 10_000)
    positionB = judgePositions.get(candidateIdB, 10_000)

    if positionA < positionB:
        return 1.0

    if positionA > positionB:
        return 0.0

    return 0.5


def updateEloRatings(
    scoredCandidates: list[dict[str, Any]],
    judgment: dict[str, Any],
    ratingsPath: Path,
    kFactor: float = 32.0,
) -> dict[str, Any]:
    """Update persistent ratings using all pairwise candidate comparisons."""

    if ratingsPath.exists():
        storedRatings = readJson(ratingsPath)
        ratings = {
            key: float(value)
            for key, value in storedRatings.items()
        }
    else:
        ratings = {}

    candidateByAgent = {
        str(candidate["agentName"]): candidate
        for candidate in scoredCandidates
        if candidate.get("agentName")
    }
    judgePositions = {
        str(candidateId): position
        for position, candidateId in enumerate(judgment.get("ranking", []))
    }

    for agentName in candidateByAgent:
        ratings.setdefault(agentName, 1500.0)

    ratingsBefore = dict(ratings)
    ratingDeltas = {agentName: 0.0 for agentName in candidateByAgent}
    pairwiseResults: list[dict[str, Any]] = []

    for agentA, agentB in combinations(candidateByAgent.keys(), 2):
        candidateA = candidateByAgent[agentA]
        candidateB = candidateByAgent[agentB]
        actualA = determinePairwiseOutcome(
            candidateA=candidateA,
            candidateB=candidateB,
            judgePositions=judgePositions,
        )
        actualB = 1.0 - actualA
        expectedA = expectedEloScore(ratingsBefore[agentA], ratingsBefore[agentB])
        expectedB = 1.0 - expectedA

        ratingDeltas[agentA] += kFactor * (actualA - expectedA)
        ratingDeltas[agentB] += kFactor * (actualB - expectedB)
        pairwiseResults.append(
            {
                "agentA": agentA,
                "agentB": agentB,
                "actualA": actualA,
                "actualB": actualB,
                "expectedA": expectedA,
                "expectedB": expectedB,
                "objectiveScoreA": float(candidateA.get("objectiveScore", 0.0)),
                "objectiveScoreB": float(candidateB.get("objectiveScore", 0.0)),
            }
        )

    for agentName, ratingDelta in ratingDeltas.items():
        ratings[agentName] = round(ratingsBefore[agentName] + ratingDelta, 2)

    writeJson(ratingsPath, ratings)

    return {
        "ratingsBefore": ratingsBefore,
        "ratingsAfter": ratings,
        "ratingDeltas": {
            key: round(value, 2)
            for key, value in ratingDeltas.items()
        },
        "pairwiseResults": pairwiseResults,
        "kFactor": kFactor,
    }
