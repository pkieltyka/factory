# Reply and deferred update qualification, 2026-11-30

The [approved plan](../../specs/projects/factory/phase_plans/qa1_reply_intent.md) covers #246 and #248. These are pilot results pending qualification on the merged #244 base. The runs used separate private hc cores with rodeo and absolute candidate commands. The JSON records list the scratch trust paths under `trust_entries`.

## Codex member startup misses

Both attempts used Codex 0.172.0 and `gpt-6.2-astra`. The member readiness check allows 180 seconds per member after launch. Elapsed run time below runs from the UTC timestamp in the run ID to the final JSON checkpoint and includes launch, observation and teardown.

| Case and source | Run | Elapsed | Observations |
|---|---|---:|---|
| Case 11, `55c8103` | `20261130T153845Z-3213823` | About 189 s | The brief was delivered. The member was still working in turn 1 at teardown. The three case 11 rows were `not_run` at the startup gate. |
| Case 15, `5f768bd` | `20261130T155015Z-3569317` | About 258 s | Both briefs were delivered at 15:50:21 UTC. `lead-dev` missed the 180 s readiness window. Both members had posted afterwards and showed `done` at teardown. The linked request was never sent and the row remained `not_run`. |

The case 11 record is `case11-codex-2.json` under `/tmp/claude-1000/factory-qa-243-evidence-KbtHM6/`. The case 15 record is `/tmp/factory-qa-246-5f768bd.7pK72R/codex-member-15.json`. These runs establish a missed readiness window. The time at which the member first became ready is unknown in both records.

## Deferred update pilot

Codex member case 16 passed both rows on `fcb1776` (Factory `7b985510269d`, hc 0.1.20, rodeo 0.2.1). Run `20261130T155404Z-3597136` used the previously qualified `gpt-6-luna` pin. Updates #3 and #4 stayed queued and off screen with the recipient still at turn 2 across a keeper restart. The ordinary #5 carried both IDs in one submitted input, with three receipts on t3 at turn 2. The member retrieved both full bodies and wrote their tokens once in order, ending at turn 3. In the overflow row, quiet note #8 arrived while #7 stayed queued. Oversized wake #9 ran without naming #7, which remained queued. Record `/tmp/factory-qa-246-fcb1776.X2wTXp/codex-member-16.json`.
