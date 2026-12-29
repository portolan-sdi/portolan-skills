# Sources that only add rows

Some sources only add rows. Fire detections, sensor readings, and event feeds never edit a past row. A full re-extract of such a source grows without limit, and a content hash gives no benefit. [firms-catalog](https://github.com/portolan-mirrors/firms-catalog) mirrors the NASA FIRMS fire detections with a different layout:

* Partition the collection by year (`year=<Y>/`). A finished year never changes, so its files and tiles are built once.
* An hourly job rewrites one small file, `year=<Y>/live.parquet`, from the source's rolling recent window. The hourly upload is about 34 MB instead of the whole year.
* A daily job merges the window into the year's `detections.parquet` and rebuilds that year's tiles.
* The hourly job commits nothing to git. It regenerates the extents, the row counts, and `updated`, and uploads them. Git stores only the stable catalog definition.

The window moves forward and the archive does not. When the hourly job stops for longer than the window, rows age out of the feed before any file stores them. Every job still passes, and the total row count still climbs. This happened once: the hourly job failed from 2026-09-16 to 2026-09-21, and 42 hours of detections left the feed. Before each merge, firms-catalog now checks every hour of the year against the archive and the window. It refetches each missing hour from the source's API, and it fails the run when a refetch returns no data for a missing hour.

A job that commits nothing gives GitHub no repository activity. GitHub then turns the schedule off after 60 days, as [Compute for the job](../SKILL.md#compute-for-the-job) explains.

## Fill the archive the first time

The history of a source can take days to download through a rate-limited API. firms-catalog needed about 24 hours of API calls. Divide the work so that a failed run costs one small unit:

* Ask the API once which units exist, such as one sensor for one year, and write that list to a file. Work from the file.
* Give each unit its own job. The firms-catalog jobs average 26 minutes, inside the 6-hour limit of a GitHub job. They run one after another, because the rate limit applies to the key and not to the job.
* Measure the limit of the API before you start, write it down, and pace the requests to stay under it. Retries after the limit cost more time.
* Record each finished unit. A restart skips the units on that list.
* Record "the source has no data for this unit" and "the request failed" as two different results. An empty answer with status 200 can be either, so compare it with the list of units that exist.
* A partition that people can already read can still wait for some of its units. Say so in the collection's description or its `AGENTS.md`, and name the missing units, until the last one is in.
* Give the download jobs no cloud credentials. They pass their files to a short publish job as workflow artifacts. A short-lived token expires long before a run of 24 hours ends.
