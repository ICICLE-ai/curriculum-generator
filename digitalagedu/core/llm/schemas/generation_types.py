from pydantic import BaseModel, Field, model_validator
from typing import List, Literal, Optional


class ComponentSpec(BaseModel):
    """Specification of an individual class, function, or data structure within a subsystem"""
    name: str = Field(description="Name of the function, class, or data structure (e.g. 'validate_batch', 'DataBatchConfig', 'ClassifierModel')")
    kind: str = Field(description="Type of symbol: 'function' | 'class' | 'dataclass'")
    signature: str = Field(description="Complete Python signature with type hints (e.g. 'def validate_batch(samples: list) -> bool:')")
    description: str = Field(description="Concise description of the component's role and responsibility")

class MilestoneSubsystem(BaseModel):
    """A substantive engineering subsystem within the mini-project, containing cooperating components"""
    milestone_num: int = Field(description="Milestone number (1, 2, or 3)")
    title: str = Field(description="Descriptive title of the subsystem")
    objective: str = Field(description="Specific learning outcome addressed by this subsystem")
    objective_indices: List[int] = Field(
        default_factory=list,
        description="0-based indices into learning_objectives of the objectives this subsystem teaches",
    )
    components: List[ComponentSpec] = Field(description="Cluster of cooperating classes, functions, or data structures that form this subsystem")

class ProblemStatementSchema(BaseModel):
    """Schema for Agent 0: Curriculum Director / Problem Formulation Agent"""
    title: str = Field(description="Domain-grounded title of the coding exercise")
    domain_context: str = Field(description="Summary of Phase 1 dataset, task, and class labels derived dynamically from telemetry")
    problem_statement: str = Field(description="Detailed exercise directive focusing on domain challenge and Phase 1 failure modes")
    learning_objectives: List[str] = Field(description="2-3 specific learning outcomes based on Bloom's taxonomy")
    milestone_subsystems: List[MilestoneSubsystem] = Field(
        default_factory=list,
        description="3 substantive milestone subsystems, each containing multiple cooperating classes and functions"
    )
    pipeline_orchestrator_signature: str = Field(
        default="def run_pipeline() -> dict:",
        description="Signature of the overarching pipeline orchestrator function connecting all 3 subsystems"
    )
    target_input_shape: Optional[str] = Field(None, description="Optional input contract or data dimensions")
    target_output_shape: Optional[str] = Field(None, description="Optional output contract or return format")
    suggested_focus: str = Field(description="Core technical implementation focus")
    source_artifacts: List[str] = Field(
        default_factory=list,
        description="Stable artifact IDs from the workflow provenance manifest that ground this module (e.g. ['artifact_run_42_parallel_telemetry'])"
    )
    markdown_overview: str = Field(description="Comprehensive Markdown document (.md) explaining concepts, telemetry connections, and student objectives")

class AgentZeroContract(ProblemStatementSchema):
    """Agent 0's reply, validated: instructor re-asks with the error when the contract is structurally incomplete.
    Run 2736's Week 1 contract came back with 0 milestones; the plain schema accepted it, QA got an empty test plan
    and the week its weakest tests and scaffolding. Used only as Agent 0's response_model, so contracts built
    elsewhere (tests, saved runs) keep the plain schema. Whether every objective is served is checked by the
    quality gate G1 (log-only), not here, so a re-ask loop can't cost the week."""

    @model_validator(mode="after")
    def _complete(self):
        n = len(self.learning_objectives)
        problems = []
        if len(self.milestone_subsystems) < 3:
            problems.append(f"milestone_subsystems has {len(self.milestone_subsystems)} entries; write 3")
        for m in self.milestone_subsystems:
            if not m.components:
                problems.append(f"milestone {m.milestone_num} has no components; give it its functions/classes")
            if not m.objective_indices:
                problems.append(f"milestone {m.milestone_num} has no objective_indices; list the objectives it teaches")
            bad = [i for i in m.objective_indices if not 0 <= i < n]
            if bad:
                problems.append(f"milestone {m.milestone_num} objective_indices {bad} are not 0..{n - 1}")
        if problems:
            raise ValueError("; ".join(problems))
        return self


class ArbiterVerdictSchema(BaseModel):
    """Arbiter ruling on a failure that survived a repair: which side is wrong, and how to fix it."""
    # Field order matters: the model writes its reasoning before committing to a fault
    rationale: str = Field(description="Evidence from the contract, test, solution and error supporting the ruling")
    fix_directive: str = Field(description="Concrete instruction for the agent at fault (or for revising the contract)")
    fault: Literal["test", "solution", "contract"] = Field(
        description="The file your fix_directive changes: 'test' (the unit tests), 'solution' (the reference solution), 'contract' (the contract itself)"
    )

class ValidatedExerciseSchema(BaseModel):
    """Exercise bundle written to <module>_generated.json once the sandbox has verified it (see main.py)."""
    title: str = Field(description="Title of the coding exercise")
    instructions: str = Field(description="Problem statement and student directives")
    starter_code: str = Field(description="Starter Python skeleton code containing TODO comments")
    solution_code: str = Field(description="Complete Python reference solution code. Must start with required imports.")
    unit_test: str = Field(description="Standalone Python unit tests with assertions to verify solution_code.")


class ModuleManifestSchema(BaseModel):
    """
    Formal Pydantic contract for [module_id]_manifest.json enforcing
    all Table 1 provenance and governance fields. Missing or empty required
    fields trigger a ValidationError rather than serializing incomplete null data.
    """
    module_id: str = Field(..., min_length=1, description="Unique identifier for the curriculum module")
    title: str = Field(..., min_length=1, description="Human-readable module title")
    academic_week: int = Field(..., ge=1, description="Target curriculum week (>= 1)")
    difficulty: str = Field(..., min_length=1, description="Pedagogical difficulty level")
    workflow_run_id: str = Field(..., min_length=1, description="Identifies the source execution run")
    dataset_version: str = Field(..., min_length=1, description="Identifies the dataset context")
    model_version: str = Field(..., min_length=1, description="Identifies the model context")
    configuration_hash: str = Field(..., min_length=1, description="Cryptographic SHA-256 hash of workflow configuration")
    source_artifacts: List[str] = Field(..., min_length=1, description="List of validated artifact IDs linked to this module")
    learning_objective_tags: List[str] = Field(..., min_length=1, description="Pedagogical objective tags")
    learner_role: str = Field(..., min_length=1, description="Target learner role (e.g., student_practitioner)")
    permitted_representation: str = Field(..., min_length=1, description="Permitted representation format")
    selection_rule: str = Field(..., min_length=1, description="Pedagogical artifact selection rule")
    validation_status: str = Field(default="VERIFIED", pattern="^(VERIFIED|FAILED)$", description="Workflow validation status")
    binding_rule: Optional[str] = Field(default=None, description="How source_artifacts were bound: agent0 (its own choice) or a fallback (lineage.resolve_source_artifacts); None in older manifests")

