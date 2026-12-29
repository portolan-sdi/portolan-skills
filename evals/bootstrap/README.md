# Bootstrap evaluation

These cases test the decisions that `portolan-bootstrap` and `enrich-metadata` must get right: where a new catalog lives, when a missing licence decision stops publishing, how an unknown column is described, and how sliced layers are combined. One case checks that an existing catalog goes to `portolan-migrate` instead.

The cases use the [`claude plugin eval`](https://code.claude.com/docs/en/plugin-evals.md) format. They need no network access, no fixture files, and no extra tool permissions. Each run calls a model and costs money, so run them when you change one of these skills, not on every pull request.

```bash
claude plugin eval . --tag bootstrap --no-publish
```

Paste the summary table into the **Verification** section of the pull request.
