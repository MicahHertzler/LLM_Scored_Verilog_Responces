from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

from openai import OpenAI

from models import AgentConfiguration, AgentRtlOutput


@dataclass(frozen=True)
class AgentDefinition:
    """Prompt-level behavior for one Verilog generation agent."""

    agentName: str
    role: str
    strategy: str
    checklist: tuple[str, ...]
    modelEnvironmentVariable: str


agentDefinitions: dict[str, AgentDefinition] = {
    "agentA": AgentDefinition(
        agentName="agentA",
        role="Conservative specification-first RTL engineer",
        strategy=(
            "Implement the smallest conventional circuit that exactly satisfies the "
            "written specification. Favor clarity, deterministic behavior, explicit widths, "
            "and broadly supported synthesizable SystemVerilog constructs."
        ),
        checklist=(
            "Match every port name, direction, and width exactly.",
            "Use clocked and combinational processes only where required.",
            "Avoid unnecessary helper modules, parameters, and clever optimizations.",
            "Implement reset polarity and timing exactly as specified.",
            "Assign every combinational output on every path to avoid inferred latches.",
        ),
        modelEnvironmentVariable="AGENT_A_MODEL",
    ),
    "agentB": AgentDefinition(
        agentName="agentB",
        role="Verification-first RTL engineer",
        strategy=(
            "Treat the specification as a collection of observable temporal properties. "
            "Before producing RTL, internally inspect reset behavior, cycle boundaries, "
            "priority rules, arithmetic widths, signedness, overflow, illegal states, and "
            "corner cases that a hidden testbench is likely to exercise."
        ),
        checklist=(
            "Reason about values before, during, and immediately after reset.",
            "Check simultaneous control inputs and make priority explicit.",
            "Check off-by-one errors, terminal counts, wraparound, and state transitions.",
            "Use case defaults or complete assignments where needed.",
            "Do not include assertions or a testbench unless explicitly requested.",
        ),
        modelEnvironmentVariable="AGENT_B_MODEL",
    ),
    "agentC": AgentDefinition(
        agentName="agentC",
        role="Synthesis and implementation-focused RTL engineer",
        strategy=(
            "Produce functionally correct RTL while favoring structures that synthesize cleanly, "
            "meet timing, and avoid unnecessary LUTs, registers, DSPs, and deep combinational "
            "paths. Use idiomatic clock-enable and inference patterns supported by AMD Vivado."
        ),
        checklist=(
            "Preserve functional correctness over all optimization goals.",
            "Avoid redundant state, duplicated arithmetic, and avoidable logic depth.",
            "Use explicit widths and signedness to prevent accidental hardware growth.",
            "Use conventional RAM, register, mux, counter, and FSM inference patterns.",
            "Do not instantiate device-specific primitives unless required.",
        ),
        modelEnvironmentVariable="AGENT_C_MODEL",
    ),
}


class VerilogLlmAgent:
    """One configurable LLM that returns validated RTL source files."""

    def __init__(
        self,
        definition: AgentDefinition,
        modelName: str,
        client: OpenAI | None = None,
    ) -> None:
        if not modelName.strip():
            raise ValueError(f"No model name was configured for {definition.agentName}.")

        self.definition = definition
        self.modelName = modelName.strip()
        self.client = client or createOpenAiClient()

    def buildInstructions(self, expectedTopModule: str) -> str:
        checklistText = "\n".join(
            f"- {checklistItem}"
            for checklistItem in self.definition.checklist
        )

        return f"""
You are {self.definition.role}.

Design strategy:
{self.definition.strategy}

Mandatory output rules:
- Produce synthesizable Verilog or SystemVerilog only.
- The top-level module must be named exactly: {expectedTopModule}
- Return source files only through the required structured-output schema.
- Do not return Markdown, commentary, explanations, testbenches, constraints, Tcl, Python, or shell code.
- Do not create or overwrite testbench.sv, testbench.v, constraints.xdc, synth.tcl, or rtlFiles.txt.
- Include every RTL source file needed for compilation.
- Prefer one file named design.sv unless multiple modules materially improve correctness.
- Never change the required external module interface.
- Do not use unsynthesizable delays, force/release, procedural testbench constructs, or initial blocks unless the specification explicitly permits initialization.
- Do not rely on implicit nets.
- Internally review the design before returning it, but place only RTL in sourceFiles.

Agent-specific review checklist:
{checklistText}
""".strip()

    def buildInput(
        self,
        problemSpecification: str,
        previousFeedback: str | None = None,
        previousMetrics: dict[str, Any] | None = None,
        previousSourceFiles: list[dict[str, str]] | None = None,
    ) -> str:
        inputSections = [
            "PROBLEM SPECIFICATION",
            problemSpecification.strip(),
        ]

        if previousFeedback:
            inputSections.extend(
                ["\nPREVIOUS JUDGE FEEDBACK", previousFeedback.strip()]
            )

        if previousMetrics:
            inputSections.extend(
                [
                    "\nPREVIOUS AMD TOOLCHAIN METRICS",
                    json.dumps(previousMetrics, indent=2, ensure_ascii=False),
                ]
            )

        if previousSourceFiles:
            inputSections.extend(
                [
                    "\nPREVIOUS CANDIDATE RTL",
                    json.dumps(previousSourceFiles, indent=2, ensure_ascii=False),
                ]
            )

        if previousFeedback or previousMetrics or previousSourceFiles:
            inputSections.extend(
                [
                    "\nREVISION REQUIREMENT",
                    (
                        "Return a complete replacement implementation, not a patch. Correct the "
                        "reported failures without changing the specified top-level interface."
                    ),
                ]
            )

        return "\n".join(inputSections)

    def generate(
        self,
        problemSpecification: str,
        expectedTopModule: str,
        previousFeedback: str | None = None,
        previousMetrics: dict[str, Any] | None = None,
        previousSourceFiles: list[dict[str, str]] | None = None,
    ) -> AgentRtlOutput:
        response = self.client.responses.parse(
            model=self.modelName,
            instructions=self.buildInstructions(expectedTopModule),
            input=self.buildInput(
                problemSpecification=problemSpecification,
                previousFeedback=previousFeedback,
                previousMetrics=previousMetrics,
                previousSourceFiles=previousSourceFiles,
            ),
            text_format=AgentRtlOutput,
        )

        parsedOutput = extractParsedOutput(response)

        if parsedOutput.topModule != expectedTopModule:
            raise ValueError(
                f"{self.definition.agentName} returned top module "
                f"'{parsedOutput.topModule}' instead of '{expectedTopModule}'."
            )

        return parsedOutput


def createOpenAiClient() -> OpenAI:
    """Create an OpenAI or OpenAI-compatible client from environment variables."""

    baseUrl = os.getenv("OPENAI_BASE_URL", "").strip()
    apiKey = os.getenv("OPENAI_API_KEY", "").strip()
    clientArguments: dict[str, Any] = {}

    if baseUrl:
        clientArguments["base_url"] = baseUrl

    if apiKey:
        clientArguments["api_key"] = apiKey

    return OpenAI(**clientArguments)


def extractParsedOutput(response: Any) -> AgentRtlOutput:
    """Extract a Pydantic structured output from an OpenAI Responses result."""

    outputParsed = getattr(response, "output_parsed", None)

    if isinstance(outputParsed, AgentRtlOutput):
        return outputParsed

    for outputItem in getattr(response, "output", []):
        if getattr(outputItem, "type", None) != "message":
            continue

        for contentItem in getattr(outputItem, "content", []):
            if getattr(contentItem, "type", None) != "output_text":
                continue

            parsedOutput = getattr(contentItem, "parsed", None)

            if isinstance(parsedOutput, AgentRtlOutput):
                return parsedOutput

    raise RuntimeError("The model did not return a parsed AgentRtlOutput object.")


def getAgentDefinition(agentName: str) -> AgentDefinition:
    """Return one registered agent definition by name."""

    try:
        return agentDefinitions[agentName]
    except KeyError as error:
        validNames = ", ".join(sorted(agentDefinitions))
        raise ValueError(
            f"Unknown agent name '{agentName}'. Valid agents: {validNames}."
        ) from error


def getConfiguredAgents() -> list[AgentConfiguration]:
    """Read all registered agent model IDs from the environment."""

    configuredAgents: list[AgentConfiguration] = []
    missingVariables: list[str] = []

    for definition in agentDefinitions.values():
        modelName = os.getenv(definition.modelEnvironmentVariable, "").strip()

        if not modelName:
            missingVariables.append(definition.modelEnvironmentVariable)
            continue

        configuredAgents.append(
            AgentConfiguration(
                agentName=definition.agentName,
                modelName=modelName,
            )
        )

    if missingVariables:
        raise ValueError(
            "Missing required model configuration: " + ", ".join(missingVariables)
        )

    return configuredAgents


def createVerilogAgent(
    agentConfiguration: AgentConfiguration,
    client: OpenAI | None = None,
) -> VerilogLlmAgent:
    """Construct one agent from a runtime configuration."""

    return VerilogLlmAgent(
        definition=getAgentDefinition(agentConfiguration.agentName),
        modelName=agentConfiguration.modelName,
        client=client,
    )


def generateAgentRtl(
    agentConfiguration: AgentConfiguration,
    problemSpecification: str,
    expectedTopModule: str,
    previousFeedback: str | None = None,
    previousMetrics: dict[str, Any] | None = None,
    previousSourceFiles: list[dict[str, str]] | None = None,
) -> AgentRtlOutput:
    """Generate one complete RTL candidate from one registered agent."""

    agent = createVerilogAgent(agentConfiguration)
    return agent.generate(
        problemSpecification=problemSpecification,
        expectedTopModule=expectedTopModule,
        previousFeedback=previousFeedback,
        previousMetrics=previousMetrics,
        previousSourceFiles=previousSourceFiles,
    )
