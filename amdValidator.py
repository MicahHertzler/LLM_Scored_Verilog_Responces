from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from models import Candidate, ValidationResult
from storage import readJson, sanitizeIdentifier, writeJson


trustedFileNames = {
    "testbench.sv",
    "testbench.v",
    "constraints.xdc",
    "synth.tcl",
    "rtlfiles.txt",
}
sourcePathPattern = re.compile(r"^[A-Za-z0-9_./-]+\.(sv|v)$", re.IGNORECASE)


def validateSourcePath(relativePath: str) -> Path:
    """Validate that an agent-generated source path is safe and supported."""

    normalizedPath = relativePath.replace("\\", "/")

    if not sourcePathPattern.fullmatch(normalizedPath):
        raise ValueError(
            f"Unsafe or unsupported source path: {relativePath}. "
            "Use only letters, numbers, _, -, /, and a .v or .sv suffix."
        )

    candidatePath = Path(normalizedPath)

    if candidatePath.is_absolute() or ".." in candidatePath.parts:
        raise ValueError(f"Source path must remain inside the workspace: {relativePath}")

    if candidatePath.name.lower() in trustedFileNames:
        raise ValueError(f"Candidate may not overwrite trusted file: {relativePath}")

    return candidatePath


def validateCandidate(candidate: Candidate, expectedTopModule: str) -> None:
    """Validate candidate metadata and generated files before tool execution."""

    if candidate.topModule != expectedTopModule:
        raise ValueError(
            f"Expected top module '{expectedTopModule}', received "
            f"'{candidate.topModule}'."
        )

    seenPaths: set[str] = set()
    totalCharacters = 0

    for sourceFile in candidate.sourceFiles:
        sourcePath = validateSourcePath(sourceFile.path)
        normalizedPath = sourcePath.as_posix().lower()

        if normalizedPath in seenPaths:
            raise ValueError(f"Duplicate source path: {sourceFile.path}")

        seenPaths.add(normalizedPath)
        totalCharacters += len(sourceFile.content)

    if totalCharacters > 2_000_000:
        raise ValueError("Candidate source exceeds the 2,000,000-character limit.")


def resolveAmdTool(toolName: str) -> str:
    """Resolve an AMD Vivado command from AMD_VIVADO_BIN or PATH."""

    amdVivadoBin = os.getenv("AMD_VIVADO_BIN", "").strip()
    toolCandidates = [
        toolName,
        f"{toolName}.bat",
        f"{toolName}.cmd",
        f"{toolName}.exe",
    ]

    if amdVivadoBin:
        for toolCandidate in toolCandidates:
            candidatePath = Path(amdVivadoBin) / toolCandidate

            if candidatePath.exists():
                return str(candidatePath)

    for toolCandidate in toolCandidates:
        discoveredTool = shutil.which(toolCandidate)

        if discoveredTool:
            return discoveredTool

    raise FileNotFoundError(
        f"Could not find AMD tool '{toolName}'. Add the Vivado bin folder to PATH "
        "or set AMD_VIVADO_BIN in .env."
    )


def runCommand(
    command: list[str],
    workingDirectory: Path,
    timeoutSeconds: int,
    extraEnvironment: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run one external tool command and capture a normalized result."""

    commandEnvironment = os.environ.copy()

    if extraEnvironment:
        commandEnvironment.update(extraEnvironment)

    if os.name == "nt":
        commandString = subprocess.list2cmdline(command)
        actualCommand = ["cmd.exe", "/d", "/s", "/c", commandString]
    else:
        actualCommand = command

    try:
        completedProcess = subprocess.run(
            actualCommand,
            cwd=workingDirectory,
            env=commandEnvironment,
            capture_output=True,
            text=True,
            timeout=timeoutSeconds,
            check=False,
        )

        return {
            "command": command,
            "returnCode": completedProcess.returncode,
            "stdout": completedProcess.stdout,
            "stderr": completedProcess.stderr,
            "timedOut": False,
        }

    except subprocess.TimeoutExpired as error:
        stdoutValue = error.stdout.decode() if isinstance(error.stdout, bytes) else error.stdout
        stderrValue = error.stderr.decode() if isinstance(error.stderr, bytes) else error.stderr

        return {
            "command": command,
            "returnCode": -1,
            "stdout": stdoutValue or "",
            "stderr": stderrValue or "",
            "timedOut": True,
        }


def saveCommandLogs(
    reportsDirectory: Path,
    phaseName: str,
    commandResult: dict[str, Any],
) -> None:
    """Save command metadata, stdout, and stderr for one validator phase."""

    writeJson(
        reportsDirectory / f"{phaseName}Command.json",
        {
            "command": commandResult["command"],
            "returnCode": commandResult["returnCode"],
            "timedOut": commandResult["timedOut"],
        },
    )
    (reportsDirectory / f"{phaseName}Stdout.log").write_text(
        commandResult["stdout"],
        encoding="utf-8",
    )
    (reportsDirectory / f"{phaseName}Stderr.log").write_text(
        commandResult["stderr"],
        encoding="utf-8",
    )


def createCandidateWorkspace(
    candidate: Candidate,
    generationDirectory: Path,
    benchmarkDirectory: Path,
    runSynthesis: bool,
) -> Path:
    """Create an isolated workspace containing trusted and generated files."""

    candidateDirectory = generationDirectory / sanitizeIdentifier(candidate.candidateId)

    if candidateDirectory.exists():
        shutil.rmtree(candidateDirectory)

    reportsDirectory = candidateDirectory / "reports"
    reportsDirectory.mkdir(parents=True)

    requiredTrustedFiles = ["testbench.sv"]

    if runSynthesis:
        requiredTrustedFiles.extend(["constraints.xdc", "synth.tcl"])

    for trustedFileName in requiredTrustedFiles:
        sourcePath = benchmarkDirectory / trustedFileName

        if not sourcePath.exists():
            raise FileNotFoundError(f"Missing trusted benchmark file: {sourcePath}")

        shutil.copy2(sourcePath, candidateDirectory / trustedFileName)

    rtlFilePaths: list[str] = []

    for sourceFile in candidate.sourceFiles:
        relativePath = validateSourcePath(sourceFile.path)
        outputPath = candidateDirectory / relativePath
        outputPath.parent.mkdir(parents=True, exist_ok=True)
        outputPath.write_text(sourceFile.content, encoding="utf-8")
        rtlFilePaths.append(relativePath.as_posix())

    (candidateDirectory / "rtlFiles.txt").write_text(
        "\n".join(rtlFilePaths) + "\n",
        encoding="utf-8",
    )
    writeJson(candidateDirectory / "candidate.json", candidate.model_dump(mode="json"))

    return candidateDirectory


def simulationMetricsPassed(simulationMetrics: dict[str, Any]) -> bool:
    """Interpret the trusted testbench's functional result contract."""

    passedValue = simulationMetrics.get("passed")

    if isinstance(passedValue, bool):
        return passedValue

    failedTests = simulationMetrics.get("failedTests")

    if isinstance(failedTests, int):
        return failedTests == 0

    return False


def validateCandidateThroughAmd(
    candidate: Candidate,
    generationDirectory: Path,
    benchmarkDirectory: Path,
    expectedTopModule: str,
    testbenchTop: str,
    partName: str,
    runSynthesis: bool,
) -> dict[str, Any]:
    """Run compile, elaboration, simulation, and optional Vivado synthesis."""

    validationResult = ValidationResult(
        candidateId=candidate.candidateId,
        generationId=candidate.generationId,
        agentName=candidate.agentName,
        modelName=candidate.modelName,
    )
    reportsDirectory: Path | None = None

    try:
        validateCandidate(candidate, expectedTopModule)

        if runSynthesis and not partName.strip():
            raise ValueError("PART_NAME or --part-name is required when synthesis is enabled.")

        candidateDirectory = createCandidateWorkspace(
            candidate=candidate,
            generationDirectory=generationDirectory,
            benchmarkDirectory=benchmarkDirectory,
            runSynthesis=runSynthesis,
        )
        reportsDirectory = candidateDirectory / "reports"

        xvlogPath = resolveAmdTool("xvlog")
        xelabPath = resolveAmdTool("xelab")
        xsimPath = resolveAmdTool("xsim")
        sourcePaths = [sourceFile.path for sourceFile in candidate.sourceFiles]

        compileCommand = [
            xvlogPath,
            "-work",
            "work",
            "-sv",
            *sourcePaths,
            "testbench.sv",
            "-log",
            "reports/xvlog.log",
        ]
        compileResult = runCommand(
            compileCommand,
            candidateDirectory,
            timeoutSeconds=180,
        )
        saveCommandLogs(reportsDirectory, "compile", compileResult)

        if compileResult["returnCode"] != 0:
            validationResult.failurePhase = "compile"
            writeJson(
                reportsDirectory / "validatorMetrics.json",
                validationResult.model_dump(mode="json"),
            )
            return validationResult.model_dump(mode="json")

        validationResult.compilePassed = True

        snapshotName = "simulationSnapshot"
        elaborationCommand = [
            xelabPath,
            f"work.{testbenchTop}",
            "-s",
            snapshotName,
            "-log",
            "reports/xelab.log",
        ]
        elaborationResult = runCommand(
            elaborationCommand,
            candidateDirectory,
            timeoutSeconds=300,
        )
        saveCommandLogs(reportsDirectory, "elaboration", elaborationResult)

        if elaborationResult["returnCode"] != 0:
            validationResult.failurePhase = "elaboration"
            writeJson(
                reportsDirectory / "validatorMetrics.json",
                validationResult.model_dump(mode="json"),
            )
            return validationResult.model_dump(mode="json")

        validationResult.elaborationPassed = True

        simulationCommand = [
            xsimPath,
            snapshotName,
            "-R",
            "-log",
            "reports/xsim.log",
        ]
        simulationResult = runCommand(
            simulationCommand,
            candidateDirectory,
            timeoutSeconds=600,
        )
        saveCommandLogs(reportsDirectory, "simulation", simulationResult)

        if simulationResult["returnCode"] != 0:
            validationResult.failurePhase = "simulationRuntime"
            writeJson(
                reportsDirectory / "validatorMetrics.json",
                validationResult.model_dump(mode="json"),
            )
            return validationResult.model_dump(mode="json")

        simulationMetricsPath = reportsDirectory / "simulationResults.json"

        if not simulationMetricsPath.exists():
            validationResult.failurePhase = "missingSimulationMetrics"
            validationResult.error = (
                "The trusted testbench must write reports/simulationResults.json."
            )
            writeJson(
                reportsDirectory / "validatorMetrics.json",
                validationResult.model_dump(mode="json"),
            )
            return validationResult.model_dump(mode="json")

        simulationMetrics = readJson(simulationMetricsPath)
        validationResult.simulationMetrics = simulationMetrics
        validationResult.simulationPassed = simulationMetricsPassed(simulationMetrics)

        if not validationResult.simulationPassed:
            validationResult.failurePhase = "functionalCorrectness"
            writeJson(
                reportsDirectory / "validatorMetrics.json",
                validationResult.model_dump(mode="json"),
            )
            return validationResult.model_dump(mode="json")

        if not runSynthesis:
            writeJson(
                reportsDirectory / "validatorMetrics.json",
                validationResult.model_dump(mode="json"),
            )
            return validationResult.model_dump(mode="json")

        vivadoPath = resolveAmdTool("vivado")
        synthesisEnvironment = {
            "TOP_MODULE": expectedTopModule,
            "PART_NAME": partName,
            "REPORTS_DIR": str(reportsDirectory.resolve()),
        }
        synthesisCommand = [
            vivadoPath,
            "-mode",
            "batch",
            "-source",
            "synth.tcl",
            "-nojournal",
            "-log",
            "reports/vivado.log",
        ]
        synthesisResult = runCommand(
            synthesisCommand,
            candidateDirectory,
            timeoutSeconds=3000,
            extraEnvironment=synthesisEnvironment,
        )
        saveCommandLogs(reportsDirectory, "synthesis", synthesisResult)

        if synthesisResult["returnCode"] != 0:
            validationResult.failurePhase = "synthesis"
            writeJson(
                reportsDirectory / "validatorMetrics.json",
                validationResult.model_dump(mode="json"),
            )
            return validationResult.model_dump(mode="json")

        validationResult.synthesisPassed = True
        synthesisMetricsPath = reportsDirectory / "synthesisResults.json"

        if synthesisMetricsPath.exists():
            validationResult.synthesisMetrics = readJson(synthesisMetricsPath)

        writeJson(
            reportsDirectory / "validatorMetrics.json",
            validationResult.model_dump(mode="json"),
        )
        return validationResult.model_dump(mode="json")

    except Exception as error:
        validationResult.failurePhase = validationResult.failurePhase or "validator"
        validationResult.error = f"{type(error).__name__}: {error}"

        if reportsDirectory is not None:
            writeJson(
                reportsDirectory / "validatorMetrics.json",
                validationResult.model_dump(mode="json"),
            )

        return validationResult.model_dump(mode="json")
