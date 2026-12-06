# #335 · Who hands off each item

Use the existing `## Workflow` in `skill/templates/FACTORY.md` as the single editable lifecycle. Setup copies it to the project and `render_team_brief` delivers the project’s version to every member. Keeping it only in the operator’s leading guide would make members seek out a second document. Build after #334 and use its eight role names.

## 1. Tighten the existing table

Replace its seven rows in place. Keep the project’s configurable review, concurrency, worktree and tracker rules below it. Fold overlapping prose into the rows.

| Step | Handoff |
|---|---|
| 1. Direction | The owner marks an item ready. If it grows beyond the ask, the operator takes the scope decision back to the owner before assigning the extra work. |
| 2. Prepare | The operator names the writer, follower when available, issue, criteria, ticket branch and full base commit where applicable, agreed checks and the risky assumption the follower should probe. For UI work, the operator or architect asks the designer for screens and states before planning. The operator, architect or pm can commission the researcher with a question, decision and size limit. Each specialist gives the requester a file and a short report. |
| 3. Plan | The architect sends the plan to architect-2 when present. After at most two rounds the operator decides. On Small, lead-dev writes the nontrivial plan and reviewer checks it once. Small fixes can skip planning. The build handoff names **one approved plan commit** covering all later decisions. If approval changes the plan, commit the revision and confirm its SHA before the writer starts. |
| 4. Build | Lead-dev writes, or frontend-dev writes a frontend ticket. A second developer follows the writer’s commits and sends focused evidence about the assigned risk. The writer runs the agreed suite. |
| 5. Review | On GUI/TUI work, designer checks the running flow and qa exercises the built product through its real interface before acceptance. With no specialist, the operator assigns that check to an available member. The planning architect checks fit when present. The reviewer gives the verdict on the exact diff or commit, always the exact head for a PR. |
| 6. Integrate | The operator confirms the current approvals and checks. Anyone authorized to push the integration branch, including the operator, must first have a passing full project suite on the candidate being integrated. Keep the project’s push permissions and separate-review rules. |
| 7. Record and continue | After confirmed integration, pm records the commit, verdict and next step. The operator tracks when there is no pm and takes the next ready item. |

## 2. Point to the handoffs

Add one short pointer to each post-#334 file under `skill/roles/`. Name the project’s `{brief}`, its Workflow section and the relevant step by name. Use Prepare for researcher, Prepare and Review for designer, Plan for architect, Build for both developers, Review for reviewer and qa, and Record for pm. `member_prompt` already expands `{brief}` in role text. The project’s own workflow governs existing teams.

In `skill/references/leading.md`, point Assign and coordinate to the project’s Workflow. Keep the command detail there. For #324, name one requester per reviewer and topic. When the head moves, replace the outstanding request by message ID with a self-contained request naming the new branch and full SHA. A delivered request may already be under review. Have the reviewer check the current head before starting or issuing a verdict and report a mismatch. A prior verdict cannot authorize the new head. Preserve separate verdicts on the same commit for security or data-loss work.

## 3. Prove it

Mirror Workflow verbatim in the existing fenced default in `specs/projects/factory/components/cli_skill.md`. Keep step 6 as the integration step the PR recipe customizes. Extend `SkillTextTests` to check the role pointers against the default step names. Run `python3 tests/test_factory.py SkillTextTests ConfigTests DocumentationTests` and the full suite. Walk a Small shared-checkout fix and an Elite UI ticket through the resulting text, including a plan correction and a moved review head. Check that each handoff has a recipient and the same suite and approval rules reach integration in both cases.
