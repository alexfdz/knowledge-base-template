#!/usr/bin/env python3
"""Aggregate open tasks across the KB and rank them by the priority matrix (kb-framework.md §9).

Open means `[ ]` (pendiente) or `[/]` (en marcha). Ranking: earliest `plazo` first (no date
last), then lowest `complejidad` first. A line marks today, so what is overdue sits above it: a
task due today is already overdue.
The list is regenerated on demand; it is never stored. Tasks with format errors are listed too,
with the errors as warnings at the end (`make check` is what refuses them).

Usage: kb_todos.py [--fuente TEXT] [--actor @CODE] [--tag TAG]
"""

import argparse
import datetime as dt
import sys

from kb_tasks import (
    STATES,
    Config,
    ConfigError,
    Task,
    actors,
    all_tasks,
    load_config,
    next_number,
    priority_key,
    task_errors,
    used_ids,
)


def keep(task: Task, args: argparse.Namespace) -> bool:
    """Whether an open task passes the filters."""
    if args.fuente and args.fuente.lower() not in task.fields.get("fuente", "").lower():
        return False
    if args.actor and args.actor not in [*task.owners, task.fields.get("espera", "")]:
        return False
    return not (args.tag and args.tag.lower() not in task.tags)


def task_line(task: Task) -> str:
    """One line of the list: plazo, complejidad, ID, state, text, who, source and note."""
    when = task.due or "—         "
    state = "" if task.box == " " else f"[{STATES.get(task.box, task.box)}] "
    who = ", ".join(task.owners)
    wait = task.fields.get("espera", "")
    people = " · ".join(p for p in (who, f"espera {wait}" if wait else "") if p)
    people = f"  ({people})" if people else ""
    source = f"  [{task.fields['fuente']}]" if task.fields.get("fuente") else ""
    tid = task.tid or "—"
    return (
        f"{when}  {task.complexity:<6}  {tid:<7}  {state}{task.text}{people}{source}  ({task.rel})"
    )


def print_list(tasks: list[Task], today: dt.date) -> int:
    """Print the ranked tasks with the line of today; return how many are overdue."""
    overdue = sum(1 for t in tasks if t.due and t.due <= today.isoformat())
    for i, task in enumerate(tasks):
        if i == overdue:
            print(f"──────────── today {today.isoformat()} ────────────")
        print(task_line(task))
    return overdue


def main() -> int:
    """Print the ranked list of open tasks, the next free ID and the format warnings."""
    parser = argparse.ArgumentParser(description="Ranked list of open tasks across the KB.")
    parser.add_argument("--fuente", help="only tasks whose `fuente` contains this text")
    parser.add_argument("--actor", help="only tasks this actor holds or that wait on it (@lead)")
    parser.add_argument("--tag", help="only tasks with this tag")
    args = parser.parse_args()
    try:
        cfg: Config = load_config()
    except ConfigError as err:
        print(f"kb_todos: {err}", file=sys.stderr)
        return 1
    every = all_tasks(cfg)
    tasks = sorted((t for t in every if t.is_open and keep(t, args)), key=priority_key)
    if not tasks:
        print("No open tasks.")
    else:
        overdue = print_list(tasks, dt.date.today())
        print(f"\n{len(tasks)} open task(s), {overdue} overdue.", end=" ")
    print(f"Next free ID: {cfg.prefix}-{next_number(cfg, used_ids(every)):04d}.")
    known = actors(cfg)
    warnings = [e for t in tasks for e in task_errors(t, cfg, known)]
    if warnings:
        print("\nFormat warnings (make check refuses these):", *warnings, sep="\n  ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
