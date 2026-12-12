# Portable repository installation with local runtime preferences

Status: accepted

Date: 2026-12-11

Decision owner: Codex, within the repository owner's authorized installation redesign.

Confirmation: The repository owner requested shared repository setup and canonical `bstack-setup` naming on 2026-12-11.

The repository owns its pinned BStack package, portable skill entries, host configuration, and installation record. These files can be committed together so a clone has complete instructions and discoverable skills before personal setup. The installation record uses project-relative paths and contains only BStack-owned contributions. Interpreter selection, model launch commands, credentials, trust, and work records remain local.

Keep the installed package at `.bstack/package`, separate from any distributor-owned installer folder. A distributor update or removal must not silently change a project's configured version. Sharing the repository installation does not transfer that ownership to the distributor. The cost is a second copy when the installer itself is retained in the project.

Hooks use an explicit local interpreter preference when present, otherwise a compatible interpreter from PATH. They do not perform setup or write a runtime preference on first use. This avoids a required activation step and concurrent installation writes during hook execution. A stale explicit preference reports a repair requirement rather than silently changing runtimes. Host trust remains a separate local decision.

We keep one installation format at the existing paths rather than adding shared and local install modes. The project can choose whether to commit the portable files; the controller applies the same ownership, upgrade, and removal checks either way. Ignoring only private data by default prevents new run records from becoming shared just because the package is committed.
