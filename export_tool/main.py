"""CLI entrypoint for Enterprise AI Platform filesystem exports."""

from __future__ import annotations

import argparse
import importlib
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from export_tool.config import ExportConfig
from export_tool.utils.manifest import ExportResult, write_manifest

EXPORTER_IMPORTS = {
    "postgres": "export_tool.exporters.postgres_exporter:PostgresExporter",
    "neo4j": "export_tool.exporters.neo4j_exporter:Neo4jExporter",
    "milvus": "export_tool.exporters.milvus_exporter:MilvusExporter",
    "elasticsearch": "export_tool.exporters.elasticsearch_exporter:ElasticsearchExporter",
}
CONFIG_ATTRS = {
    "postgres": "postgres",
    "neo4j": "neo4j",
    "milvus": "milvus",
    "elasticsearch": "elasticsearch",
}


def parse_args() -> argparse.Namespace:
    """Parse CLI options."""
    parser = argparse.ArgumentParser(
        description="Export Enterprise AI Platform data into portable filesystem artifacts.",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("./exports"))
    parser.add_argument("--compression", choices=["none", "gzip", "zstd"], default="none")
    parser.add_argument("--batch-size", type=int, default=5_000)
    parser.add_argument("--postgres", action="store_true", help="Export PostgreSQL only/also.")
    parser.add_argument("--neo4j", action="store_true", help="Export Neo4j only/also.")
    parser.add_argument("--milvus", action="store_true", help="Export Milvus only/also.")
    parser.add_argument(
        "--elasticsearch",
        action="store_true",
        help="Export Elasticsearch only/also.",
    )
    parser.add_argument("--include", action="append", default=[], help="fnmatch include filter.")
    parser.add_argument("--exclude", action="append", default=[], help="fnmatch exclude filter.")
    parser.add_argument(
        "--incremental",
        action="store_true",
        help="Export records changed since --since.",
    )
    parser.add_argument(
        "--since",
        help="Incremental lower-bound timestamp, preferably UTC ISO-8601.",
    )
    parser.add_argument(
        "--parallel",
        action="store_true",
        help="Run selected source exporters in parallel.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser.parse_args()


def configure_logging(level: str) -> logging.Logger:
    """Configure process-wide logging."""
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)sZ %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    logging.Formatter.converter = time_gmt_converter
    return logging.getLogger("export_tool")


def time_gmt_converter(*_: object) -> object:
    """Force logging timestamps to UTC."""
    import time

    return time.gmtime()


def selected_exporters(args: argparse.Namespace) -> dict[str, str]:
    """Return exporter classes selected by CLI flags; default to all systems."""
    selected = {
        name: import_path
        for name, import_path in EXPORTER_IMPORTS.items()
        if getattr(args, name)
    }
    return selected or EXPORTER_IMPORTS


def explicit_system_selection(args: argparse.Namespace) -> bool:
    """Return whether the operator explicitly selected at least one system."""
    return any(getattr(args, name) for name in EXPORTER_IMPORTS)


def readiness_errors(config: ExportConfig, systems: dict[str, str]) -> dict[str, str]:
    """Return system readiness errors keyed by system name."""
    errors: dict[str, str] = {}
    for system in systems:
        system_config = getattr(config, CONFIG_ATTRS[system])
        missing_fields = system_config.missing_fields()
        if missing_fields:
            errors[system] = "missing required configuration: " + ", ".join(missing_fields)
    return errors


def filter_ready_exporters(
    exporters: dict[str, str],
    readiness: dict[str, str],
) -> dict[str, str]:
    """Return exporters whose config is ready."""
    return {
        system: import_path
        for system, import_path in exporters.items()
        if system not in readiness
    }


def load_exporter(import_path: str) -> type:
    """Import an exporter class on demand."""
    module_name, class_name = import_path.split(":", maxsplit=1)
    module = importlib.import_module(module_name)
    return getattr(module, class_name)


def run_exporter(import_path: str, config: ExportConfig, logger: logging.Logger) -> ExportResult:
    """Instantiate and run one exporter."""
    exporter_cls = load_exporter(import_path)
    exporter = exporter_cls(config, logger.getChild(exporter_cls.system_name))
    return exporter.export()


def main() -> int:
    """Run the CLI export workflow."""
    args = parse_args()
    logger = configure_logging(args.log_level)
    config = ExportConfig.from_env(
        output_dir=args.output_dir.resolve(),
        compression=args.compression,
        batch_size=args.batch_size,
        incremental=args.incremental,
        since=args.since,
        include=tuple(args.include),
        exclude=tuple(args.exclude),
        parallel=args.parallel,
    )
    config.output_dir.mkdir(parents=True, exist_ok=True)
    exporters = selected_exporters(args)
    explicit_selection = explicit_system_selection(args)
    readiness = readiness_errors(config, exporters)
    skipped: dict[str, str] = {}
    if explicit_selection and readiness:
        for system, reason in readiness.items():
            logger.error("configuration error for %s: %s", system, reason)
    elif readiness:
        skipped = readiness
        exporters = filter_ready_exporters(exporters, readiness)
        for system, reason in skipped.items():
            logger.warning("skipping %s: %s", system, reason)
    logger.info(
        "starting export",
        extra={"systems": ",".join(exporters), "output_dir": str(config.output_dir)},
    )

    results: list[ExportResult] = []
    failures: dict[str, str] = readiness if explicit_selection else {}
    if explicit_selection and readiness:
        pass
    elif args.parallel and len(exporters) > 1:
        with ThreadPoolExecutor(max_workers=len(exporters)) as executor:
            future_map = {
                executor.submit(run_exporter, import_path, config, logger): name
                for name, import_path in exporters.items()
            }
            for future in as_completed(future_map):
                name = future_map[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    failures[name] = str(exc)
                    logger.exception("export failed", extra={"system": name})
    else:
        for name, import_path in exporters.items():
            try:
                results.append(run_exporter(import_path, config, logger))
            except Exception as exc:
                failures[name] = str(exc)
                logger.exception("export failed", extra={"system": name})

    manifest_path, checksums_path = write_manifest(
        config.output_dir,
        config.platform_version,
        results,
        extra={
            "compression": config.compression,
            "batch_size": config.batch_size,
            "incremental": config.incremental,
            "since": config.since,
            "include": config.include,
            "exclude": config.exclude,
            "failures": failures,
            "skipped_systems": skipped,
        },
    )
    logger.info(
        "wrote manifest",
        extra={"manifest": str(manifest_path), "checksums": str(checksums_path)},
    )
    print_summary(results, failures, skipped, manifest_path, checksums_path)
    return 1 if failures else 0


def print_summary(
    results: list[ExportResult],
    failures: dict[str, str],
    skipped: dict[str, str],
    manifest_path: Path,
    checksums_path: Path,
) -> None:
    """Print a compact export summary for operators."""
    print("\nExport summary")
    for result in results:
        total = sum(result.counts.values())
        print(f"- {result.system}: {len(result.files)} files, {total} rows/documents/entities")
    if failures:
        print("- failures:")
        for system, reason in failures.items():
            print(f"  {system}: {reason}")
    if skipped:
        print("- skipped:")
        for system, reason in skipped.items():
            print(f"  {system}: {reason}")
    print(f"- manifest: {manifest_path}")
    print(f"- checksums: {checksums_path}")


if __name__ == "__main__":
    raise SystemExit(main())
