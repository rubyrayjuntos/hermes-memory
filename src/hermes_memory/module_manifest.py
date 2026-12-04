"""Load and validate a memory-module manifest.

The field names are the contract in
``docs/superpowers/specs/2026-12-04-module-manifest-contract.md``.
Unknown keys are refused. Resource strings are kept as written, including
``not measured yet``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

SLOTS = ("write", "retrieval", "rank", "background")
MEMORY_TYPES = (
    "episodic",
    "semantic",
    "documentary",
    "preference",
    "procedural",
    "work",
)
CONTRACT_FIELDS = (
    "name",
    "slot",
    "enabled",
    "capability",
    "memory_types",
    "dependencies",
    "resources",
    "external_inference",
    "data_exposure",
    "lifecycle",
    "evaluation",
    "compatibility",
    "provenance",
    "table",
)
RESOURCE_FIELDS = ("ram", "vram", "cpu", "disk")
_ID = re.compile(r"^[a-z][a-z0-9-]*$")
_TABLE = re.compile(r"^[a-z_][a-z0-9_]*$")
_SCHEMA = re.compile(r"^V[1-9][0-9]*$")
_ENV = re.compile(r"^[A-Z][A-Z0-9_]*$")
_PASSWORD = re.compile(r"://[^/\s:]+:[^/\s@]+@")
_DEPENDENCY_KEYS = ("module", "package", "command", "env")


class ManifestError(Exception):
    """One or more contract violations. ``errors`` is safe to print."""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("\n".join(self.errors))


@dataclass(frozen=True)
class Resources:
    ram: str
    vram: str
    cpu: str
    disk: str


@dataclass(frozen=True)
class ExternalInference:
    uses: str
    which: str


@dataclass(frozen=True)
class DataExposure:
    leaves_machine: str
    notes: str


@dataclass(frozen=True)
class Lifecycle:
    install: str
    migrate: str
    disable: str
    remove: str


@dataclass(frozen=True)
class Evaluation:
    results: str
    benefit: str
    limits: str


@dataclass(frozen=True)
class Compatibility:
    core: str
    schema: str


@dataclass(frozen=True)
class Provenance:
    rule: str
    turn_id: str = ""
    span_id: str = ""
    file_path: str = ""
    hash: str = ""


@dataclass(frozen=True)
class ModuleDeclaration:
    name: str
    slot: str
    enabled: bool
    capability: str
    memory_types: tuple[str, ...]
    dependencies: tuple[object, ...]
    resources: Resources
    external_inference: ExternalInference
    data_exposure: DataExposure
    lifecycle: Lifecycle
    evaluation: Evaluation
    compatibility: Compatibility
    provenance: Provenance
    table: str
    source: str


@dataclass(frozen=True)
class LoadedManifest:
    _modules: tuple[ModuleDeclaration, ...]

    def modules(self) -> tuple[ModuleDeclaration, ...]:
        return self._modules

    def get(self, name: str) -> ModuleDeclaration:
        for module in self._modules:
            if module.name == name:
                return module
        known = ", ".join(module.name for module in self._modules) or "(none)"
        raise ManifestError([f"no module named '{name}'. Modules in this manifest: {known}."])


def render_resource_report(module: ModuleDeclaration) -> str:
    """RAM, VRAM, CPU, disk, and what leaves the machine, copied from the manifest."""
    lines = [
        f"Module {module.name}",
        f"RAM: {module.resources.ram}",
        f"VRAM: {module.resources.vram}",
        f"CPU: {module.resources.cpu}",
        f"Disk: {module.resources.disk}",
        f"Data leaving the machine: {module.data_exposure.leaves_machine}",
    ]
    notes = module.data_exposure.notes.strip()
    if notes:
        lines.append(notes)
    return "\n".join(lines) + "\n"


def load_manifest_text(text: str, *, source: str) -> ModuleDeclaration:
    """Validate one manifest document. Raises ``ManifestError`` with every problem found."""
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        raise ManifestError([
            f"{source}: manifest is not valid YAML. Fix the indentation and try again."
        ]) from None
    errors: list[str] = []
    module = _validate(loaded, source, errors)
    if errors or module is None:
        raise ManifestError(errors or [f"{source}: manifest must be a mapping of the contract fields."])
    return module


def load_manifest(root: Path | None = None) -> LoadedManifest:
    """Load ``modules/*/manifest.yaml`` under ``root`` (the repo when omitted)."""
    if root is None:
        found = _discover_root()
        if found is None:
            return LoadedManifest(())
        root = found
    modules_dir = Path(root) / "modules"
    if not modules_dir.is_dir():
        return LoadedManifest(())
    paths = sorted(path for path in modules_dir.glob("*/manifest.yaml") if path.is_file())
    errors: list[str] = []
    modules: list[ModuleDeclaration] = []
    for path in paths:
        try:
            modules.append(load_manifest_text(path.read_text(encoding="utf-8"), source=str(path)))
        except ManifestError as exc:
            errors.extend(exc.errors)
    if errors:
        raise ManifestError(errors)
    names = [module.name for module in modules]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    for name in duplicates:
        errors.append(f"module name '{name}' is declared more than once. Each module id is used once.")
    known = set(names)
    for module in modules:
        for dependency in module.dependencies:
            other = _module_dependency(dependency)
            if other is None:
                continue
            if other not in known:
                errors.append(
                    f"{module.source}: module '{module.name}' depends on '{other}', "
                    "which is not in this manifest. Add that module or remove the dependency."
                )
    if errors:
        raise ManifestError(errors)
    ordered = tuple(sorted(modules, key=lambda module: module.name))
    return LoadedManifest(ordered)


def _discover_root() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "modules").is_dir() and (parent / "sql" / "migrations").is_dir():
            return parent
    bundled = here.parent / "_bundle"
    if (bundled / "modules").is_dir() and (bundled / "sql" / "migrations").is_dir():
        return bundled
    return None


def _validate(loaded: object, source: str, errors: list[str]) -> ModuleDeclaration | None:
    if not isinstance(loaded, dict):
        errors.append(f"{source}: manifest must be a mapping of the contract fields.")
        return None
    for key in loaded:
        if key not in CONTRACT_FIELDS:
            allowed = ", ".join(CONTRACT_FIELDS)
            errors.append(
                f"{source}: unknown field '{key}'. Remove it. The contract fields are {allowed}."
            )
    name = _identifier(loaded.get("name"), source, "name", errors, missing=(
        f"{source}: missing field 'name'. Set a short id, such as reference."
    ))
    slot = _slot(loaded, source, errors)
    enabled = _enabled(loaded, source, errors)
    capability = _identifier(loaded.get("capability"), source, "capability", errors, missing=(
        f"{source}: missing field 'capability'. Set it to one id for what the module adds, "
        "such as reference-note."
    ))
    memory_types = _memory_types(loaded, source, errors)
    dependencies = _dependencies(loaded, source, errors)
    resources = _resources(loaded, source, errors)
    external = _external(loaded, source, errors)
    exposure = _exposure(loaded, source, errors)
    lifecycle = _lifecycle(loaded, source, errors)
    evaluation = _evaluation(loaded, source, errors)
    compatibility = _compatibility(loaded, source, errors)
    provenance = _provenance(loaded, source, errors)
    table = _table(loaded, source, errors)
    if errors or None in (
        name, slot, enabled, capability, memory_types, dependencies, resources,
        external, exposure, lifecycle, evaluation, compatibility, provenance, table,
    ):
        return None
    assert name is not None and slot is not None and enabled is not None
    assert capability is not None and memory_types is not None and dependencies is not None
    assert resources is not None and external is not None and exposure is not None
    assert lifecycle is not None and evaluation is not None and compatibility is not None
    assert provenance is not None and table is not None
    return ModuleDeclaration(
        name=name,
        slot=slot,
        enabled=enabled,
        capability=capability,
        memory_types=memory_types,
        dependencies=dependencies,
        resources=resources,
        external_inference=external,
        data_exposure=exposure,
        lifecycle=lifecycle,
        evaluation=evaluation,
        compatibility=compatibility,
        provenance=provenance,
        table=table,
        source=source,
    )


def _identifier(value: object, source: str, field: str, errors: list[str], *, missing: str) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(missing)
        return None
    text = value.strip()
    if _PASSWORD.search(text):
        errors.append(
            f"{source}: {field} contains a password. "
            "Name an environment variable instead of writing the secret in the manifest."
        )
        return None
    if not _ID.fullmatch(text):
        errors.append(
            f"{source}: {field} must be a short id of lowercase letters, digits, and hyphens, "
            f"such as reference-note."
        )
        return None
    return text


def _slot(loaded: dict, source: str, errors: list[str]) -> str | None:
    if "slot" not in loaded:
        errors.append(
            f"{source}: missing field 'slot'. Set it to one of {', '.join(SLOTS)}."
        )
        return None
    value = loaded["slot"]
    if not isinstance(value, str) or value not in SLOTS:
        shown = value if isinstance(value, str) else type(value).__name__
        errors.append(
            f"{source}: slot '{shown}' is not one of {', '.join(SLOTS)}. "
            "Pick the place this module runs."
        )
        return None
    return value


def _enabled(loaded: dict, source: str, errors: list[str]) -> bool | None:
    if "enabled" not in loaded:
        errors.append(
            f"{source}: missing field 'enabled'. Set enabled: false. "
            "Modules default off until a benchmark says to turn them on."
        )
        return None
    value = loaded["enabled"]
    if type(value) is not bool:
        errors.append(
            f"{source}: enabled must be true or false, not a string. "
            "New modules set enabled: false."
        )
        return None
    return value


def _memory_types(loaded: dict, source: str, errors: list[str]) -> tuple[str, ...] | None:
    if "memory_types" not in loaded:
        errors.append(
            f"{source}: missing field 'memory_types'. List one or more of {', '.join(MEMORY_TYPES)}."
        )
        return None
    value = loaded["memory_types"]
    if not isinstance(value, list):
        errors.append(
            f"{source}: memory_types must be a list. Use one or more of {', '.join(MEMORY_TYPES)}."
        )
        return None
    if not value:
        errors.append(
            f"{source}: memory_types is empty. List one or more of {', '.join(MEMORY_TYPES)}."
        )
        return None
    bad = False
    seen: list[str] = []
    for item in value:
        if not isinstance(item, str) or item not in MEMORY_TYPES:
            shown = item if isinstance(item, str) else type(item).__name__
            errors.append(
                f"{source}: memory_types contains '{shown}', which is not one of "
                f"{', '.join(MEMORY_TYPES)}."
            )
            bad = True
            continue
        if item in seen:
            errors.append(f"{source}: memory_types lists '{item}' more than once. List it once.")
            bad = True
            continue
        seen.append(item)
    if bad:
        return None
    return tuple(seen)


def _dependencies(loaded: dict, source: str, errors: list[str]) -> tuple[object, ...] | None:
    if "dependencies" not in loaded:
        errors.append(
            f"{source}: missing field 'dependencies'. Use an empty list if the module stands alone."
        )
        return None
    value = loaded["dependencies"]
    if not isinstance(value, list):
        errors.append(f"{source}: dependencies must be a list. Use [] if the module stands alone.")
        return None
    parsed: list[object] = []
    bad = False
    for item in value:
        if isinstance(item, str):
            if not _ID.fullmatch(item):
                errors.append(
                    f"{source}: dependency '{item}' is not a module id. "
                    "Use a module id, or a mapping with module, package, command, or env."
                )
                bad = True
                continue
            parsed.append(item)
            continue
        if not isinstance(item, dict) or len(item) != 1:
            errors.append(
                f"{source}: each dependency must be a module id or one of "
                f"{', '.join(_DEPENDENCY_KEYS)}."
            )
            bad = True
            continue
        key, raw = next(iter(item.items()))
        if key not in _DEPENDENCY_KEYS:
            errors.append(
                f"{source}: dependencies entry has unknown field '{key}'. "
                "Use module, package, command, or env. Do not put a secret value in the manifest."
            )
            bad = True
            continue
        if not isinstance(raw, str) or not raw.strip() or _PASSWORD.search(raw):
            errors.append(
                f"{source}: dependencies.{key} must name a requirement, not a secret value. "
                "Name an environment variable when the requirement is a secret."
            )
            bad = True
            continue
        text = raw.strip()
        if key == "env" and not _ENV.fullmatch(text):
            errors.append(
                f"{source}: dependencies.env must be an environment variable name, "
                "such as HYBRID_AGE_EXTRACT_URL. Do not write the value."
            )
            bad = True
            continue
        if key == "module" and not _ID.fullmatch(text):
            errors.append(f"{source}: dependencies.module must be a module id.")
            bad = True
            continue
        parsed.append({key: text})
    if bad:
        return None
    return tuple(parsed)


def _resources(loaded: dict, source: str, errors: list[str]) -> Resources | None:
    block = loaded.get("resources")
    if not isinstance(block, dict):
        errors.append(
            f"{source}: resources must be a mapping with ram, vram, cpu, and disk. "
            "Write what the module needs, or the words not measured yet."
        )
        return None
    for key in block:
        if key not in RESOURCE_FIELDS:
            errors.append(
                f"{source}: resources has unknown field '{key}'. "
                f"The resource fields are {', '.join(RESOURCE_FIELDS)}."
            )
    values: dict[str, str] = {}
    missing = False
    for key in RESOURCE_FIELDS:
        raw = block.get(key)
        if not isinstance(raw, str) or not raw.strip():
            errors.append(
                f"{source}: missing field 'resources.{key}'. "
                "Write what the module needs, or the words not measured yet."
            )
            missing = True
            continue
        text = raw.strip()
        if _PASSWORD.search(text):
            errors.append(
                f"{source}: resources.{key} contains a password. "
                "Name an environment variable instead of writing the secret in the manifest."
            )
            missing = True
            continue
        values[key] = text
    if missing or len(values) != len(RESOURCE_FIELDS):
        return None
    return Resources(
        ram=values["ram"],
        vram=values["vram"],
        cpu=values["cpu"],
        disk=values["disk"],
    )


def _external(loaded: dict, source: str, errors: list[str]) -> ExternalInference | None:
    block = loaded.get("external_inference")
    if not isinstance(block, dict):
        errors.append(
            f"{source}: external_inference must be a mapping with uses and which. "
            "uses is yes or no."
        )
        return None
    for key in block:
        if key not in {"uses", "which"}:
            errors.append(
                f"{source}: external_inference has unknown field '{key}'. The fields are uses and which."
            )
    uses = _normalize_uses(block.get("uses"))
    if uses is None:
        errors.append(f"{source}: external_inference.uses must be yes or no.")
        return None
    which_raw = block.get("which")
    if not isinstance(which_raw, str) or not which_raw.strip():
        errors.append(
            f"{source}: external_inference.which must name the model or an environment variable "
            "when uses is yes, and must be none when uses is no."
        )
        return None
    which = which_raw.strip()
    if _PASSWORD.search(which):
        errors.append(
            f"{source}: external_inference.which contains a password. "
            "Name an environment variable instead of writing the secret in the manifest."
        )
        return None
    if uses == "no" and which != "none":
        errors.append(
            f"{source}: external_inference.uses is no, so which must be none. "
            "This module declares no external inference."
        )
        return None
    if uses == "yes" and which == "none":
        errors.append(
            f"{source}: external_inference.which must name the model or an environment variable "
            "when uses is yes."
        )
        return None
    return ExternalInference(uses=uses, which=which)


def _normalize_uses(value: object) -> str | None:
    if value is True or value == "yes":
        return "yes"
    if value is False or value == "no":
        return "no"
    return None


def _exposure(loaded: dict, source: str, errors: list[str]) -> DataExposure | None:
    block = loaded.get("data_exposure")
    if not isinstance(block, dict):
        errors.append(
            f"{source}: data_exposure must be a mapping. "
            "leaves_machine is none when nothing leaves, or a URL, vendor, or payload class."
        )
        return None
    for key in block:
        if key not in {"leaves_machine", "notes"}:
            errors.append(
                f"{source}: data_exposure has unknown field '{key}'. "
                "The fields are leaves_machine and notes."
            )
    leaves = block.get("leaves_machine")
    if not isinstance(leaves, str) or not leaves.strip():
        errors.append(
            f"{source}: missing field 'data_exposure.leaves_machine'. "
            "'none' is a real answer when nothing leaves the machine."
        )
        return None
    text = leaves.strip()
    if _PASSWORD.search(text):
        errors.append(
            f"{source}: data_exposure.leaves_machine contains a password. "
            "Name an environment variable instead of writing the secret in the manifest."
        )
        return None
    notes_raw = block.get("notes", "")
    if notes_raw is None:
        notes_raw = ""
    if not isinstance(notes_raw, str):
        errors.append(f"{source}: data_exposure.notes must be text.")
        return None
    if _PASSWORD.search(notes_raw):
        errors.append(
            f"{source}: data_exposure.notes contains a password. "
            "Name an environment variable instead of writing the secret in the manifest."
        )
        return None
    return DataExposure(leaves_machine=text, notes=notes_raw.strip())


def _lifecycle(loaded: dict, source: str, errors: list[str]) -> Lifecycle | None:
    block = loaded.get("lifecycle")
    if not isinstance(block, dict):
        errors.append(
            f"{source}: lifecycle must be a mapping with install, migrate, disable, and remove."
        )
        return None
    for key in block:
        if key not in {"install", "migrate", "disable", "remove"}:
            errors.append(
                f"{source}: lifecycle has unknown field '{key}'. "
                "The fields are install, migrate, disable, and remove."
            )
    values: dict[str, str] = {}
    missing = False
    for key in ("install", "disable", "remove"):
        raw = block.get(key)
        if not isinstance(raw, str) or not raw.strip():
            errors.append(
                f"{source}: lifecycle.{key} is empty. Say what this operation does for the module."
            )
            missing = True
            continue
        values[key] = raw.strip()
    migrate = block.get("migrate")
    if not isinstance(migrate, str) or not migrate.strip():
        errors.append(
            f"{source}: lifecycle.migrate is empty. Point it at a file inside the module "
            "directory, for example modules/reference/migrations/V1__reference_note.sql."
        )
        missing = True
    else:
        relative_text = migrate.strip().replace("\\", "/")
        relative = Path(relative_text)
        filename = relative.name
        in_core_chain = relative_text.startswith("sql/migrations/") or "/sql/migrations/" in relative_text
        in_module_dir = relative_text.startswith("modules/") and not in_core_chain
        named = bool(re.fullmatch(r"V[1-9][0-9]*__[A-Za-z0-9_]+\.sql", filename))
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or not relative_text.endswith(".sql")
            or not in_module_dir
            or not named
        ):
            errors.append(
                f"{source}: lifecycle.migrate must be a V<number>__<name>.sql file inside the "
                "module directory, for example modules/reference/migrations/V1__reference_note.sql. "
                "sql/migrations is the core chain and runs on every install, including when "
                "this module is off."
            )
            missing = True
        else:
            values["migrate"] = relative_text
    if missing or "migrate" not in values:
        return None
    return Lifecycle(
        install=values["install"],
        migrate=values["migrate"],
        disable=values["disable"],
        remove=values["remove"],
    )


def _evaluation(loaded: dict, source: str, errors: list[str]) -> Evaluation | None:
    block = loaded.get("evaluation")
    if not isinstance(block, dict):
        errors.append(
            f"{source}: evaluation must be a mapping with results, benefit, and limits."
        )
        return None
    for key in block:
        if key not in {"results", "benefit", "limits"}:
            errors.append(
                f"{source}: evaluation has unknown field '{key}'. "
                "The fields are results, benefit, and limits."
            )
    results = block.get("results")
    if results is None:
        results = ""
    if not isinstance(results, str):
        errors.append(
            f"{source}: evaluation.results must be empty until a run exists, "
            "or a path under docs/evals/, or an http(s) report."
        )
        return None
    results = results.strip()
    if results and not (
        results.startswith("docs/evals/")
        or results.startswith("https://")
        or results.startswith("http://")
    ):
        errors.append(
            f"{source}: evaluation.results must be empty, a path under docs/evals/, "
            "or an http(s) report."
        )
        return None
    if _PASSWORD.search(results):
        errors.append(
            f"{source}: evaluation.results contains a password. "
            "Link a report path, not a secret."
        )
        return None
    benefit = block.get("benefit")
    limits = block.get("limits")
    if not isinstance(benefit, str) or not benefit.strip():
        errors.append(
            f"{source}: evaluation.benefit is empty. Write the measured gain, "
            "or the words not measured yet."
        )
        return None
    if not isinstance(limits, str) or not limits.strip():
        errors.append(f"{source}: evaluation.limits is empty. Say what this module does not do.")
        return None
    return Evaluation(results=results, benefit=benefit.strip(), limits=limits.strip())


def _compatibility(loaded: dict, source: str, errors: list[str]) -> Compatibility | None:
    block = loaded.get("compatibility")
    if not isinstance(block, dict):
        errors.append(f"{source}: compatibility must be a mapping with core and schema.")
        return None
    for key in block:
        if key not in {"core", "schema"}:
            errors.append(
                f"{source}: compatibility has unknown field '{key}'. The fields are core and schema."
            )
    core = block.get("core")
    schema = block.get("schema")
    if isinstance(core, bool) or not isinstance(core, str) or not core.strip():
        errors.append(
            f"{source}: compatibility.core must be a quoted package version, such as \"1.0.2\"."
        )
        return None
    if not isinstance(schema, str) or not _SCHEMA.fullmatch(schema.strip()):
        errors.append(
            f"{source}: compatibility.schema must be a migration id such as V24."
        )
        return None
    return Compatibility(core=core.strip(), schema=schema.strip())


def _provenance(loaded: dict, source: str, errors: list[str]) -> Provenance | None:
    block = loaded.get("provenance")
    allowed = {"rule", "span_id", "turn_id", "file_path", "hash"}
    if not isinstance(block, dict):
        errors.append(
            f"{source}: provenance must be a mapping. provenance.rule says how a derived row "
            "points at its evidence (span id, turn id, file path, or hash)."
        )
        return None
    for key in block:
        if key not in allowed:
            errors.append(
                f"{source}: provenance has unknown field '{key}'. "
                f"The fields are {', '.join(sorted(allowed))}."
            )
    rule = block.get("rule")
    if not isinstance(rule, str) or not rule.strip():
        errors.append(
            f"{source}: missing field 'provenance.rule'. Say how a derived row points at its "
            "evidence (span id, turn id, file path, or hash)."
        )
        return None
    extras: dict[str, str] = {}
    for key in ("span_id", "turn_id", "file_path", "hash"):
        raw = block.get(key, "")
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            errors.append(f"{source}: provenance.{key} must be text.")
            return None
        extras[key] = raw.strip()
    return Provenance(rule=rule.strip(), **extras)


def _table(loaded: dict, source: str, errors: list[str]) -> str | None:
    if "table" not in loaded:
        errors.append(
            f"{source}: missing field 'table'. Name the relation the doctor checks, "
            "such as reference_note."
        )
        return None
    value = loaded["table"]
    if not isinstance(value, str) or not _TABLE.fullmatch(value):
        errors.append(
            f"{source}: table must be one lowercase SQL identifier "
            "(letters, digits, underscore), such as reference_note."
        )
        return None
    return value


def _module_dependency(dependency: object) -> str | None:
    if isinstance(dependency, str):
        return dependency
    if isinstance(dependency, dict) and "module" in dependency:
        value = dependency["module"]
        if isinstance(value, str):
            return value
    return None
