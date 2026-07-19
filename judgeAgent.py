from __future__ import annotations

import json
import os
from typing import Any

from openai import OpenAI
from pydantic import BaseModel

from models import JudgeOutput, JudgeResult


def createOpenAiClient() -> OpenAI:
    """Create an OpenAI or OpenAI-compatible client for the judge."""

    baseUrl = os.getenv("OPENAI_BASE_URL", "").strip()
    apiKey = os.getenv("OPENAI_API_KEY", "").strip()
    clientArguments: dict[str, Any] = {}

    if baseUrl:
        clientArguments["base_url"] = baseUrl

    if apiKey:
        clientArguments["api_key"] = apiKey

    return OpenAI(**clientArguments)


def extractParsedOutput(response: Any, expectedType: type[BaseModel]) -> BaseModel:
    """Extract a Pydantic object from an OpenAI Responses structured output."""

    outputParsed = getattr(response, "output_parsed", None)

    if isinstance(outputParsed, expectedType):
        return outputParsed

    for outputItem in getattr(response, "output", []):
        if getattr(outputItem, "type", None) != "message":
            continue

        for contentItem in getattr(outputItem, "content", []):
            if getattr(contentItem, "type", None) != "output_text":
                continue

            parsedOutput = getattr(contentItem, "parsed", None)

            if isinstance(parsedOutput, expectedType):
                return parsedOutput

    raise RuntimeError("The judge response did not contain parsed structured output.")


def buildDefaultRanking(scoredCandidates: list[dict[str, Any]]) -> list[str]:
    """Build the authoritative deterministic ranking used as a fallback."""

    validCandidates = [
        candidate
        for candidate in scoredCandidates
        if candidate.get("candidateId")
    ]

    orderedCandidates = sorted(
        validCandidates,
        key=lambda candidate: (
            bool(candidate.get("simulationPassed")),
            float(candidate.get("objectiveScore", 0.0)),
            bool(candidate.get("synthesisPassed")),
            bool(candidate.get("synthesisMetrics", {}).get("timingMet")),
        ),
        reverse=True,
    )

    return [str(candidate["candidateId"]) for candidate in orderedCandidates]


def sanitizeJudgeRanking(
    scoredCandidates: list[dict[str, Any]],
    proposedRanking: list[str],
) -> list[str]:
    """
    Preserve objective correctness while using the judge to break equivalent scores.

    A simulation failure can never outrank a simulation pass. Objective score remains
    primary; the judge position is used only after those constraints.
    """

    validCandidates = {
        str(candidate["candidateId"]): candidate
        for candidate in scoredCandidates
        if candidate.get("candidateId")
    }
    proposedPositions = {
        candidateId: position
        for position, candidateId in enumerate(proposedRanking)
        if candidateId in validCandidates
    }

    orderedCandidates = sorted(
        validCandidates.values(),
        key=lambda candidate: (
            bool(candidate.get("simulationPassed")),
            float(candidate.get("objectiveScore", 0.0)),
            -proposedPositions.get(str(candidate["candidateId"]), 10_000),
        ),
        reverse=True,
    )

    return [str(candidate["candidateId"]) for candidate in orderedCandidates]


def judgeCandidates(
    problemSpecification: str,
    scoredCandidates: list[dict[str, Any]],
    judgeModel: str,
) -> JudgeResult:
    """Ask the judge LLM to diagnose candidates and sanitize its ranking."""

    defaultRanking = buildDefaultRanking(scoredCandidates)

    if not judgeModel.strip():
        return JudgeResult(
            ranking=defaultRanking,
            assessments=[],
            judgeError="JUDGE_MODEL was not configured; objective ranking used.",
        )

    judgePayload = [
        {
            "candidateId": candidate.get("candidateId"),
            "agentName": candidate.get("agentName"),
            "modelName": candidate.get("modelName"),
            "objectiveScore": candidate.get("objectiveScore"),
            "scoreBreakdown": candidate.get("scoreBreakdown", {}),
            "compilePassed": candidate.get("compilePassed"),
            "elaborationPassed": candidate.get("elaborationPassed"),
            "simulationPassed": candidate.get("simulationPassed"),
            "synthesisPassed": candidate.get("synthesisPassed"),
            "failurePhase": candidate.get("failurePhase"),
            "error": candidate.get("error"),
            "simulationMetrics": candidate.get("simulationMetrics", {}),
            "synthesisMetrics": candidate.get("synthesisMetrics", {}),
        }
        for candidate in scoredCandidates
    ]

    judgeInstructions = """
You are an RTL benchmark judge. Interpret the supplied objective AMD toolchain metrics,
diagnose failures, rank candidates, and provide actionable feedback for the next generation.
Functional correctness is mandatory. Never rank a candidate that failed simulation above a
candidate that passed simulation. Objective scores and supplied metrics are authoritative.
Do not invent missing metrics. Provide one concise assessment for every candidate ID.
""".strip()

    judgeInput = (
        "PROBLEM SPECIFICATION\n"
        f"{problemSpecification}\n\n"
        "CANDIDATE METRICS\n"
        f"{json.dumps(judgePayload, indent=2, ensure_ascii=False)}"
    )

    try:
        client = createOpenAiClient()
        response = client.responses.parse(
            model=judgeModel.strip(),
            instructions=judgeInstructions,
            input=judgeInput,
            text_format=JudgeOutput,
        )
        parsedOutput = extractParsedOutput(response, JudgeOutput)
        assert isinstance(parsedOutput, JudgeOutput)

        validCandidateIds = {
            str(candidate["candidateId"])
            for candidate in scoredCandidates
            if candidate.get("candidateId")
        }
        sanitizedAssessments = [
            assessment
            for assessment in parsedOutput.assessments
            if assessment.candidateId in validCandidateIds
        ]
        sanitizedRanking = sanitizeJudgeRanking(
            scoredCandidates=scoredCandidates,
            proposedRanking=parsedOutput.ranking,
        )

        return JudgeResult(
            ranking=sanitizedRanking,
            assessments=sanitizedAssessments,
            judgeError=None,
        )

    except Exception as error:
        return JudgeResult(
            ranking=defaultRanking,
            assessments=[],
            judgeError=f"{type(error).__name__}: {error}",
        )
