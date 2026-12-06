"""Command-line interface.

Every command accepts ``--config`` (or ``RAG_ENGINE_CONFIG``). Commands that print results accept
``--json`` for machine-readable output on stdout; human-readable diagnostics go to stderr.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

import typer

from rag_engine import __version__
from rag_engine.config import DEFAULT_CONFIG_FILENAME, Settings, load_settings
from rag_engine.core.errors import RagEngineError
from rag_engine.core.models import IngestionItemResult, IngestionStatus, RetrievalMode
from rag_engine.engine import RAGEngine
from rag_engine.observability.logging import configure_logging

app = typer.Typer(
    name="rag-engine",
    help="Local-first retrieval engine: ingest documents, retrieve evidence, cite answers.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    add_completion=False,
)
collections_app = typer.Typer(help="Manage collections.", no_args_is_help=True)
documents_app = typer.Typer(help="Inspect, tag and delete documents.", no_args_is_help=True)
config_app = typer.Typer(help="Inspect and validate configuration.", no_args_is_help=True)
benchmark_app = typer.Typer(help="Run reproducible evaluations.", no_args_is_help=True)
datasets_app = typer.Typer(
    help="Download and verify the public benchmark datasets.", no_args_is_help=True
)
suite_app = typer.Typer(help="Run several benchmarks as one suite.", no_args_is_help=True)
benchmark_app.add_typer(datasets_app, name="datasets")
benchmark_app.add_typer(suite_app, name="suite")
app.add_typer(collections_app, name="collections")
app.add_typer(documents_app, name="documents")
app.add_typer(config_app, name="config")
app.add_typer(benchmark_app, name="benchmark")

ConfigOption = Annotated[
    Path | None, typer.Option("--config", "-c", help="Path to a rag-engine.toml file.")
]
JsonOption = Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")]
CollectionOption = Annotated[str, typer.Option("--collection", "-C", help="Collection name.")]


def _err(message: str) -> None:
    typer.echo(message, err=True)


def _print_json(value: Any) -> None:
    typer.echo(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _settings(config: Path | None) -> Settings:
    settings = load_settings(config)
    configure_logging(settings.logging, stream=sys.stderr)
    return settings


@contextmanager
def _engine(config: Path | None) -> Iterator[RAGEngine]:
    with RAGEngine.from_settings(_settings(config)) as engine:
        yield engine


def _run[T](fn: Callable[[], T]) -> T:
    """Run a command body, turning engine errors into a one-line message and exit code 1."""
    try:
        return fn()
    except RagEngineError as exc:
        _err(f"error [{exc.code}]: {exc}")
        raise typer.Exit(1) from exc


def _version(value: bool) -> None:
    if value:
        typer.echo(f"rag-engine {__version__}")
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[
        bool, typer.Option("--version", callback=_version, is_eager=True, help="Show the version.")
    ] = False,
) -> None:
    """rag-engine command-line interface."""


# ---------------------------------------------------------------------------
# init / config / doctor
# ---------------------------------------------------------------------------

_CONFIG_TEMPLATE = """\
# rag-engine configuration. Environment variables override these values,
# e.g. RAG_ENGINE_RETRIEVAL__TOP_K=8. Secrets are never stored here.

data_dir = ".rag-engine"

[embedding]
provider = "fastembed"            # "fastembed" (local ONNX) or "hashing" (offline test baseline)
model = "BAAI/bge-small-en-v1.5"

[vector_store]
provider = "qdrant"               # embedded under data_dir; set url = "http://..." for a server

[metadata_store]
provider = "sqlite"               # under data_dir; "postgres" to share it (DSN from the env)

[chunking]
strategy = "recursive"            # fixed | recursive | sentence | paragraph | structure
max_tokens = 256
overlap_tokens = 32

[retrieval]
mode = "hybrid"                   # dense | sparse | hybrid | auto
top_k = 5
candidate_k = 50

[reranking]
provider = "none"                 # "fastembed" enables cross-encoder reranking
model = "Xenova/ms-marco-MiniLM-L-6-v2"

[context]
budget_tokens = 1500

[generation]
provider = "none"   # ollama | vllm | llamacpp | openai | anthropic | gemini | openai_compatible
# provider = "ollama"
# model = "qwen2.5:3b"
# Remote providers additionally require: allow_remote = true

[api]
host = "127.0.0.1"
port = 8000

[telemetry]
enabled = false                   # OpenTelemetry traces and metrics over OTLP/HTTP
endpoint = "http://127.0.0.1:4318"
"""


@app.command()
def init(
    directory: Annotated[Path, typer.Argument(help="Where to create the config.")] = Path(),
    force: Annotated[bool, typer.Option(help="Overwrite an existing config file.")] = False,
) -> None:
    """Create a rag-engine.toml with local-first defaults."""
    target = directory / DEFAULT_CONFIG_FILENAME
    if target.exists() and not force:
        _err(f"{target} already exists (use --force to overwrite)")
        raise typer.Exit(1)
    directory.mkdir(parents=True, exist_ok=True)
    target.write_text(_CONFIG_TEMPLATE, encoding="utf-8")
    typer.echo(f"wrote {target}")


@config_app.command("validate")
def config_validate(config: ConfigOption = None) -> None:
    """Validate the configuration and exit non-zero if it is invalid."""
    settings = _run(lambda: load_settings(config))
    typer.echo(f"configuration is valid (data_dir: {settings.data_dir})")


@config_app.command("show")
def config_show(config: ConfigOption = None) -> None:
    """Print the effective configuration (secrets are referenced by variable name only)."""
    _print_json(_run(lambda: load_settings(config)).redacted())


@app.command()
def doctor(config: ConfigOption = None, json_output: JsonOption = False) -> None:
    """Check configuration, storage, models and providers."""
    from rag_engine.cli.doctor import run_checks

    checks = run_checks(config)
    if json_output:
        _print_json([c.as_dict() for c in checks])
    else:
        for check in checks:
            typer.echo(f"[{check.status:^4}] {check.name}: {check.detail}")
    if any(c.status == "fail" for c in checks):
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# collections / documents
# ---------------------------------------------------------------------------


@collections_app.command("create")
def collections_create(
    name: str, config: ConfigOption = None, exist_ok: bool = False, json_output: JsonOption = False
) -> None:
    """Create a collection bound to the configured embedding model."""

    def body() -> None:
        with _engine(config) as engine:
            info = engine.create_collection(name, exist_ok=exist_ok)
        if json_output:
            _print_json(info.model_dump(mode="json"))
        else:
            typer.echo(
                f"collection '{info.name}' ready ({info.embedding_model}, {info.dimension}d)"
            )

    _run(body)


@collections_app.command("list")
def collections_list(config: ConfigOption = None, json_output: JsonOption = False) -> None:
    """List collections."""

    def body() -> None:
        with _engine(config) as engine:
            items = engine.list_collections(limit=1000)
        if json_output:
            _print_json([c.model_dump(mode="json") for c in items])
            return
        if not items:
            typer.echo("no collections")
        for c in items:
            typer.echo(
                f"{c.name}\t{c.document_count} documents\t{c.chunk_count} chunks"
                f"\t{c.embedding_model}"
            )

    _run(body)


@collections_app.command("delete")
def collections_delete(
    name: str,
    config: ConfigOption = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask for confirmation.")] = False,
) -> None:
    """Delete a collection with all of its documents, chunks and vectors."""
    if not yes:
        typer.confirm(
            f"Permanently delete collection '{name}' and all its indexed data?", abort=True
        )

    def body() -> None:
        with _engine(config) as engine:
            engine.delete_collection(name)
        typer.echo(f"deleted collection '{name}'")

    _run(body)


@collections_app.command("verify")
def collections_verify(name: str, config: ConfigOption = None) -> None:
    """Check that stored chunks and vectors agree."""

    def body() -> None:
        with _engine(config) as engine:
            report = engine.verify_collection(name)
        _print_json(report)
        if not report["consistent"]:
            raise typer.Exit(1)

    _run(body)


@documents_app.command("list")
def documents_list(
    collection: CollectionOption,
    config: ConfigOption = None,
    limit: int = 100,
    offset: int = 0,
    query: Annotated[
        str | None,
        typer.Option("--query", "-q", help="Only documents whose title or source contains this."),
    ] = None,
    json_output: JsonOption = False,
) -> None:
    """List documents in a collection."""

    def body() -> None:
        with _engine(config) as engine:
            docs = engine.list_documents(collection, limit, offset, query)
        if json_output:
            _print_json([d.model_dump(mode="json") for d in docs])
            return
        for d in docs:
            typer.echo(f"{d.id}\tv{d.version}\t{d.chunk_count} chunks\t{d.source_key}")

    _run(body)


@documents_app.command("delete")
def documents_delete(
    document_ids: Annotated[list[str], typer.Argument(help="One or more document IDs.")],
    collection: CollectionOption,
    config: ConfigOption = None,
) -> None:
    """Delete documents and their indexed chunks."""

    def body() -> None:
        with _engine(config) as engine:
            report = engine.delete_documents(collection, document_ids)
        for item in report.deleted:
            typer.echo(f"deleted document {item.document_id} ({item.chunks_removed} chunks)")
        for missing in report.missing:
            _err(f"not found: {missing}")
        if report.missing:
            raise typer.Exit(1)

    _run(body)


def _parse_assignments(values: list[str] | None) -> dict[str, Any]:
    """``key=value`` pairs; values are read as JSON when they parse, otherwise as text."""
    parsed: dict[str, Any] = {}
    for value in values or []:
        key, sep, raw = value.partition("=")
        if not sep:
            raise typer.BadParameter(f"expected key=value, got {value!r}")
        try:
            parsed[key] = json.loads(raw)
        except ValueError:
            parsed[key] = raw
    return parsed


@documents_app.command("tag")
def documents_tag(
    document_ids: Annotated[list[str], typer.Argument(help="One or more document IDs.")],
    collection: CollectionOption,
    set_values: Annotated[
        list[str] | None,
        typer.Option("--set", help="key=value to set (JSON values, else text). Repeatable."),
    ] = None,
    remove: Annotated[
        list[str] | None, typer.Option("--remove", help="Metadata key to remove. Repeatable.")
    ] = None,
    config: ConfigOption = None,
    json_output: JsonOption = False,
) -> None:
    """Set or remove metadata keys on documents without re-indexing them."""

    def body() -> None:
        values = _parse_assignments(set_values)
        with _engine(config) as engine:
            report = engine.update_documents_metadata(
                collection, document_ids, set=values, remove=remove or []
            )
        if json_output:
            _print_json(report.model_dump(mode="json"))
        else:
            for document in report.updated:
                typer.echo(f"{document.id}	{json.dumps(document.metadata, sort_keys=True)}")
        for missing in report.missing:
            _err(f"not found: {missing}")
        if report.missing:
            raise typer.Exit(1)

    _run(body)


# ---------------------------------------------------------------------------
# ingest / retrieve / query
# ---------------------------------------------------------------------------


@app.command()
def ingest(
    paths: Annotated[list[Path], typer.Argument(help="Files or directories to ingest.")],
    collection: CollectionOption,
    config: ConfigOption = None,
    create: Annotated[bool, typer.Option(help="Create the collection if it is missing.")] = True,
    recursive: bool = True,
    access_group: Annotated[
        list[str] | None,
        typer.Option(
            help="Access group of the documents (repeatable). Without it, replaced documents "
            "keep their groups and new ones have none."
        ),
    ] = None,
    public: Annotated[
        bool, typer.Option(help="Remove the access groups of the ingested documents.")
    ] = False,
    json_output: JsonOption = False,
) -> None:
    """Ingest documents (PDF, DOCX, Markdown, HTML, text, CSV, JSON)."""
    if public and access_group:
        raise typer.BadParameter("--public and --access-group cannot be combined")
    groups: list[str] | None = [] if public else (access_group or None)

    def progress(done: int, total: int, item: IngestionItemResult) -> None:
        if not json_output:
            note = f" ({item.error})" if item.error else ""
            _err(f"[{done}/{total}] {item.status.value:<9} {item.source}{note}")

    def body() -> None:
        reports = []
        with _engine(config) as engine:
            if create:
                engine.create_collection(collection, exist_ok=True)
            for path in paths:
                reports.append(
                    engine.ingest_path(
                        collection,
                        path,
                        recursive=recursive,
                        access_groups=groups,
                        progress=progress,
                    )
                )
        items = [i for r in reports for i in r.items]
        if json_output:
            _print_json([i.model_dump(mode="json") for i in items])
        else:
            counts = {s.value: sum(1 for i in items if i.status is s) for s in IngestionStatus}
            summary = ", ".join(f"{n} {k}" for k, n in counts.items() if n)
            typer.echo(f"{len(items)} files: {summary}")
        if any(i.status is IngestionStatus.FAILED for i in items):
            raise typer.Exit(2)

    _run(body)


def _parse_filters(values: list[str] | None) -> dict[str, Any] | None:
    return _parse_assignments(values) or None


@app.command()
def retrieve(
    query: str,
    collection: CollectionOption,
    config: ConfigOption = None,
    top_k: Annotated[int | None, typer.Option("--top-k", "-k")] = None,
    mode: Annotated[RetrievalMode | None, typer.Option(case_sensitive=False)] = None,
    rerank: Annotated[bool | None, typer.Option("--rerank/--no-rerank")] = None,
    multi_step: Annotated[
        bool | None,
        typer.Option(
            "--multi-step/--single-step",
            help="Retrieve in rounds with follow-up queries the generation model writes.",
        ),
    ] = None,
    graph: Annotated[
        bool | None,
        typer.Option(
            "--graph/--no-graph",
            help="Place chunks linked to the top hits by shared names among the hits.",
        ),
    ] = None,
    filter_: Annotated[
        list[str] | None, typer.Option("--filter", help="key=value (repeatable)")
    ] = None,
    trace: Annotated[bool, typer.Option(help="Show per-stage candidates and latency.")] = False,
    json_output: JsonOption = False,
) -> None:
    """Retrieve evidence without generating an answer."""

    def body() -> None:
        with _engine(config) as engine:
            result = engine.retrieve(
                query,
                collection,
                top_k=top_k,
                mode=mode,
                rerank=rerank,
                filters=_parse_filters(filter_),
                multi_step=multi_step,
                graph=graph,
            )
        if json_output:
            _print_json(result.model_dump(mode="json"))
            return
        if not result.hits:
            typer.echo("no results")
        for hit in result.hits:
            meta = hit.chunk.metadata
            where = _location(
                meta.location.page_start, meta.location.heading_path, meta.location.label
            )
            typer.echo(
                f"#{hit.rank}  {hit.score:.4f} ({hit.score_kind})  {meta.document_title}{where}"
            )
            typer.echo("    " + " ".join(hit.chunk.text.split())[:240])
        if trace:
            typer.echo("")
            for stage in result.trace.stages:
                typer.echo(
                    f"{stage.name:<17} {stage.latency_ms:>9.2f} ms  "
                    f"{len(stage.candidates)} candidates"
                )
                if stage.name == "multi_step":
                    for number, step in enumerate(stage.detail["rounds"], start=1):
                        typer.echo(f"  round {number}: {step['query']} ({step['new_hits']} new)")
                    typer.echo(f"  stopped: {stage.detail['stop_reason']}")
                if stage.name == "graph":
                    for placed in stage.detail["placed"]:
                        typer.echo(
                            f"  placed {placed['chunk_id']} (link {placed['link']:.2f}, "
                            f"query {placed['query']:.2f})"
                        )
            typer.echo(f"{'total':<17} {result.trace.total_latency_ms:>9.2f} ms")
        for warning in result.trace.warnings:
            _err(f"warning: {warning}")

    _run(body)


def _location(page: int | None, headings: tuple[str, ...], label: str | None) -> str:
    parts = []
    if page is not None:
        parts.append(f"p. {page}")
    if headings:
        parts.append(" > ".join(headings))
    if label:
        parts.append(label)
    return f"  [{'; '.join(parts)}]" if parts else ""


@app.command()
def query(
    question: str,
    collection: CollectionOption,
    config: ConfigOption = None,
    top_k: Annotated[int | None, typer.Option("--top-k", "-k")] = None,
    mode: Annotated[RetrievalMode | None, typer.Option(case_sensitive=False)] = None,
    rerank: Annotated[bool | None, typer.Option("--rerank/--no-rerank")] = None,
    multi_step: Annotated[
        bool | None,
        typer.Option(
            "--multi-step/--single-step",
            help="Retrieve in rounds with follow-up queries the generation model writes.",
        ),
    ] = None,
    graph: Annotated[
        bool | None,
        typer.Option(
            "--graph/--no-graph",
            help="Place chunks linked to the top hits by shared names among the hits.",
        ),
    ] = None,
    check_answerable: Annotated[
        bool | None,
        typer.Option(
            "--check-answerable/--no-check-answerable",
            help="Ask the model first whether the sources state the answer; abstain if not.",
        ),
    ] = None,
    stream: Annotated[bool, typer.Option(help="Stream the answer as it is generated.")] = False,
    json_output: JsonOption = False,
) -> None:
    """Answer a question from retrieved evidence, with validated citations."""

    def body() -> None:
        with _engine(config) as engine:
            if stream and not json_output:
                answer = None
                for event in engine.stream_query(
                    question,
                    collection,
                    top_k=top_k,
                    mode=mode,
                    rerank=rerank,
                    multi_step=multi_step,
                    graph=graph,
                    answerability_check=check_answerable,
                ):
                    if event.type == "delta":
                        typer.echo(event.data, nl=False)
                    elif event.type == "answer":
                        answer = event.data
                typer.echo("")
            else:
                answer = engine.query(
                    question,
                    collection,
                    top_k=top_k,
                    mode=mode,
                    rerank=rerank,
                    multi_step=multi_step,
                    graph=graph,
                    answerability_check=check_answerable,
                )
        if answer is None:
            return
        if json_output:
            _print_json(answer.model_dump(mode="json"))
            return
        if not stream:
            typer.echo(answer.text or "(no answer)")
        typer.echo(
            f"\nstatus: {answer.status.value}"
            + (f" - {answer.abstain_reason}" if answer.abstain_reason else "")
        )
        for c in answer.citations:
            where = _location(c.location.page_start, c.location.heading_path, c.location.label)
            support = (
                "" if c.lexical_support is None else f"  (lexical support {c.lexical_support:.2f})"
            )
            excerpt = " ".join(c.excerpt.split())
            typer.echo(f'[{c.marker}] {c.document_title}{where}{support}\n    "{excerpt}"')
            if c.lexical_support is not None and c.lexical_support < 0.5:
                _err(f"warning: citation [{c.marker}] shares few words with the sentence citing it")
        if answer.invalid_citation_markers:
            _err(
                "warning: the model cited sources that were not provided: "
                f"{list(answer.invalid_citation_markers)}"
            )

    _run(body)


# ---------------------------------------------------------------------------
# serve / benchmark
# ---------------------------------------------------------------------------


@app.command()
def serve(
    config: ConfigOption = None,
    host: Annotated[
        str | None, typer.Option(help="Bind address (default from config: 127.0.0.1).")
    ] = None,
    port: Annotated[int | None, typer.Option()] = None,
) -> None:
    """Run the REST API server."""
    try:
        import uvicorn

        from rag_engine.api.app import create_app
    except ImportError as exc:
        _err("the API server needs the 'server' extra: pip install 'rag-engine[server]'")
        raise typer.Exit(1) from exc

    settings = _settings(config)
    overrides: dict[str, Any] = {}
    if host:
        overrides["host"] = host
    if port:
        overrides["port"] = port
    if overrides:
        settings = settings.model_copy(update={"api": settings.api.model_copy(update=overrides)})
    application = _run(lambda: create_app(settings))
    uvicorn.run(application, host=settings.api.host, port=settings.api.port, log_config=None)


@benchmark_app.command("run")
def benchmark_run(
    config_file: Annotated[Path, typer.Argument(help="Benchmark TOML file.")],
    output: Annotated[Path, typer.Option(help="Directory for reports.")] = Path(
        "benchmarks/reports"
    ),
    max_queries: Annotated[
        int | None, typer.Option(help="Override the number of sampled queries.")
    ] = None,
) -> None:
    """Run a benchmark and write manifest, raw results and a summary table."""
    from dataclasses import replace

    from rag_engine.evaluation.runner import BenchmarkRunner, load_benchmark_config

    def body() -> None:
        _quiet_logging()
        cfg = load_benchmark_config(config_file)
        if max_queries is not None:
            cfg = replace(cfg, max_queries=max_queries)
        report = BenchmarkRunner(cfg, output_root=output, log=_err).run()
        typer.echo((report / "summary.md").read_text(encoding="utf-8"))
        _err(f"report written to {report}")

    _run(body)


DatasetsRootOption = Annotated[
    Path, typer.Option("--root", help="Directory that holds the datasets.")
]
_DEFAULT_DATASETS_ROOT = Path("benchmarks/datasets")


def _quiet_logging() -> None:
    configure_logging(
        load_settings().logging.model_copy(update={"level": "WARNING"}), stream=sys.stderr
    )


def _catalog_specs(names: list[str]) -> list[Any]:
    from rag_engine.core.errors import InvalidInputError
    from rag_engine.evaluation.catalog import CATALOG

    unknown = [n for n in names if n not in CATALOG]
    if unknown:
        raise InvalidInputError(
            f"unknown dataset(s): {', '.join(unknown)}; known: {', '.join(CATALOG)}"
        )
    return [CATALOG[n] for n in names] if names else list(CATALOG.values())


@datasets_app.command("list")
def datasets_list(
    root: DatasetsRootOption = _DEFAULT_DATASETS_ROOT, as_json: JsonOption = False
) -> None:
    """List the catalogued datasets and whether each is installed and verified."""
    from rag_engine.evaluation.catalog import CATALOG
    from rag_engine.evaluation.fetch import dataset_status

    def body() -> None:
        rows = []
        for spec in CATALOG.values():
            status = dataset_status(spec, root)
            rows.append(
                {
                    "name": spec.name,
                    "title": spec.title,
                    "language": spec.language,
                    "split": spec.split,
                    "documents": spec.documents,
                    "queries": spec.queries,
                    "download_mb": round(sum(f.size for f in spec.files) / 1024**2, 1),
                    "license": spec.license,
                    "installed": status.installed,
                    "verified": status.matches,
                }
            )
        if as_json:
            _print_json(rows)
            return
        typer.echo(
            f"{'name':<11} {'lang':<4} {'split':<5} {'docs':>8} {'queries':>7} "
            f"{'MB':>6}  status      license"
        )
        for r in rows:
            state = "verified" if r["verified"] else ("modified" if r["installed"] else "missing")
            typer.echo(
                f"{r['name']:<11} {r['language']:<4} {r['split']:<5} {r['documents']:>8,} "
                f"{r['queries']:>7,} {r['download_mb']:>6}  {state:<10}  {r['license']}"
            )

    _run(body)


@datasets_app.command("fetch")
def datasets_fetch(
    names: Annotated[
        list[str] | None, typer.Argument(help="Datasets to fetch (default: all).")
    ] = None,
    root: DatasetsRootOption = _DEFAULT_DATASETS_ROOT,
    force: Annotated[
        bool, typer.Option(help="Move a modified copy aside and fetch a fresh one.")
    ] = False,
) -> None:
    """Download, verify (SHA-256) and convert datasets into the BEIR layout."""
    from rag_engine.evaluation.fetch import fetch_dataset

    def body() -> None:
        for spec in _catalog_specs(names or []):
            _err(f"{spec.name}: {spec.title}. License: {spec.license}. Cite: {spec.citation}")
            fetch_dataset(spec, root, force=force, log=_err)

    _run(body)


@datasets_app.command("verify")
def datasets_verify(
    names: Annotated[
        list[str] | None, typer.Argument(help="Datasets to check (default: all installed).")
    ] = None,
    root: DatasetsRootOption = _DEFAULT_DATASETS_ROOT,
) -> None:
    """Recompute dataset fingerprints and compare them with the catalog."""
    from rag_engine.evaluation.fetch import dataset_status

    def body() -> None:
        failed = False
        for spec in _catalog_specs(names or []):
            status = dataset_status(spec, root)
            if not status.installed:
                if names:
                    typer.echo(f"{spec.name}: missing ({status.path})")
                    failed = True
                continue
            verdict = "ok" if status.matches else "MODIFIED"
            typer.echo(f"{spec.name}: {verdict} ({status.fingerprint})")
            failed = failed or not status.matches
        if failed:
            raise typer.Exit(1)

    _run(body)


@suite_app.command("run")
def suite_run(
    suite_file: Annotated[Path, typer.Argument(help="Suite TOML file.")],
    output: Annotated[Path, typer.Option(help="Directory for reports.")] = Path(
        "benchmarks/reports"
    ),
    max_queries: Annotated[
        int | None, typer.Option(help="Sample this many queries per dataset (a quick check).")
    ] = None,
    allow_modified: Annotated[
        bool, typer.Option(help="Run even if a dataset differs from its catalog entry.")
    ] = False,
) -> None:
    """Run every benchmark of a suite and write a combined summary."""
    from rag_engine.evaluation.suite import SuiteRunner, load_suite

    def body() -> None:
        _quiet_logging()
        suite = load_suite(suite_file)
        report = SuiteRunner(
            suite,
            output_root=output,
            max_queries=max_queries,
            allow_modified=allow_modified,
            log=_err,
        ).run()
        typer.echo((report / "summary.md").read_text(encoding="utf-8"))
        _err(f"suite report written to {report}")

    _run(body)


@benchmark_app.command("compare")
def benchmark_compare(
    base: Annotated[Path, typer.Argument(help="Base report directory.")],
    new: Annotated[Path, typer.Argument(help="New report directory (may equal the base).")],
    metric: Annotated[str, typer.Option(help="Per-query metric to compare.")] = "ndcg@10",
    base_variant: Annotated[str | None, typer.Option(help="Variant of the base report.")] = None,
    new_variant: Annotated[str | None, typer.Option(help="Variant of the new report.")] = None,
    as_json: JsonOption = False,
) -> None:
    """Compare two benchmark reports query by query, with intervals and p-values."""
    from rag_engine.evaluation.reports import compare_reports, load_report, render_comparison

    def body() -> None:
        result = compare_reports(
            load_report(base),
            load_report(new),
            metric=metric,
            base_variant=base_variant,
            new_variant=new_variant,
        )
        if as_json:
            _print_json(result)
        else:
            typer.echo(render_comparison(result))

    _run(body)


if __name__ == "__main__":  # pragma: no cover
    app()
