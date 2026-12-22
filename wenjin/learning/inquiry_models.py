"""Task contracts and immutable artifact snapshots; no mastery or grade fields."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NumericRule(StrictModel):
    left: str = Field(min_length=1, max_length=200)
    operator: Literal["eq", "le", "ge"] = "eq"
    right: str = Field(min_length=1, max_length=200)


class ArtifactCriterion(StrictModel):
    id: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$")
    description: str = Field(min_length=1, max_length=600)
    rule: NumericRule | None = None


class InquiryMilestone(StrictModel):
    id: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=120)
    deliverable: str = Field(min_length=1, max_length=1000)
    objective_ids: list[str] = Field(default_factory=list, max_length=12)
    depends_on: list[str] = Field(default_factory=list, max_length=8)


class InquirySpec(StrictModel):
    title: str = Field(min_length=1, max_length=160)
    problem: str = Field(min_length=1, max_length=3000)
    deliverable: str = Field(min_length=1, max_length=1500)
    constraints: list[str] = Field(default_factory=list, max_length=12)
    time_budget: str = Field(default="", max_length=600)
    criteria: list[ArtifactCriterion] = Field(min_length=1, max_length=12)
    milestones: list[InquiryMilestone] = Field(min_length=1, max_length=10)

    @field_validator("constraints")
    @classmethod
    def bound_constraints(cls, values):
        if any(not v.strip() or len(v) > 600 for v in values):
            raise ValueError("每项约束需为1-600字")
        return values

    @model_validator(mode="after")
    def coherent(self):
        for values in (self.criteria, self.milestones):
            if len({v.id for v in values}) != len(values):
                raise ValueError("标准或里程碑编号不能重复")
        seen = set()
        for milestone in self.milestones:
            if not set(milestone.depends_on) <= seen:
                raise ValueError("里程碑依赖只能指向前面的阶段")
            if len(set(milestone.objective_ids)) != len(milestone.objective_ids):
                raise ValueError("关联知识点不能重复")
            seen.add(milestone.id)
        return self


class ContractVersion(StrictModel):
    version: int
    spec: InquirySpec
    digest: str
    goal_version: int
    context_signature: str
    at: float


class ArtifactVersion(StrictModel):
    version: int
    milestone_id: str
    parent: int
    content: str = Field(min_length=1, max_length=24000)
    values: dict[str, str] = Field(default_factory=dict, max_length=30)
    source_ids: list[str] = Field(default_factory=list, max_length=12)
    contribution: Literal["learner_reported", "ai_generated", "mixed", "imported", "unknown"]
    note: str = Field(default="", max_length=600)
    digest: str
    contract_version: int
    at: float
    session_id: str = ""
    turn_id: str = ""


class InquiryReview(StrictModel):
    id: str
    artifact_version: int
    artifact_digest: str
    contract_version: int
    contract_digest: str
    context_signature: str
    at: float
    results: list[dict] = Field(max_length=12)
    status: Literal["needs_revision", "inconclusive", "suggested_ready", "checked"]
    model: str = ""
    limitations: list[str] = Field(default_factory=list)


class InquiryRun(StrictModel):
    id: str
    version: int = 1
    created_at: float
    updated_at: float
    state: Literal["draft", "active", "paused", "completed", "archived"] = "draft"
    proposal: InquirySpec | None = None
    proposal_authority: Literal["learner", "tutor_model"] = "learner"
    proposal_session: str = ""
    proposal_turn: str = ""
    contracts: list[ContractVersion] = Field(default_factory=list)
    current_milestone: str = ""
    milestone_states: dict[str, str] = Field(default_factory=dict)
    artifacts: list[ArtifactVersion] = Field(default_factory=list)
    reviews: list[InquiryReview] = Field(default_factory=list)
    decisions: list[dict] = Field(default_factory=list)
    activities: list[dict] = Field(default_factory=list)
    requests: dict[str, str] = Field(default_factory=dict)


class InquiryCommand(StrictModel):
    action: Literal[
        "propose",
        "confirm",
        "focus",
        "save",
        "restore",
        "milestone",
        "pause",
        "resume",
        "finish",
        "archive",
        "expose",
        "next",
    ]
    source_revision: StrictInt = Field(ge=0)
    request_id: str = Field(min_length=8, max_length=120)
    task_id: str = Field(default="", max_length=100)
    spec: InquirySpec | None = None
    milestone_id: str = Field(default="", max_length=60)
    parent_version: StrictInt = Field(default=0, ge=0)
    artifact_version: StrictInt = Field(default=0, ge=0)
    content: str = Field(default="", max_length=24000)
    values: dict[str, str] = Field(default_factory=dict, max_length=30)
    source_ids: list[str] = Field(default_factory=list, max_length=12)
    contribution: Literal["learner_reported", "mixed", "imported", "unknown"] = "learner_reported"
    status: Literal["todo", "in_progress", "done"] = "in_progress"
    reason: str = Field(default="", max_length=600)
