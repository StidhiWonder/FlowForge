# Acceptance record — v1.1.0 Studio Edition

## Local acceptance

The results below were reported by the project owner after running the application and test commands on Windows. They are not independent certification or a production security audit.

| Test group | Result |
|---|---:|
| Initial v1.0 functional UAT | 10/10 |
| Studio Edition GUI UAT | 14/14 |
| Final automated regression suite (includes security tests) | 55/55 |
| REST API integration lab | 12/12 |
| Scheduling and concurrency lab | 12/12 |
| Scheduling GUI UAT | 5/5 |
| Windows executable acceptance | 15/15 |
| Total recorded checks across groups | 123/123 |
| Ruff | All checks passed |

The 12 security tests are included in the 55 automated tests and are not counted twice. The count aggregates manual and automated checks, not 123 distinct unit tests. Final reported pytest result: 55 passed, 1 warning in 4.81s. The warning concerns Starlette TestClient and httpx compatibility.

The concurrency lab completed 24 jobs using two workers with no observed duplicate execution, tested scheduled runs, schedule persistence and disabling, queued cancellation, overlap prevention, injected retry failures and interruption handling. The API lab used real loopback HTTP and temporary SQLite storage. The GUI acceptance and EXE checks were confirmed by the owner; the packaged FastAPI server was shown running outside the project directory.

## Release gates still outstanding

- Remote GitHub Actions runs and release artifact validation.
- Optional screenshots with synthetic data only.
- Independent Windows clean-machine validation; unsigned executable.
- Live outbound HTTPS integration (security tests simulate responses).
- Docker: configured but local deployment deliberately skipped, runtime unverified.

## Security scope

Single administrative API key, local trusted-user deployment. No individual accounts or role-based authorization. SQLite payloads/results are plaintext. The endpoint allowlist, HTTPS restrictions, redirect rejection and size limits are not comprehensive SSRF protection. Do not expose directly to the Internet. Retries do not guarantee exactly-once external side effects. Workflows are sequential, not branching DAGs.
