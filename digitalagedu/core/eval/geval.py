"""G-Eval scoring (Liu et al., EMNLP 2023) of the same rubric as judge.py, with DeepEval's GEval metric: one narrow
question per call, fixed steps (rubric_steps.yaml), only the materials that question needs, and the mean of several
samples. The paper sampled GPT-4 the same way; token probabilities are not used, because our judge reasons first and is
already certain when it writes the digit. DeepEval is imported only here and only when a week is scored."""
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List

import yaml

from digitalagedu.core.eval.judge import level_and_objectives, SAMPLES, WORKERS, combine, material_parts, run_data, viewpoint
from digitalagedu.core.eval.load import WeekBundle
from digitalagedu.core.llm.ai_setup import llm_kwargs

# DeepEval reads these on import: no usage data to its makers, no reading our .env, no files in the job folder
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")
os.environ.setdefault("DEEPEVAL_DISABLE_DOTENV", "1")
os.environ.setdefault("DEEPEVAL_FILE_SYSTEM", "READ_ONLY")

STEPS_PATH = os.path.join(os.path.dirname(__file__), "rubric_steps.yaml")
# Added after every score's own steps
LAST_STEPS = [
    "List every problem the steps above turned up and where it is (slide number, function or test name, quote), or "
    "state that there are none. The reason must contain this list.",
    # Without the last sentence, 3 of 5 live minimax replies wrote the score first
    "Weigh that list against the rubric, and only then choose the score. In the JSON, write \"reason\" before \"score\".",
]


def load_steps(rubric: List[Dict[str, Any]], path: str = STEPS_PATH) -> Dict[str, List[str]]:
    with open(path, encoding="utf-8") as f:
        steps = yaml.safe_load(f) or {}
    missing = [d["id"] for d in rubric if not steps.get(d["id"])]
    if missing:
        raise ValueError(f"{path} has no evaluation steps for {missing}")
    return steps


def _judge(client, model: str, samples: int):
    """`model` on our LLM gateway as a DeepEval judge. The first call asks for all the samples in one request; each
    call then returns the next one, so DeepEval builds one prompt and parses every sample itself."""
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.models.llms.multimodal import to_openai_content

    class GatewayJudge(DeepEvalBaseLLM):
        def __init__(self):
            self.waiting: List[str] = []
            self.left = samples
            super().__init__(model)

        def load_model(self):
            return client.client  # the OpenAI client under instructor, whose create streams (silent calls get dropped)

        def get_model_name(self) -> str:
            return model

        def supports_multimodal(self) -> bool:
            return True

        def supports_log_probs(self) -> bool:
            return False

        def generate(self, prompt: str, schema=None) -> str:
            if not self.waiting:  # also when the gateway sent fewer samples than asked
                reply = self.model.chat.completions.create(
                    model=model, messages=[{"role": "user", "content": to_openai_content(prompt)}], max_tokens=16384,
                    n=self.left, temperature=1, top_p=1, **llm_kwargs(model))
                self.waiting = [c.message.content or "" for c in reply.choices]
            self.left -= 1
            return self.waiting.pop(0)

        async def a_generate(self, *args, **kwargs):
            return self.generate(*args, **kwargs)

    return GatewayJudge()


def _score_dimension(client, model: str, d: Dict[str, Any], steps: List[str], parts: Dict[str, str],
                     slide_pngs: List[str], context: str, facts: str, samples: int) -> Dict[str, Any]:
    from deepeval.metrics import GEval
    from deepeval.metrics.g_eval import Rubric
    from deepeval.test_case import LLMTestCase, MLLMImage, SingleTurnParams

    sees = d.get("sees") or list(parts)
    images = [str(MLLMImage(url=p)) for p in slide_pngs] if "slides" in sees else []
    fields = [SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT] + ([SingleTurnParams.CONTEXT] if d.get("run_data") else [])
    case = LLMTestCase(input=context, actual_output="\n\n".join([parts[k] for k in parts if k in sees] + images),
                       context=[facts] if d.get("run_data") else None)
    metric = GEval(
        name=d["id"], model=_judge(client, model, samples), async_mode=False, evaluation_params=fields,
        evaluation_steps=[viewpoint(), f"The one question to answer: {d['question']}", *steps, *LAST_STEPS],
        rubric=[Rubric(score_range=(int(k), int(k)), expected_outcome=v) for k, v in d["anchors"].items()])
    got, errors = [], []
    for _ in range(samples):
        try:
            metric.measure(case, _show_indicator=False)
            # DeepEval rescales the 1-5 rubric to 0-1
            got.append({"score": round(1 + 4 * metric.score, 3), "evidence": metric.reason})
        except Exception as err:
            errors.append(repr(err))
    return combine(got, samples, errors)


def score_week(client, model: str, bundle: WeekBundle, slide_pngs: List[str], slide_texts: List[str],
               run_facts: str, student_level: str, rubric: List[Dict[str, Any]], samples: int = SAMPLES) -> Dict[str, Any]:
    """judge.score_week's result. A dimension with too few good samples is listed as missing; the others still count."""
    steps = load_steps(rubric)
    parts = material_parts(bundle, slide_pngs, slide_texts)
    context = level_and_objectives(bundle, student_level)
    _version()  # imports DeepEval once, before the threads
    scores: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {d["id"]: pool.submit(_score_dimension, client, model, d, steps[d["id"]], parts, slide_pngs, context,
                                     run_data(run_facts), samples) for d in rubric}
        for name, job in jobs.items():
            try:
                scores[name] = {"dimension": name, **job.result()}
            except Exception as err:
                errors[name] = repr(err)
    if not scores:
        raise RuntimeError(f"every dimension failed: {errors}")
    return {"scores": scores, "missing_dimensions": list(errors), "errors": errors,
            "judged_without_images": not slide_pngs, "engine": f"deepeval {_version()}"}


def _version() -> str:
    import deepeval.metrics  # noqa: F401
    from importlib.metadata import version
    return version("deepeval")
