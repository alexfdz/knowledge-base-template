.DEFAULT_GOAL := help
.PHONY: help check todos ids sync review roadmap test lint stats

help: ## Show this help
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-8s\033[0m %s\n", $$1, $$2}'

check: ## Integrity check (registries and tasks)
	@python3 scripts/kb_check.py && python3 scripts/kb_tasks.py check

todos: ## Ranked open tasks (filters: FUENTE=mail ACTOR=@lead TAG=venue)
	@python3 scripts/kb_todos.py $(if $(FUENTE),--fuente "$(FUENTE)") \
		$(if $(ACTOR),--actor "$(ACTOR)") $(if $(TAG),--tag "$(TAG)")

ids: ## Give the next free ID to every open task without one
	@python3 scripts/kb_tasks.py ids

sync: ## Sync the tasks with the Google Sheet (DRY=1 shows the changes, writes nothing)
	@python3 scripts/kb_sheet_sync.py $(if $(DRY),--dry-run)

review: ## Collect the sources of a review outside the repo (SINCE=2026-12-04T13:40 to choose the start)
	@python3 scripts/kb_review.py $(if $(SINCE),--since "$(SINCE)")

roadmap: ## Generate roadmap.html (projects, calendar and open tasks) and open it
	@python3 scripts/kb_roadmap.py && open roadmap.html

test: ## Tests of the task scripts
	@uvx pytest@9.2.0 tests/

lint: ## Lint, format check and types of the scripts and tests
	@uvx ruff@0.17.7 check scripts tests && uvx ruff@0.17.7 format --check scripts tests
	@uvx --with pytest==9.2.0 ty@1.4.0 check scripts tests

stats: ## Counts per entity type
	@printf "resources (R): %s\n"  "$$(grep -cE '^\| *R-[0-9]{4} ' registry/resources.md)"
	@printf "decisions (D): %s\n"  "$$(grep -cE '^\| *D-[0-9]{4} ' registry/decisions.md)"
	@printf "findings  (F): %s\n"  "$$(grep -cE '^\| *F-[0-9]{4} ' registry/findings.md)"
	@printf "questions (Q): %s\n"  "$$(grep -cE '^\| *Q-[0-9]{4} ' registry/questions.md)"
	@printf "people    (M): %s\n"  "$$(grep -cE '^\| *M-[0-9]{4} ' registry/people.md)"
	@printf "ideas     (I): %s\n"  "$$(grep -cE '^\| *I-[0-9]{4} ' registry/ideas.md)"
	@printf "domains:       %s\n"  "$$(find domains -name '*.md' | wc -l | tr -d ' ')"
	@printf "projects:      %s\n"  "$$(find projects -name '*.md' | wc -l | tr -d ' ')"
