# Sources that disappear or keep only the latest release

## Save each release before it is replaced

Some publishers replace the file at one URL and keep no earlier copy. A release that you do not save is gone. Set this up before you decide how to show earlier releases in the catalog, because you can change the layout later and you cannot get the bytes back.

1. Run a job more often than the publisher makes releases. For a monthly release, run it weekly.
2. Download the original file, and store it unchanged under a folder with the release date, such as `_source/2026-07/`. Do this before any conversion, in a job of its own, so that a failed conversion cannot stop the download.
3. Add a row to a list that you commit, such as `tools/releases.json`. Write down the release, the URL, the size, the sha256, and the day you first saw it.
4. Write down gaps too. A month without a release and a month that you missed are different facts, and later nobody can tell them apart.

The list is a file for your own scripts. The specification does not yet say how a catalog shows earlier releases. [portolan-spec#298](https://github.com/portolan-sdi/portolan-spec/issues/298) tracks that decision. Until it closes, do not present the list as a Portolan format.

Check the licence before you publish the saved files. If it does not allow you to share them, keep them in a private bucket.

## Rebuild only what the publisher replaced

A publisher often replaces a dataset in parts, such as one municipality, one map sheet, or one satellite scene. Find the smallest part that the publisher replaces on its own. Partition the collection by that part, record the edit date of each part, and rebuild only the parts whose date moved. Keep the entries of the other parts in the manifest as they are.

Give a new part time to settle. Some publishers correct a scene in the first days after its release, so wait for a fixed number of days before you process it. Report the parts that disappeared, and do not delete them.

Some download links expire. When a catalog points at such links, store the id of the release and the service that turns it into a link, and get new links on a schedule. When that service answers with an older release than the one you have, keep the one you have.

## When a source stops working

First find out whether it is gone or only down. Look for a notice from the publisher, or ask them. One failed request proves nothing.

While you find out:

- Leave the published catalog online. Stop the update job, so that it cannot publish an empty or partial result.
- Keep the original source URL in the metadata. Say in the description that it stopped working, and give the date of your check.
- Record the request that failed and the answer. This is also what to do when the source works for others and blocks you.
- Do not put another edition in its place without saying so, even when it looks the same.

## Before you change to another source

A publisher can move a dataset to a new portal, or you can find it at another publisher. Compare the new source with the last data you have:

| Check | Question |
|---|---|
| Access | Can the update job download it without a person? |
| Licence | Do the terms allow what the catalog does now? |
| Schema | Are the same columns there, with the same units and codes? |
| Coverage | Are the same area and the same years there? Compare counts for each region |
| Method | Did the publisher collect it in the same way? |

When every answer is yes, continue in the same collection. When the meaning of the data changes, publish a new collection, and link the two. A chart over both would show a change that never happened.

Record the change where readers see it: the old source, the new source, the date, the reason, and what differs. When a series uses different sources for different years, add a table with the source, the terms, and the credit line of each year.
