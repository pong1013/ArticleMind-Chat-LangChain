# Issue tracker: GitHub

Issues and specifications for this repository live in GitHub Issues. Use the `gh` CLI for operations.

## Repository identity

- **Repository:** `pong1013/ArticleMind-Chat-LangChain`
- **Configured from remote:** `origin`

Replace these values during setup. Never infer a target again when the configured repository and current remotes disagree; stop and ask the user to resolve the conflict. Do not store GitHub tokens or credentials in this file.

## Read operations

- Read an issue and comments with `gh issue view <number> --repo pong1013/ArticleMind-Chat-LangChain --comments` and request structured JSON fields when the caller needs exact metadata.
- List issues with `gh issue list --repo pong1013/ArticleMind-Chat-LangChain --state <state> --json ...` and use an explicit filter rather than assuming every open issue belongs to the Feature Run.
- Resolve a bare number as an issue or pull request before acting because GitHub shares one number space. For a multi-repository Feature Run always use the full owner/repository#number identity, verified against the controller-approved scope route.

## Write operations

Every write requires the gate named by the calling workflow. Revalidate owner/repository and authentication immediately before acting.

- Create an issue with `gh issue create --repo pong1013/ArticleMind-Chat-LangChain --title <title> --body-file <file>`.
- Comment or edit only when that exact mutation was disclosed and approved.
- Never pass credentials on the command line or write them into body files.

## AI Workflow conventions

- The canonical specification is one GitHub parent issue. In a Home Repo Full Workflow a single-repository scope uses that repository’s tracker, whereas a multi-repository scope uses Home. Apply this routing separately to each specification and ticket. The controller verifies every destination and affected checkout before the applicable approval.
- Implementation tickets are separate issues linked to the parent as native sub-issues when available.
- Create ticket issues blockers-first so dependency edges can reference existing identifiers.
- Prefer native GitHub issue dependencies. The dependency API uses the blocker's numeric database ID, not its displayed issue number or GraphQL node ID.
- When native sub-issues or dependencies are unavailable, use an explicitly approved `Part of owner/repository#<parent>` or `Blocked by: owner/repository#<number>` body fallback and report the limitation. Verify relationships using the related repository and numeric database ID.
- The ready frontier contains open child tickets whose blockers are all complete in the current run. The controller schedules frontier tickets in approved order, subject to established isolated workspaces, disjoint write ownership and live capacity for both worker roles.
- Do not apply labels in this release.
- Do not assign, close, or otherwise mutate issues merely because implementation passed.
- Draft pull requests use fully qualified non-closing `Refs owner/repository#number` lines. A final approved PR may use `Closes owner/repository#number` only when its own verified tip covers the issue’s complete required single-repository scope. Shared multi-PR issues retain non-closing references and the controller reports that automatic closure is unavailable. `$ai-workflow` never merges or directly closes issues.

## When a Skill says "publish to the issue tracker"

Create the exact GitHub issue authorized by the current Specification or Ticket Breakdown Gate in the explicitly approved scope-routed repository (the configured repository when invoked independently).

## When a Skill says "fetch the relevant ticket"

Read the exact issue, comments, parent/sub-issue relationship, and dependencies from the approved repository identity. In multi-repository work use fully qualified references rather than assuming the checkout and issue repositories are identical.
