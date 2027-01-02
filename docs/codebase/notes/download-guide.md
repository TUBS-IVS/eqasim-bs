# Download guide: the `distribution` block of a dataset record

One place answers "how do I get this input": the optional `distribution` block in
`docs/registry/data/<dataset>.yml`. Provider, licence and what a table rests on stay in
`provider`, `acquisition.source` and `licensing`; the block never repeats
`licensing.redistribution` or `storage.local_only`.

| Key | Meaning |
|---|---|
| `route` (required) | `provided` (committed), `download`, `generate`, `apply`, `on_request`: `schema.DISTRIBUTION_ROUTES` |
| `account` | the account a person needs, when one is needed |
| `steps` | in order: `action` (required), `page`, `file` (an address that returns the file, needs `save_as`), `save_as` (under `eqasim-data/data/`), `only_file_in_folder` (download step only: the pipeline reads every file of that suffix in the folder of `save_as`) |
| `built_from` | route `generate` only: the recorded datasets a person needs to build this one; they then count as needed by the same pipelines |
| `prepare` | committed command that turns the download into what the pipeline reads; written as it is run, without a `<...>` placeholder |
| `recompute` | route `provided` only: `own_mid`, `public_sources`, `not_possible` (`schema.RECOMPUTE`) |
| `version_used` | `label`, `newest_only`, `files` of `path`, `sha256` (64 hex characters), `bytes` (at least 1) |
| `verified` | the day somebody carried the steps out, or `unverified: <why>` |

Quote every text that holds ` #`: YAML reads an unquoted ` #123` as a comment and drops the rest.
The check `R10-cut-text` covers the block like the rest of the record.

Check `D9-route` (`checks.check_distribution_routes`): every dataset a pipeline reads has a route; `provided` needs
`storage.committed: true` and the reverse; `storage.expected_path` starts with `eqasim-data/data/` or, for `provided`, names a tracked file.

A stage whose code reads an input only in some pipelines says so in its stage record:
`input_pipelines: {<dataset>: [<pipeline>, ...]}` (for example `mid2023_b1` in `data.census.filtered`). An empty list says that no committed configuration
reads it; the guide then leaves the dataset out.

Code: `braunschweig/documentation/distribution.py` (which pipeline needs a dataset, local path of a
recorded path, `version_status`); `python -m braunschweig.documentation usage [--pipeline NAME]`
lists the datasets with route and pipelines. A further reader is the input check below; the guide page is
described after it.

## The input check asks only for what the run reads

`--config` (the stages of the run config, resolved with synpp) or `--pipeline` (the stored graph of a workflow) decides
which entries count: `is_required`
combines `Input.optional` with `distribution.pipelines_needing` and `requirements.production`. An unread file is
`[NOT NEEDED]` and does not stop the start of a run. Without both options everything counts that some workflow
needs. The
guide page also lists what a generated input is built from (`built_from`); the check does not, because a run reads only
the generated file (`build_sources=False`). The answer is only as good as `inputs` in the stage records: a table that a stage reads and its
record does not name would be dropped. `tests/test_verify_braunschweig_inputs.py` pins what production drops and adds;
before you change that list, look into the code of the stages. A setting that makes a stage read another file without adding a stage
is not covered; the stage itself then names the missing file.

## The input check reads the block

`scripts/verify_braunschweig_inputs.py` maps a record to its entry by `verification.verifier_entry` (the first word of
`Input.name`; one record can serve several entries and one entry several records). For a missing entry the checklist
prints the route and the steps of the record (`Route:` and `Step 1:` lines), or, when the record has no steps
yet and the entry keeps no `source` text, the recorded `acquisition.source`. An `Input.source` text is removed only
where the steps say the same; an entry whose record has no block prints its `source` as before. If the records cannot
be read (no `docs/registry`, no PyYAML, a broken record) one line says that the routes cannot be named and the check
runs on with an unchanged result.

`--versions` compares every present file of an OK entry with `version_used.files` of its record, through
`distribution.version_status`: `[SAME VERSION]`, `[OTHER VERSION]` (exit code unchanged), `[NO RECORDED VERSION]`
(nothing or no hash recorded) or `[NOT AT RECORDED PATH]`. It hashes the files (a file is read only when its size
matches), so it takes time for large ones and is off by default; never run it on a full data folder unattended.
`--records-dir` points at another folder of records (tests).

## The download helper

`scripts/fetch_input_data.py` carries out the steps of the block that a program may: it downloads every step with a
`file` address to its `save_as` and lists the other steps (action, page, target) as work for a person. It never logs
in and sends only a generic user agent. Calls and options: the docstring of the script (`--pipeline`, `--only`,
`--dry-run`, `--force`, `--prepare`); `main` returns 1 when a step failed.

- **Statuses** (`Result.status`): `present` (recorded hash matches, or none is recorded), `other_version` (kept;
  `--force` replaces it), `downloaded`, `by_hand`, `failed`. With `--dry-run` a missing file shows as `downloaded` with
  the detail "dry run, nothing written"; the summary line counts it as "would be fetched".
- **No download although the target is missing:** `present` when `save_as` is none of `version_used.files` and all
  of those are there (a dated feed, a ring cut from a larger file; `--force` downloads anyway). `other_version`
  when the step says `only_file_in_folder` and another file of that suffix lies in the folder; `--force` does not
  override this, a person removes one first.
- **Safe writing:** the file goes to `<target>.part` and is renamed after the status, the content type (a web page for
  a file is refused) and the promised length were checked. A failure removes the `.part` file and leaves no target.
- **Limits:** only `http` and `https` addresses, also after a redirect; `save_as` must stay below the data folder
  (`distribution.local_path` plus a check on the resolved path). Each error names dataset, address and reason.
- **Certificates:** where Python cannot read the Windows certificate store (`[ASN1: NOT_ENOUGH_DATA]`, seen with Python 3.10 and
  OpenSSL 3.6), `tls_context` checks servers against the list of `certifi`. `download_regiostar.py`,
  `download_german_wide_freight.py` and `preprocess_lod2_heights.py` use it through `use_readable_certificates`,
  `download_verbindungen.py` and `download_zensus_grid.py` through `download`.
- **`--prepare`:** needs `--only` and the default data folder, which the commands name. The commands run after all
  downloads, in the order of `--only`; the helper knows no dependencies between them, so a dataset is named before the
  one that reads its result (`osm_niedersachsen` before `lsn_schools`). It runs the `prepare`
  command of a record only when every `save_as` of its steps exists, and not when the recorded result is there
  (every file of `version_used` with its hash, at least one of them no download) unless `--force`; a record that
  lists only its downloads says nothing about the output, so its command runs. The command
  is shown first and run without a shell (split by `shlex`, so write paths with `/`); a leading `python` is replaced by
  the interpreter that runs the helper. Without `--prepare` the command is only shown.
- **Which datasets:** those some pipeline reads (`distribution.pipelines_needing`), narrowed by `--pipeline` and
  `--only`; a record without a block is named once and skipped.
- **Tests** (`tests/test_fetch_input_data.py`) use a local `http.server` and small records of their own; no test
  reaches the internet.

## Carrying the steps out (2026-12-24 and 2026-12-25)

Every download that needs no account, captcha or contract was carried out and compared with the recorded file; the
result stands in the steps of each record. Not carried out: the entries whose `verified` starts with `unverified:`. What the
run found in the code:

- The export of table 12411-0018 has a new layout (reference date in the first column of every row);
  `braunschweig.data.census.population` reads both and refuses a file with more than one reference date.
- The VerBindungen offer is now one package ([record](../../registry/data/verbindungen.yml)), and the z22data mirror
  packed its grid again with the same values ([record](../../registry/data/zensus2022_grid_open.yml)).
- `osmconvert --complete-ways` writes an empty file from the Geofabrik extract, so `preprocess_osm_pois.py` fell back to
  reading the whole state. It now cuts without that option; a cut with a margin of 0.1 instead of 0.01 degrees gives the
  same places (memory use and number of places: [record](../../registry/data/osm_niedersachsen.yml)).
- LSN names the sheet of the vocational schools differently in the 2025 edition; `extract_nds_schools.py` reads both.

## The guide page and its check

`render.render_downloads` renders `docs/generated/DOWNLOADS.md` (ADR-0296): the three ways to run the model,
then the datasets by route, then a table of the committed ones. Only datasets some pipeline reads appear.
`D10-download-guide` (`checks.check_distribution_complete`, FAIL) lists per record what the page still lacks. The section "Data setup" of `docs/USAGE.md`
only links to the page; put a new fact about an input into its record, not into that page.

- **Add a dataset:** add the `distribution` block to its record. Route `download` needs a step with `page` or `file`,
  `version_used` (with the files and hashes where the file can be recorded) and `verified`; `generate` needs
  `prepare` or steps and `verified`; `apply` and `on_request` need a step with `page`; `provided` needs `recompute`.
- **Record a new version:** replace `version_used` (label, files with `sha256` and `bytes`, hash of a downloaded file
  from `braunschweig.synpp_tokens.file_sha256`), and set `verified` to the day somebody carried the steps out again.
- Never edit the page: the generated-views workflow rebuilds it on main (ADR-0168).
