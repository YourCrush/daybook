# Security

Daybook is a personal journal, so its security matters even though it only runs on your own computer.

## Reporting a problem

Please don't open a public issue for a security problem. Instead, use **Report a vulnerability** on the repository's [Security tab](https://github.com/YourCrush/daybook/security/advisories/new) (GitHub's private vulnerability reporting). Include what you found, how to reproduce it, and what someone could do with it.

You'll get a reply as soon as possible. Fixes go out as new commits on `main`; update with `git pull` and run the installer again.

## What's in scope

- The local server (`src/daybook/api.py`): anything a web page, another user's program or a crafted file could do to it.
- Handling of files Daybook reads: uploaded audio, backups being restored, its own database and settings.
- What's sent to Claude, and what a Claude answer can make the window do.
- The local model option: what gets downloaded and run, and who can reach its server.
- The installers and the GitHub workflows.

The design and the protections already in place are described in [docs/DESIGN.md](docs/DESIGN.md) (see "Security review") and in the README under "Your data and privacy".
