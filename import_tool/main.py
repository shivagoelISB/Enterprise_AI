"""CLI entrypoint for Enterprise AI Platform filesystem imports."""

from __future__ import annotations

import argparse
import importlib
import sys
import time
from pathlib import Path
from typing import Any

if __package__ is None or __package__ == "":
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from import_tool.config import ImportOptions, ImportSettings, ImportSystem
from import_tool.importers.base import ImportResult
from import_tool.utils.json_utils import utc_now_iso, write_json
from import_tool.utils.logging import configure_logging
from import_tool.validators.checksum_validator import ChecksumValidator
from import_tool.validators.manifest_validator import ManifestValidator

IMPORTER_IMPORTS = {
    "postgres": "import_tool.importers.postgres_importer:PostgresImporter",
    "neo4j": "import_tool.importers.neo4j_importer:Neo4jImporter",
    "milvus": "import_tool.importers.milvus_importer:MilvusImporter",
    "elasticsearch": "import_tool.importers.elasticsearch_importer:ElasticsearchImporter",
}


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Import Enterprise AI Platform export artifacts into a target environment.",
    )
    parser.add_argument("--input-dir", type=Path, default=Path("./exports"))
    parser.add_argument("--postgres", action="store_true", help="Import PostgreSQL artifacts.")
    parser.add_argument("--neo4j", action="store_true", help="Import Neo4j artifacts.")
    parser.add_argument("--milvus", action="store_true", help="Import Milvus artifacts.")
    parser.add_argument(
        "--elasticsearch",
        action="store_true",
        help="Import Elasticsearch artifacts.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate and plan without writing.")
    parser.add_argument("--validate-only", action="store_true", help="Run validation and exit.")
    parser.add_argument(
        "--truncate-existing",
        action="store_true",
        help="Clear target resources before import.",
    )
    parser.add_argument("--skip-checksums", action="store_true", help="Skip SHA256 validation.")
    parser.add_argument("--batch-size", type=int, help="Rows/documents per write batch.")
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Continue importing other systems after errors.",
    )
    parser.add_argument("--schema", default=None, help="Target PostgreSQL schema.")
    parser.add_argument(
        "--es-index-prefix",
        default=None,
        help="Prefix target Elasticsearch indices.",
    )
    parser.add_argument("--include", action="append", default=[], help="fnmatch include filter.")
    parser.add_argument("--exclude", action="append", default=[], help="fnmatch exclude filter.")
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser.parse_args()


def selected_systems(
    args: argparse.Namespace,
    manifest: dict[str, Any],
) -> tuple[ImportSystem, ...]:
    """Return explicitly selected systems, or systems listed in the manifest."""
    selected = tuple(
        system
        for system in IMPORTER_IMPORTS
        if getattr(args, system)
    )
    if selected:
        return selected
    manifest_systems = tuple(manifest.get("source_systems_exported", ()))
    return tuple(system for system in manifest_systems if system in IMPORTER_IMPORTS)


def load_importer(import_path: str) -> type:
    """Import an importer class on demand."""
    module_name, class_name = import_path.split(":", maxsplit=1)
    module = importlib.import_module(module_name)
    return getattr(module, class_name)


def run_importer(
    system: ImportSystem,
    settings: ImportSettings,
    options: ImportOptions,
    manifest: dict[str, Any],
) -> ImportResult:
    """Run one system importer."""
    importer_cls = load_importer(IMPORTER_IMPORTS[system])
    importer = importer_cls(settings, options, manifest)
    return importer.import_data()


def main() -> int:
    """Run the import workflow."""
    args = parse_args()
    logger = configure_logging(args.log_level)
    started_at = time.monotonic()
    settings = ImportSettings()
    input_dir = args.input_dir.resolve()

    manifest_result = ManifestValidator(input_dir).validate()
    checksum_result = None if args.skip_checksums else ChecksumValidator(input_dir).validate()
    validation_ok = manifest_result.ok and (
        args.skip_checksums or bool(checksum_result and checksum_result.ok)
    )
    validation_errors = list(manifest_result.errors)
    validation_warnings = list(manifest_result.warnings)
    checksum_errors = [] if checksum_result is None else list(checksum_result.errors)
    if checksum_errors:
        validation_errors.extend(checksum_errors)

    manifest = manifest_result.manifest
    systems = selected_systems(args, manifest)
    options = ImportOptions(
        input_dir=input_dir,
        systems=systems,
        dry_run=args.dry_run,
        validate_only=args.validate_only,
        truncate_existing=args.truncate_existing or settings.import_truncate_existing,
        skip_checksums=args.skip_checksums,
        batch_size=args.batch_size or settings.import_batch_size,
        continue_on_error=args.continue_on_error or settings.import_continue_on_error,
        postgres_schema=args.schema or settings.postgres_schema,
        es_index_prefix=args.es_index_prefix
        if args.es_index_prefix is not None
        else settings.es_index_prefix,
        include=tuple(args.include),
        exclude=tuple(args.exclude),
    )

    logger.info(
        "validation_complete",
        extra={"system": "validation", "resource": input_dir.as_posix()},
    )
    if args.validate_only or (not validation_ok and not options.continue_on_error):
        report_path = write_report(
            input_dir,
            settings,
            options,
            manifest,
            [],
            validation_ok,
            validation_errors,
            validation_warnings,
            checksum_result.ok if checksum_result else None,
            checksum_errors,
            started_at,
        )
        if validation_errors:
            for error in validation_errors:
                logger.error(error, extra={"system": "validation", "resource": "manifest"})
        print(f"import report: {report_path}")
        return 0 if validation_ok or options.continue_on_error else 1

    results: list[ImportResult] = []
    for system in systems:
        try:
            logger.info("import_start", extra={"system": system, "resource": "-"})
            result = run_importer(system, settings, options, manifest)
            results.append(result)
            if result.errors and not options.continue_on_error:
                break
        except Exception as exc:
            result = ImportResult(system=system, errors=[str(exc)], dry_run=options.dry_run)
            results.append(result)
            logger.exception("import_failed", extra={"system": system, "resource": "-"})
            if not options.continue_on_error:
                break

    report_path = write_report(
        input_dir,
        settings,
        options,
        manifest,
        results,
        validation_ok,
        validation_errors,
        validation_warnings,
        checksum_result.ok if checksum_result else None,
        checksum_errors,
        started_at,
    )
    print_summary(results, report_path)
    return 1 if any(result.errors for result in results) else 0


def write_report(
    input_dir: Path,
    settings: ImportSettings,
    options: ImportOptions,
    manifest: dict[str, Any],
    results: list[ImportResult],
    validation_ok: bool,
    validation_errors: list[str],
    validation_warnings: list[str],
    checksum_ok: bool | None,
    checksum_errors: list[str],
    started_at: float,
) -> Path:
    """Write imports/import_report.json."""
    report_path = input_dir / "imports" / "import_report.json"
    report = {
        "import_timestamp": utc_now_iso(),
        "target_environment": settings.target_environment,
        "imported_systems": [result.system for result in results],
        "row_document_counts_imported": {
            result.system: result.imported_counts for result in results
        },
        "skipped_files": {
            result.system: result.skipped_files for result in results if result.skipped_files
        },
        "failed_records": {
            result.system: result.failed_records for result in results if result.failed_records
        },
        "errors": {result.system: result.errors for result in results if result.errors},
        "warnings": {
            result.system: result.warnings for result in results if result.warnings
        },
        "validation_status": {
            "ok": validation_ok,
            "errors": validation_errors,
            "warnings": validation_warnings,
        },
        "checksum_status": {
            "ok": checksum_ok,
            "skipped": options.skip_checksums,
            "errors": checksum_errors,
        },
        "duration_per_system_seconds": {
            result.system: result.duration_seconds for result in results
        },
        "post_import_validation": compare_counts(manifest, options, results),
        "total_duration_seconds": round(time.monotonic() - started_at, 3),
        "options": {
            "dry_run": options.dry_run,
            "validate_only": options.validate_only,
            "truncate_existing": options.truncate_existing,
            "batch_size": options.batch_size,
            "continue_on_error": options.continue_on_error,
            "postgres_schema": options.postgres_schema,
            "es_index_prefix": options.es_index_prefix,
            "include": options.include,
            "exclude": options.exclude,
        },
    }
    write_json(report_path, report)
    return report_path


def compare_counts(
    manifest: dict[str, Any],
    options: ImportOptions,
    results: list[ImportResult],
) -> dict[str, Any]:
    """Compare imported counts with manifest counts where names can be matched."""
    expected_by_system = manifest.get("row_document_counts", {})
    comparisons: dict[str, Any] = {}
    for result in results:
        expected_counts = expected_by_system.get(result.system, {})
        system_comparison: dict[str, Any] = {}
        for imported_name, actual in result.imported_counts.items():
            expected = expected_for_resource(
                result.system,
                imported_name,
                expected_counts,
                options,
            )
            system_comparison[imported_name] = {
                "expected": expected,
                "imported": actual,
                "matches_manifest": expected is None or expected == actual,
            }
        comparisons[result.system] = system_comparison
    return comparisons


def expected_for_resource(
    system: str,
    imported_name: str,
    expected_counts: dict[str, int],
    options: ImportOptions,
) -> int | None:
    """Find a manifest count for an imported resource."""
    if imported_name in expected_counts:
        return expected_counts[imported_name]
    if system == "postgres":
        table_name = imported_name.split(".", maxsplit=1)[-1]
        for expected_name, expected in expected_counts.items():
            if expected_name.split(".", maxsplit=1)[-1] == table_name:
                return expected
    if system == "elasticsearch" and options.es_index_prefix:
        source_name = imported_name.removeprefix(options.es_index_prefix)
        return expected_counts.get(source_name)
    return expected_counts.get(imported_name)


def print_summary(results: list[ImportResult], report_path: Path) -> None:
    """Print a concise operator summary."""
    print("\nImport summary")
    for result in results:
        total = sum(result.imported_counts.values())
        print(f"- {result.system}: {total} rows/documents/entities")
        if result.errors:
            print(f"  errors: {len(result.errors)}")
        if result.failed_records:
            print(f"  failed records/batches: {len(result.failed_records)}")
    print(f"- report: {report_path}")


if __name__ == "__main__":
    raise SystemExit(main())
