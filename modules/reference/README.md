# Reference module

Copy this directory when you add a memory module. Leave the core alone.

```bash
cp -a modules/reference modules/<your-module>
```

Then edit the copy:

1. `manifest.yaml` — change `name`, `capability`, and `table`. Keep `enabled: false`. A module stays off until its own benchmark says to turn it on.
2. `slot` — one of `write`, `retrieval`, `rank`, `background`.
3. `memory_types` — only `episodic`, `semantic`, `documentary`, `preference`, `procedural`, `work`.
4. `external_inference.uses` — leave this `"no"` and `which: "none"` unless the module really calls a model or a URL. Do not put a password or a token in the file. Name an environment variable instead.
5. `resources` — `ram`, `vram`, `cpu`, and `disk`. If you have not measured them, write `not measured yet`. Do not invent a number.
6. `data_exposure.leaves_machine` — `none` when nothing leaves the machine. The installer and the doctor print this text as written.
7. `lifecycle.migrate` — a new file under `sql/migrations/` using the next free `V` number. Check `ls sql/migrations` at merge time. The SQL creates only this module's table and points each derived row at a source turn id. It does not delete conversation rows.
8. `evaluation.results` — leave it empty until a run exists. `benefit` stays `not measured yet` until that file records a gain.
9. `compatibility.schema` — the migration id from step 7. `compatibility.core` is the package version you built against, quoted.

The doctor reports drift when `table` is missing. Turning `enabled` back to `false` is the rollback. Stored conversations stay.

Run the loader against your copy:

```bash
python -c "from hermes_memory.module_manifest import load_manifest; load_manifest()"
```

A validation error names the field to fix. Tests for this fixture live in `tests/test_module_manifest.py` and `tests/test_module_manifest_acceptance.py`. The acceptance test uses a throwaway `*_eval` database and does not connect to port 5450 or 5452.
