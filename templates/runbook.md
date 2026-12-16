# Runbook — <process>

> Optional shape for a domain that is a repeatable process (taking in speakers, onboarding a
> member, closing the books), so a newcomer can run it. Put these sections under `## How it works`
> in `domains/<CODE>.md`, one heading level down, and delete this note. Each fact cites its F-,
> D- or R-####.

## Before you start

- **Access:** the tools and accounts needed. How to get in is in [`sources.md`](../sources.md).
- **Mental model:** which system owns which data (e.g. <tool A> owns the content, <tool B> the
  status), and the cycle in one line.
- **Golden rules:** the few rules that cost the most when broken.

## Tools

| Tool | Used for | In `sources.md` |
|---|---|---|
| <tool> | <what this process does with it> | <section> |

## Flow

```mermaid
flowchart TD
  A[<step>] --> B[<step>]
  B --> C[<step>]
```

1. **<Step>:** who does it, with which tool, and what it produces.

Steps repeated per person or per item go in their own numbered list, after the main one.

## Special cases

- **<Case>:** what changes.

## Improvement ideas

- <idea, or its I-####>
