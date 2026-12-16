# <Report title> — contract

> Last updated: YYYY-MM-DD
> **Status**: `active` · `paused` · `retired`
> **Issues**: `reports/<key>/YYYY-MM-DD.md`

The contract every issue of this report is written from. When an issue needs something else,
change the contract first, then write the issue.

## Purpose

<What the report is for: the decision or the follow-up it supports.>

## Audience

<Who reads it (roles or `M-####`), what they already know, and what they must not receive.>

## Period and delivery

- **Period:** <what each issue covers, e.g. the week to Sunday, with the day before as overlap>.
- **When:** <day and time it goes out>.
- **Channel:** <where it is sent or posted, and who sends it; an agent never sends it without the
  owner's OK unless the source's Rules allow it>.

## Content

Numbered blocks, always in this order. Each says what goes in, where it comes from and when it is
left out.

1. **<Block>** — <what> · source: <registry, task list, chat, mail> · omit when <…>.
2. **<Block>** — …

## Sources

<Each source the issue reads, with a pointer to its section in `sources.md`.>

## Procedure

1. <How to collect the period's material: what changed in the KB, new registry rows, closed
   tasks (`git log -p --since=<date>` with `rg '^\+\s*- \[x\]'`), messages and mail.>
2. <How to draft each block.>
3. Run the checks below; show the draft to the owner; send only after the OK.

## Format

<Length, structure, language, whether it is pasted into a chat (one line per paragraph, no hard
wraps) or sent as a document.>

## Privacy and tone

<What never goes in (personal data, money with names, health); neutral about people: "pending
since <date>", not who failed; a delicate subject gets one line, to be talked about in person.>

## Checks before sending

- [ ] Every figure and date checked against its source.
- [ ] Nothing from Privacy and tone.
- [ ] Every block present, or left out for its stated reason.

## Issue template

```
# <Report title> — YYYY-MM-DD

<block 1>
<block 2>

## Sources (not sent)
- <what was read, with IDs>
```

## To decide

- <Open questions about the report itself.>

## History

| Date | Issue | Notes |
|------|-------|-------|

## Changelog

| Date | Change |
|------|--------|
| YYYY-MM-DD | Contract created. |
