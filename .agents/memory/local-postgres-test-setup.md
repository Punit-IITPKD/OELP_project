---
name: Local PostgreSQL test setup
description: Workspace-specific setup for an isolated local PostgreSQL service used by platform tests.
---

The Nix PostgreSQL 17 default Unix socket directory can point to `/run/postgresql`, which is absent in this container. A foreground server started from a one-shot shell command may also be terminated when that command exits.

**Why:** Local platform integration tests need a persistent isolated PostgreSQL process, and the default socket path is not writable here.

**How to apply:** Confirm the test port is unused; initialize a database under `/tmp`; start `postgres` as a tracked background shell task with `-h 127.0.0.1`, an explicit test port, and `-k` set to a writable directory. In this workspace's initialized cluster, the migration-test superuser is `runner`, not the conventional `postgres` role. Stop the task after verification.
