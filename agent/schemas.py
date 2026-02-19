from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field


# ---------- Planner plan.json schema (compatible with yours) ----------

class PlanStep(BaseModel):
    id: str
    title: str
    rationale: str
    files_to_create_or_modify: List[str] = Field(default_factory=list)
    commands_to_run: List[str] = Field(default_factory=list)
    acceptance_criteria: List[str] = Field(default_factory=list)


class PlanOutput(BaseModel):
    objective: str
    assumptions: List[str] = Field(default_factory=list)
    constraints: List[str] = Field(default_factory=list)
    architecture: Optional[str] = None
    project_type: Literal["webapi", "console", "library", "worker", "unknown"] = "unknown"
    target_framework: str = "net8.0"
    solution_structure: List[str] = Field(default_factory=list)
    steps: List[PlanStep]
    risks: List[str] = Field(default_factory=list)
    open_questions: List[str] = Field(default_factory=list)


# ---------- tasks.json schema (compatible with yours) ----------

class TaskItem(BaseModel):
    title: str
    detail: str
    owner: Literal["human", "agent"] = "agent"
    order: int = 0


class TaskList(BaseModel):
    tasks: List[TaskItem]


# ---------- Code generation I/O ----------

class CodeGenRequest(BaseModel):
    step_id: str
    step_title: str
    objective: str
    target_framework: str
    architecture: Optional[str]
    constraints: List[str]
    files: List[str]
    repo_tree_hint: List[str] = Field(default_factory=list)
    build_errors: Optional[str] = None


class CodeGenResponse(BaseModel):
    files: dict[str, str]
    notes: List[str] = Field(default_factory=list)


# ---------- Optional: mapping tasks -> plan steps (LLM output) ----------

class TaskToStepsMapping(BaseModel):
    task_title: str
    task_detail: str
    step_ids: List[str] = Field(default_factory=list)