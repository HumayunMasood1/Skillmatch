"""Validation helpers for single and bulk PDF resume uploads."""
import hashlib
from dataclasses import dataclass
from typing import Sequence


MAX_FILES_PER_BATCH = 50
MAX_FILE_BYTES = 5 * 1024 * 1024          # 5 MB
MAX_BATCH_BYTES = 100 * 1024 * 1024       # 100 MB


@dataclass
class BatchValidationResult:
    is_valid: bool
    errors: list[str]
    total_size_bytes: int = 0


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_pdf_magic_header(data: bytes) -> bool:
    return bool(data) and data.lstrip()[:5] == b'%PDF-'


def validate_bulk_upload_request(
    files: Sequence,
    *,
    attestation_accepted: bool,
    max_files: int = MAX_FILES_PER_BATCH,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_batch_bytes: int = MAX_BATCH_BYTES,
) -> BatchValidationResult:
    errors: list[str] = []

    if not attestation_accepted:
        errors.append('Recruiter attestation is required before uploading candidate resumes.')

    if not files:
        errors.append('Please select at least one PDF file to upload.')
        return BatchValidationResult(is_valid=False, errors=errors)

    if len(files) > max_files:
        errors.append(f'Batch exceeds the maximum limit of {max_files} PDF files ({len(files)} provided).')

    total_size = 0
    for f in files:
        name = getattr(f, 'name', 'unnamed')
        size = getattr(f, 'size', 0)
        total_size += size
        if not name.lower().endswith('.pdf'):
            errors.append(f'"{name}" is not a .pdf file.')
        if size <= 0:
            errors.append(f'"{name}" is empty (0 bytes).')
        elif size > max_file_bytes:
            errors.append(f'"{name}" exceeds the 5 MB per-file size limit.')

    if total_size > max_batch_bytes:
        errors.append(
            f'Combined batch size ({total_size / (1024 * 1024):.1f} MB) exceeds the 100 MB limit.'
        )

    return BatchValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        total_size_bytes=total_size,
    )
