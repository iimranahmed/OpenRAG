# Quickstart: Validate the CI Update

Needs the [GitHub CLI](https://cli.github.com), signed in with read access to the repository.

## 1. All checks pass (US2, SC-002)

```bash
gh pr checks 34 -R iimranahmed/OpenRAG
```

Expected: `test (3.11)`, `test (3.12)` and `test (3.13)` all pass. These are the names the
merge rules on `main` require (FR-003).

## 2. No deprecation warnings (US1, SC-001)

```bash
R=repos/iimranahmed/OpenRAG
SHA=$(gh api $R/pulls/34 --jq .head.sha)
for id in $(gh api $R/commits/$SHA/check-runs --jq '.check_runs[].id'); do
  gh api $R/check-runs/$id/annotations --jq '.[].message'
done
```

Expected: no output. Before the change, each job printed "Node.js 20 is deprecated…".

## 3. The same steps still run (FR-002)

```bash
git diff origin/main -- .github/workflows/ci.yml
```

Expected: only the two `uses:` lines differ.

## 4. After merging (US1, scenario 2)

Repeat step 2 with `SHA=$(gh api $R/commits/main --jq .sha)` once CI on `main` finishes.
