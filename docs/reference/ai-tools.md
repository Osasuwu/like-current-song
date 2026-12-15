# AI tools used on this repository

Spotify's Developer Terms (in force from 2027-01-07) cover AI-assisted
development tools in section IV.4:

- **IV.4.1**: such a tool may receive only Spotify's documentation, sample
  material and Platform APIs. Any other Spotify content, user data included,
  is off limits.
- **IV.4.2**: what it does receive must not be kept beyond the session or used
  to train a model.
- **IV.4.3**: on request, the developer says which tools were used and for
  what.

This page is the IV.4.3 list. The rule that keeps real user data out of these
tools is in [`AGENTS.md`](../../AGENTS.md) ("Real Spotify data stays out of AI
tools") and in [`CONTRIBUTING.md`](../../CONTRIBUTING.md) ("Conventions").

The data settings below (retention, no-training) are account settings of the
tool's vendor, not something the repository can show. Each one stays marked
**to be checked by the owner** until the maintainer has looked at the account
and filled in what it says and the date checked.

## Claude Code (development)

| | |
|---|---|
| Tool | Claude Code, Anthropic's coding agent |
| Where it runs | The maintainer's machine, and Claude Code cloud sessions |
| Used for | Writing and changing code, tests and docs; reading issues and PRs; opening PRs |
| What it receives | This repository's files and history, issue and PR text, Spotify's public developer documentation |
| What it must not receive | Real Spotify user data: IDs from a real account, tokens, counter-sheet contents, `~/.like_spotify/`, `logs/`, device logs |
| Account and plan | To be checked by the owner |
| Data retention | To be checked by the owner |
| Used for model training (opt-out setting) | To be checked by the owner |
| Checked on | To be checked by the owner |

## CI code reviewer (`.github/workflows/code-review.yml`)

| | |
|---|---|
| Tool | Claude Code run headless through `anthropics/claude-code-action` v1, pinned to commit `1d6de8cb0c237e7c15e9e1bdf973826ebae490cc` |
| Model | Not pinned in the workflow: the CLI's default for the account behind the token |
| Credential | The `CLAUDE_CODE_OAUTH_TOKEN` repository secret |
| Used for | Reviewing every PR into `main` against eight defect classes; its only output is `.review/findings.json`, which `code-gate-verdict.yml` turns into the `verify-verdict` check |
| What it receives | The base branch checkout (files and up to 1000 commits of history); the PR's changed files and diff, fetched through the GitHub API into `.pr-head/` as inert data; PR, issue and commit text through read-only `gh` calls. Its Bash can reach `api.github.com` only (`.github/review-sandbox.json`) |
| What it does not receive | Spotify credentials or Spotify API output: no workflow holds a Spotify secret, so no CI job can call the Spotify API for a user |
| Account and plan behind the token | To be checked by the owner |
| Data retention | To be checked by the owner |
| Used for model training (opt-out setting) | To be checked by the owner |
| Checked on | To be checked by the owner |

`.github/workflows/review-sandbox-canary.yml` runs the same action with the
same token and a fixed prompt, on PRs that change the reviewer's sandbox. It
checks out the PR's merge commit and, like the reviewer, holds no Spotify
secret. Its data settings are the reviewer's.

GitHub, not the AI vendor, keeps two records of each review run: the
reviewer's execution log, a workflow artifact kept 7 days, and the
`review-evidence` artifact, kept 90 days.

## Other AI tools

None is configured in this repository. Dependabot opens dependency PRs and is
not an AI tool. Whether any other AI tool (an editor assistant, a chat
assistant) is used on this code: to be checked by the owner.

## Keeping this list true

A PR that brings in an AI tool, or moves one to another account or plan,
updates this page in the same PR, with its settings marked to be checked by
the owner until they are.
