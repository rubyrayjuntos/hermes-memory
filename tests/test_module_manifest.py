"""Manifest contract: the loader refuses a bad module file in plain language.

The wished-for API is ``load_manifest_text`` / ``load_manifest``. These tests
name the field a contributor has to fix. They do not open a database.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from hermes_memory.module_manifest import (
    MEMORY_TYPES,
    SLOTS,
    ManifestError,
    load_manifest,
    load_manifest_text,
    render_resource_report,
)

REPO = Path(__file__).resolve().parents[1]


def _document() -> dict:
    return {
        "name": "reference",
        "slot": "background",
        "enabled": False,
        "capability": "reference-note",
        "memory_types": ["episodic"],
        "dependencies": [],
        "resources": {
            "ram": "not measured yet",
            "vram": "not measured yet",
            "cpu": "not measured yet",
            "disk": "not measured yet",
        },
        "external_inference": {"uses": "no", "which": "none"},
        "data_exposure": {
            "leaves_machine": "none",
            "notes": (
                "This module does not send text off the machine. "
                "Bytes sent are not measured yet."
            ),
        },
        "lifecycle": {
            "install": "Copy modules/reference and leave enabled false.",
            "migrate": "modules/reference/migrations/V1__reference_note.sql",
            "disable": "Set enabled to false. Stored conversations stay.",
            "remove": "Drop table reference_note only.",
        },
        "evaluation": {
            "results": "",
            "benefit": "not measured yet",
            "limits": "A copyable fixture. It does not answer questions and it does not call a model.",
        },
        "compatibility": {"core": "1.0.2", "schema": "V25"},
        "provenance": {
            "rule": "Each reference_note row stores source_turn_id, the conversations.id it came from.",
            "turn_id": "source_turn_id",
        },
        "table": "reference_note",
    }


def _text(**overrides) -> str:
    data = deepcopy(_document())
    for key, value in overrides.items():
        if value is _DELETE:
            data.pop(key, None)
        else:
            data[key] = value
    return yaml.safe_dump(data, sort_keys=False)


_DELETE = object()


def _errors(text: str, source: str = "modules/example/manifest.yaml") -> str:
    with pytest.raises(ManifestError) as caught:
        load_manifest_text(text, source=source)
    return "\n".join(caught.value.errors)


def test_valid_document_keeps_the_contract_fields():
    module = load_manifest_text(_text(), source="modules/reference/manifest.yaml")
    assert module.name == "reference"
    assert module.slot == "background"
    assert module.enabled is False
    assert module.capability == "reference-note"
    assert module.memory_types == ("episodic",)
    assert module.dependencies == ()
    assert module.resources.ram == "not measured yet"
    assert module.resources.vram == "not measured yet"
    assert module.resources.cpu == "not measured yet"
    assert module.resources.disk == "not measured yet"
    assert module.external_inference.uses == "no"
    assert module.external_inference.which == "none"
    assert module.data_exposure.leaves_machine == "none"
    assert "not measured yet" in module.data_exposure.notes
    assert module.lifecycle.migrate == "modules/reference/migrations/V1__reference_note.sql"
    assert module.evaluation.benefit == "not measured yet"
    assert module.evaluation.results == ""
    assert module.compatibility.schema == "V25"
    assert module.compatibility.core == "1.0.2"
    assert "source_turn_id" in module.provenance.rule
    assert module.table == "reference_note"


def test_slots_and_memory_types_are_the_closed_lists():
    assert SLOTS == ("write", "retrieval", "rank", "background")
    assert MEMORY_TYPES == (
        "episodic",
        "semantic",
        "documentary",
        "preference",
        "procedural",
        "work",
    )


def test_missing_capability_names_the_field_and_the_file():
    message = _errors(_text(capability=_DELETE))
    assert "modules/example/manifest.yaml" in message
    assert "capability" in message
    assert "one id" in message


def test_several_missing_fields_are_all_reported():
    message = _errors(_text(capability=_DELETE, slot=_DELETE))
    assert "capability" in message
    assert "slot" in message


def test_unknown_key_names_the_key_to_remove():
    data = _document()
    data["gpu"] = "lots"
    message = _errors(yaml.safe_dump(data, sort_keys=False))
    assert "gpu" in message
    assert "unknown" in message.lower()


def test_slot_outside_the_four_lists_the_allowed_slots():
    message = _errors(_text(slot="prefetch"))
    assert "prefetch" in message
    for slot in SLOTS:
        assert slot in message


def test_memory_type_outside_the_six_names_the_bad_value():
    message = _errors(_text(memory_types=["episodic", "gossip"]))
    assert "gossip" in message
    assert "episodic" in message
    assert "procedural" in message


def test_empty_memory_types_asks_for_one_of_the_six():
    message = _errors(_text(memory_types=[]))
    assert "memory_types" in message
    assert "episodic" in message


def test_missing_enabled_tells_the_contributor_the_default_is_off():
    message = _errors(_text(enabled=_DELETE))
    assert "enabled" in message
    assert "false" in message


def test_enabled_must_be_a_boolean():
    message = _errors(_text(enabled="false"))
    assert "enabled" in message
    assert "true or false" in message


def test_unquoted_yaml_no_is_accepted_as_uses_no():
    text = _text().replace("uses: 'no'", "uses: no").replace('uses: "no"', "uses: no")
    module = load_manifest_text(text, source="modules/example/manifest.yaml")
    assert module.external_inference.uses == "no"


def test_external_inference_uses_must_be_yes_or_no():
    data = _document()
    data["external_inference"] = {"uses": "maybe", "which": "none"}
    message = _errors(yaml.safe_dump(data, sort_keys=False))
    assert "external_inference.uses" in message
    assert "yes" in message
    assert "no" in message


def test_uses_no_rejects_a_model_name():
    data = _document()
    data["external_inference"] = {"uses": "no", "which": "some-model"}
    message = _errors(yaml.safe_dump(data, sort_keys=False))
    assert "which" in message
    assert "none" in message


def test_uses_yes_requires_which_and_refuses_a_password():
    data = _document()
    data["external_inference"] = {
        "uses": "yes",
        "which": "postgres://user:supersecret@example/db",
    }
    message = _errors(yaml.safe_dump(data, sort_keys=False))
    assert "supersecret" not in message
    assert "password" in message.lower() or "env" in message.lower()


def test_uses_yes_accepts_an_env_var_name():
    data = _document()
    data["external_inference"] = {"uses": "yes", "which": "HYBRID_AGE_EXTRACT_URL"}
    module = load_manifest_text(yaml.safe_dump(data, sort_keys=False), source="m.yaml")
    assert module.external_inference.uses == "yes"
    assert module.external_inference.which == "HYBRID_AGE_EXTRACT_URL"


def test_resources_missing_vram_names_that_key():
    data = _document()
    del data["resources"]["vram"]
    message = _errors(yaml.safe_dump(data, sort_keys=False))
    assert "resources.vram" in message
    assert "not measured yet" in message


def test_installer_text_quotes_the_manifest_and_not_a_hardcoded_sentence():
    module = load_manifest_text(_text(), source="m.yaml")
    report = render_resource_report(module)
    assert "RAM: not measured yet" in report
    assert "VRAM: not measured yet" in report
    assert "CPU: not measured yet" in report
    assert "Disk: not measured yet" in report
    assert "Data leaving the machine: none" in report
    assert "not measured yet" in report.split("Data leaving the machine: none", 1)[1]

    data = _document()
    data["resources"]["ram"] = "scratch-ram"
    data["resources"]["vram"] = "scratch-vram"
    data["data_exposure"]["leaves_machine"] = "scratch-leaves"
    data["data_exposure"]["notes"] = "scratch-notes"
    changed = load_manifest_text(yaml.safe_dump(data, sort_keys=False), source="m.yaml")
    rendered = render_resource_report(changed)
    assert "RAM: scratch-ram" in rendered
    assert "VRAM: scratch-vram" in rendered
    assert "Data leaving the machine: scratch-leaves" in rendered
    assert "scratch-notes" in rendered
    assert "RAM: not measured yet" not in rendered
    assert "VRAM: not measured yet" not in rendered


def test_dependency_on_a_missing_module_names_both(tmp_path: Path):
    alone = tmp_path / "modules" / "reference"
    alone.mkdir(parents=True)
    data = _document()
    data["dependencies"] = ["lexical-arm"]
    (alone / "manifest.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    with pytest.raises(ManifestError) as caught:
        load_manifest(tmp_path)
    message = "\n".join(caught.value.errors)
    assert "reference" in message
    assert "lexical-arm" in message


def test_package_dependency_is_accepted_and_an_unknown_dependency_key_is_not(tmp_path: Path):
    root = tmp_path / "modules" / "reference"
    root.mkdir(parents=True)
    data = _document()
    data["dependencies"] = [{"package": "example-pkg"}, {"env": "HYBRID_AGE_EXTRACT_URL"}]
    (root / "manifest.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    manifest = load_manifest(tmp_path)
    assert manifest.get("reference").dependencies == (
        {"package": "example-pkg"},
        {"env": "HYBRID_AGE_EXTRACT_URL"},
    )

    data["dependencies"] = [{"secret": "supersecret"}]
    (root / "manifest.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    with pytest.raises(ManifestError) as caught:
        load_manifest(tmp_path)
    message = "\n".join(caught.value.errors)
    assert "secret" in message
    assert "supersecret" not in message


def test_core_chain_path_is_refused_for_a_module_migration():
    message = _errors(_text(lifecycle={
        "install": "copy",
        "migrate": "sql/migrations/V25__reference_note.sql",
        "disable": "flag off",
        "remove": "drop table reference_note only",
    }))
    assert "lifecycle.migrate" in message
    assert "sql/migrations" in message
    assert "module is off" in message


def test_migrate_path_must_stay_inside_the_repo():
    message = _errors(_text(lifecycle={
        "install": "copy",
        "migrate": "../secrets.sql",
        "disable": "flag off",
        "remove": "drop table reference_note only",
    }))
    assert "lifecycle.migrate" in message


def test_table_name_must_be_an_identifier():
    message = _errors(_text(table="reference_note; drop table conversations"))
    assert "table" in message


def test_provenance_requires_a_rule():
    message = _errors(_text(provenance={"turn_id": "source_turn_id"}))
    assert "provenance.rule" in message


def test_yaml_that_is_not_a_mapping_names_the_file():
    message = _errors("- just a list\n", source="modules/example/manifest.yaml")
    assert "modules/example/manifest.yaml" in message
    assert "mapping" in message


def test_core_migrate_chain_does_not_include_the_reference_module_table():
    """sql/migrations is the core chain. It runs with the module off."""
    import sys

    scripts = REPO / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import migrate

    core_dir = REPO / "sql" / "migrations"
    names = [path.name for path in core_dir.glob("V*.sql")]
    assert not any("reference" in name for name in names)
    for path in core_dir.glob("V*.sql"):
        assert "reference_note" not in path.read_text(encoding="utf-8").lower()
    versions = [version for version, _, _, _, _ in migrate.list_migrations(core_dir)]
    assert "V24" in versions
    assert all(not version.startswith("module:") for version in versions)
    module = load_manifest(REPO).get("reference")
    assert module.enabled is False
    assert module.lifecycle.migrate == "modules/reference/migrations/V1__reference_note.sql"
    assert module.compatibility.schema == "V24"
    assert not module.lifecycle.migrate.startswith("sql/migrations/")


def test_shipped_reference_module_is_default_off_and_uses_no_external_inference():
    manifest = load_manifest(REPO)
    module = manifest.get("reference")
    assert module.enabled is False
    assert module.slot in SLOTS
    assert module.external_inference.uses == "no"
    assert module.external_inference.which == "none"
    assert module.resources.ram == "not measured yet"
    assert module.resources.vram == "not measured yet"
    assert module.resources.cpu == "not measured yet"
    assert module.resources.disk == "not measured yet"
    assert module.data_exposure.leaves_machine == "none"
    assert "not measured yet" in module.data_exposure.notes
    assert module.evaluation.results == ""
    assert module.evaluation.benefit == "not measured yet"
    assert module.table == "reference_note"
    migration = REPO / module.lifecycle.migrate
    assert migration.is_file()
    sql = migration.read_text(encoding="utf-8").lower()
    assert "create table if not exists reference_note" in sql
    assert "source_turn_id" in sql
    assert "drop table conversations" not in sql
    assert "delete from conversations" not in sql
    readme = (REPO / "modules" / "reference" / "README.md").read_text(encoding="utf-8")
    assert "copy" in readme.lower()
    assert "enabled: false" in readme
    assert "not measured yet" in readme
    for module in manifest.modules():
        assert module.enabled is False


def test_wheel_bundle_is_a_manifest_root_when_the_checkout_is_absent(tmp_path: Path, monkeypatch):
    import hermes_memory.module_manifest as manifest_mod

    package = tmp_path / "hermes_memory"
    bundle = package / "_bundle"
    (bundle / "modules" / "reference").mkdir(parents=True)
    (bundle / "sql" / "migrations").mkdir(parents=True)
    (bundle / "modules" / "reference" / "manifest.yaml").write_text(_text(), encoding="utf-8")
    fake = package / "module_manifest.py"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setattr(manifest_mod, "__file__", str(fake))
    assert manifest_mod._discover_root() == bundle
    assert manifest_mod.load_manifest().get("reference").resources.ram == "not measured yet"


def test_installer_seam_loads_the_same_reference_module():
    from hermes_memory.librarian_install import load_manifest as install_load

    modules = install_load().modules()
    assert any(module.name == "reference" and module.enabled is False for module in modules)


def test_front_door_prints_ram_vram_and_data_exposure_from_the_manifest(capsys):
    from hermes_memory.librarian_install import _print_manifest_resources

    _print_manifest_resources()
    printed = capsys.readouterr().out
    assert "RAM: not measured yet" in printed
    assert "VRAM: not measured yet" in printed
    assert "Data leaving the machine: none" in printed
