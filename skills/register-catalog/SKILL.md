---
name: register-catalog
description: Submit a Portolan catalog to the registry, or ask to remove or deprecate one that is listed there, by following the registry README. Use when someone wants to register, list, unlist, withdraw, retire, or replace a catalog in the Portolan registry.
---

<!-- drift: depends-on: portolan-registry -->

# Register, remove, or deprecate a catalog in the Portolan registry

The [registry README](https://github.com/portolan-sdi/portolan-registry/blob/main/README.md) has the steps for each task. Read the current version, and follow it together with the pages it links to. This page adds what an agent needs besides those steps.

To see which tools are missing, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill register-catalog`. `SKILL` is the directory of this skill.

Ask for required information that the user has not given. Never guess an email address or read one from git config. Finish with the URL of the request. If something blocks you, say what the user needs to provide or fix.

## Register a catalog

Grade the catalog first with the [`catalog-grader`](../catalog-grader/SKILL.md) skill and its `--registry-submission` option. The registry accepts a grade of B or better, and it is quicker to fix the findings before the review.

Then use the submission method that the user prefers. A pull request needs the sections of the [organization's template](https://github.com/portolan-sdi/portolan-ops/blob/main/templates/PULL_REQUEST_TEMPLATE.md), and `gh pr create --body` does not add them. Ask the user to write the summary and to tick the box about the policies, because the template wants a person to do both.

If the catalog replaces one that is already listed, decide first whether it keeps its id. A catalog that only moves to another address keeps its id and gets a new URL. A catalog with a different scope or publisher gets its own id, and the old entry is deprecated.

## Remove or deprecate a catalog

Ask the user which one they want:

- **Remove** takes the catalog out of the registry's list. Nobody can use the id again for another catalog.
- **Deprecate** keeps the catalog in the list with a mark, and can point to its replacement. Choose this when people still use the catalog.

Neither one deletes any data. The files stay online until the publisher deletes them.

If a new catalog takes its place, check the new one before you name it. Open its URL, run `rashid check <url>`, and compare its collections with those of the old one. It must be in the registry already, or be added in the same pull request. Otherwise readers lose the old catalog before they can find the new one.

The request is a public issue, and the registry sends it by email to the person who registered the catalog. Show the user the full text, and wait for their approval before you create it.

GitHub does not apply the form when you use `gh issue create`. Write the form's headings yourself. The registry's email script looks for the first four, so copy them exactly:

```bash
cat > removal.md <<'EOF'
### Catalog ID

example-catalog

### Action

Deprecate

### Relationship

I registered this catalog

### Why

A new catalog covers the same data with yearly updates.

### Replacement catalog ID

example-catalog-2
EOF

gh issue create --repo portolan-sdi/portolan-registry \
  --title "Deprecate example-catalog" \
  --label catalog-removal --body-file removal.md
```

The answers for **Action** and **Relationship** must be choices that the [form](https://github.com/portolan-sdi/portolan-registry/blob/main/.github/ISSUE_TEMPLATE/catalog-removal.yml) offers. If GitHub refuses the label because the user cannot set labels in that repository, give the user the [link to the form](https://github.com/portolan-sdi/portolan-registry/issues/new?template=catalog-removal.yml) and the text for each field. Without the label, the registry sends no email.

GitHub can also drop the label without a message. So look at the new issue:

```bash
gh issue view <number> --repo portolan-sdi/portolan-registry --json labels --jq '.labels[].name'
```

If this does not print `catalog-removal`, do not create a second issue. Tell the user, and ask in a comment on the issue that a maintainer adds the label.

Then open the pull request that the README describes, and link it to the issue.
