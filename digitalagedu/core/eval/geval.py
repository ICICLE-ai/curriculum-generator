"""G-Eval scoring (Liu et al., EMNLP 2023) of the same rubric as judge.py, with DeepEval's GEval metric: one call per
dimension with a fixed checklist (rubric_steps.yaml), and a score averaged over the judge's own probability for each
digit. DeepEval is imported only here and only when a week is scored, so nothing else depends on it."""
import math
import os
import re
from typing import Any, Dict, List, Optional

import yaml

from digitalagedu.core.eval.judge import materials
from digitalagedu.core.eval.load import WeekBundle
from digitalagedu.core.llm.ai_setup import llm_kwargs

# DeepEval reads these on import: no usage data to its makers, no reading our .env, no files in the job folder
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")
os.environ.setdefault("DEEPEVAL_DISABLE_DOTENV", "1")
os.environ.setdefault("DEEPEVAL_FILE_SYSTEM", "READ_ONLY")

# Written once by scripts/geval_steps.py and reviewed by a person; never regenerated per run, or scores drift
STEPS_PATH = os.path.join(os.path.dirname(__file__), "rubric_steps.yaml")
MIN_DIGIT_MASS = 0.5
_SCORE = re.compile(r'"score"\s*:\s*([1-5])\b')
TOP_LOGPROBS = 5  # the 1-5 scale has five candidates
LAST_STEP = ("Judge what students would learn: polish and length are not quality. In the reason, cite specific evidence "
             "(quotes, slide numbers, test names).")


def load_steps(rubric: List[Dict[str, Any]], path: str = STEPS_PATH) -> Dict[str, List[str]]:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"G-Eval scoring needs {path}: write it with scripts/geval_steps.py and review it")
    with open(path, encoding="utf-8") as f:
        steps = yaml.safe_load(f) or {}
    missing = [d["id"] for d in rubric if not steps.get(d["id"])]
    if missing:
        raise ValueError(f"{path} has no evaluation steps for {missing}")
    return steps


def _judge(client, model: str):
    """`model` on our LLM gateway as a DeepEval judge. `score` and `token` are the latest reply's score and its token."""
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.models.llms.multimodal import to_openai_content

    class GatewayJudge(DeepEvalBaseLLM):
        score: Optional[int] = None
        token: Any = None

        def load_model(self):
            return client.client  # the OpenAI client under instructor, whose create streams (silent calls get dropped)

        def get_model_name(self) -> str:
            return model

        def supports_multimodal(self) -> bool:
            return True

        def generate_raw_response(self, prompt: str, top_logprobs: int = TOP_LOGPROBS):
            self.score = self.token = None
            reply = self.model.chat.completions.create(
                model=model, messages=[{"role": "user", "content": to_openai_content(prompt)}], max_tokens=16384,
                logprobs=True, top_logprobs=top_logprobs, **llm_kwargs(model))
            tokens = (reply.choices[0].logprobs.content if reply.choices[0].logprobs else None) or []
            written = _SCORE.findall(reply.choices[0].message.content or "")
            if written:
                self.score = int(written[-1])
                self.token = next((t for t in reversed(tokens) if t.token == written[-1]), None)
            return reply, None

        # DeepEval calls these only when probabilities are unavailable, and would then report a whole number as if it
        # were a weighted score
        def generate(self, *args, **kwargs):
            raise RuntimeError(f"{model} returned no token probabilities, so G-Eval cannot weight its score")

        async def a_generate(self, *args, **kwargs):
            return self.generate()

    return GatewayJudge(model)


def _digit_mass(token: Any) -> float:
    """Total probability on 1-5 at the score token; near 0 means the judge was not really choosing a score there."""
    return sum(math.exp(t.logprob) for t in token.top_logprobs if t.token in tuple("12345")) if token else 0.0


def score_week(client, model: str, bundle: WeekBundle, slide_pngs: List[str], slide_texts: List[str],
               run_facts: str, student_level: str, rubric: List[Dict[str, Any]]) -> Dict[str, Any]:
    """judge.score_week's result, plus weighted, digit_mass and reliable per dimension. A dimension whose call fails
    is listed as missing; the others still count."""
    from deepeval.metrics import GEval
    from deepeval.metrics.g_eval import Rubric
    from deepeval.test_case import LLMTestCase, MLLMImage, SingleTurnParams

    steps = load_steps(rubric)
    judge = _judge(client, model)
    week = materials(bundle, slide_pngs, slide_texts, run_facts, student_level)
    case = LLMTestCase(input=f"Create one week of course materials for this student level: {student_level}",
                       actual_output="\n".join([week] + [str(MLLMImage(url=p)) for p in slide_pngs]))
    got: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    for d in rubric:
        try:
            metric = GEval(
                name=d["id"], model=judge, async_mode=False, top_logprobs=TOP_LOGPROBS,
                evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
                evaluation_steps=[f"The question to answer: {d['question']}", *steps[d["id"]], LAST_STEP],
                rubric=[Rubric(score_range=(int(k), int(k)), expected_outcome=v) for k, v in d["anchors"].items()])
            metric.measure(case, _show_indicator=False)
            weighted = 1 + 4 * metric.score  # DeepEval rescales the 1-5 rubric to 0-1; the raters' sheet uses 1-5
            mass = _digit_mass(judge.token)
            got[d["id"]] = {"dimension": d["id"], "evidence": metric.reason,
                            "score": judge.score or round(weighted), "weighted": weighted,
                            "digit_mass": mass, "reliable": mass >= MIN_DIGIT_MASS}
        except Exception as err:
            errors[d["id"]] = repr(err)
    if not got:
        raise RuntimeError(f"every dimension failed: {errors}")
    return {"scores": got, "missing_dimensions": list(errors), "errors": errors, "judged_without_images": not slide_pngs,
            "engine": f"deepeval {_version()}"}


def _version() -> str:
    from importlib.metadata import version
    return version("deepeval")
