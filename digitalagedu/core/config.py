from pathlib import Path
from typing import List, Literal, Optional, Dict, Any, Union
import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

# -----------------------------------------------------
# Topic Model
# -----------------------------------------------------
class Topic(BaseModel):
    name: str
    description: str
    project: str
    dataset_metadata: Optional[Dict[str, Any]] = None


# -----------------------------------------------------
# Models Making up The Root Model
# -----------------------------------------------------
class ProjectModel(BaseModel):
    domain: str
    context_statement: str
    use_case: Optional[str] = None

class DatasetModel(BaseModel):
    root_path: str
    structure: Optional[str] = None
    train_split: Optional[float] = None
    validation_split: Optional[float] = None
    ignore_list: Optional[List[str]] = None
    save_class_mapping: Optional[bool] = True

class OutputModel(BaseModel):
    directory: str
    save_plots: Optional[bool] = None
    artifact_path: Optional[str] = None

class LLMModels(BaseModel):
    """NRP managed LLM per Phase 2 role; any role can be overridden in YAML under execution.llm_models."""
    planner: str = "deepseek-v4-flash"  # syllabus/contract (Agent 0) + problem statement
    coder: str = "glm-5"  # QA tests, reference solutions, starter code, repairs
    arbiter: str = "deepseek-v4-flash"  # a different family from the coder, so it doesn't judge its own model's code
    # sees slide screenshots, so it must accept images (glm-5 does not). gemma, not deepseek: ~2x faster (median 43 vs
    # 86 s) and the same final decision on 62% of 50 slides in the review test (job af5759b7, scripts/vlm_review_test)
    slide_reviewer: str = "gemma"
    # reads each finished slide and its notes for false statements; not the slides' model family. glm-5 caught 6 of 11
    # known mistakes at ~20 s a slide, gemma 7 at ~95 s (2026-12-24, one deck)
    fact_checker: str = "glm-5"
    # slide code and edits. qwen3-small since Dec 7 2026: NRP moved it to Qwen3.8-27B, which streamed 126 tok/s (deepseek
    # 48) with images and sat nearly idle while deepseek ran ~96 requests. Switched without an A/B test (schedule): the
    # older qwen3-small wrote buggy chart code and ignored length limits, so if decks get worse, revert to
    # "deepseek-v4-flash" (Dec 5 benchmark: deck 40-50 min/week)
    slides: str = "deepseek-v4-flash"
    # Pedagogy-eval judge, quiz writer and simulated learner: a third family (neither glm-5 nor deepseek, whose work it
    # scores) that accepts images. minimax since 2026-12-20: NRP dropped kimi (gateway 404), and minimax is the strongest
    # remaining vision model outside both families; it also returns logprobs (for G-Eval scoring). Fallback: qwen
    # (eval/run.py FALLBACK_JUDGE)
    judge: str = "minimax"


class ExecutionModel(BaseModel):
    environment: Optional[str] = None
    device: str
    batch_size: int
    image_size: int
    max_samples: Optional[int] = None
    seed: Optional[int] = None
    # --- W&B Setup ---
    use_wandb: Optional[bool] = False
    use_profiler: Optional[bool] = False
    wandb_project: Optional[str] = "digitalagedu"
    # --- Phase 2 LLM Setup ---
    use_llm: Optional[bool] = True
    # The project's LLM proxy (holds the NRP key; callers send their Tapis token). Set to
    # https://ellm.nrp-nautilus.io/v1 with NRP_LLM_API to call NRP directly
    llm_base_url: Optional[str] = "https://smartcurriculumdesigner.pods.icicleai.tapis.io/llm/v1"
    llm_models: LLMModels = Field(default_factory=LLMModels)
    # Concurrent requests allowed per NRP model across the whole run (NRP fair use: glm-5 is 2 per user, doubled to 4
    # for SDSC/Internet2 affiliates; this key ran 6 at once without throttling on 2026-11-03); models not listed are uncapped
    llm_concurrency: Dict[str, int] = Field(default_factory=lambda: {"glm-5": 4})
    parallel_weeks: Optional[int] = None  # weeks built at once after their problem statements; None = the coder's cap
    # Lesson evaluation (digitalagedu/core/eval) always scores finished weeks into exercises/evaluation/ after Phase 2;
    # log-only, never changes generation or the run's outcome. On Tapis it is its own CPU job with
    # tapis_handoff.EVAL_BUDGET_MINUTES; this budget is for inline (local) runs and revisions, and stops starting new weeks
    pedagogy_eval_minutes: Optional[float] = 60
    # Quality gates between Phase 2 steps (core/llm/gates.py, dev/plans/quality_gates.md): "log" records their
    # findings in each week's log, trace and <module>_gates.json without changing generation; "off" skips them
    quality_gates: Literal["log", "off"] = "log"
    # --- Qdrant Cloud RAG Setup ---
    use_qdrant_rag: Optional[bool] = True
    qdrant_endpoint: Optional[str] = "https://digitalageduvdb.pods.icicleai.tapis.io"
    qdrant_collection: Optional[str] = "digitalagedu_rag_knowledge"
    qdrant_top_k: Optional[int] = 5


class PipelineStageModel(BaseModel):
    name: str
    active: bool
    task_type: str
    module: Optional[str] = None
    model_path: Optional[str] = None
    prompt: Optional[str] = None
    target_metric: Optional[str] = None

class PipelineModel(BaseModel):
    stages: List[PipelineStageModel]

class ResourceModel(BaseModel):
    name: str
    url: str

# -----------------------------------------------------
# Curriculum Module Model
# -----------------------------------------------------
class CurriculumModuleModel(BaseModel):
    id: str
    week: Optional[int] = Field(None, ge=1, le=24, description="Target week number.")
    weeks: Optional[int] = Field(None, ge=1, le=24, description="Duration in weeks or week alias.")
    title: Optional[str] = None
    context: Optional[str] = None
    difficulty: Optional[str] = None
    estimated_days: Optional[float] = Field(None, gt=0, description="Estimated number of days spent on this module.")
    learning_outcomes: Optional[List[str]] = Field(default_factory=list, description="Target student learning outcomes.")



# -----------------------------------------------------
# Curriculum Model
# -----------------------------------------------------
class CurriculumConfig(BaseModel):
    subject: str
    grade: Optional[Union[int, str]] = Field(10, description="Target grade or academic level")
    target_level: Optional[str] = None
    weeks: Optional[int] = Field(
        None, description="Optional number of weeks; if not provided, calculated dynamically if modules provided"
    )

    modules: Optional[List[CurriculumModuleModel]] = None
    topics: List[Topic] = []  # Default to empty list for modules-only configs
    resources: Optional[List[ResourceModel]] = None

    @field_validator("weeks")
    @classmethod
    def check_weeks_range(cls, value):
        if value is not None:
            if value < 4 or value > 24:
                raise ValueError("Curriculum weeks must be between 4 and 24")
        return value

    @property
    def level(self) -> str:
        """The students' level for prompts: the portal's target_level, else grade (a bare number reads as a grade)."""
        level = str(self.target_level or self.grade or 10).strip()
        return f"Grade {level}" if level.isdigit() else level

# -----------------------------------------------------
# Root Model
# -----------------------------------------------------
class RootConfig(BaseModel):
    project: Optional[ProjectModel] = Field(default_factory=lambda: ProjectModel(domain="General AI", context_statement="General AI Curriculum"))
    dataset: Optional[DatasetModel] = Field(default_factory=lambda: DatasetModel(root_path="."))
    output: Optional[OutputModel] = Field(default_factory=lambda: OutputModel(directory="./output"))
    pipeline: Optional[PipelineModel] = Field(default_factory=lambda: PipelineModel(stages=[]))
    execution: Optional[ExecutionModel] = Field(default_factory=lambda: ExecutionModel(device="cpu", batch_size=16, image_size=518))
    curriculum: CurriculumConfig

    @model_validator(mode='after')
    def resolve_implicit_pipeline_defaults(self):
        project = self.project
        pipeline = self.pipeline

        if project and pipeline and pipeline.stages:
            use_case_clean = project.use_case.lower().replace(" ", "_") if project.use_case else "general"
            for stage in pipeline.stages:
                # 1. Resolve missing Modules based on stage name
                if not stage.module:
                    if stage.name == "Classification":
                        stage.module = "curriculum_resources.classification.solution"
                    elif stage.name == "Segmentation":
                        stage.module = "curriculum_resources.segmentation.solution"
                    elif stage.name in ["VisionQA", "VisualXAI"]:
                        stage.module = "curriculum_resources.xai.solution"

                # 2. Resolve missing Model Paths dynamically
                if not stage.model_path:
                    if stage.name in ["Classification", "VisualXAI"]:
                        stage.model_path = f"models/dinov2_{use_case_clean}_classifier.pth"
                    elif stage.name == "Segmentation":
                        stage.model_path = "models/sam_vit_b.pth"
        return self

    

# -----------------------------------------------------
# Loader Function
# -----------------------------------------------------
def load_config(config_path: str) -> RootConfig:
    path = Path(config_path)

    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(path, "r") as f:
        data = yaml.safe_load(f)

    config = RootConfig(**data)
    return config