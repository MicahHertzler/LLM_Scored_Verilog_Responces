from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SourceFile(BaseModel):
    """One Verilog or SystemVerilog source file returned by an agent."""

    path: str
    content: str

    @field_validator("path")
    @classmethod
    def validatePath(cls, value: str) -> str:
        normalizedValue = value.strip().replace("\\", "/")

        if not normalizedValue:
            raise ValueError("A source-file path may not be empty.")

        pathParts = normalizedValue.split("/")

        if normalizedValue.startswith("/") or ".." in pathParts:
            raise ValueError(
                "A source-file path must remain inside the candidate workspace."
            )

        if not normalizedValue.lower().endswith((".sv", ".v")):
            raise ValueError("An RTL source file must end in .sv or .v.")

        return normalizedValue

    @field_validator("content")
    @classmethod
    def validateContent(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("An RTL source file may not be empty.")

        return value


class AgentRtlOutput(BaseModel):
    """Structured RTL payload returned by a Verilog LLM agent."""

    topModule: str
    language: Literal["systemverilog", "verilog"] = "systemverilog"
    sourceFiles: list[SourceFile] = Field(min_length=1, max_length=20)

    @field_validator("topModule")
    @classmethod
    def validateTopModule(cls, value: str) -> str:
        strippedValue = value.strip()

        if not strippedValue:
            raise ValueError("topModule may not be empty.")

        return strippedValue

    @model_validator(mode="after")
    def validateUniquePaths(self) -> AgentRtlOutput:
        normalizedPaths = [sourceFile.path.lower() for sourceFile in self.sourceFiles]

        if len(normalizedPaths) != len(set(normalizedPaths)):
            raise ValueError("The agent returned duplicate source-file paths.")

        return self


class AgentConfiguration(BaseModel):
    """Runtime configuration supplied by verilogAgents.py to the orchestrator."""

    agentName: str
    modelName: str

    @field_validator("agentName", "modelName")
    @classmethod
    def validateNonEmpty(cls, value: str) -> str:
        strippedValue = value.strip()

        if not strippedValue:
            raise ValueError("Agent configuration values may not be empty.")

        return strippedValue


class Candidate(BaseModel):
    """One generated RTL candidate and its experiment metadata."""

    candidateId: str
    generationId: str
    agentName: str
    modelName: str
    topModule: str
    language: Literal["systemverilog", "verilog"]
    sourceFiles: list[SourceFile] = Field(min_length=1, max_length=20)


class CandidateAssessment(BaseModel):
    """Judge-generated diagnosis and revision guidance for one candidate."""

    candidateId: str
    diagnosis: str
    feedback: str


class JudgeOutput(BaseModel):
    """Structured response produced directly by the judge LLM."""

    ranking: list[str]
    assessments: list[CandidateAssessment]


class JudgeResult(BaseModel):
    """Sanitized judge result returned to the workflow."""

    ranking: list[str]
    assessments: list[CandidateAssessment] = Field(default_factory=list)
    judgeError: str | None = None


class ValidationResult(BaseModel):
    """Normalized result from AMD compilation, simulation, and synthesis."""

    model_config = ConfigDict(extra="allow")

    candidateId: str | None = None
    generationId: str | None = None
    agentName: str | None = None
    modelName: str | None = None
    compilePassed: bool = False
    elaborationPassed: bool = False
    simulationPassed: bool = False
    synthesisPassed: bool = False
    simulationMetrics: dict[str, Any] = Field(default_factory=dict)
    synthesisMetrics: dict[str, Any] = Field(default_factory=dict)
    failurePhase: str | None = None
    error: str | None = None


class ScoreBreakdown(BaseModel):
    """Human-readable components of the deterministic objective score."""

    compile: float = 0.0
    elaboration: float = 0.0
    simulation: float = 0.0
    synthesis: float = 0.0
    timing: float = 0.0
    total: float = 0.0
