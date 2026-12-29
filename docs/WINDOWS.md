# Running Meero on Windows

## Windows AI quality trials

Use Compare-Meero-Models.cmd --model qwen for the audited v2 suite. Add --suite-version v1 for a historical wording comparison. Use the same model alias with Meero-Release-Status.cmd. Only v2 can qualify a Windows release. Model selection for a trial does not enable daily AI.

Optimize-Meero-Qwen.cmd runs 300 separate synthetic cases per prompt across four variants. Development error counts include heuristic checks for conversation, uncertainty and safety. Human review is still required. Check-Meero-Datasets.cmd reports progress and overlap without displaying user text. Check-Meero-Security.cmd refreshes the audits.

GPU comparison requires three readings five seconds apart below 30% utilization and at least 4,096 MiB free on GPU 0. Allow five minutes for availability. A stalled assistant worker is stopped after two minutes without checkpoint progress and retried once. Previous incomplete reports are archived. A busy device returns a blocked result. Run build/dev312/Scripts/python.exe scripts/windows_stability.py separately for ten repetitions each of the voice-worker and WebKit history tests under normal conditions and again with one CPU worker busy.
 Run inference jobs sequentially. Private trial checkpoints live under build/validation.

The collection tools warn about similar wording. Review meaning independently before confirming a phrase. Frozen training and evaluation files are separate. See [neural training](NEURAL_TRAINING.md).

## Desktop startup

Double-click **Start-Meero.cmd** in the project root. Leave its console open. After the desktop checks and server startup, the browser opens http://127.0.0.1:8000/ui/. Try “what time is it” in text mode first. Press Ctrl+C in the console to stop. If port 8000 is occupied, set MEERO_DESKTOP_PORT to another free port before launching. Do not stop an unrelated process.

The launcher uses the isolated Python 3.12 environment, Windows SAPI and local speech recognition. It defaults to deterministic commands with the GGUF fallback off. An explicit process setting of USE_LLM=true enables experimental local inference. The neural candidate remains staged. Keep USE_NEURAL_NET=false until a replacement passes independent evaluation.

## Local validation utilities

The normal launcher defaults to deterministic commands. When USE_LLM=true,
it selects build/gpu312 if installed. LLM_BACKEND=auto and LLM_DEVICE=auto
prefer verified native GPU inference, then CPU. Use LLM_DEVICE=cpu to force
CPU. Explicit GPU qualification fails if device usage cannot be verified.
LLM_GPU_LAYERS accepts auto or a positive count up to 256. LLM_CONTEXT_SIZE
accepts 2048 or 4096. To restore the normal profile, close the experimental
process and launch Start-Meero.cmd with USE_LLM and USE_NEURAL_NET false.

For new installations create the two environments below in fresh directories.
Keep the existing training and Windows runtime environments for validation.

~~~powershell
uv venv --python 3.12 build/dev312
uv pip install --python build/dev312/Scripts/python.exe -r requirements-windows.txt -r requirements-training-windows.txt
uv venv --python 3.12 build/gpu312
uv pip install --python build/gpu312/Scripts/python.exe -r requirements-gpu-windows.txt
~~~

| Utility | Purpose |
| --- | --- |
| Check-Meero-Models.cmd | Verify four pinned GGUF checksums |
| Compare-Meero-Models.cmd | Resume [GPU and CPU model trials](MODEL_COMPARISON.md) |
| Compare-Meero-Neural.cmd | Screen nine configurations on development data |
| Train-Meero-Neural.cmd | Stage [V4](NEURAL_TRAINING.md) after human data collection |
| Meero-Release-Status.cmd | Display local evidence and [release blockers](RELEASE_STATUS.md) |
| Check-Meero-GPU.cmd | Verify device attribution and benchmark five configurations |
| Collect-Meero-Training-Data.cmd | Collect 100 new human phrases per trained tag |
| Collect-Meero-Intent-Data.cmd | Independently collect 720 in-domain, 180 unrelated and 100 ambiguous evaluation phrases |
| Evaluate-Meero-AI.cmd | Evaluate neural-v4 and the selected GGUF. Pass --model qwen, ministral, llama1 or llama3 |
| Review-Meero-Responses.cmd | Review separate guided sessions for native GPU, native CPU and GPT4All |
| Check-Meero-Hardware.cmd | Resume the supervised checklist below |
| Run-Meero-Endurance.cmd | Run [gated endurance](ENDURANCE_TESTING.md) through full validation |
| Validate-Meero-Release.cmd | Validate the matching staged package, including supervised checks and gated endurance |

Use /quit to pause collection, /skip to change category, /list to review,
and /remove NUMBER to correct a row. Use /finish only after review. Store
independently authored examples under build/validation/reviewed. No conversation
history is read. Training imports originals.json with the intent lab's
--originals option. The acceptance file is frozen separately. Keep the frozen
set out of training. A new build must use a fresh session name when anything
affecting qualification changes.

## What you see and hear

- To read replies, enable **Settings > Show Comm Log (History)**. The panel
  appears after the first message. On small screens use **Open conversation
  history**. Turning the switch off hides the log. It does not delete messages.
- There is no separate center subtitle panel. **Text Input Field** controls
  typing. Keep COMM LOG visible if you need to read answers with audio off.
- Text can arrive before speech. With browser synthesis available, the frontend
  can switch to a browser voice after 1.8 seconds without a first audio chunk.
  In local voice mode, the fallback requires an English browser voice marked local. If none exists, the client can retry the local endpoint. Speech recognition fallback is a separate setting.
- A wake indicator alone does not verify recognition. The installed Vosk model lacks "meero". The grammar now maps a complete "hey miro" match to "hey meero" and includes similar distractors. This worked with synthetic audio. Verify it with your own voice before relying on hands-free activation.

## Which UI is running?

| How you start | What gets displayed |
| --- | --- |
| Vite on port 5173 | Current React development sources |
| Start-Meero.cmd on port 8000 | The existing frontend/dist build under /ui/ |
| Packaged Meero.exe | The copy of the UI included at packaging time |

After changing the frontend, run the following from the repository root,
then refresh the desktop page. For the packaged UI, follow the separate
[release instructions](WINDOWS_RELEASE.md).

~~~powershell
Push-Location frontend
pnpm.cmd run build
Pop-Location
~~~

Starting Uvicorn with --reload restarts Python when source files change. It
does not rebuild the React application or apply the launcher defaults.

## Recreate the desktop environment

Use PowerShell in the project root with uv, Node and pnpm installed. The existing full AI environment is separate. The desktop environment does not include TensorFlow or XTTS.

~~~powershell
uv venv --python 3.12 build\win312
uv pip install --python build\win312\Scripts\python.exe -r requirements-windows.txt
uv pip check --python build\win312\Scripts\python.exe
Push-Location frontend
pnpm.cmd install --frozen-lockfile
pnpm.cmd run build
Pop-Location
~~~

On a fresh checkout, use .env.example as the starting point for a private .env. Preserve any existing secrets and authentication requirements. Process variables take precedence over backend/.env, which takes precedence over the root .env. Review both files. Only enable desktop mode on a trusted local PC.

~~~ini
LOCAL_DESKTOP_MODE=true
WEB_SAFE_MODE=false
SERVE_FRONTEND=true
RATE_LIMIT_BACKEND=auto
APP_LAUNCH_ALLOWLIST=notepad,calculator,paint,vscode,spotify,vlc
APP_CLOSE_ALLOWLIST=notepad,calculator,paint,vscode,spotify,vlc
USE_NEURAL_NET=false
USE_LLM=false
VOICE_TTS_PROVIDER=sapi
~~~

Keep force-close permissions separate. Listing an app grants permission only if it is installed and can be resolved. Voice needs an installed local Vosk model under models/local-stt/vosk-en-us. Rebuild the frontend after source changes. The launcher builds automatically only when the UI is missing.

## Build and verify

**Release on hold.** See [Windows AI qualification](AI_VALIDATION.md) for the
current results. Both models must qualify before distribution. The commands
below build a local candidate only.

The following commands assume a full test environment in build/dev312, a separate build\win312 environment, and installed Playwright browsers including Edge. Run the build into a fresh output directory if the old output contains any local configuration. PyInstaller replaces its output.

~~~powershell
$out = "build/check-$(Get-Date -Format yyyyMMdd-HHmmss)"
build\win312\Scripts\python.exe scripts\build_windows_release.py --output $out
if ($LASTEXITCODE) { throw "Candidate build failed" }
build\win312\Scripts\python.exe scripts\windows_smoke.py --launcher
build\win312\Scripts\python.exe scripts\windows_smoke.py --exe "$out/dist/Meero/Meero.exe"
build\dev312\Scripts\python.exe scripts\validate_project.py --profile windows --exe "$out/dist/Meero/Meero.exe"
build\dev312\Scripts\python.exe scripts\validate_project.py --profile security
~~~

Keep Meero.exe together with its _internal folder. The distribution excludes private data, credentials and models. It defaults to web-safe operation on a fresh machine. For desktop use, configure a private .env beside the executable and set MEERO_MODEL_DIR to the absolute local model directory. Smoke tests inject a disposable desktop configuration and disable automatic browser opening.

The validator writes logs and JSON and Markdown summaries under build/validation. A failed or blocked check returns a nonzero exit code. Security audits query package advisory services. Use the AI profile with --candidate pointing at a staged model directory. Keep evaluation data separate from training. The strict number-only LLM test measures both correctness and response format.

~~~powershell
build\dev312\Scripts\python.exe scripts\validate_project.py --profile ai --candidate build/candidates/neural-v4 --model qwen
build\dev312\Scripts\python.exe scripts\validate_project.py --profile voice --interactive
build\dev312\Scripts\python.exe scripts\validate_project.py --profile performance --endurance
~~~

The performance profile measures restarts and local workloads. The endurance option adds two hours of periodic commands and eight hours of health polling with memory samples. Inspect the memory trend separately. The windows-release profile combines the checks. Docker is excluded.

## Supervised checklist

For release use the [selected package and matching options](HARDWARE_TESTING.md). For everyday diagnostics start **Start-Meero.cmd** with a separate session. Open **Check-Meero-Hardware.cmd**
in a separate window. The checklist only records counts. Use Meero itself for
each trial. Use local voice, disable browser recognition fallback and keep
the existing volume. Use test phrases only. Normal history settings apply.

Enter the successful count after a complete group. Press Enter to skip or type
q to mark all remaining groups blocked. Results are operator observations in
build/validation under the timestamped summary. They do not measure audio latency.
Reopen **Check-Meero-Hardware.cmd** to resume. Completed groups, including failed
groups, stay recorded in build/validation/hardware/guided-<candidate-id>.json. A new test
campaign after a fix should use a new session name, for example
`--profile hardware --interactive --session after-fix`. Use that same name for
the supervised release run. An unattended run cannot certify hardware.

| Group | Trials | Required successes |
| --- | --- | --- |
| Quiet and noisy input | Repeat "What time is it?", "What is the date?" and "Hello" ten times each per environment. Count correct command responses. | 29/30 quiet, 26/30 noisy |
| Distance and pace | Ten time and ten date requests at different distances. Repeat alternating slow and fast speech. | 17/20 each |
| Wake | Say "Hey Meero" 50 times in quiet conditions and 50 times in ordinary noise. Return to idle each time. | 48/50 and 43/50 |
| Distractors | Alternate "Hey mirror", "Hey hero", "Hey Nero" and "Hey" for 100 trials. Then try 100 unrelated utterances. Count correct rejections. | 99/100 each |
| Self-trigger and disabled wake | Observe 30 spoken replies. Disable wake detection and say the phrase 20 times. Count trials with no activation. | 30/30 and 20/20 |
| Passive monitoring | Enable wake detection and supervise an hour without saying the phrase. | One hour with no activation |
| Speakers | Check a greeting, numbers, a longer joke, interruption, then a new reply. Check for duplicate or resumed cancelled audio. | 5/5 |
| Recovery | Deny and restore microphone permission. Separately reconnect an available test input and check a command. | 1/1 each |
| Apps | For each approved app use a new empty instance. Launch, cancel a close request, then confirm a fresh close request. Unrelated windows must stay open. | 3/3 each |

Skip apps with open work or shared processes and unavailable devices. Never
enable force-close for testing. Restore original preferences afterwards.

## Recovery

Stop the desktop process before restoring data. Keep a separate copy of current settings and databases. Restore only the needed files from a verified backup, preserving relative paths and matching SQLite sidecar files. Recheck the two allowlists and authentication settings before restarting. Keep backups, model reports, test logs and local configuration outside version control.
