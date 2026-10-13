# Step8A backend hosting report

## Scope and pre-task snapshot

- Worked only in backend source/tests and this report. No commits, resets, live-service restarts, provider calls, secret/config changes, or dist/data edits were performed.
- Before editing existing source, copied the exact pre-task versions of `config.py`, `main.py`, and `session.py` to `C:\Users\30290\AppData\Local\Temp\step8-backend-9849461c5c0f456b8edd14f11f1b3fba` with `Copy-Item`.
- The checkout was already dirty. Snapshot-to-current review shows that this task changed only the lines described below in the three existing source files, preserving the unrelated work already present.
- Inspected the preserved legacy `dist`: `index.html` has only `./assets/index-C28x3yzT.js` and `./assets/index-BjRlN-9F.css`; searches found no additional root-absolute HTML/CSS asset references. Serving the same index at `/legacy/` therefore makes its relative references resolve correctly under `/legacy/assets/` without editing the build.

## Files and exact edits versus pre-task state

- `backend/app/config.py`: added optional `Settings.frontend_next_dist_dir: Path | None = None`; retained `frontend_dist_dir` unchanged as the legacy location.
- `backend/app/frontend_hosting.py` (new): added the focused frontend route registrar. It selects the new dist for root only when explicitly configured, always exposes the legacy dist at `/legacy/`, redirects `/legacy` to `/legacy/`, serves exact safe files, retains SPA fallback for non-file deep paths, fails with `frontend_not_built` 503 when the selected shell index is absent, keeps `/api` isolated, returns 404 for absent static-looking paths, denies traversal/hidden/NUL paths, and applies `no-store` to HTML plus `public, max-age=0, must-revalidate` to assets.
- `backend/app/main.py`: removed the inline frontend `StaticFiles`/catch-all block and its now-unused imports; imported and called `register_frontend_routes(app, resolved_settings)` after API router registration. No API router, middleware, provider, persistence, or error-envelope code was otherwise changed.
- `backend/app/api/session.py`: changed only the fixed successful browser-login target: `/#generator` when `frontend_next_dist_dir` is configured, otherwise the existing `/#/dashboard`. Form parameters, cookie settings, audit behavior, and failure responses are unchanged.
- `backend/tests/test_frontend_hosting.py` (new): added real TestClient coverage for new-root opt-in, `/pages` HTML and root assets, legacy redirect/index/relative assets/hash-shell entry, API isolation, explicit missing-index fail-closed behavior, static 404 behavior, cache headers, traversal/dotfiles/NUL denial, and both fixed browser-login targets with isolated credentials and an ignored malicious redirect field.
- `docs/step8-backend-report.md` (new): this report.

## TDD evidence

Initial RED command:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_frontend_hosting.py -q
```

Result before production edits: `15 failed, 2 passed, 1 warning`. Expected failures covered new-root selection, legacy routing, explicit missing-next fail-closed behavior, missing resource handling, cache headers, hidden/traversal protection, and the new browser-login target. The two passing cases were existing baseline behavior: the old login target and one already-mounted missing `/assets` response.

Initial GREEN command after the minimal hosting implementation:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_frontend_hosting.py -q
```

Result: `17 passed, 1 warning`.

Security self-review identified an unhandled encoded NUL path. Added it as a regression case and ran:

```powershell
.\.venv\Scripts\python.exe -m pytest "tests/test_frontend_hosting.py::test_traversal_and_dotfiles_are_not_exposed[/assets/bad%00.js]" -q
```

RED result: `1 failed, 1 warning`, with `ValueError: stat: embedded null character in path`. After rejecting NUL before filesystem resolution, the full focused suite result was `18 passed, 1 warning`.

Existing health/security regression command:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_health.py tests/test_security_and_recovery.py -q
```

Result: `16 passed, 1 warning`.

Final combined verification also compiled every changed Python module/test and reran the complete focused set:

```powershell
.\.venv\Scripts\python.exe -m compileall -q app/frontend_hosting.py app/config.py app/main.py app/api/session.py tests/test_frontend_hosting.py
.\.venv\Scripts\python.exe -m pytest tests/test_frontend_hosting.py tests/test_health.py tests/test_security_and_recovery.py -q
```

Result: compile exit `0`; pytest `34 passed, 1 warning`.

The warning in these runs is pre-existing and outside this task: Pydantic reports that field `copy` in `app/services/ecommerce_generation/contracts.py` shadows a parent attribute.

## Self-review

- Compared every touched existing source file against the unique pre-task snapshot, rather than against dirty `HEAD`; no unrelated existing edits were removed or reformatted.
- Route ordering keeps all registered `/api` handlers ahead of the frontend catch-all, while an explicit `/api` guard preserves the standard API 404 envelope.
- Root selection is fail-closed: an explicitly configured missing new index cannot silently fall back to the legacy shell. The preserved legacy build remains independently reachable at `/legacy/`.
- Filesystem access resolves paths against the configured dist, verifies containment after resolution, rejects hidden segments and traversal spellings (including backslashes), and rejects NUL before `pathlib` access.
- Missing paths under `assets` or `pages`, and other missing paths with a file suffix, return 404 rather than the SPA index. Extensionless application deep links retain the prior shell fallback.
- Cache policy is deliberately conservative: every HTML shell/page is `no-store`; all assets revalidate. Even hashed assets revalidate rather than receive an aggressive immutable policy, avoiding an incorrect immutable claim for mutable reference assets.
- Browser login accepts no redirect target. The test submits an attacker-controlled extra form field and verifies the response still uses only the configured fixed target and does not expose the isolated access token.

## Concerns and full-suite status

- This task does not introduce immutable caching for hashed assets. That is a safe performance tradeoff, not a correctness gap; it can be optimized later with a proven filename contract.
- The full backend suite was not run in this subtask. The task brief records five known pre-existing failures in `agent_e2e`, `message_sources`, `skill_entries`, and `task_field_contracts`; the coordinator also reproduced those five separately and owns any routing follow-up. They were not changed or hidden here.
- No paid-provider tests were run.
