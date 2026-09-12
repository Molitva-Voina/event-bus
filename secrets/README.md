# Production secrets

Do not put secret values in this directory in Git. The production Compose example
accepts absolute secret-file paths through environment variables. Provision the
files with the deployment secret manager, mode `0400`/`0440` where the container
runtime supports it, and rotate them according to `docs/RUNBOOK.md`.

