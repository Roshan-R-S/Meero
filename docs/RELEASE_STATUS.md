# Windows release status, 29 December 2026

**HOLD.** Keep the existing deterministic launcher. No model or Windows package has been promoted. The previous staged v3 package is a smoke-test fixture. Release requires both AI models, actual GPU execution with CPU recovery, security, supervised hardware and timed endurance in one complete Windows release report.

## Quality branch

The [versioned benchmark audit](MODEL_COMPARISON.md) isolates the list-position wording change. The clarification prompt regressed on both devices and was rejected. Trial outputs stay private under build/validation. The original application prompt remains active. Qwen and Ministral both passed v2 strict evaluation on both devices. Both failed broader CPU assistant requirements. The restored Qwen GPU run resumed and completed with 341/350 objective replies and a reasoning miss. All five performance configurations passed. Both human collections remain empty.

The renewed dependency audit still flags Pillow in four environments. The [GitHub advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) lists versions through 13.0.0 and no patched version at the time of review. No exception was added.

The final quick profile using staged v3 fixtures passed 323 backend and 63 frontend tests. One Windows symlink test remained skipped. The voice-worker timeout cleared on rerun. The Windows profile passed 47/48 UI cases and 8/8 live cases. WebKit history passed in isolation. Build, bundle, desktop, launcher and package smoke passed. The initial Windows report retains its failed test collection and WebKit results. No clean release run is claimed.

The next prompt trial used 300 development cases per variant. The finalist passed strict checks and scored 340/350 objective responses with 44/50 reasoning. It missed the 45/50 requirement. The baseline stays active. Desktop OCR uses Pillow directly and screen capture relies on image handling. Removing it from the installed Windows profiles risks breaking those features. The dependency audit remains blocked.

The final quick profile passed 329 backend tests with one Windows symbolic-link skip and three container tests excluded. The separate Windows run passed 63 frontend unit tests, 48 browser UI tests, eight live tests, builds and staged smoke checks. A prompt echo regression in that run was corrected and covered by the subsequent backend run. Both voice cancellation and WebKit history passed ten repetitions each under normal conditions and ten each with one busy CPU worker. Portable path containment and Windows junction checks passed. They do not certify the skipped symbolic-link test.

## Earlier evidence

- [GGUF comparison](MODEL_COMPARISON.md) covers four installed models, three strict runs on each device and a separate 500-case assistant suite on each device. No candidate met both strict and assistant requirements. The independent prompt-marker check found 13 GPU replies with internal delimiters from Llama 3B and 17 from Ministral. The responses were synthetic.
- [Neural development](NEURAL_TRAINING.md) completed nine configurations and six additional seed runs. None passed calibration. A one-epoch development-only export smoke test matched 2,265 of 2,265 labels, with maximum absolute error 1.86e-8 and Windows ONNX p95 of 0.031 ms. This verifies export mechanics only. The latest staged v3 acceptance result remains 69.11%. No V4 release training was performed.
- GPU performance passed all four five-configuration comparisons on the RTX 4050. Qwen had the best automated assistant score with 341/350 GPU and 338/350 CPU. An ambiguity in the strict list-position question accounted for all 20 Qwen misses in the diagnostic rerun. The original threshold and scores stand.
- Windows frontend unit tests passed 63/63, browser UI 48/48 and live integration 8/8. Build, bundle budget, launcher, desktop and staged package smoke checks passed. The final backend run passed 321 tests with three container checks excluded. The backend gate remains blocked because Windows denied symbolic link creation in the document-index isolation test. Docker checks were excluded by request.
- Dependency audits flagged Pillow 13.0.0 (CVE-2026-137940) in dev312, win312, gpu312 and ai312. The audit supplied no fixed version. The training and frontend audits passed. Keep the finding open, recheck the dependency advisories and verify a patched build before release. Secret scanning, artifact hygiene, Bandit and dependency consistency checks passed.
- Human data collection has not started. Training needs 1,800 originals and the independent acceptance set needs 1,000 examples. Both are guided local sessions. Never substitute generated rows or user history.
- [Supervised hardware](HARDWARE_TESTING.md) remains pending. [Endurance](ENDURANCE_TESTING.md) is gated. No microphone, speaker or physical application trial was scored during this comparison.

## What to run next

1. Use Collect-Meero-Training-Data.cmd and Collect-Meero-Intent-Data.cmd for independent collections. Train-Meero-Neural.cmd stages a new candidate after the originals are frozen.
2. Investigate model reasoning, formatting and internal marker failures. Keep benchmark wording and release thresholds fixed for comparison. Repeat the comparison after an inference change. Use human review only when an automatic pass is still possible.
3. Resolve the dependency finding and run the filesystem test on a Windows account with symbolic-link capability. Repeat security and Windows validation.
4. Build a matching package only for an eligible pair. Complete response review, supervised trials and gated endurance using the same package, model, candidate and session. Check Meero-Release-Status.cmd with the same selection. Only the full windows-release profile can report READY.

Generated reports, synthetic replies and operator data stay under build and outside version control.
