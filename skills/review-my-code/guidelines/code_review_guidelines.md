# Code Review Guidelines

Guidelines for performing thorough code reviews that provide actionable feedback on code quality, security, performance, and best practices. The goal is to check alignment with the GitHub issue's acceptance criteria and consistency with any relevant specs.

## Review Areas

### 1. Code Quality

- **Style consistency**: Does this follow the same patterns as the rest of the codebase?
- **Naming**: Are variables, functions, and types named clearly? Can you understand what they do without reading implementation?
- **Duplication**: Is similar logic repeated 3+ times, or properly extracted?
- **Complexity**: Are functions doing one thing, or juggling multiple responsibilities?
- **Abstraction**: Is functionality extracted when it adds clarity, or does it add unnecessary indirection?

### 2. Technical Correctness

- **Edge cases**: What happens with empty arrays, null values, boundary conditions?
- **Error handling**: What happens when API calls fail, network is down, or data is invalid?
- **Input validation**: Are user inputs validated before use? Are they sanitized for SQL/XSS?
- **Resource cleanup**: Are connections, files, timers properly closed/cancelled?
- **Race conditions**: Can concurrent requests cause issues? Are shared resources protected?

### 3. Testing & Documentation

- **Test coverage**: Are new functions tested? Are happy path, error cases, and edge cases covered?
- **Test quality**: Do tests verify behavior or just mock return values?
- **Enforcement path**: Are high-priority regression tests placed in suites that are routinely enforced before merge?
- **Documentation**: Are complex algorithms explained? Is the "why" captured for non-obvious decisions?
- **API contracts**: If this changes an interface, is it documented and backwards-compatible?

### 4. Integration & System Impact

- **Dependencies**: Are new packages necessary? Are they well-maintained? Do they increase bundle size significantly?
- **Breaking changes**: Does this change break existing APIs or database schemas?
- **Side effects**: Does this impact other features, shared state, or system performance?
- **Migrations**: Are database schema changes handled with proper migrations?

## Review Report Structure

Follow this structure for all code reviews, prioritizing findings first:

**Findings-First Approach:**
- Lead with critical findings: bugs, risks, regressions, missing tests
- Cite specific file:line references for each finding
- Follow with brief summary and overall assessment
- If no critical findings, note residual risks or test coverage gaps

**Report Sections:**
1. **Executive Summary**: High-level overview and overall assessment
2. **Statistics**: Files changed, lines added/removed, commits reviewed, critical issues found
3. **Strengths**: What was done well
4. **Issues by Priority**:
   - 🔴 **Critical**: Must fix before merging (bugs, security issues)
   - 🟡 **Important**: Should address (performance, maintainability)
   - 🟢 **Suggestions**: Nice to have improvements
5. **Detailed Findings**: For each issue include file:line reference, question framing the concern, context, and code example if helpful
6. **Security Review**: Specific security considerations
7. **Performance Review**: Performance implications
8. **Testing Recommendations**: What tests should be added
9. **Documentation Needs**: What documentation should be updated

## Feedback Style: Questions, Not Directives

**Frame feedback as questions to encourage dialogue and respect the author's context.**

❌ **Don't write:**

- "You should use early returns here"
- "This needs error handling"
- "Extract this into a separate function"

✅ **Do write:**

- "Could this be simplified with an early return?"
- "What happens if this API call fails? Would error handling help here?"
- "Would it make sense to extract this into its own function for reusability?"
