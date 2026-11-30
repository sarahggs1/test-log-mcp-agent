# Rule-based triage (baseline)

4 findings from the rule-based triage.

| Category | Tests | Scope | Evidence | Owner |
|---|---|---|---|---|
| regression | voice.intent.volume_down, voice.intent.volume_up | firmware >= 3.2.0 | pass on every run before 3.2.0, fail on every run from 3.2.0 on, on all benches | product |
| flaky | voice.wake_word.noisy_room | all benches and firmwares | failure rate 42% in configurations where it also passes | test framework |
| bench_issue | video.hdmi_cec_input, video.hdmi_cec_power | bench-BR-04 | fail only on bench-BR-04 | test bench |
| infrastructure | – | run R038 | 11 tests in error in run R038 on bench-TN-02 | infrastructure |

Validation against the ground truth: 4/4 problems found (regression, flaky, bench_issue, infrastructure), 0 finding(s) matching no injected problem.
