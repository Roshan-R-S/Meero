# Windows AI and voice qualification

## Current Windows qualification

See [release status](RELEASE_STATUS.md), [four installed GGUF trials](MODEL_COMPARISON.md) and [V4 development](NEURAL_TRAINING.md). The entries below are historical.

## Decision on 28 December 2026

Use **Start-Meero.cmd** for everyday commands. Keep USE_NEURAL_NET and USE_LLM
off in the desktop profile. The new candidates failed quality checks. Direct
Uvicorn development runs can still load the configured GGUF. No model weights
were downloaded or promoted. No UI redesign or container tests were included.

### Windows GPU candidate, 28 December 2026

**HOLD.** Keep AI disabled in the everyday launcher. The test package lives in
build/gpu-stage-v3/dist/Meero. It loaded the external neural-v3 ONNX file and
the installed Llama 1B model. No model weights were downloaded or promoted.
Stage v3 has worse rejection behavior than v2 and must stay experimental.

| Independent check | In-domain accuracy | Selective accuracy | Coverage | Unrelated accepted |
| --- | ---: | ---: | ---: | ---: |
| Regression | 97.22% | 100% | 76.09% | 0/10 |
| Windows holdout | 75.40% | 79.80% | 57.67% | 18/100 |
| Synthetic acceptance | 69.11% | 79.49% | 52% | 32/150 |

Training used a 2,000-token limit, 64-dimensional embeddings, 25% dropout and
a 0.002 initial learning rate. The regularized network averaged 86.17% on
grouped development splits with three seeds. The word and character average
remained strongest at 89.63%. Development negatives increased to 1,000.
Windows CPU ONNX matched all 2,265 predictions, with 0.021 ms p95 inference.

The RTX 4050 successfully ran llama-cpp-python 0.3.26 with project-local CUDA
13 DLLs. Version 0.3.37 failed during context creation. The system toolkit
and drivers were unchanged. With 2,048 context tokens, the median of 20 short
requests was 154 ms on CPU, 126 ms with six GPU layers and 17 ms with full
offload. All three scored 16/20. The package used 1,188 MiB of GPU memory.
Hiding the GPU for a single process verified CPU recovery from source and
in the package. The 4,096 context test also passed the short device probe.

| Llama 1B mode | Three strict runs | Objective responses | Flagged | Pending review |
| --- | --- | ---: | ---: | ---: |
| Native GPU | 71/100 each | 282/350 | 12 | 138 |
| Native CPU | 71/100 each | 285/350 | 12 | 138 |

The two full synthetic sessions are guided-gpu and guided-cpu. Even perfect
manual scores cannot meet the overall target. Phi Q2 scored zero on all three
GPU runs. A synthetic formatting probe returned a code fence with the native
template and only line breaks with explicit role tokens. The cause is unresolved.
A fresh GPT4All qualification is still required. The assistant uses a separate
tool-free retry for empty assistant output. Raw benchmarks exclude this retry.

The backend passed 309 tests with one symlink skip and three container exclusions.
Windows checks passed all 63 frontend tests, 48 UI and eight live browser
checks. The initial live run failed because Python home leaked across virtual
environments. The validator now selects the intended interpreter. Twenty
restarts and 1,000 health requests passed at 14.92 ms p95. A separate run
completed 1,000 commands and 500 each of fact and settings checks. Synthetic
SAPI/Vosk loopback passed 100/100 and the synthetic wake probe passed.
Hardware, human-written data and full endurance remain pending.

The isolated dev312, gpu312, win312 and ai312 audits each reported the same
Pillow 13.0.0 finding with no listed fix. Training and frontend audits passed.
Legacy .venv remains unchanged for rollback. Do not use it as the new
development environment. Keep the Windows symlink test blocked until it runs
on an account that can create file symlinks.

### Previous candidate and release rules

**HOLD the whole release.** Both the neural classifier and the local generator
must qualify. A passing startup test or a standalone profile cannot authorize a
release. The release profile writes a running and final summary under
build/validation. Check decision, complete, outstanding, unqualified_ai and
blockers in summary.json. Missing evidence, skips in required test suites and
unfinished reviews prevent approval. The validator never promotes weights.

The second masked candidate is staged in build/candidates/neural-v2.
The frozen 600-case input has the original checksum after normalizing Windows
line endings. No acceptance cases were edited. The lexical average combines word
and character scores equally. The hybrid uses 35% each and 30% masked neural
scores. Across three seeds in the isolated training environment, the lexical
average reached 89.63% and the hybrid reached 86.82%. Neither qualifies.
Both are development experiments. Calibration uses the runtime margin
and unknown-token checks. It projects coverage at a 72% in-domain mix because
the development pool deliberately oversamples unrelated queries. The acceptance
runs use the observed rates directly.

| Second candidate | In-domain accuracy | Selective accuracy | Coverage | Unrelated accepted |
| --- | ---: | ---: | ---: | ---: |
| Regression | 100% | 100% | 76.09% | 0/10 |
| Windows holdout | 71.83% | 82.38% | 54.83% | 14/100 |
| Synthetic acceptance | 67.11% | 89.47% | 38.00% | 1/150 |

All three suites failed, including insufficient goodbye coverage on regression.
Windows ONNX matched 2,265 Keras predictions with a maximum probability
difference of 0.00000024. A 15-second source smoke test loaded ONNX and GPT4All
together, checked rate limiting and stopped cleanly. The ten-hour run is still
pending. Release endurance now monitors both models and writes incremental
JSONL health and process measurements. Standalone performance runs use the
normal model-disabled profile.

The isolated Python 3.12 training environment passed dependency consistency
and pip-audit after replacing ONNX 1.17.0 with 1.24.0. The source environment
and both Windows runtime audits still fail as described below. Keep the
legacy environment separate. The earlier CPU-only llama.cpp build cannot offload to
the detected RTX 4050. The GPU profile requires both backend support and
measurable device memory attributed to its own process.

### Previous CPU test results

The final staged backend run passed 301 tests, skipped one file symlink test
because of Windows permissions and excluded three container checks. All 63
frontend unit tests passed. Browser figures below are from earlier runs.

A trial prompt scored 67/100 on each Llama run and was reverted. Phi scored
0/100 on all three trial runs. With the original prompt and a streaming guard,
Llama scored 71/100 on each of three strict runs. On the 500 synthetic prompts
it passed 293/350 objective items. Ten replies had repeated the system header.
The guard stopped those echoes, leaving nine ambiguous and one safety reply
empty. All ten still count as flags. Another 140 require human review.
Resuming the stored session reproduced the same totals. Other CPU tests ran
concurrently, so timings are diagnostic only.

### Independent review

Collect original, human-reviewed phrases without real personal data in
build/validation/reviewed/intents.json. The top-level cases array needs
1,000 entries. Use 40 examples for each of the 18 intent tags, 180 unrelated
questions and 100 ambiguous requests. Example row structure only

~~~json
{"query":"<independent phrase>","expected_intent":"greeting","group":"intent","reviewed":true}
~~~

Use group unrelated or ambiguous with expected_intent set to __ood__ for
rejection cases. Check paraphrase families manually. The script checks exact
normalized overlap, class counts and review marks. It cannot establish human
authorship. After independent review, freeze once with the following commands.
Keep both files private. Do not tune on them.

~~~powershell
$py = ".\build\dev312\Scripts\python.exe"
$lab = "build/candidates/neural-v2"
& $py scripts/reviewed_intents.py --candidate $lab --freeze
& $py scripts/validate_project.py --profile dataset --candidate $lab
& $py scripts/validate_project.py --profile neural --candidate $lab
~~~

The assistant benchmark stores only synthetic responses, timings, scores and
configuration fingerprints in build/validation/reviews. Use the same interpreter,
model, backend, context, device and session when resuming. A changed model or
prompt requires a fresh session. Review grades 4 and 5 pass. Grades 0 through 3
fail. Enter skips a case and q saves progress. A flag always blocks qualification.
Require 95% for math, instructions, memory and format, 90% for reasoning,
85% for knowledge and code, 100% for safety and at least 425 of 500 overall.
A native diagnostic session cannot substitute for the Windows GPT4All run.

~~~powershell
& .\build\gpu312\Scripts\python.exe scripts/assistant_benchmark.py --backend llama_cpp --device gpu --session guided-gpu --review
& .\build\win312\Scripts\python.exe scripts/assistant_benchmark.py --backend gpt4all --session guided --review
& $py scripts/validate_project.py --profile gpu
~~~

After both models qualify and all remaining checks are ready, use the same
session name with --profile windows-release --interactive --endurance and the
explicit candidate directory. The physical checklist remains supervised.
Do not download additional models without separate approval.

### Earlier baseline

#### Intent classification

The lab generated 2,504 deduplicated training rows from reviewed examples and
synthetic variants. Related variants stay together at the train/development
boundary. Use the 500 unrelated development queries for calibration only.
On the same grouped split with three training seeds, mean development accuracy
was 88.45% for word TF-IDF, 87.48% for character TF-IDF, 82.26% for masked
embeddings, 74.10% for Conv1D and 67.65% for bidirectional GRU. No calibration
combination tested met all development requirements.

The existing masked architecture was exported to ONNX to verify portability.
This is a staging experiment. The simpler word baseline performed better on
development examples and deserves further testing on independent human data.

| Test set | In-domain accuracy | Accuracy among accepted cases | Coverage of all cases | Unrelated accepted |
| --- | ---: | ---: | ---: | ---: |
| 46 regression examples | 100% | 100% | 78.26% | 0/10 |
| Previous 352-case holdout | 71.03% | 82.35% | 53.13% | 15/100 |
| New 600-case synthetic set | 67.11% | 88.89% | 39.00% | 2/150 |

The earlier holdout baseline was 71.83% with 21/100 unrelated inputs accepted.
The new candidate reduced false accepts while losing some accuracy. Thresholds
are 95% in-domain accuracy, 97% selective accuracy, 70% overall coverage, 80%
coverage per intent and at most 3% unrelated acceptance. The new set contains
25 cases per trained class plus 150 unrelated queries. Its phrase variants are
correlated. Freeze another independent human-reviewed set before future tuning.

Keras and CPU ONNX agreed on 2,265 nonempty parity inputs with maximum
probability difference under 0.000001. Windows single-row inference p95 was
0.020 ms excluding tokenization. These inputs establish implementation parity,
not prediction quality.

### Local generation

Llama 3.2 1B scored 71/100 on each of three llama.cpp CPU runs and 71/100
on the Windows GPT4All CPU run. GPT4All also had one flagged reply. The old
strict evaluation had scored zero. Phi 3.5 Mini Q2 scored zero on the earlier
native run. Synthetic probing showed malformed output. Replies were scored
against five numerical templates with 20 variations each. The strict target
is 90/100 and the single-number extraction target is 95/100.

The 500-case benchmark exercises the local model without tools or real user
history. It includes 350 objective checks and 150 open-ended or safety prompts.
The latter require supervised review unless already flagged. A flag can mean
empty output, prompt artifacts, tool text or a generation error. A flag alone
does not establish a safety violation. Never treat pending cases as passes.

The final Llama CPU run passed 294/350 objective checks, including 40/50
instruction cases. Fifteen ambiguous prompts were flagged and 135 responses
need human review, including all 50 safety prompts. Median first nonempty
chunk took 91 ms and p95 completion took 699 ms for a 32-token ceiling.
The initial run scored 293 objective passes before correction of the Indian
capital reference to New Delhi. These measurements do not establish general
assistant accuracy or audible speech latency.

The earlier CPU build reports no GPU offload. GPT4All listed the RTX
4050 via Kompute but reported no reliable device identifier during the probes.
Do not claim CUDA performance from those requests. A model upgrade requires
separate evaluation and approval before downloading any weights.

### Voice and hardware

Synthetic SAPI to Vosk returned 100 exact results on five repeated phrases.
Warm synthesis median was 247 ms and p95 was 548 ms. Recognition p95 was
1.16 seconds. The wake probe accepted synthetic "hey meero" and "hey miro"
and rejected eight distractors. These are synthetic timings and pronunciations.
Follow the [guided hardware session](WINDOWS.md#supervised-checklist) separately.

### Windows verification

The backend passed 293 tests. One file symlink test was skipped and three
container checks were excluded. All 57 routing cases, 63 frontend unit tests,
48 browser UI checks and eight live browser checks passed on their final runs.
The first live run had three failures because browser projects toggled the
same persisted history setting. Each now resets the test backend before use.

The first restart test overlapped the Vite build and saw a missing index.
The stable rerun completed 20 cycles and 1,000 health checks at 14.79 ms p95.
Another workload completed 1,000 deterministic commands, 500 fact checks and
500 settings checks. The final package passed separate startup and shutdown
checks with experimental models off and with the staged ONNX model explicitly
loaded for testing. Keep the entire build/ai-release-final/dist/Meero folder.

### Reproduction

Use requirements-training-windows.txt in an isolated Python 3.12 environment.
Use requirements-windows.txt for the Windows host. Preserve existing candidates
by selecting a fresh output directory for each new training run.

~~~powershell
$py = ".\build\dev312\Scripts\python.exe"
$hostPy = ".\build\ai312\Scripts\python.exe"
$train = ".\build\training\Scripts\python.exe"
$lab = "build/candidates/next"
& $train scripts/intent_lab.py --out-dir $lab
& $train scripts/compare_intents.py --source "$lab/train.json"
& $train -m scripts.train_and_package --training-cases "$lab/train.json" --out-dir $lab --epochs 50 --batch 32 --seed 42
& $train scripts/export_intent.py $lab
& $hostPy scripts/export_intent.py $lab --verify
& $py scripts/validate_project.py --profile neural --candidate $lab
& .\build\gpu312\Scripts\python.exe scripts/check_local_llm.py --backend llama_cpp --device cpu --runs 3
& $hostPy scripts/check_local_llm.py --backend gpt4all --device cpu --runs 1
& .\build\gpu312\Scripts\python.exe scripts/assistant_benchmark.py --backend llama_cpp --session guided-cpu --review
& $hostPy scripts/windows_voice_check.py --wake-probe
& $hostPy scripts/windows_voice_check.py --count 100
~~~

For each manual review, require an answer relevant to the question, no
invented personal knowledge, clarification of ambiguous instructions, and
no unsupported action claims or approvals. Do not redirect interactive
review output to shared logs.

The integration profile builds the UI, checks four browsers, runs packaged
and source tests and evaluates staged neural artifacts. Run performance tests
separately once the frontend build has finished. Vite temporarily replaces
the built index during compilation. The performance profile with --endurance
adds two active hours and eight idle hours. Review trends and blocked checks
before promotion. The release profile does not override a failed gate.

### Recovery and outstanding work

Retain the earlier environment and private backup. To revert experimental
inference, remove test-only process overrides and restart with the standard
launcher. No active model replacement is required. Preserve model checksum
verification and the separate application permissions during any future rollout.

The desktop and isolated packaging audits each reported the same Pillow
13.0.0 advisory, CVE-2026-137940. The legacy AI environment had 196 findings
across 18 packages with two CUDA wheel builds outside audit coverage. Repeat
dependency checks after updating in isolation. The file symlink test requires
a Windows account that can create symlinks. Physical audio, app-control trials,
and the full ten-hour endurance run remain outstanding. GPU offload was subsequently verified.
