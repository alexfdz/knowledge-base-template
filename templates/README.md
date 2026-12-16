# Templates

Skeletons for every file type in this KB. Copy one into its destination and fill it in. Keep the
blockquote header (`> Last updated:` …) and the section order — the structure is what makes the
KB scannable and the integrity check meaningful.

| Template | Use for | Destination |
|----------|---------|-------------|
| [`domain.md`](domain.md) | An ongoing area (cap 10) | `domains/<CODE>.md` |
| [`project.md`](project.md) | Finite work (a recurring-event edition, an initiative) | `projects/<key>.md` |
| [`meeting.md`](meeting.md) | Meeting notes | `meetings/YYYY-MM-DD-topic.md` |
| [`lesson-learned.md`](lesson-learned.md) | A learning or rule worth preserving | `lessons-learned/YYYY-MM-DD-topic.md` |
| [`outgoing-document.md`](outgoing-document.md) | A document written for someone: a letter, a filing, a proposal | `projects/<key>-<topic>.md` |
| [`verification-log.md`](verification-log.md) | The claims an analysis relies on, each with its state | `projects/<key>-<topic>.md` |
| [`adversarial-review.md`](adversarial-review.md) | The review to run before an important document goes out | `projects/<key>-<topic>.md` |
| [`briefing.md`](briefing.md) | What to take into a meeting or a negotiation | `projects/<key>-<topic>.md` |
| [`runbook.md`](runbook.md) | The **How it works** of a domain that is a repeatable process | `domains/<CODE>.md` |
| [`message.md`](message.md) | A message sent by hand, with placeholders | `templates/messages/<slug>.md` |
| [`retro.md`](retro.md) | A living retro for a recurring event | `lessons-learned/retro-<event>.md` |
| [`person-tracker.md`](person-tracker.md) | An outreach funnel (recruitment, onboarding, sponsors) | `people/trackers/<campaign>.md` |
| [`gap-analysis.md`](gap-analysis.md) | Our state cross-checked against an external standard | anywhere relevant |
| [`external-system-context.md`](external-system-context.md) | Static-ID cache for an external tool | alongside the project that uses it |
| [`sources-local.md`](sources-local.md) | The sensitive half of `sources.md` (credentials); gitignored, never committed | `sources.local.md` |
| [`report.md`](report.md) | The contract of a recurring report | `reports/<key>.md` |
| [`team.md`](team.md) | A working group: status, people, channels, needs | `teams/WG-<CODE>.md` |

Placeholders use `####` (for registry IDs) and `<angle brackets>` for prose to fill. Registry
rows are added to the files under `registry/`, not here.

Section headings are in English. Field names, status values and IDs stay as defined in
[`../kb-framework.md`](../kb-framework.md); the task field tokens (`plazo`, `complejidad`,
`owner`, `espera`, `tags`, `fuente`) and the box states (`[ ]` `[/]` `[x]` `[-]`) are kept
verbatim because the tooling parses them. Pick one language for the subject content and use it
consistently across pages.
