# Testing Guidelines

Use the project's own test runner and conventions. If it has none, say so in the review rather than inventing one.

## Philosophy
- Tests describe behaviour. A test that only checks a mock's return value proves nothing.
- Cover the happy path, error cases and edge cases (empty, null, boundaries).
- A bug fix comes with a regression test that fails without the fix.

## Quality
- One reason to fail per test; clear names that say what is expected.
- No dependence on test order or shared mutable state. Use shared setup blocks for repeated setup.
- Mock external services and third-party code; don't mock the code under test.
- Parameterise tests that share identical logic and differ only in data.

## Organisation
- Put tests where the project already puts them, next to similar tests.
- Put high-priority regression tests in a suite that runs before merge.

## Debugging a failing test
- Run that one test first, then with verbose output; fix the cause, not the assertion.
