# ADR 0004: Parse untrusted documents in a limited worker process

- Status: accepted
- Date: 2026-11-30

## Context

Ingestion parses untrusted bytes with third-party libraries (pypdf, python-docx) and the standard
library. Size and structure limits (file size, pages, characters, ZIP ratio, JSON depth) catch
known amplification attacks, but a crafted file can still make a parser loop, allocate without
bound or crash the interpreter, which would take down the API process with it.

Options considered:

- **A fresh process per document**: strongest isolation, but starting an interpreter and
  importing the parsers takes 0.7-0.9 s on the development machine (Windows), which would add
  hours to a 67k-document ingestion.
- **A persistent worker process**: one process serves many documents; it is replaced after any
  failure and recycled periodically.
- **OS sandboxes** (seccomp, AppArmor, Windows AppContainer): stronger file system and network
  confinement, but platform-specific and much more code; containers already provide this layer.

## Decision

- `ingestion.isolation = "process"` (the default) runs `rag_engine.ingestion.parsers.parse` in a
  persistent worker (`python -P -m rag_engine.ingestion._worker`) managed by
  `ParserSandbox`. `"none"` keeps in-process parsing.
- **Time**: the parent enforces `parse_timeout_s` (60 s) on wall-clock time and kills the worker.
  A cumulative CPU-time rlimit is not used because the worker is long-lived.
- **Memory**: the worker limits itself to `parse_memory_mb` (1024) before it reads any input:
  `RLIMIT_AS` on POSIX, a Job Object with a process memory limit on Windows (which also forbids
  child processes). A `MemoryError` fails the document and replaces the worker. macOS does not
  enforce `RLIMIT_AS`.
- **Crashes** fail only the current document; the next document starts a new worker. The worker
  is also recycled after `worker_max_documents` (1000) documents.
- **Protocol**: length-prefixed frames over stdin/stdout. Replies are JSON validated into
  `ParsedDocument`, never pickle, and their size is capped at 16 bytes per allowed extracted
  character plus 1 MiB, so a compromised worker can neither run code in the parent nor exhaust
  its memory. The worker's stdout is redirected to stderr so library output cannot corrupt
  frames.
- **Environment**: the worker receives an allowlist of variables (`PATH`, Python and locale
  variables, temp directories), so credentials such as `OPENAI_API_KEY` and `RAG_ENGINE_*`
  settings are not visible to it. `-P` keeps the working directory off `sys.path`. On Linux the
  worker asks to be killed when its parent dies.
- Parsing is serialized through one worker per engine.
- The top-level `rag_engine` package exports its names lazily, so the worker imports only the
  parsers (0.7 s, no NumPy) instead of the whole engine (1.5 s).

## Consequences

- Hostile files that loop, allocate or crash now fail one ingestion item instead of the process.
  Tests cover each case with injected parsers on Windows and Linux.
- Overhead: about 0.5 ms per document over the pipe, plus about 0.9 s per worker start (once
  per 1000 documents by default). Ingesting 2,000 SciFact abstracts took 13.5-14.1 ms per
  document instead of 11.7-11.8 ms.
- The worker can still read files and open network connections with the API process's
  permissions. Run ingestion of untrusted files in a container (the provided image runs as an
  unprivileged user) for file system and network confinement.
- On Windows, a worker busy with a document keeps running if the parent process is killed, until
  its document finishes or it reads end-of-file; on Linux it is killed with the parent.
- Concurrent ingestion jobs in one engine wait for the single worker; a pool of workers is a
  possible follow-up if parsing becomes the bottleneck.
