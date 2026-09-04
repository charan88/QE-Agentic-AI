# Authentication and Browser State

## State modes

Playwright MCP supports multiple ways to work with authenticated state. Current official documentation describes persistent profiles, isolated contexts with optional storage state, and connection to an existing browser/extension.

## Persistent profile

Useful for iterative exploration where cookies/local storage should survive. It can also accidentally retain stale state, so use isolated state for deterministic tests when appropriate.

## Isolated + storage state

Good for repeatable automation. A known storage-state file can seed an isolated session. The storage capability can save/restore state when enabled.

## Existing browser / extension

Useful for enterprise SSO/MFA and applications that depend on browser extensions. This can expose a real logged-in session to the agent. Use only when the user has intentionally configured/authorized it.

## Security rules

- Never echo passwords, tokens, cookies, or storage-state contents unless explicitly necessary and safe.
- Treat storage-state files as credentials; do not commit them to source control.
- Prefer secret/config mechanisms rather than hardcoded credentials in generated tests.
- Do not save authentication state to arbitrary locations.
- Do not bypass MFA/security controls. Reuse authorized state only as configured by the user.
- Be careful with destructive actions when operating an authenticated real environment.

## Test architecture

For durable Playwright tests, follow the project's authentication fixture/setup pattern. MCP state is exploratory/runtime state; it should not become an undocumented dependency of the committed test suite.

## Diagnosing auth failures

Use snapshot + URL + relevant network/console evidence to distinguish:
- login page redirect;
- authorization/403;
- expired session;
- missing cookie/storage;
- wrong user role;
- application defect.

Do not "heal" an authorization failure by changing the test's expected page.
