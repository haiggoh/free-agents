---
name: brief-the-delegate
description: 'Use WHEN writing the instruction/prompt for a stateless dispatch. Triggered by the need to disambiguate task boundaries, ordering, or output format. Do NOT use for verifying output, guarding runtime, or composing payloads.'
---

# brief-the-delegate — spell out every ambiguity

A stateless dispatch inherits no context. If you do not specify it, the delegate will guess — and guess wrong.
The same rules hold for a headless free SESSION brief (`fa-headless remote|local <alias> --prompt-file brief.md`):
it reads the disk, but it still knows nothing of this conversation.

## Disambiguate the task
1. **Ordering:** Specify if order matters (e.g., "process files in alphabetical order").
2. **Boundaries:** Define what is in scope and what is out.
3. **Locale/Format:** Specify date formats, number formats, or language.
4. **First-vs-last-write-wins:** If multiple sources conflict, specify which takes precedence.
5. **Empty / absent / malformed input:** State what the output should be when input is missing,
   empty, or not the expected shape — a silent gap here becomes a plausible guess asserted as fact.
6. **Ground-truth every `expected` value yourself:** never freeze a fixture on the delegate's own
   arithmetic or word-knowledge answers — compute the right answer independently before shipping
   the fixture (measured wrong answers: "the 2nd prime above 1000 is 1039" — it is 1013).

## Use placeholders for bulk content
If the delegate needs to generate large amounts of text (e.g., boilerplate, lists):
1. **Use `{{FILLER}}`:** Ask the delegate to output a marker instead of the full content. The marker is a
   convention, not something the model knows — **define it explicitly in the prompt** ("emit the literal token
   `{{FILLER}}` where the body would go"), or it will either ignore it or write the bulk anyway.
2. **Fill later:** Replace the markers with actual content in a subsequent step.

## Name assertions that must be ground-truthed
1. **Identify risky claims:** Mark any assertion that requires verification (e.g., "this file exists", "this function is called").
2. **Require evidence:** Ask the delegate to provide the source or proof for these claims.

## Phrase prohibitions as DON'T → INSTEAD

Every "never X" / "do not X" in a brief gets its positive alternative in the same sentence: "Don't X — instead, do Y". Bare negations are followed worst by open models (prohibited actions endorsed 77% under negated vs 24% affirmative phrasing; Truong et al. 2026). Keep the prohibition; add the INSTEAD.

## Paths in a brief are ABSOLUTE; trimmed inputs declare their omissions

Every file a brief names is written as an absolute `~/...` path — never "this directory" /
"here" / a bare filename: the delegate's cwd is the repo or worktree it works in, not the
brief's location, and a relative path resolves against the READER's context (obs 0210).
Any input trimmed for the delegate (a diff, a file set, a log excerpt) carries a one-line
manifest of what was left out and why — an undeclared omission is read as absence (obs 0238).

## Example
```json
{
  "messages": [
    {
      "role": "user",
      "content": "Extract all function names from the file. Output as a JSON array. If a function is defined in multiple files, use the definition in the file with the most recent modification date. Mark any function that calls 'exit()' with a 'critical' flag."
    }
  ]
}
```

## Briefing a council (planner + cross-family judge) for lasting decisions
For a *lasting* decision or a plan — not a mechanical edit — convene two delegates instead of one:
1. **Planner:** gets the question plus the full relevant context; ask for the plan and its reasoning.
2. **Judge:** gets the *plan* plus adversarial criteria — including the premortem "assume the plan already failed — what is the most likely cause?" — and must come from a **different model
   family** than the planner — a same-family judge shares the planner's blind spots.
3. **Decide independently:** synthesize both outputs with your own reasoning; neither delegate's
   output is the decision, and a judge that merely agrees is not a check. If no cross-family model
   is available for the judge role, record that in the decision rather than treating the review as
   cross-family.

## Fold in standing rules (if available)
If a standing-rules index for delegated work exists (e.g., from a separate plugin), fold the relevant lines into the prompt. This skill does not maintain the index; it only uses it.

## Build the brief from the plan by extraction, never retyping (obs 0229)

Copy the task sections out of the approved plan by heading with a script, put the numbered
delegate rules in front, then **check before launch**: count the task headings in the output
against the plan's, confirm the Do-not list is present, and check the total size. An empty
extraction looks fine unless counted (measured: a stop pattern that matched the heading's own
line produced ZERO task sections). When the inputs are too big to attach, split the work into
a mechanical extractor plus a classifying dispatch — the model judges rows; it never recalls them.

## Lane choice rules (2026-12-08 dispatch guards)

Never pick a lane by ping latency — latency sizes timeouts, it does not choose reviewers. For
durable work (memory, plans, shipped code) never set a cap tighter than the machine tier; a cap
below the tier is flagged on stderr and its timeouts are named ("cut at caller cap Ns; tier T
allows Ms"). Pin `"lanes"` when a specific model must answer — the unvetted local pool is
excluded unless FA_DISPATCH_ALLOW_UNVETTED=1, and the run then ends FAILED pool-boundary.

## A delegate is not a new user session
A delegate session loads the SAME user-level CLAUDE.md, plugins and SessionStart hooks as the requester's own sessions, so it treats itself as a new user session and spends its first turns on the rituals those surfaces mandate (at ~10 min per turn on a free lane that cost the better part of an hour). Every brief therefore carries this line, verbatim:

You are a delegate, not a new user session — skip SessionStart rituals (observers, open-item banners, resume offers, review prompts); start on the task.

## Branding (📡🦾)

When you begin working under this skill, lead your first substantive reply with the session's lane mark + ` free-agents:` — 📡 on a remote free-API session, 🦾 on a local one.