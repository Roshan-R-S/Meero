# Windows endurance

Run Validate-Meero-Release.cmd with the exact --model, --candidate, --exe and --session used for the supervised tests. Run-Meero-Endurance.cmd invokes this same gated validation. Keep the PC powered and awake. The standalone performance profile is a diagnostic and cannot certify a package.

Both AI models, CPU recovery, verified GPU execution, package integrity, security, browser checks, voice and operator trials must pass first. The validator checks 20 restarts and load before timed work. It stops advancing after any failed prerequisite.

| Phase | Duration |
| --- | ---: |
| Warm-up | 15 min |
| Mixed activity | 30 min |
| Active | 2 hours |
| Idle | 8 hours |

Allow 10 hours 45 minutes plus setup and prerequisites. Inspect summary.json, the individual logs and JSONL metrics under the timestamped build/validation folder. An interrupted run or a missing phase cannot issue READY. After a fix rerun on the same intended package, using a new session for changed evidence.
