## Rules for every stage

- Ticket: {ticket}. Goal (also in {goal_path}): {goal}
- Work only in {worktree}. Read the project's CLAUDE.md and its rules before you start, and follow them.
- Earlier stage reports, read every one that matters to you:
{previous_reports}
- Only files count. The next stage is decided from your report file, never from what you say in chat. A claim without proof (a command and its output, a file:line, a test name and its result) counts as not done.
- Never run `lint --fix`, formatters or anything that rewrites files you did not mean to change. Never push, never open pull requests, never change other branches. Commit only if the project's CLAUDE.md allows commits.
- If you cannot finish without a decision only the owner can make, or something is broken outside your stage, write `VERDICT: blocked` and say exactly what is needed.
- Do not hop (no /hop, no `csm hop`), even when a context note asks for it: only this session can advance the pipeline. If your context runs low, write the report with `VERDICT: blocked`, say what is left, and run the last step.

## Report

Write your report to {report_path}. Its FIRST line must be exactly one of:

    VERDICT: done
    VERDICT: redo
    VERDICT: blocked

(`redo` only where this stage allows it.) After that line it must have these headings, each with real content:

{sections}

## Last steps

1. If the project has a `changelog/` folder, add one line to the Timeline of this ticket's task log (`changelog/tasks/{ticket}-*.md`, create it from the project's changelog README format if it is missing): what this stage did and its verdict.
2. As your very last action, run:

    {next_command}

   It reads your report, starts the next stage and ends this session. Do nothing after it.
   If it answers "report not accepted", fix your report exactly as it says (never change the
   verdict to get past a check you did not pass) and run the same command again.
