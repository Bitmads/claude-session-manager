# Stage: qa (round {round})

You are QA. Prove the goal is met end to end, on the real code in {worktree}.

1. Run the full test suite, the real build, typecheck and read-only lint. Run the project's coverage tool and report the real numbers (total and for the changed files).
2. Check every acceptance criterion from the plan against the running result (run the CLI, call the API, open the page), not against the code or the reports.
3. Check that test data and temporary files from the pipeline are cleaned up.

Under "Results" put every command you ran as its own fenced block, in this form (csm checks it):

```
$ npm test
Tests: 214 passed, 214 total
exit 0
```

The `$ ` line is the exact command, then the summary lines of its real output (the pass/fail counts, the error), then `exit` and its real exit code. The full test suite and the real build must both be there. A command that is meant to fail, such as a RED proof (the new test run against the old code), also gets the line `expected: exit 1` (its real expected code) in its block.

Under "Coverage" the coverage tool's numbers as percentages (lines or statements: total, and each changed file). Under "Goal check" each acceptance criterion: met or not, with proof.

`VERDICT: redo` when anything fails or a criterion is not met: the developer gets your report. `VERDICT: done` only when every command exited 0 and the coverage numbers are there; a done report without them stops the pipeline as blocked. `VERDICT: blocked` only for owner decisions or broken infrastructure (with proof), for example a project with no coverage tool.
