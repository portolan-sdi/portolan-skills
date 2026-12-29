# Reading evaluation

These cases test the mistakes that `reading-portolan` must prevent. Each one gives a wrong answer without an error:

| Case | Mistake |
|---|---|
| `reading-edge-features` | A bbox filter drops the features that cross the edge of the search window |
| `reading-row-grain` | A sum counts each place once for every period |
| `reading-join-counts` | The number of joined rows is reported as the number of matched rows |
| `reading-partition-glob` | A public glob is read with the wrong address style, or as an https URL |
| `reading-margin-of-error` | An estimate is compared with a threshold as if it were exact |

The cases use the [`claude plugin eval`](https://code.claude.com/docs/en/plugin-evals.md) format. They need no network access, no fixture files, and no extra tool permissions. Each run calls a model and costs money, so run them when you change the skill, not on every pull request.

```bash
claude plugin eval . --tag reading --no-publish
```

Paste the summary table into the **Verification** section of the pull request.
