# Download guide: the `distribution` block of a dataset record

One place answers "how do I get this input": the optional `distribution` block in
`docs/registry/data/<dataset>.yml`. Provider, licence and what a table rests on stay in
`provider`, `acquisition.source` and `licensing`; the block never repeats
`licensing.redistribution` or `storage.local_only`.

| Key | Meaning |
|---|---|
| `route` (required) | `provided` (committed), `download`, `generate`, `apply`, `on_request`: `schema.DISTRIBUTION_ROUTES` |
| `account` | the account a person needs, when one is needed |
| `steps` | in order: `action` (required), `page`, `file` (an address that returns the file, needs `save_as`), `save_as` (under `eqasim-data/data/`) |
| `built_from` | route `generate` only: the recorded datasets a person needs to build this one; they then count as needed by the same pipelines |
| `prepare` | committed command that turns the download into what the pipeline reads |
| `recompute` | route `provided` only: `own_mid`, `public_sources`, `not_possible` (`schema.RECOMPUTE`) |
| `version_used` | `label`, `newest_only`, `files` of `path`, `sha256` (64 hex characters), `bytes` (at least 1) |
| `verified` | the day somebody carried the steps out, or `unverified: <why>` |

Quote every text that holds ` #`: YAML reads an unquoted ` #123` as a comment and drops the rest.
The check `R10-cut-text` covers the block like the rest of the record.

Check `D9-route` (`checks.check_distribution_routes`): every dataset a pipeline reads has a route; `provided` needs
`storage.committed: true` and the reverse; `storage.expected_path` starts with `eqasim-data/data/` or, for `provided`, names a tracked file.

A stage whose code reads an input only in some pipelines says so in its stage record:
`input_pipelines: {<dataset>: [<pipeline>, ...]}` (for example `mid2023_b1` in `data.census.filtered`).

Code: `braunschweig/documentation/distribution.py` (which pipeline needs a dataset, local path of a
recorded path, `version_status`); `python -m braunschweig.documentation usage [--pipeline NAME]`
lists the datasets with route and pipelines. Readers of the block (guide page, checks, input
check) are added by the later tasks of the download-guide plan.
