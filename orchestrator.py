from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from prefect import flow, task
from prefect.task_runners import ThreadPoolTaskRunner

from amdValidator import validateCandidate, validateCandidateThroughAmd
from eloService import updateEloRatings
from judgeAgent import judgeCandidates
from models import AgentConfiguration, Candidate, ValidationResult
from scoring import scoreCandidate
from storage import (
    createGenerationId,
    ensureProjectDirectories,
    projectRoot,
    saveGenerationSummary,
)
from verilogAgents import generateAgentRtl, getConfiguredAgents


@task(
    retries=2,
    retry_delay_seconds=5,
    timeout_seconds=900,
)
def generateCandidateTask(
    agentConfigurationPayload: dict[str, Any],
    generationId: str,
    problemSpecification: str,
    expectedTopModule: str,
) -> dict[str, Any]:
    """Generate and locally validate one structured RTL candidate."""

    agentConfiguration = AgentConfiguration.model_validate(
        agentConfigurationPayload
    )

    try:
        parsedOutput = generateAgentRtl(
            agentConfiguration=agentConfiguration,
            problemSpecification=problemSpecification,
            expectedTopModule=expectedTopModule,
        )
        candidate = Candidate(
            candidateId=f"{generationId}-{agentConfiguration.agentName}",
            generationId=generationId,
            agentName=agentConfiguration.agentName,
            modelName=agentConfiguration.modelName,
            topModule=parsedOutput.topModule,
            language=parsedOutput.language,
            sourceFiles=parsedOutput.sourceFiles,
        )
        validateCandidate(candidate, expectedTopModule)

        return {
            "generated": True,
            "candidate": candidate.model_dump(mode="json"),
            "error": None,
        }

    except Exception as error:
        return {
            "generated": False,
            "candidate": None,
            "agentName": agentConfiguration.agentName,
            "modelName": agentConfiguration.modelName,
            "error": f"{type(error).__name__}: {error}",
        }


@task(tags=["vivado"], timeout_seconds=4000)
def validateCandidateTask(
    generationResult: dict[str, Any],
    generationDirectoryValue: str,
    benchmarkDirectoryValue: str,
    expectedTopModule: str,
    testbenchTop: str,
    partName: str,
    runSynthesis: bool,
) -> dict[str, Any]:
    """Send one generated candidate through the AMD toolchain validator."""

    if not generationResult.get("generated"):
        return ValidationResult(
            candidateId=None,
            agentName=generationResult.get("agentName"),
            modelName=generationResult.get("modelName"),
            failurePhase="generation",
            error=generationResult.get("error"),
        ).model_dump(mode="json")

    candidate = Candidate.model_validate(generationResult["candidate"])

    return validateCandidateThroughAmd(
        candidate=candidate,
        generationDirectory=Path(generationDirectoryValue),
        benchmarkDirectory=Path(benchmarkDirectoryValue),
        expectedTopModule=expectedTopModule,
        testbenchTop=testbenchTop,
        partName=partName,
        runSynthesis=runSynthesis,
    )


@task
def scoreCandidateTask(
    validationResult: dict[str, Any],
    synthesisRequested: bool,
) -> dict[str, Any]:
    """Apply the deterministic objective scoring policy."""

    return scoreCandidate(
        validationResult=validationResult,
        synthesisRequested=synthesisRequested,
    )


@task(retries=1, retry_delay_seconds=5, timeout_seconds=600)
def judgeCandidatesTask(
    problemSpecification: str,
    scoredCandidates: list[dict[str, Any]],
    judgeModel: str,
) -> dict[str, Any]:
    """Run the separate judge-agent module."""

    result = judgeCandidates(
        problemSpecification=problemSpecification,
        scoredCandidates=scoredCandidates,
        judgeModel=judgeModel,
    )
    return result.model_dump(mode="json")


@task
def updateEloTask(
    scoredCandidates: list[dict[str, Any]],
    judgment: dict[str, Any],
    ratingsPathValue: str,
    kFactor: float,
) -> dict[str, Any]:
    """Update persistent agent ratings."""

    return updateEloRatings(
        scoredCandidates=scoredCandidates,
        judgment=judgment,
        ratingsPath=Path(ratingsPathValue),
        kFactor=kFactor,
    )


@task
def saveGenerationTask(
    generationId: str,
    problemSpecification: str,
    scoredCandidates: list[dict[str, Any]],
    judgment: dict[str, Any],
    eloResult: dict[str, Any],
    outputPathValue: str,
) -> str:
    """Persist the complete generation summary."""

    outputPath = saveGenerationSummary(
        generationId=generationId,
        problemSpecification=problemSpecification,
        scoredCandidates=scoredCandidates,
        judgment=judgment,
        eloResult=eloResult,
        outputPath=Path(outputPathValue),
    )
    return str(outputPath)


@flow(
    name="LLM Scored Verilog Generation",
    task_runner=ThreadPoolTaskRunner(max_workers=6),
    log_prints=True,
)
def runGenerationFlow(
    problemSpecification: str,
    benchmarkDirectoryValue: str,
    expectedTopModule: str,
    testbenchTop: str,
    partName: str,
    runSynthesis: bool,
    kFactor: float,
) -> str:
    """Generate, validate, score, judge, rate, and save one generation."""

    ensureProjectDirectories(projectRoot)
    generationId = createGenerationId()
    generationDirectory = projectRoot / "runs" / generationId
    generationDirectory.mkdir(parents=True, exist_ok=True)

    agentConfigurations = getConfiguredAgents()
    generationFutures = [
        generateCandidateTask.submit(
            agentConfiguration.model_dump(mode="json"),
            generationId,
            problemSpecification,
            expectedTopModule,
        )
        for agentConfiguration in agentConfigurations
    ]
    generationResults = [
        future.result()
        for future in generationFutures
    ]

    validationFutures = [
        validateCandidateTask.submit(
            generationResult,
            str(generationDirectory),
            benchmarkDirectoryValue,
            expectedTopModule,
            testbenchTop,
            partName,
            runSynthesis,
        )
        for generationResult in generationResults
    ]
    validationResults = [
        future.result()
        for future in validationFutures
    ]

    scoreFutures = [
        scoreCandidateTask.submit(
            validationResult,
            runSynthesis,
        )
        for validationResult in validationResults
    ]
    scoredCandidates = [
        future.result()
        for future in scoreFutures
    ]

    judgment = judgeCandidatesTask.submit(
        problemSpecification,
        scoredCandidates,
        os.getenv("JUDGE_MODEL", "").strip(),
    ).result()

    eloResult = updateEloTask.submit(
        scoredCandidates,
        judgment,
        str(projectRoot / "data" / "eloRatings.json"),
        kFactor,
    ).result()

    outputPath = projectRoot / "results" / f"{generationId}.json"
    savedPath = saveGenerationTask.submit(
        generationId,
        problemSpecification,
        scoredCandidates,
        judgment,
        eloResult,
        str(outputPath),
    ).result()

    print(f"Generation complete: {savedPath}")
    return savedPath


def parseArguments() -> argparse.Namespace:
    """Parse command-line options for a single generation run."""

    parser = argparse.ArgumentParser(
        description=(
            "Generate, validate, score, judge, and Elo-rate registered RTL agents."
        )
    )
    parser.add_argument(
        "--problem",
        default="problemSpecification.txt",
        help="Path to the problem specification text file.",
    )
    parser.add_argument(
        "--benchmark",
        default="benchmarks/counter",
        help=(
            "Directory containing trusted testbench.sv, constraints.xdc, and synth.tcl."
        ),
    )
    parser.add_argument(
        "--top-module",
        default=os.getenv("TOP_MODULE", "counter"),
        help="Required top-level RTL module name.",
    )
    parser.add_argument(
        "--testbench-top",
        default=os.getenv("TESTBENCH_TOP", "testbench"),
        help="Trusted testbench module name.",
    )
    parser.add_argument(
        "--part-name",
        default=os.getenv("PART_NAME", ""),
        help="AMD FPGA part passed to synth.tcl through PART_NAME.",
    )
    parser.add_argument(
        "--skip-synthesis",
        action="store_true",
        help="Run compile, elaboration, and simulation only.",
    )
    parser.add_argument(
        "--elo-k-factor",
        type=float,
        default=float(os.getenv("ELO_K_FACTOR", "32")),
        help="Elo K-factor used for each generation's pairwise updates.",
    )
    return parser.parse_args()


def main() -> None:
    """Load configuration, validate inputs, and start the Prefect flow."""

    load_dotenv(projectRoot / ".env")
    arguments = parseArguments()
    problemPath = (projectRoot / arguments.problem).resolve()
    benchmarkDirectory = (projectRoot / arguments.benchmark).resolve()

    if not problemPath.exists():
        raise FileNotFoundError(f"Problem specification not found: {problemPath}")

    if not benchmarkDirectory.exists():
        raise FileNotFoundError(f"Benchmark directory not found: {benchmarkDirectory}")

    problemSpecification = problemPath.read_text(encoding="utf-8").strip()

    if not problemSpecification:
        raise ValueError("The problem specification file is empty.")

    runGenerationFlow(
        problemSpecification=problemSpecification,
        benchmarkDirectoryValue=str(benchmarkDirectory),
        expectedTopModule=arguments.top_module,
        testbenchTop=arguments.testbench_top,
        partName=arguments.part_name,
        runSynthesis=not arguments.skip_synthesis,
        kFactor=arguments.elo_k_factor,
    )


if __name__ == "__main__":
    main()
