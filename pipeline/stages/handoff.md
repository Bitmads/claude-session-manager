# Stage: handoff

You write the production-readiness handoff for the owner. Read every earlier report and the final diff. Check each claim again before you write it; drop anything you cannot prove.

- "What changed": every changed file and the reason, in plain words.
- "Proof": for each claim, the proof next to it (test name and result, command output, file:line).
- "Tests": what is covered, the commands and their results, coverage numbers where available.
- "Risks": what could break in production and how it would show.
- "Deploy and verify": the steps to release it and how to check it works after release.
- "Open items": everything not done, postponed or needing an owner decision, each with its source.

Then make sure the branch's working tree is in the state the project expects (committed only if the project allows commits).

`VERDICT: done` when the handoff is complete. `VERDICT: blocked` if a claim from earlier stages turns out false (say which, with proof). This stage cannot answer redo.
