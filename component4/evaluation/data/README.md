# Real evaluation data

Place device-captured hierarchy XML files and hand-labelled release-pair
manifests here for local evaluation. The directory is gitignored because real
application dumps may contain project-specific data.

## Release-pair manifest

The manifest is a JSON array. Each case must provide `name`, `app_name`,
`package`, `old_version`, `new_version`, `change_category`, `old_xml_path`,
`new_xml_path`, `script_locator`, `expected_outcome`, and `expected_new`.
Each locator is `{ "by": "...", "value": "..." }`; supported strategies are
`id`, `accessibility id`, `-android uiautomator`, and `xpath` (their accepted
aliases are validated too). `expected_outcome` is `heal` or `refuse`.
`expected_new` must identify one element for a heal case; a refusal may use
`null` for a removed element or provide the known replacement for an ambiguous
case. Hierarchy paths may be absolute or relative to the manifest file.

The old locator must uniquely match the old hierarchy and must not match the
new one. Any supplied expected replacement must uniquely match the new
hierarchy. Include real app/version labels and only enter outcomes supported by
the captured hierarchies.

Run the hierarchy-only comparison with:

```powershell
python -m evaluation.run_healing_eval --hierarchies evaluation/data/hierarchies `
  --release-manifest evaluation/data/release_pairs.json --embedder lexical `
  --out evaluation/runs/release_pairs
```

This writes `release_pairs.csv` and `release_pairs.json` with per-method
outcomes, plus release-pair metrics in `summary.json`. These results verify
hierarchy matching only; they do not verify that an APK installs, that the
repaired Appium test executes, or that it passes. Use
`python -m evaluation.release_healing survey` and `run` for device execution;
record compatibility failures separately from locator-healing outcomes.
