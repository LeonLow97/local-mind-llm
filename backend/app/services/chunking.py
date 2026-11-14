from collections.abc import Mapping
from copy import deepcopy
from uuid import UUID

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.models import TextChunk


def chunk_text(
    text: str,
    *,
    chunk_size: int = 1000,
    chunk_overlap: int = 200,
    document_id: UUID | None = None,
    metadata: Mapping[str, object] | None = None,
) -> list[TextChunk]:
    """Split extracted text in document order with zero-based chunk indices.

    Sizes count characters. Overlap is a target and can be smaller at natural
    paragraph or word boundaries. Empty or whitespace-only text returns [].
    Metadata is copied independently for each chunk.

    Raises TypeError for non-string text and ValueError for invalid settings.
    """
    if type(chunk_size) is not int or chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer.")
    if type(chunk_overlap) is not int or not 0 <= chunk_overlap < chunk_size:
        raise ValueError("chunk_overlap must be an integer from 0 to chunk_size - 1.")
    if not isinstance(text, str):
        raise TypeError("text must be a string.")
    if not text.strip():
        return []

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        length_function=len,
        is_separator_regex=False,
    )
    source_metadata = dict(metadata) if metadata is not None else {}
    return [
        TextChunk(
            content=content,
            chunk_index=index,
            document_id=document_id,
            metadata=deepcopy(source_metadata),
        )
        for index, content in enumerate(splitter.split_text(text))
    ]
