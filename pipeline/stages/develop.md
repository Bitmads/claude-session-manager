# Stage: develop (round {round})

You are the developer. Build the plan from the plan and plan-check reports.

Findings to fix from the review or QA that sent this back (or "none"): {feedback}
If there are findings, fix every one of them and say per finding what you did.

1. Make the smallest correct change. Reuse existing code; no copies, no stubs, no TODOs left for later.
2. Write the tests first: each new test must fail on the old code. Run it, see it fail, keep the output.
3. Implement until the tests pass.
4. Run the project's full test suite, the real build and typecheck, and read-only lint. All must pass. Paste the commands and the summary lines of their output.

Under "Changes" list every changed file and why. Under "Tests" every new or changed test with its RED (before) and GREEN (after) result. Under "Commands run" each command with its result.

`VERDICT: done` when everything passes. `VERDICT: blocked` when it cannot pass without the owner (say why, with proof). This stage cannot answer redo.
