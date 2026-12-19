# Project Contract

## Verification

- Status: complete
- Complete verification: `python3 -c 'from pathlib import Path; paths = list(Path("chatbot-server").rglob("*.py")); assert paths; [compile(p.read_bytes(), str(p), "exec") for p in paths]; print(f"Compiled {len(paths)} Python files")' && (cd chatbot-gui && CI=true pnpm --config.verify-deps-before-run=false test --watchAll=false --runInBand && pnpm --config.verify-deps-before-run=false run build)`
- Prepare Node.js 20 or newer and pnpm. Install frontend dependencies with `pnpm install --frozen-lockfile` from `chatbot-gui/` before verification. Explicit checks use the installed dependency tree without triggering a second install.
- The local checks cover Python source compilation, frontend routing and authentication-boundary tests, and the production frontend build. The routing tests isolate Google OAuth and the chatbot page. Backend services, real authentication, MongoDB, Chroma, LangChain, external model APIs, and live deployment require separate acceptance evidence when affected by the feature.

## Workspace

- Default branch: `master`.
- Preserve unrelated working-tree changes. Follow repository branch conventions and obtain approval for branch/worktree mutations.
- Keep frontend and backend changes scoped to the approved feature. Use root domain documentation for shared concepts, creating it as needed.
- Keep local `.env` configuration, credentials, and user-provided documents out of commits, logs, and workflow evidence.

## Delivery

- GitHub Issues: `pong1013/ArticleMind-Chat-LangChain` via `origin`.
- Obtain repository-specific approval before pushing or creating a pull request. Do not merge or directly close tracked issues.
