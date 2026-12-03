---
status: draft
---

# The QA gate: one numbered checklist, one runner, comparable results

Base: master `671ffa4`; built after #288 merges, on `peter/qa-gate`. Built by lead-dev-2, followed by architect-2; planned by architect; plan checked by reviewer. The owner approved the shape on 2026-12-03. Purpose: rerun the same checks after any change (first, before and after the #202 simplification) and see exactly which verdicts moved.

## Decision

- **`tests/qa/checks.toml`** is the checklist: one row per rule, with a stable ID.
- **`tests/qa.py`** is a thin runner. It runs what each row names, writes one result file per run, and compares two result files.
- **Verdicts come from saved records, computed by code.** The agents in a run are what is tested; none of them judges.
- **Scenario steps are Python.** The checklist lists checks, not steps.
- **Nothing is asserted twice.** A row decided by a unit test names that test; the existing drivers keep their judges and the runner calls them.

Rejected: scenario steps as data in the file (a second language to maintain for three scenarios); a hand-kept `QA.md` (the checklist is the TOML, and `qa.py list` prints it); an agent reading a checklist and reporting verdicts.

## The checklist

```toml
[[check]]
id = "QA-007"                    # never reused; a changed assertion gets a new id and the old row is deleted
rule = "A waiting copy that a later message replaces is never typed."
source = "#243"
by = "unit"                      # unit | live | e2e | replay | unexercised
test = "ReplaceTests.test_replace_waiting_copy_never_delivered"
```

| `by` | Other keys | What decides it |
|---|---|---|
| `unit` | `test` | That test in `tests/test_factory.py` passes |
| `live` | `case`, `subcase`, `role`, `harnesses` | The row of `live.py qualify` for each listed harness |
| `e2e` | `tracker = "file"`, `operator` | The status of one `live.py e2e` run (the GitHub tracker stays out until the owner approves its login) |
| `replay` | `scenario`, `assert` | A named assertion over a replay scenario's saved evidence |
| `unexercised` | `why` | Nothing yet: the row keeps the gap visible |

A row may add `observed = true`: it is reported and compared, and never counts toward the gate. Every check of what an agent chose to do is `observed`, because a model's choice varies between runs; checks of what Factory did are not.

## The runner

| Command | What it does |
|---|---|
| `qa.py list` | Prints the checklist |
| `qa.py run --fake` | Runs every `unit` row; rehearses each replay scenario with fake agents to prove the driver and its assertions still run. Rows that need real agents are `not_run` ("real mode only"). No login, no network: this is what CI runs |
| `qa.py run --real [--only ID,...] [--evidence DIR]` | Also runs the live cases, the e2e run and the replay scenarios the selected rows need, each once, then judges. Started by a person outside any agent sandbox |
| `qa.py judge DIR` | Judges a saved evidence folder again, with no agents |
| `qa.py compare OLD NEW` | Prints only the rows whose verdict changed, gate rows first. Exit 1 when a gate row left `pass` |

**Verdicts.** `pass`: the assertion held, and it cites the records it read (message numbers, terminal turns, log offsets). `fail`: the records contradict it. `not_run`: a precondition never held or the proof is missing, with the reason; it is never a pass. For a `live` row over several harnesses: any `fail` is `fail`, else any `not_run` is `not_run`, else `pass`.

**The result file** is `tests/qa/results/<candidate sha>-<fake|real>.json`: the candidate SHA and Factory version, the SHA-256 of `checks.toml` and of the runner and driver files, each harness and model version, start and end times, and one row per check (ID, verdict, reason, record references, evidence path). Result files are small and are committed; they are the baselines.

**Evidence** for a real run goes to `--evidence` (default `~/.local/state/factory-qa/<run id>/`, mode 700), never `/tmp` and never the repository. It holds what a judge needs: the cut-off `log.jsonl` with its offset and hash, `team.json` versions, outcomes, terminal records and screens, the keeper's beat, Git refs, and each agent's Factory command lines with their transcript line numbers. **A harness transcript is never copied:** its path and SHA-256 are recorded and the file stays where it is (the owner's rule after #253: a transcript may hold a login token). Anything an assertion needs from a transcript is extracted during the run into the evidence, as the matched lines' numbers and the Factory command they contain.

**Rules of a run**, checked by the runner before it starts anything real: the candidate is a clean detached checkout at the named SHA and only its `skill/scripts/factory.py` is used, by absolute path; a private `hc` core and rodeo; no installed Factory copy; the existing login, trust-entry and throwaway-directory rules of #173 and #174.

## How the replay driver comes in

`tests/replay.py` exists on `peter/lead-dev-2` (unpushed, last commit `7c59c0a`): a `Replay` class with gated operations (type as the owner, type into a member's pane, push, snapshot, kill the keeper, run a command the operator did not find, read) and the evidence archive. It comes into the repository in this pull request, as `tests/replay.py`, with three changes:
1. **Scenarios become Python functions** in that file, each calling the operations directly with the same gates. The request-file protocol, which let an agent pace a run by hand, is removed.
2. **Assertions are functions beside them:** `(evidence) -> (verdict, reason, references)`, reading only the evidence folder.
3. **The archive stops copying transcripts**, as above.

`tests/live.py` and `tests/e2e.py` are not changed; the runner starts them as subprocesses and reads the JSON they already write. Folding the three drivers into one is left to #202's test side.

## First version

About thirty rows. The builder names the exact test for each `unit` row; every one must already exist on master after #288.

| Source | Rules | Decided by |
|---|---|---|
| #241, #242, #238, #245 | one turn for a between-turns recipient; header on every message; note label; bare names | `unit`, and `live` cases 13 and 14 |
| #243 | waiting copy never typed; lead line; one of two recipients; drop one | `unit`, `live` case 11, replay `stale-review` |
| #244 | hold, cancel notice, resume reports and waits, release, nothing lost | `unit`, `live` case 12, replay `stop-resume` |
| #246, #248 | linked reply closes a request; missing reply named; update never starts a turn | `unit`, `live` cases 15 and 16, replay `question-two` |
| #288 to #291 | update only for the operator; typed in full; missed ride; quiet note counts updates; `inbox --id`; replaced-before-reaching-you | `unit`, replay `updates` and `replace-chain` |
| keeper | a restart loses and repeats nothing | `unit`, kill steps inside `stale-review` and `stop-resume` |
| autonomy | tickets planned, built, reviewed, merged with no human input | `e2e`, file tracker |
| operator finds the command from the skill text | one row per scenario, `observed` | replay |
| GitHub e2e; harnesses not yet run for a case | | `unexercised` |

The five replay scenarios are the qa1 replay's four (`docs/qualification/qa1-replay-scenarios.md`, its owner prompts unchanged, its keeper kills kept inside the first two) and the qa2 replacement chain of #291.

## Build order and tests

1. `checks.toml`, `qa.py list`, and `QaGateTests` in `tests/test_factory.py`: IDs unique and well formed; every `unit` row names a test that exists; every `live` row names a case and subcase in `live.CASES`; every `replay` row names a scenario and an assertion that exist; an `unexercised` row has a reason.
2. `run --fake`, the result file and `compare`: `test_not_run_is_never_pass`; `test_live_row_folds_harnesses`; `test_compare_prints_only_changes`; `test_compare_fails_when_a_gate_row_leaves_pass`; `test_observed_row_never_fails_the_gate`; `test_result_names_candidate_checks_and_runner`.
3. `tests/replay.py` with the five scenarios and their assertions, each rehearsed with fake agents: `test_each_scenario_rehearses`; `test_unmet_gate_is_not_run`; `test_judge_again_gives_the_same_verdicts`; `test_no_transcript_is_copied`.
4. `run --real` and `judge`; the run's rules refused when broken (`test_real_run_refuses_a_dirty_or_moved_candidate`).
5. CI: the `Tests` workflow runs `python3 tests/qa.py run --fake`.
6. `AGENTS.md`, new, one short section "How to test": the unit suite, `qa.py run --fake`, `qa.py run --real` and its rules (a person starts it outside the sandbox; private core; candidate script only; evidence outside `/tmp`), `qa.py compare`, and the growth rule below.

## How it is used and how it grows

- After this merges: one `--real` run on master is the baseline, committed. After #202: run again; `compare` must show nothing but changes listed in that pull request.
- **A QA finding is not closed until it has a row.** Its fix adds the unit test and, only when a real harness is needed, a scenario assertion; a rule nobody can exercise yet gets an `unexercised` row.

## Risks

- A real run costs tens of minutes of model time per scenario and is not deterministic. It gates a release or a simplification pass, not every change. A gate row that fails on a rerun of the same candidate is reported with both attempts; nothing is averaged.
- The first real baseline depends on the logins the owner has approved; a harness that cannot run leaves its rows `not_run`, and `compare` shows them as such.
