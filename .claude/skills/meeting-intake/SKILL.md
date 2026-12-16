---
name: meeting-intake
description: Turn a meeting's notes, transcript or automatic summary into the KB (raw file, R-#### row, meeting note, registry rows, task changes) and answer with a fixed report and a short summary for the attendees. Use whenever the owner pastes or points to the notes or transcript of a meeting ("here is the transcript", "add this meeting to the KB").
---

# Meeting intake

One procedure for every meeting, so the result does not depend on how the request is worded. The
KB rules still apply (`CLAUDE.md`, `kb-framework.md` §6, §9). This file is in English; what goes
into the KB and the reply is in the KB's content language (`CLAUDE.md` → Language).

## Mode

- **apply** (default): consolidate everything, tasks included, then report what changed. Tasks are
  plain text in git, so a wrong one is cheap to fix.
- **propose**: when the owner wants to approve the tasks first. Do steps 1–4 and 6, list the task
  changes in the report as a numbered proposal, and apply them only after the owner's OK.

Use the default unless the request says otherwise; don't ask which mode.

## 1. Read before writing

- Date (from the request or the text, else today), place, and who was there. Map every person to
  an `M-####` in `registry/people.md`; add a row only for a new contact, with role and work
  contact, nothing personal (`kb-framework.md` §10).
- Open tasks: `make todos`, and `make todos ACTOR=@x` for the actors involved.
- Next free IDs: the last row of each registry (`rg "^\| R-0" registry/resources.md | tail -1`,
  and the same for D, F, Q, I, M).
- Privacy: who the meeting was among, and so who its summary may reach.

Automatic transcripts are unreliable: speaker labels ("Speaker 3") mix people, and names get
misheard. Attribute a statement by its content and the speaker's role, or write "in the meeting";
never guess who said something important. Known mishearings, to fix on sight (add a row when a new
one shows up):

| Heard | Is |
|---|---|

## 2. Raw file

`raw/meetings/YYYY-MM-DD-<slug>.txt`, verbatim (summary and transcript), except: replace health
data, anything about a minor, ID numbers, bank accounts, home addresses and passwords with
`[removed: <kind>]`, and say at the top what was removed. If `CLAUDE.md` says transcripts stay
outside the repo, put the file there and point to it instead.

## 3. Resource row and meeting note

- `R-####` in `registry/resources.md`: kind `meeting`, domains and project keys, location = the
  note and the raw file, and the caveats (unreliable speakers, missing parts, private).
- `meetings/YYYY-MM-DD-<slug>.md` from `templates/meeting.md`:
  - **Header:** attendees as `M-####` with their role, the source with its caveats, the privacy
    line.
  - **Conclusions:** by topic, most important first. Each claim cites its `D`, `F`, `Q` or `I`.
  - **Actions:** the commitments, with their owner.
  - **Decisions:** the `D-####` IDs.
  - **Not yet in the KB:** facts that came up here and nowhere else.
  - **Resources:** related `R-####`.

  Leave out what does not help anyone act: venting, private life, health, small talk.

## 4. Registries

| What was said | Where | Rule |
|---|---|---|
| A choice made in the meeting | `D-####` | Append-only; "decided by" lists who agreed |
| How something works, a result, a date, a contact, a number | `F-####` | Evidence: "<who> in the meeting (R-####)". If it contradicts an older F, say so in the new one and leave the old one as it is |
| Something open that nobody decided | `Q-####` | An answered question: set `answered` and cite the F or D |
| A proposal nobody owns yet | `I-####` | Note who would have to approve it |

## 5. Tasks

1. **Candidates:** the summary's next steps, every explicit commitment in the transcript ("I'll
   handle it", "I'll ask X"), and every pending item that was reviewed.
2. **Match each candidate** with `make todos` and `rg` on two or three keywords. If an open task
   already covers the same outcome, update that task; don't create another one.
3. **Updates** go in the task's history, `- Contexto (YYYY-MM-DD): <text> (reunión R-####).` When
   the state changes, the line starts with the new one:

   | Case | Box | Line starts with |
   |---|---|---|
   | Done | `[x]` | `→ hecha.` |
   | Started, or partly done | `[/]` | `→ en marcha.` |
   | Dropped | `[-]` | `→ descartada.` |

   Change `owner`, `espera` or `plazo` only when the meeting says so, and say why in the same line.
4. **New tasks** go on the page that owns the topic (domain, project or team), in the §9 format,
   written without an ID (`make ids` gives it):
   - `plazo: —`, unless §9 → "When a task gets a `plazo`" gives it one;
   - `complejidad`, and `owner` with actors only;
   - `fuente: reunión R-####`;
   - `hoja:` when the sheet can't show the task's text (people's data, IDs);
   - a first `Contexto (YYYY-MM-DD):` line.
5. **The owner's own reminders** ("I'll ask X") become a history line on the related task, not a
   new task, unless no task exists.

## 6. Pages, checks, commit

- **Domain and project pages:** where a fact changes how something works, add a line with its `F`
  or `D` and a changelog row. Bump `Last updated` on every page you touch.
- **Checks:** `make ids`, then `make check`. With a task sheet, `make sync` (`sources.md` → Task
  sheet).
- **Commit:** one commit per meeting, as `.claude/rules/base.md` → Git and concurrent sessions
  says.

## 7. Report (always this shape)

1. **Saved:** one line each for the R, the note, and the D, F, Q, I and M rows, and what was left
   out on purpose.
2. **Tasks:** four short lists (new, closed, state or owner changes, context only), each item with
   its ID and page. In propose mode, a numbered proposal instead.
3. **Doubts:** at most three, only what the owner can settle (contradictions, unknown names,
   missing parts), asked with the agent's question tool (`.claude/rules/base.md` → Asking the
   owner).
4. **Summary for the attendees,** in a code block, ready to paste:
   - a title with the date, at most six bullets of conclusions, then "New tasks" as "who → what",
     only those with an owner;
   - where it may go follows the privacy line;
   - never: names of minors, health, money of identifiable people, complaints about people, or
     anything said in confidence.

Don't send it: the owner sends it, or asks for it.
