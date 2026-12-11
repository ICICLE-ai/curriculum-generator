# Smart Curriculum Designer

An AI-driven educational framework that integrates automated curriculum generation with an end-to-end computer vision pipeline, enabling learning for high school and undergraduate students combining domain agnostic datasets with machine learning and AI concepts.

### License

[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](../LICENSE) 

**Tags:** `AI4CI`, `CI4AI`, `Foundation-AI`, `Visual-Analytics`

## References

- [Tapis v3 — HPC job execution framework](https://tapis-project.org)
- [DINOv2 — Learning Robust Visual Features without Supervision](https://github.com/facebookresearch/dinov2)
- [Segment Anything (SAM) — Meta AI Foundation Model](https://github.com/facebookresearch/segment-anything)
- [San Diego Supercomputer Center (SDSC Expanse)](https://www.sdsc.edu/support/user_guides/expanse.html)
- [Ohio Supercomputer Center (OSC)](https://www.osc.edu/)
- [ICICLE AI Institute](https://icicle.ai/)

## Acknowledgements
*Developed at The Ohio State University (Systems and AI Lab, advised by Dr. Hari Subramoni), subsequently submitted to and implemented as part of the AI Presidential Challenge, with domain expertise and educator feedback from Dr. Scott Shearer and Dr. Lisa Abrams, and pilot deployment support from the Columbus School for Girls.*

## Issue reporting

Please open an issue at [github.com/ICICLE-ai/curriculum-generator/issues](https://github.com/ICICLE-ai/curriculum-generator/issues) with a description of the problem, steps to reproduce, and any relevant logs from pipeline runs or cluster jobs.

## Tutorials

- **Step-by-Step Tutorials & Deployment:** [HOW_TO_USE.md](./HOW_TO_USE.md)
- **YAML Configuration Guide & Reference:** [YAML_CONFIG_GUIDE.md](./YAML_CONFIG_GUIDE.md)
- **Curriculum Modules Guide (what each week contains):** [TEMPLATES_GUIDE.md](./TEMPLATES_GUIDE.md)

---

### Project Philosophy: The Pipeline is the Curriculum

Traditional AI education frequently treats machine learning as a simplified black box using sterile datasets that mask real-world data science challenges. DigitalAgEdu adheres to the principle that **the pipeline itself is the curriculum**. 

Rather than working on generic toy examples, learners execute an end-to-end foundation model pipeline on authentic domain datasets (agriculture, dermatology, disaster response, etc.). The metrics, class imbalances, confusion matrices, and segmentation masks generated during execution are dynamically injected into scaffolded Python exercises. Students dissect, recreate, optimize, and explain the exact stages they just witnessed.

```
       Image Dataset (Any Domain / Kaggle / Tapis)
                          │
                          ▼
    [1] Dataset Ingestion         (Class discovery, validation, sample audits)
                          │
                          ▼
    [2] DINOv2 Classification     (Transfer learning & robust visual representation)
                          │
                          ▼
    [3] SAM Segmentation          (Promptable region-of-interest mask extraction)
                          │
                          ▼
    [4] Grad-CAM Explainability   (Class activation heatmaps & visual evidence)
                          │
                          ▼
    [5] Artifact Packaging        (curriculum.json, syllabus markdown, results.csv, assets)
                          │
                          ▼
    [6] Multi-Agent Synthesis     (Multi-week syllabus & widescreen lecture slides)
                          │
                          ▼
    [7] Exercise Scaffolding      (Scaffolded starter code & PyTorch solutions)
                          │
                          ▼
    [8] Sandboxed Verification    (Unit tests, self-healing repairs & an independent Arbiter)
```

### End-to-End Architecture

The DigitalAgEdu architecture consists of decoupled modular systems:

- **Orchestrator & Scanner (`digitalagedu/core/`):** Ingests YAML configurations, parses image directories, computes class distributions, and validates execution readiness.
- **Foundation Vision Pipeline (`curriculum_resources/`):** Houses execution stages for DINOv2 classification (`curriculum_resources/classification/`), SAM segmentation (`curriculum_resources/segmentation/`), and Grad-CAM visual explainability (`curriculum_resources/xai/`).
- **Autonomous Multi-Agent Curriculum Engine (`digitalagedu/core/llm/`):** Cooperating AI agents (Syllabus Architect, Problem Formulation, QA, Coder, an independent Arbiter, and a Presentation Designer) authoring lesson overviews, scaffolded coding exercises, reference solutions, sandboxed unit tests, and lecture slides.
- **Smart Curriculum Designer Web Portal (`frontend/`):** Visual web application delivering interactive pipeline design, 1-click HPC cluster job submission via Tapis v3, and live pipeline stage monitoring.
- **Supercomputing Infrastructure:** Managed job execution on SDSC Expanse with Lustre high-performance scratch storage and Slurm GPU allocation.

### Computer Vision Foundation Models

- **DINOv2 (Vision Transformer Backbone):** Utilizes self-supervised Vision Transformers (ViT) to extract domain-invariant image representations. Enables high classification precision without requiring massive labeled training sets.
- **Segment Anything Model (SAM):** Generates zero-shot promptable segmentation masks to isolate regions of interest (e.g. lesion borders, leaf foliage, flood zones).
- **Grad-CAM (Visual Explainability):** Generates gradient-weighted class activation mapping (CAM) heatmaps to highlight exact visual regions influencing classification decisions, teaching students interpretability and saliency analysis.

### Autonomous Curriculum Generation Process

The generation engine in `digitalagedu/core/llm/` operates via a multi-agent, Test-Driven Development (TDD) workflow that grounds educational content directly in empirical pipeline telemetry:

1. **Telemetry & Provenance Ingestion:** Loads execution telemetry from the computer vision stages (`results.csv`, confusion matrix heatmaps, segmented mask fixtures, class distributions, and runtime performance).
2. **Syllabus Architecture:** When explicit modules are not pre-defined in YAML, the Syllabus Architect agent reviews dataset metadata and performance characteristics to formulate a multi-week academic syllabus (`syllabus_plan.json`, `course_syllabus.md`) with progressive difficulty.
3. **Agent 0 (Problem Formulation & Subsystem Contracts):** Deconstructs each weekly topic into concrete student learning objectives, domain context, and formal subsystem component contracts (`[topic]_overview.md`), linking each topic to verified workflow artifact IDs (`[topic]_manifest.json`).
4. **Agent 2 (Test-First QA Specification):** In accordance with TDD principles, Agent 2 writes unit tests *before* code implementation. The test suite asserts tensor shapes, return types, and algorithmic behavior based on the subsystem contracts (`[topic]_test.py`).
5. **Agent 1 (Reference Solution Synthesis):** Implements the complete PyTorch reference solution designed to pass the unit tests authored by Agent 2 (`[topic]_solution.py`).
6. **Execution Sandbox Verification & Self-Healing:** The synthesized solution and unit tests are executed inside an isolated runtime sandbox (`run_in_sandbox`). If a test fails, the failure is traced to either the tests or the solution and sent back to the agent that wrote it (Agent 2 or Agent 1). A failure that survives a repair goes to an independent Arbiter, an AI model from a different family than the one writing the code, which rules whether the tests, the solution or the week's contract is wrong. If the contract is at fault, Agent 0 rewrites it and the week is rebuilt. Only a week that passes every test goes on to starter code and slides (`[topic]_verification.json`).
7. **Exercise Scaffolding:** From the verified reference solution, student starter code is generated with guided docstrings, `# TODO` implementation milestones, and structural type hints (`[topic]_exercise.py`).
8. **Automated 16:9 Presentation Synthesis:** The Presentation Designer synthesizes structured presentation schemas incorporating pipeline diagrams, evaluation metrics, and theoretical concepts into formatted widescreen PowerPoint slide decks (`[topic]_presentation.pptx`). Each slide plots only this run's real data, and a vision-capable AI reviewer checks a screenshot of every slide for readability before it is kept.
9. **Cumulative Memory Ledger:** Updates a state ledger across academic weeks, ensuring subsequent modules build upon concepts introduced in earlier weeks without redundant backtracking.
10. **Packaging & Lineage Reconciliation:** Packages student dependencies (`requirements.txt`), master curriculum syllabi (`curriculum.json`, `curriculum_[level].md`), and reconciles bidirectional artifact lineage into `provenance.json`. Every week also gets a W3C PROV generation trace (`[topic]_generation_trace.json`) recording each AI request, code version, test run and repair, so instructors can see exactly how its materials were produced.
11. **Lesson Review:** After the run, a separate job scores every finished week against a teaching rubric with an AI judge from a third model family, checks objective coverage and step-by-step scaffolding, and turns the results into plain-English findings (`exercises/evaluation/`). It only reports, and never changes the materials.

### Smart Curriculum Designer Web Portal

The framework includes a modern web portal providing visual workflows for educators and students:

- **Assistant:** A chat assistant that plans a course with you in plain language, finds or downloads a dataset, submits the run, re-runs the lesson-building phase, and walks you through the Lesson Review's findings.
- **Config Studio:** Visual curriculum designer with 4-step segmented navigation (`Course & Data`, `Syllabus`, `Weekly Labs`, `Lab Settings`), pre-configured domain presets (Crop Leaf Disease Detection, Skin Lesion Diagnostics, Food & Nutrition Image AI), dynamic cluster dataset scanning via Tapis Files API, and a live YAML preview with export capabilities.
- **HPC Job Submission:** 1-click job submission to SDSC Expanse using the Tapis v3 Jobs API. Automatically synchronizes cluster scratch roots, config file locations, Slurm GPU allocation (`--gpus=1`), and Slurm project accounts (`-A uot260`).
- **Live Pipeline Monitor:** Real-time stage stepper telemetry tracking active pipeline progression (`dataset_ingestion` → `classification` → `segmentation` → `curriculum_synthesis` → `exercise_generation` → `packaging`), cluster heartbeat monitoring and stdout log inspection.
- **Courses:** Every finished run with its files, plus ready-to-run **student packs** for each module (starter code, tests, slides, and the run data the exercise reads) and **teacher packs** that add the solution.
- **Token & Identity Management (navbar token menu):** Inspects CILogon / ICICLE Tapis JWTs, provides 1-click 30-day refresh token generation, and handles +4-hour access token renewals.

### Supercomputing Infrastructure (SDSC Expanse & Tapis v3)

- **Cluster Computing:** Scalable compute executed on San Diego Supercomputer Center's (SDSC) Expanse supercomputer utilizing NVIDIA V100 GPU nodes.
- **Fast I/O Scratch Storage:** Jobs execute within dedicated Lustre scratch storage (`/expanse/lustre/scratch/harvest/temp_project/`) for rapid dataset throughput.
- **Tapis v3 Distributed Framework:** Secure job submission, file transfers, and system management using standard Tapis v3 APIs (`/v3/jobs`, `/v3/files`, `/v3/systems`, `/v3/tokens`).

---

# Step-by-Step User Guide & Portal Walkthrough

This guide shows how to use the **Smart Curriculum Designer**, the machine learning and AI curriculum generator. Educators use it to generate models, lessons, exercises and solutions built around the domain and dataset they choose.

---

## What You Need

- **An ACCESS / CILogon account** to log in to ICICLE's Tapis platform (steps below).
- **Nothing else for the AI.** The lessons, code and slides are written by AI models on the National Research Platform's managed LLM service. The project provides access: you do not need your own key.
- **A labeled image dataset**: one folder per category (for example `pizza/`, `pasta/`), or one of the built-in presets. The Assistant can also find one for you.
- **Time**: a 4-week course takes about 3.5–4.5 hours to run once it starts, and the cluster queue can add anywhere from a few minutes to a few hours before it starts.

## Getting Started

This application uses Tapis. If you already have a Tapis account and an authenticated system, you can skip to the [End-to-End Example](#end-to-end-example).

1. Go to [https://icicleai.tapis.io/#/login](https://icicleai.tapis.io/#/login) and select **University Accounts (CILogon)**. If you do not have an ACCESS account, create one at [https://account.access-ci.org/register](https://account.access-ci.org/register).

   ![Tapis login page](./images/guide_1.png)

2. Select the university you are affiliated with and log in.

   ![Select your institution](./images/guide_2.png)

3. After logging in, you will see the main page of ICICLE's Tapis.

   ![Tapis main page](./images/guide_3.png)

---

## End-to-End Example

Open [https://smartcurriculumdesigner.pods.icicleai.tapis.io/](https://smartcurriculumdesigner.pods.icicleai.tapis.io/) and [https://icicleai.tapis.io/#/home](https://icicleai.tapis.io/#/home). You need your JWT token to log in to the Smart Curriculum Designer portal. To get it, log in to Tapis, click the **Gear icon**, and click **Copy Token**.

![Tapis gear menu](./images/guide_4.png)

![Copy Token](./images/guide_5.png)

Back on [https://smartcurriculumdesigner.pods.icicleai.tapis.io/](https://smartcurriculumdesigner.pods.icicleai.tapis.io/), you will see a screen asking for your JWT token. Paste it into **Tapis Access Token** and click **Connect to Portal**.

You can also click **Sign in with ICICLE Credentials** and enter your Tapis username and password instead. If the portal finds an active Tapis session in your browser, it signs you in without showing this screen.

![Portal token login](./images/guide_6.png)

![Token pasted](./images/guide_7.png)

After logging in, you will see a tutorial screen. Follow along: it walks you through how to use the application. If you ever need more information about a page, click **Tour this page**.

![Tour this page button](./images/guide_8.png)

There are two ways to create a curriculum: through the **Assistant** or through **Curriculum Config**. Both are covered below.

### Assistant

The Assistant lets you create a curriculum by describing it in plain language. The walkthrough below is one example; the exact messages you see will differ. Go to **Assistant**.

![Assistant navigation](./images/guide_9.png)

![Assistant start](./images/guide_10.png)

In this example we are an 8th grade biology teacher. Describe the course you plan to teach.

![Describing the course](./images/guide_11.png)

![Assistant follow-up questions](./images/guide_12.png)

When the Assistant has enough details, it shows the suggested weekly labs and modules for your curriculum. You can review them, add your own modules, or ask the Assistant for changes.

![Suggested weekly plan](./images/guide_13.png)

Once the plan is done, the Assistant asks whether you want it to find a dataset or provide your own. Searching for one can take 15–20+ minutes; you can come back later, and the Assistant tells you when the dataset has finished downloading.

![Dataset choice](./images/guide_14.png)

![Dataset search](./images/guide_15.png)

![Dataset search in progress](./images/guide_16.png)

You can go back or cancel the search at any time. In this example we use a dataset that was already downloaded.

![Choosing a downloaded dataset](./images/guide_17.png)

![Dataset selected](./images/guide_18.png)

When everything is ready, the Assistant opens the job confirmation window. Check that everything is what you want, then click **Submit Run**.

![Job confirmation](./images/guide_19.png)

![Run submitted](./images/guide_20.png)

### Curriculum Config

Go to **Curriculum Config**. The first page, **Course & Data**, covers the subject area, the goals of the curriculum and the dataset the run uses. You can also turn on computer vision tools to add extra artifacts to your curriculum. If you have a question about a field, click the **?** button next to it, or click **Tour this page**.

![Course & Data](./images/guide_21.png)

On the **Syllabus** page you give the course a title and set the grade level you teach. You can also set a core focus for the whole curriculum, describe what the syllabus should look like, and add resource links for students.

![Syllabus](./images/guide_22.png)

On the **Weekly Labs** page you define the modules for each week: a name, a description, how long it should take, and which week it is taught. You can also set learning objectives for each module; if you are unsure what to add, click **Generate Ideas**.

![Weekly Labs](./images/guide_23.png)

> [!NOTE]
> If you leave **Weekly Labs** empty along with **Core Topic Focus** and **Topic Description**, the AI plans a 6-week course for you from your subject, problem statement and dataset, and saves the plan as `course_syllabus.md`. If you leave **Weekly Labs** empty but fill in **Core Topic Focus**, the course is a single week about that topic. See the [Curriculum Modules Guide](./TEMPLATES_GUIDE.md) for what each week contains.

**Lab Settings** holds more technical settings that affect the run itself. For example, you can lower the maximum number of samples to generate artifacts faster.

![Lab Settings](./images/guide_24.png)

When you are done, click **Export To Tapis**, name your YAML configuration, and click **Save To Tapis**.

Then go to **Submit Job**, click **Browse** next to the **Path on Cluster** field, and choose the YAML configuration you just saved. Click **Submit Run**.

![Submit Job](./images/guide_25.png)

![Choosing the configuration](./images/guide_26.png)

![Submit Run](./images/guide_27.png)

---

## Understanding the Outputs

### Tracking a run

Check the status of your runs in **Live Monitor**. It shows each stage of the pipeline as it runs, along with the live log.

![Live Monitor](./images/guide_28.png)

**What to expect while it runs** (measured on a 4-week plant disease course):
- **Waiting in the queue:** from minutes to a couple of hours, depending on how busy the cluster is.
- **Vision pipeline (DINOv2, SAM, Grad-CAM):** about 40 minutes.
- **Planning each week's lesson:** about 15 minutes.
- **Building the weeks:** about 2–3.5 hours for a 4-week course. Up to four weeks are built at the same time, so the slowest week sets the pace. Speed also depends on how busy the shared AI service is.

If one week fails, the other weeks still finish, and the log says which week failed.

### Getting your course

When a run finishes, open **Courses**. Every run is listed with its status; click **View** to browse and download its files.

The **Student packs** card at the bottom gives each week as a ready-made zip:
- **Student pack:** the week's handout, starter code, tests and slides.
- **Teacher pack:** the same, plus the solution.

Use **All student packs** or **All teacher packs** to download every week at once.

![Courses and student packs](./images/guide_29.png)

> [!IMPORTANT]
> Download your results soon after the job finishes. Jobs run on a shared, community-managed Expanse system whose storage may be cleared to free space.

### What's in a run

You will mostly need the files in each week's folder; the rest is for checking how the run went.

#### Each week: `{output_directory_name}/exercises/Week_{xx}/{module}/`
- **`{module}_overview.md`:** The week's student handout: the problem, the concepts behind it, how it connects to your dataset, and what students build in each milestone.
- **`{module}_exercise.py`:** Starter code for students, with `# TODO` steps. It is meant to be incomplete, so its tests fail until the student finishes it.
- **`{module}_solution.py`:** The complete solution, for instructors. It passed every test before anything else was built from it.
- **`{module}_test.py`:** Tests students run to check their work, also usable for autograding. See [Using a Week in Class](./TEMPLATES_GUIDE.md#using-a-week-in-class).
- **`{module}_presentation.pptx`:** The week's lecture slides, built from your run's real results and data.

Supporting files in the same folder:
- **`{module}_verification.json`:** Whether the solution passed its tests, and which repairs were needed.
- **`{module}_manifest.json`:** Which pipeline outputs the week is based on.
- **`{module}_generation_trace.json`** and **`trace/`:** A full record of how the week was made: every AI request and reply, code version, test run and repair.
- **`{module}_phase2.log`:** The week's build log, useful if something went wrong.
- **`presentation_assets/`:** Charts and images used in the slides.

#### The whole course: `{output_directory_name}/exercises/`
- **`requirements.txt`:** The Python packages students need to run the exercises.
- **`course_syllabus.md`** and **`syllabus_plan.json`:** The planned course, only when the AI planned the weeks for you.

#### The vision pipeline: `{output_directory_name}/`
- **`curriculum_{level}.md`** and **`curriculum.json`:** The curriculum for your grade level, as a readable document and as data.
- **`run_summary.json`:** Overall accuracy, AUC-ROC, class balance and per-class metrics.
- **`confusion_matrix.png`** and **`eval_confusion_matrix.png`:** Confusion matrices across the cross-validation folds and for the final model.
- **`cv_report.json`:** Model performance per fold.
- **`results.csv`:** One row per image: its prediction, true label and confidence.
- **`class_mapping.json`:** Which number stands for which class.
- **`validation_report.json`:** Checks that each pipeline output is complete and well-formed.
- **`provenance.json`:** Which results and data each week was built from, with integrity checks.
- **`parallel_telemetry.json`:** Timing and GPU use across parallel workers, when the run used more than one.
- **`images/masks/`** and **`images/segmented/`:** Segmentation masks and the segmented images produced by SAM.

#### `models/`
- The trained DINOv2 classifier weights (`.pth`) and the SAM segmentation weights (`sam_vit_b_.pth`).

---

## Known Limitations

- **The project's AI access is shared** by everyone using the portal, with a limit on how many requests run at once. When many courses are being built at the same time, each one takes longer.

# Contributing to Smart Curriculum Designer

Thank you for helping improve Smart Curriculum Designer. Contributions may include bug reports, documentation improvements, new domain presets, dataset scanners, model evaluation stages, workflow or configuration artifacts, and code changes.

## Before Contributing

1. Read the [README.md](../README.md), [HOW_TO_USE.md](./HOW_TO_USE.md), and [YAML_CONFIG_GUIDE.md](./YAML_CONFIG_GUIDE.md).
2. Review open issues and pull requests to avoid duplicate work.
3. **Do not submit credentials, private keys, proprietary data, restricted data, sensitive locations, personally identifiable information, or material that you are not authorized to share.**
4. Use the issue templates to report a problem or propose a change before beginning a substantial contribution.

## Contribution Pathways

The project welcomes contributions in increasing order of technical and maintenance responsibility:

1. **Execute an example**: Run a sample pipeline configuration (e.g. `configs/skin_cancer_config.yaml` or `configs/food_config.yaml`) and report any problems.
2. **Improve documentation or tutorials**: Refine user guides, YAML parameter descriptions, or educational explanations.
3. **Add or improve automated tests**: Expand test coverage for dataset scanners, the AI curriculum agents, slide generation, or metric extractors.
4. **Propose domain presets & datasets**: Contribute new portal presets (`frontend/src/presets/`) with well-specified weekly modules, or domain dataset adapters.
5. **Prepare a bounded code contribution**: Submit modular enhancements to the orchestrator, vision stages, or curriculum agents.

## Pull Requests

A pull request should:

- Reference the related issue or explain the user/maintainer problem being addressed.
- Be limited to one coherent, self-contained change.
- Include or update unit tests when practical (`pytest`).
- Update documentation when user-visible behavior, interfaces, configuration parameters, installation steps, or limitations change.
- Identify dependencies, data assumptions, security implications, and maintenance implications.
- Not include secrets, unreviewed large binary weights, private datasets, or unlicensed materials.

Maintainers may request changes, defer a contribution, or decline it when the change lacks a clear maintenance owner, conflicts with project scope, introduces unacceptable security or data risks, or cannot be reviewed with available resources.

## License and Contributor Rights

By submitting a contribution, you represent that you have the right to submit it and that it may be distributed under this repository's BSD 3-Clause license. If your employer, institution, funder, or data provider imposes restrictions, obtain authorization before contributing.

## Security Issues

Do not report suspected vulnerabilities in a public issue. Follow [SECURITY.md](../SECURITY.md).

# Security Policy

## Supported release

Security fixes are evaluated for the most recent tagged release and the default branch. The supported-release policy will be updated as the project establishes a release cadence.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability or exposure of credentials, restricted data, or sensitive configuration. Report it privately to:

- Security contact: **Jason Seh <seh.1@osu.edu>**
- Security contact: **Hari Subramoni <subramoni.1@osu.edu>**
- Backup contact: **[GitHub private security advisory](https://github.com/ICICLE-ai/curriculum-generator/security/advisories/new)**

Include a concise description, affected version or commit, reproduction steps when safe to provide, potential impact, and any suggested mitigation.

## Maintainer response

Maintainers will acknowledge receipt, assess severity and scope, coordinate remediation, and determine whether a security advisory, patch release, configuration change, or documentation update is needed. The project does not promise a specific response time until maintainers adopt and resource one.

## Contributor security expectations

Contributors must not commit secrets, credentials, private certificates, proprietary data, restricted datasets, or malicious code. Contributions that add dependencies, services, data interfaces, workflow execution paths, or deployment configuration must identify the new dependency or trust boundary and any required credentials or permissions.

