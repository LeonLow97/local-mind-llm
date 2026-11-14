from pathlib import Path
from uuid import UUID

import pymupdf

from app.models import TextChunk
from app.services.chunking import chunk_text


class ExtractionError(ValueError):
    """An unsupported or unreadable document with a user-facing explanation."""


def extract_text(path: Path, suffix: str) -> str:
    """Run in a worker process. PyMuPDF does not support multithreaded use."""
    try:
        if suffix == '.pdf':
            with pymupdf.open(path, filetype='pdf') as document:
                if document.needs_pass:
                    raise ExtractionError("Password-protected PDFs are not supported.")
                if document.page_count > 1000:
                    raise ExtractionError("PDFs must contain no more than 1000 pages.")
                pages: list[str] = []
                length = 0
                for page in document:
                    text = page.get_text(sort=True)
                    length += len(text)
                    if length > 2_000_000:
                        raise ExtractionError("Document text exceeds the 2 million character limit.")
                    pages.append(text)
                text = '\n\n'.join(pages)
        else:
            data = path.read_bytes()
            encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
            text = data.decode(encoding)
            if any(ord(character) < 32 and character not in '\t\n\r\f' for character in text):
                raise ExtractionError("Text files must contain readable UTF-8 or BOM-marked UTF-16 text.")
            if len(text) > 2_000_000:
                raise ExtractionError("Document text exceeds the 2 million character limit.")
    except ExtractionError:
        raise
    except (ValueError, RuntimeError) as error:
        raise ExtractionError("Could not extract text. Use a readable PDF, UTF-8, or BOM-marked UTF-16 file.") from error
    if not text.strip():
        message = "No readable text found."
        if suffix == '.pdf':
            message += " Scanned PDFs require OCR, which is not supported yet."
        raise ExtractionError(message)
    return text


def extract_chunks(path: Path, suffix: str, document_id: UUID, filename: str) -> list[TextChunk]:
    return chunk_text(
        extract_text(path, suffix), document_id=document_id,
        metadata={"filename": filename, "file_type": suffix.lstrip('.')},
    )
