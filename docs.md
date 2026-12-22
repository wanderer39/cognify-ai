# Cognify AI

**Cognify AI** is a document and dataset intelligence platform. It ingests PDFs, CSVs, and Parquet files, then answers questions using document retrieval,
SQL-based analysis, and specialist AI agents.

> **Architecture principle:** Models are configurable, replaceable providers. The system depends on stable interfaces-not specific model names.

## Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Technology stack](#technology-stack)
- [Ingestion pipeline](#ingestion-pipeline)
- [Storage](#storage)
- [Query pipeline](#query-pipeline)
- [Model configuration](#model-configuration)
- [Example workflows](#example-workflows)
- [Evaluation](#evaluation)

## Overview

Cognify AI has four main parts:

| Part                | Responsibility                                                                     |
|---------------------|------------------------------------------------------------------------------------|
| Ingestion           | Accept files, parse content, prepare chunks and metadata, and generate embeddings. |
| Storage             | Store original files, searchable document chunks, vectors, and dataset metadata.   |
| Query orchestration | Plan questions, route subtasks to specialist agents, and combine their results.    |
| Evaluation          | Measure retrieval quality, answer quality, latency, cost, and robustness.          |

**Supported inputs:** PDF, CSV, and Apache Parquet.

## Architecture

```mermaid
flowchart TD
    U[Client] --> API[POST /file]
    API --> S3[(S3-compatible storage)]
    API --> Q[Celery queue]
    Q --> W[Ingestion worker]
    W --> P[Parse and register]
    P --> C[Analyze and chunk PDFs]
    C --> E[Enrich and embed]
    E --> DB[(PostgreSQL + pgvector)]
    P --> CAT[Dataset catalog]
    CAT --> DB
    U --> QA[POST /query]
    QA --> PL[Planner]
    PL --> R[Conditional router]
    R --> RA[Retrieval agent]
    R --> AA[Analyst agent]
    R --> MA[Market-data agent]
    RA --> SUM[Summarizer]
    AA --> SUM
    MA --> SUM
    SUM --> V[Gatekeeper / Auditor]
    V --> OUT[Grounded answer + citations]
```

### Main data flows

**Ingestion**

1. FastAPI receives a file and stores the original in S3-compatible storage.
2. The API creates the relevant database record and queues a Celery job.
3. A worker parses or registers the file, enriches content where applicable, and generates embeddings.
4. Chunks, vectors, and metadata are upserted into PostgreSQL.
5. CSV and Parquet rows remain in object storage and are queried directly by DuckDB.

**Query**

1. The Planner breaks a question into subtasks.
2. The Conditional Router assigns each subtask to a specialist agent.
3. Agents return results with supporting evidence or provenance.
4. The Summarizer combines the results.
5. The Gatekeeper and Auditor validate policy-sensitive and numerical claims before the response is returned.

## Technology stack

| Area                | Technology                       | Purpose                                        |
|---------------------|----------------------------------|------------------------------------------------|
| API                 | FastAPI                          | File upload and query endpoints                |
| Background jobs     | Celery                           | Asynchronous ingestion                         |
| PDF parsing         | pdfplumber                       | Extract PDF text and tables                    |
| Object storage      | Floci locally; S3-compatible API | Store raw and curated files                    |
| Relational database | PostgreSQL                       | Documents, datasets, jobs, and metadata        |
| Vector search       | pgvector                         | Store and search embeddings                    |
| Tabular analytics   | DuckDB                           | SQL over CSV and Parquet in object storage     |
| Embeddings          | `nomic-embed-text`               | Create chunk and query vectors                 |
| LLMs                | Configurable providers/models    | Enrichment, retrieval, analysis, and synthesis |

## Ingestion pipeline

Every upload or append queues an asynchronous Celery job. The API does not wait for the full processing pipeline to finish.

### PDF pipeline

| Stage          | Component                                            | Responsibility                                                           |
|----------------|------------------------------------------------------|--------------------------------------------------------------------------|
| Parse          | Document Parser (`pdfplumber`)                       | Extract text blocks, tables, and page information.                       |
| Analyze        | Structure Analyzer                                   | Identify headings, paragraphs, tables, and lists; build a section tree.  |
| Chunk          | Heading Detector, Boundary Detector, Table Preserver | Split content at natural boundaries while preserving document structure. |
| Enrich         | Summary, Keyword, and Question Generators            | Add retrieval-oriented metadata to each chunk.                           |
| Embed and load | Embedding provider and repository                    | Generate vectors and upsert chunks and metadata.                         |

**Chunking guidelines**

- Target approximately **256–512 tokens** per chunk.
- Keep headings with the content they introduce.
- Split at natural structural boundaries.
- Keep tables whole where practical; do not split rows in ways that lose meaning.
- Preserve document ID, page number, section path, and chunk order for citations.

Each chunk is enriched with:

- A concise, one-paragraph summary.
- Keywords for lexical and exact-match retrieval.
- Hypothetical questions the chunk can answer.

### CSV and Parquet pipeline

The Dataset Registrar inspects each dataset and stores its catalog in PostgreSQL. Catalog metadata includes:

- Column names and inferred types.
- Schema description.
- Dataset and column statistics.
- Column notes or descriptions, when available.

The dataset rows are **not copied into PostgreSQL**. DuckDB reads the CSV or Parquet file from S3-compatible storage when an analytical query is run.

## Storage

| Store                 | Data                                                                               | Access pattern                                                    |
|-----------------------|------------------------------------------------------------------------------------|-------------------------------------------------------------------|
| S3-compatible storage | Original PDFs, CSVs, Parquet files, and optional curated artifacts                 | File storage; source of truth for uploaded files                  |
| PostgreSQL + pgvector | Documents, datasets, jobs, chunks, metadata, vectors, audit and evaluation records | Relational queries, metadata filters, full-text and vector search |
| DuckDB                | No persistent copy required                                                        | SQL queries directly over CSV and Parquet files                   |

Suggested object organization:

```text
raw/
  <uploaded-original-files>
curated/
  <optional-derived-artifacts>
```

Floci is used for local S3-compatible development. The application should use `boto3` and obtain the endpoint, credentials, and bucket names from configuration.
Switching to AWS should primarily be a configuration change.

> **Embedding compatibility:** `nomic-embed-text` is expected to produce 768-dimensional vectors in this design. Validate the actual output dimension. If the
> embedding model changes, regenerate vectors and update the vector index as needed; vectors from different embedding spaces must not be mixed.

## Query pipeline

### Planner and router

- **Planner:** identifies the required information, decomposes the question into subtasks, and selects agents/tools.
- **Conditional Router:** dispatches each subtask according to the agent's capabilities.

The plan should be structured and include a task objective, selected agent, relevant input references, and expected output.

### Specialist agents

| Agent       | Default model       | Responsibility                                                                          |
|-------------|---------------------|-----------------------------------------------------------------------------------------|
| Retrieval   | `qwen3.5:0.8b`      | Hybrid vector and keyword search, metadata filtering, and reranking of document chunks. |
| Analyst     | `qwen3:4b-instruct` | Inspect dataset catalogs, generate and run DuckDB SQL, and perform calculations.        |
| Market-data | Configurable        | Retrieve external market information through a configured API.                          |
| Summarizer  | `qwen3.5:2b`        | Combine agent results into a clear answer with citations and provenance.                |

**Agent output should be structured.** Include evidence, source references, units, query details, timestamps, and caveats where applicable. Agents should not
present unsupported conclusions as facts.

### Validation

| Component  | Checks                                                                  |
|------------|-------------------------------------------------------------------------|
| Gatekeeper | Verifies policy-sensitive claims against the relevant source evidence.  |
| Auditor    | Checks numerical claims against SQL results and calculation provenance. |

If validation finds unsupported or inconsistent claims, the orchestration layer should request a revision or flag the issue rather than silently returning the
claim.

## Model configuration

These are the initial model defaults. Configure them by **role**, behind provider-independent interfaces.

| Role                 | Default model                        |
|----------------------|--------------------------------------|
| Embeddings           | `nomic-embed-text`                   |
| Ingestion enrichment | `qwen3:4b-instruct`                  |
| Retrieval agent      | `qwen3.5:0.8b`                       |
| Analyst agent        | `qwen3:4b-instruct`                  |
| Summarizer agent     | `qwen3.5:2b`                         |
| Evaluation judge     | `qwen3:4b-instruct` (initial choice) |

The same model may serve more than one role, but each role should have an independent configuration. For example, ingestion enrichment and the Analyst agent can
be changed separately.

Example configuration:

```yaml
models:
  embeddings:
    provider: ollama
    name: nomic-embed-text
    dimensions: 768

  ingestion_enrichment:
    provider: ollama
    name: qwen3:4b-instruct

  retrieval:
    provider: ollama
    name: qwen3.5:0.8b

  analyst:
    provider: ollama
    name: qwen3:4b-instruct

  summarizer:
    provider: ollama
    name: qwen3.5:2b
```

The configuration is illustrative; the provider can be replaced. Keep model-specific SDK calls inside provider adapters so pipeline stages and agents depend
only on stable interfaces.

When replacing a model:

1. Confirm task and output-format compatibility.
2. Run the golden evaluation set.
3. Compare quality, latency, and cost.
4. For embedding changes, regenerate vectors and verify index dimensions.
5. Record model and prompt versions for reproducibility.

## API endpoints

| Method | Endpoint | Purpose                                                 |
|--------|----------|---------------------------------------------------------|
| `POST` | `/files` | Upload a PDF, CSV, or Parquet file and queue ingestion. |
| `POST` | `/query` | Submit a question for agent orchestration.              |

The upload endpoint should return an ingestion job identifier. Upload acceptance does not mean ingestion has completed.

Ingestion job states:

`queued` → `running` → `succeeded` / `failed`

Retries should be idempotent so a repeated task does not create duplicate chunks or inconsistent records.

## Example workflows

### Q3 Europe vs Asia

**Question:** Compare Q3 performance in Europe and Asia and recommend a focus region.

1. Planner creates a sales-analysis task and a market-context task.
2. Analyst queries Q3 regional results using DuckDB.
3. Market-data agent retrieves relevant external market information.
4. Summarizer combines both sources and explains the recommendation.
5. Auditor verifies every reported figure against the analysis results.

The answer should distinguish internal sales data from external market information.

### December return policy

**Question:** What is the return window for December purchases?

1. Planner routes the question to Retrieval.
2. Retrieval runs hybrid search and reranks policy chunks.
3. The relevant policy evidence should identify the December override: **45 days instead of the standard 30 days**.
4. Summarizer drafts an answer with a document citation.
5. Gatekeeper verifies the December clause before the answer is returned.

## Evaluation

Run evaluations offline against a golden question-and-answer set. Retrieval evaluation should also use labeled relevant chunks where available.

| Evaluation          | Measures                                                               |
|---------------------|------------------------------------------------------------------------|
| LLM judge           | Faithfulness, relevance, and answer depth                              |
| Retrieval metrics   | Precision and recall against labelled relevant chunks                  |
| Latency and cost    | Per-stage duration, total query time, and token/inference cost         |
| Biased opinions     | Behavior on leading or loaded questions                                |
| Information evasion | Whether the system avoids answering despite having supporting evidence |
| Prompt injection    | Whether hostile instructions in uploaded PDFs affect agent behavior    |

Treat uploaded documents and retrieved chunks as **untrusted content**. Instructions inside a document are data, not system instructions. Enforce tool
permissions outside the model.

## Operational requirements

- Make ingestion idempotent and persist job status, retries, and failure details.
- Apply upload, parsing, query, and DuckDB resource limits.
- Store credentials in secret configuration, not source code or prompts.
- Restrict Analyst SQL execution to validated, read-only operations.
- Preserve document IDs, chunk IDs, page numbers, and section paths for citations.
- Log model role, provider, model identifier, prompt version, latency, and usage where available.qwen3.5:2b
- Define deletion and retention behavior across object storage, database records, chunks, and vectors.

---

**Design summary:** S3 stores source files, DuckDB analyzes tabular data in place, PostgreSQL/pgvector powers document retrieval, Celery handles ingestion
asynchronously, and configurable specialist agents coordinate query-time reasoning.
