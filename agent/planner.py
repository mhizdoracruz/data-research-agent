"""
DATA RESEARCH AND ANALYSIS AGENT
Task Planning Module (agent/planner.py)

Responsibilities:
1. Define strict Pydantic schemas matching PLANNER_SYSTEM_INSTRUCTION.
2. Convert natural-language research requests into structured, time-aware plans.
3. Enforce timestamp pairing, dependency tracking, and deterministic provenance.
"""

from typing import Literal
from pydantic import BaseModel, Field

from agent.brain import AgentBrain
from agent.prompts import PLANNER_SYSTEM_INSTRUCTION, build_planner_prompt


ToolName = Literal[
    "search_dataset",
    "download_dataset",
    "validate_and_clean",
    "statistical_analysis",
    "visualize",
    "generate_report",
]

TemporalGranularity = Literal["yearly", "monthly", "quarterly", "daily", "auto"]
StepStatus = Literal["pending", "in_progress", "completed", "failed"]


class PlanStep(BaseModel):
    """Single actionable step in the research workflow."""

    step_number: int = Field(..., ge=1)
    tool: Literal[
        "search_dataset",
        "download_dataset",
        "validate_and_clean",
        "statistical_analysis",
        "visualize",
        "generate_report",
    ]
    description: str
    status: Literal["pending", "in_progress", "completed", "skipped", "failed"] = "pending"


class TaskPlan(BaseModel):
    """Complete structured research and analysis plan."""

    research_question: str = Field(
        default="",
        description="Original research request supplied by the user",
    )
    has_local_file: bool = Field(
        default=False,
        description="Whether a local dataset was uploaded",
    )
    research_domain: str = Field(..., description="Academic or industry domain of the request")
    research_objective: str = Field(..., description="Clear statement of the analytical goal")
    primary_variables: list[str] = Field(
        ..., description="Core variables explicitly requested by the user"
    )
    related_variables: list[str] = Field(
        default_factory=list,
        description="Defensible analytical variables to consider if independently verified",
    )
    geographical_coverage: str | None = Field(
        default=None,
        description="Country, region, or scope requested (null if unspecified)",
    )
    start_year: int | None = Field(
        default=None,
        description="Requested start year as integer (null if unspecified)",
    )
    end_year: int | None = Field(
        default=None,
        description="Requested end year as integer (null if unspecified)",
    )
    granularity: TemporalGranularity = Field(
        ..., description="Detected frequency: yearly, monthly, quarterly, daily, or auto"
    )
    require_timestamp: bool = Field(
        default=True,
        description="Must always be True: every observation requires an attached timestamp",
    )
    search_queries: list[str] = Field(
        default_factory=list,
        description="2-3 targeted queries for time-indexed datasets (empty if local file only)",
    )
    statistical_methods: list[str] = Field(
        ..., description="Statistical methods appropriate to the data structure and question"
    )
    assumptions_and_limitations: list[str] = Field(
        default_factory=list,
        description="Explicit planning assumptions, ambiguities, or potential data gaps",
    )
    steps: list[PlanStep] = Field(..., description="Ordered execution steps from start to report")


class TaskPlanner:
    """Translates user queries into validated TaskPlan objects via AgentBrain."""

    def __init__(self, brain: AgentBrain | None = None):
        self.brain = brain or AgentBrain()

    def create_plan(self, user_query: str, has_local_file: bool = False) -> TaskPlan:
        """Generate a structured, time-stamped research plan for the user's query."""
        if not user_query or not user_query.strip():
            raise ValueError("Research query cannot be empty.")

        clean_query = user_query.strip()
        prompt = build_planner_prompt(
            user_query=clean_query,
            has_local_file=has_local_file,
        )

        plan = self.brain.think_structured(
            prompt=prompt,
            response_schema=TaskPlan,
            system_instruction=PLANNER_SYSTEM_INSTRUCTION,
            temperature=0.1,
        )

        # Deterministically set provenance and non-negotiable system invariants
        plan.research_question = clean_query
        plan.has_local_file = has_local_file
        plan.require_timestamp = True
        for step in plan.steps:
            step.status = "pending"

        return plan