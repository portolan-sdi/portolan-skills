# Build large catalogs

Read this when the data does not fit in memory or on the disk, when a build takes hours, or when a catalog has hundreds of collections.

## Before you start

- **Check the inputs.** List every input file with its size and checksum, and compare the list with the publisher's. A missing input is cheap to find now and expensive to find after a rebuild.
- **Try the largest layer first.** It shows the peak of memory and disk. Then run the others from the largest to the smallest.
- **Keep the work directory on a disk that survives a restart**, and not in `/tmp`.
- **Run `portolan add` once for each collection directory.** One `add .` on the whole tree starts again from the beginning when it fails.
- **Resume a failed extraction** with `portolan extract arcgis --resume`.

## When a layer does not fit

| Symptom | What to change |
|---|---|
| DuckDB stops with `Out of Memory Error` | Set `memory_limit` to about 60 percent of the machine and `temp_directory` to a disk with free space, so that DuckDB can write what does not fit. Then lower `threads`, because each thread holds its own buffers. |
| The process ends with `Killed` or exit code 137 | The system stopped it. Run one process for each layer, so that its memory is returned at the end. On Linux with systemd, `systemd-run --user --scope -p MemoryMax=12G <command>` stops one job before the machine runs out. |
| Memory grows during a long run and never drops | Run each unit of work in its own process. For Python with many threads on Linux, also try `MALLOC_ARENA_MAX=2`. |
| A sort runs out of memory | Write intermediate files with small row groups. Split the rows into spatial cells, sort each cell, and join the files in the order of the cells. |
| Choosing one row for each cell runs out of memory | Replace `arg_min` over a struct, or `DISTINCT ON`, with `ORDER BY` on the cell and the rank. DuckDB can sort on disk. Then read the sorted rows in order and keep the first row of each cell. |
| A tool must hold a whole layer to read it | Stream the layer through FlatGeobuf, which can be read one feature at a time. |
| The disk fills up | Work through one tile at a time: fetch, convert, upload, verify, delete. Check the free space before each tile, and stop below a limit that you set. |
| A hosted CI runner is too small | Split the work into matrix jobs that each write to a scratch prefix in the bucket. Skip a part whose object is already there with the expected checksum. |

These settings go at the start of a DuckDB script:

```sql
SET memory_limit = '9GB';
SET temp_directory = '/data/duckdb-tmp';
SET threads = 2;
SET preserve_insertion_order = false;
```

`preserve_insertion_order = false` saves memory, but the rows can come out in another order. Leave it out when the file must stay sorted.

## Process tiles so that a failed run can continue

Two large raster mirrors each invented this pipeline. Work from a list of tiles that you commit, and give each worker one tile at a time. For each tile:

1. **Claim** the tile. The coordinator gives it to one worker.
2. **Fetch** the source file and compare its size or checksum with the list.
3. **Convert** it in a scratch directory that belongs to this tile.
4. **Check** the result against the source. See [Prove that the values are unchanged](rasters.md#prove-that-the-values-are-unchanged).
5. **Upload** it.
6. **Verify the upload.** Read the size and checksum of the object from the bucket and compare them with the local file.
7. **Record** the tile as done. Only the coordinator writes the state, and only after step 6 passes for every file of the tile. Save the facts that the STAC item needs, such as the bounding box, size, checksum, and statistics.
8. **Delete** the scratch directory.

A tile that fails at any step stays open. The run continues with the next tile, and a separate command retries the failed ones. An error of credentials is different: stop the whole run, because every other tile would fail too.

Write the STAC metadata at the end from the saved facts, and only when every tile is done. You then do not have to read the pixels again.

Save a fingerprint with each finished tile: the checksum of the input, the version of the converter, and the options. When one of them changes, build that tile again. When a rebuild has several stages, record each stage separately, so that a change in the last stage does not repeat the first.

## Read selected files from a remote ZIP

You do not need to download a large archive to read a few of its files, if the server supports range requests. Get the list of members first, and then extract only what you need. Save this as `read_zip.py`, and run it with `uv run --with remotezip python read_zip.py <URL>`:

```python
import sys

from remotezip import RemoteZip

with RemoteZip(sys.argv[1]) as archive:
    wanted = [m for m in archive.infolist() if m.filename.endswith(".shp")]
    print(len(wanted), sum(m.compress_size for m in wanted))
    for member in wanted:
        archive.extract(member, "work")
```

Python checks the CRC of each member that it extracts, and raises an error when the bytes are wrong. The library also raises an error when the server ignores the range, so the script does not download the whole archive by accident. Record in `processing_notes` which members you read, and that you did not verify the checksum of the whole archive.

## Long runs

An agent can lose a job that runs in the foreground when its turn ends. In one migration, an extraction stopped at 84 of 187 layers and still reported exit code 0. Start a long run on its own, and wait for a line that the script writes only at the end:

```bash
nohup ./run-extract.sh > extract.log 2>&1 < /dev/null &
until grep -q 'DONE exit=' extract.log; do sleep 20; done
```

`run-extract.sh` ends with `echo "DONE exit=$?"` directly after the last command.

Do not trust exit code 0 alone. A command that stopped at a question can also exit with 0. Pass the option that answers the question, such as `--auto`, and compare the number of finished layers with the inventory.
