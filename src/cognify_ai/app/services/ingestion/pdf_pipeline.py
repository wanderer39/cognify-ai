"""PDF ingestion: parse, analyze structure, chunk, and enrich."""

from mypy_boto3_s3.client import S3Client

from cognify_ai.app.core.llm import LLMProvider
from cognify_ai.app.schemas.ingestion import ProcessedDocument
from cognify_ai.app.services.ingestion.chunking_service import chunk_document, document_id_for
from cognify_ai.app.services.ingestion.document_parser import parse_pdf_document
from cognify_ai.app.services.ingestion.metadata_creation import create_metadata
from cognify_ai.app.services.ingestion.structure_analyzer import analyze_structure


def run_pdf_pipeline(s3_client: S3Client, bucket: str, key: str, llm: LLMProvider) -> ProcessedDocument:
    """Run every PDF stage up to (not including) embedding and loading."""
    parsed = parse_pdf_document(s3_client=s3_client, bucket=bucket, key=key)
    structured = analyze_structure(parsed)
    chunks, metadata_warnings = create_metadata(chunk_document(structured), llm)

    return ProcessedDocument(
        document_id=document_id_for(key),
        key=key,
        filename=parsed.filename,
        page_count=parsed.page_count,
        chunks=chunks,
        warnings=structured.warnings + metadata_warnings,
    )
