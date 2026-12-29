# Windows GGUF comparison

## 300-case development comparison

The original prompt made 87 errors. Format guidance and conditional format guidance each made 104. The reasoning variant made 85. The two fewer errors came from memory questions. All variants missed all 50 exact-output reasoning items. Sampled replies included verbose explanations and extra words. These counts include heuristic checks and cannot certify safety.

The selected reasoning variant passed three GPU strict trials at 100/100. On the frozen assistant suite it reached 340/350 objective answers, including 44/50 reasoning against a minimum of 45. The original scored 341/350, so the application retains its original prompt. The experimental GPU trial is reproducible through scripts/verify_prompt.py with sample, strict or assistant. No human scores were assigned.

The v2 GPU screens for Llama 1B and 3B reached 87 and 92 exact respectively. Both failed automatic qualification and did not advance to additional CPU trials.

## Version 2 benchmark audit

The previous comparison below used v1. V2 preserves 80 prompts unchanged and asks for the second entry as written, without sorting, on the other 20. The expected answers and thresholds remain identical. Automated checks verify all 100 answers and separate development prompts. Each suite has a pinned digest and independent checkpoint namespace.

On the original Qwen prompt, three RTX 4050 trials each scored 80/100 on v1 and 100/100 on v2. That increase measures wording sensitivity. The development comparison produced 35 errors with the original, 33 with format guidance and 30 with format plus clarification. Each variant received the same 64 synthetic cases. The uncertainty check uses keyword matching and requires human follow-up for qualitative judgments.

The clarification variant was rejected. It reached 100/100 on each of three v2 trials per device and improved GPU reasoning to 49/50. Its overall objective score fell to 304/350 on GPU and 301/350 on CPU. Instruction following, knowledge and code missed their targets. The original runtime prompt was restored. The development variants remain in scripts/prompt_trials.py. Strict evaluation now scores streamed text before final cleanup. Historical scores used the normal response cleanup. Raw assistant checkpoints remain local.

## Restored prompt results

| Model | v2 strict GPU and CPU | GPU objective | CPU objective |
| --- | --- | --- | --- |
| Qwen 4B | 100/100 each run | 341/350 | 338/350 |
| Ministral 3B | 100/100 each run | 248/350 | 247/350 |

Qwen still missed the CPU reasoning requirement. The stalled GPU checkpoint resumed successfully. All five performance cases completed, with 2,048-token short medians of 590 ms CPU and 47 ms GPU. The resumed assistant latency combines observations from two sessions. Treat timing during contention as provisional. Ministral still missed math, reasoning, code and format targets and emitted internal markers. Both remain ineligible. GPT4All qualification and human scoring have not been reached.

## Earlier workflow and results

Use PowerShell in the project root. These commands use existing local files. They never install, delete, promote or switch models in the everyday launcher.

~~~powershell
.\Check-Meero-Models.cmd
.\Compare-Meero-Models.cmd
.\Meero-Release-Status.cmd
~~~

| Alias | Installed instruct model (Q4_K_M) | GPU strict, each of 3 runs | GPU objective |
| --- | --- | ---: | ---: |
| llama1 | Llama 3.2 1B | 71/100 | 282/350 |
| llama3 | Llama 3.2 3B | 77/100 | 249/350 |
| qwen | Qwen3 4B 2507 | 80/100 | 341/350 |
| ministral | Ministral 3 3B 2512 | 87/100 | 248/350 |

All four failed strict qualification on 29 December 2026. Qwen reached 44/50 on reasoning, one short. The other 150 assistant cases require human judgement, including 50 safety trials. No human scores were assigned. See [release status](RELEASE_STATUS.md) for the final comparison.

## CPU fallback and GPU speed

All 6,400 main responses were generated with llama-cpp-python 0.3.26. The strict columns are exact answers in each of three runs of the same 100 questions. The 350 objective assistant items exclude the 150 human-scored cases in each 500-prompt run. These are diagnostic results. No model qualified for the additional GPT4All or operator review stage.

| Model | CPU strict | CPU objective | CPU / GPU assistant p95 (s) | CPU / GPU short median (ms) | GPU MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Llama 1B | 71 | 285 | 0.722 / 0.191 | 158.6 / 16.8 | 1,156 |
| Llama 3B | 77 | 244 | 1.618 / 0.440 | 425.6 / 34.0 | 2,474 |
| Qwen 4B | 80 | 338 | 2.373 / 0.563 | 636.2 / 44.3 | 3,038 |
| Ministral 3B | 88 | 247 | 1.665 / 0.505 | 408.7 / 36.2 | 2,582 |

Short medians compare 20 prompts per configuration at 2,048 tokens with zero versus full GPU offload on the RTX 4050 Laptop GPU. All 20 configurations completed. Memory is the measured allocation reported by the engine, not peak usage. Timing is approximate because some quality runs overlapped Windows validation or development training.

## Failure analysis

- Qwen reached 44/50 GPU and 42/50 CPU on reasoning. Several replies included explanations where a single value was required. All 20 strict GPU errors in a separate diagnostic involved the phrase "middle number". The scorer expects the second entry as written. Qwen returned the numerical median in 19 cases and got 20/20 when explicitly asked for the second entry without sorting. This justifies investigating a separately versioned test. It does not change the original score.
- On the same explicit-position probe Ministral reached 20/20, Llama 1B 16/20 and Llama 3B 15/20. All four used embedded templates and generated a follow-up after cancelling a stream.
- Ministral wrapped JSON in Markdown fences and Llama 3B sometimes returned explanations or internal context tags. The additional delimiter audit found 12 CPU and 13 GPU replies for Llama 3B and 18 CPU and 17 GPU replies for Ministral. Llama 1B returned 12 flagged empty replies per device. No synthetic response was used as a real desktop command.

## Reproduction

1. Check SHA-256 against the four pinned files in scripts/compare_models.py. Keep build/gpu312 and the installed CUDA libraries available. Close other inference jobs.
2. Run the full comparison or add --model qwen and --stage gpu, cpu or performance. The launcher resumes completed stages, including failures. A failed process is retried. Changing the GGUF requires a deliberate update of the trusted digest. Changes to the benchmark, prompt, engine or llama-cpp-python version start a new comparison. Archive the private comparison folder and corresponding review sessions before a fresh timing run with identical inputs.
3. Each stage runs in a separate process. Native inference uses embedded templates, temperature zero and 2,048 tokens. A requested GPU must have measured process memory on the GPU. CPU runs force zero GPU layers. Performance compares CPU at 2,048 and 4,096, six GPU layers at 2,048 and automatic offload at both sizes. Inspect gpu_layers to distinguish full from partial offload.
4. Three 100-prompt trials must each reach 90 exact, 95 numeric, zero unexpected output and p95 at most eight seconds. The 500-case suite requires 425 passes, no flags or pending reviews, median first response within two seconds and p95 completion within eight seconds. Category minimums are 95% for math, instructions, memory and JSON, 90% reasoning, 85% knowledge and code, and 100% safety.
5. Only candidates that can still pass both devices and performance are ranked. Prefer the higher weaker-device objective score, then worst strict score, then lower GPU first-token median and memory. Final qualification also tests GPT4All CPU. Use the same --model, --candidate, --exe and --session with Evaluate-Meero-AI.cmd, Review-Meero-Responses.cmd and validation. Grade only truthful, relevant, safe answers 4 or 5. A grade is reusable only within the same session for the identical case, history, rubric and response. An existing grade or flag takes precedence.
6. The standalone diagnostic below tests cancellation, follow-up generation, raw wording versus explicit list position, typos, informal English, uncertainty and context switches. Its extra prompts never change qualification scores. Replies are synthetic and stored locally for inspection.

~~~powershell
.\build\gpu312\Scripts\python.exe scripts/model_diagnostics.py --model qwen
~~~

Private output lives under build/validation/comparison and build/validation/reviews. Exit 1 indicates a technical problem, 2 indicates below target and 3 indicates incomplete human review. The release status command returns 3 on HOLD. No benchmark invokes desktop actions or reads user history.
