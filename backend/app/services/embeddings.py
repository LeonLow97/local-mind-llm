import asyncio
import math
import os
from collections.abc import Sequence

import httpx

from app.models import EmbeddedChunk, TextChunk
from app.services.ollama import OllamaError


class EmbeddingError(OllamaError):
    """An embedding failure with a safe message and upstream status category."""


def get_embedding_model_name() -> str:
    model = os.getenv("OLLAMA_EMBEDDING_MODEL", "embeddinggemma").strip()
    if not model:
        raise ValueError("OLLAMA_EMBEDDING_MODEL must not be empty.")
    return model


def _parse_embeddings(
    response: httpx.Response, count: int, dimension: int | None
) -> list[list[float]]:
    payload = response.json()
    if not isinstance(payload, dict) or "error" in payload:
        raise ValueError("Expected an embedding response.")
    vectors = payload.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != count:
        raise ValueError("Expected one embedding per input text.")
    embeddings: list[list[float]] = []
    for vector in vectors:
        if not isinstance(vector, list) or not vector:
            raise ValueError("Expected a non-empty embedding vector.")
        if dimension is None:
            dimension = len(vector)
        if len(vector) != dimension:
            raise ValueError("Embedding dimensions must be consistent.")
        if any(type(value) not in (int, float) for value in vector):
            raise ValueError("Embedding values must be numbers.")
        values = [float(value) for value in vector]
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Embedding values must be finite.")
        embeddings.append(values)
    return embeddings


async def embed_texts(texts: Sequence[str], client: httpx.AsyncClient) -> list[list[float]]:
    """Embed texts in bounded batches, preserving input order.

    Reuses the caller's client configured with OLLAMA_BASE_URL. Model and batch
    size come from OLLAMA_EMBEDDING_MODEL and EMBEDDING_BATCH_SIZE. Empty input
    returns []. Invalid inputs or settings raise TypeError or ValueError, and
    upstream failures raise EmbeddingError. Oversized inputs use truncate=False.
    """
    if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
        raise TypeError("texts must be a sequence of strings.")
    inputs = list(texts)
    for text in inputs:
        if not isinstance(text, str):
            raise TypeError("Each embedding input must be a string.")
        if not text.strip():
            raise ValueError("Embedding inputs must not be empty or whitespace-only.")

    model = get_embedding_model_name()
    try:
        batch_size = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))
    except ValueError as error:
        raise ValueError("EMBEDDING_BATCH_SIZE must be a positive integer.") from error
    if batch_size <= 0:
        raise ValueError("EMBEDDING_BATCH_SIZE must be a positive integer.")

    embeddings: list[list[float]] = []
    dimension: int | None = None
    for start in range(0, len(inputs), batch_size):
        batch = inputs[start:start + batch_size]
        try:
            response = await client.post(
                "api/embed", json={"model": model, "input": batch, "truncate": False}
            )
            response.raise_for_status()
        except httpx.TimeoutException as error:
            raise EmbeddingError(504, "Local embedding request timed out. Please try again.") from error
        except httpx.HTTPStatusError as error:
            raise EmbeddingError(502, "Local embedding request failed. Please try again.") from error
        except httpx.RequestError as error:
            raise EmbeddingError(503, "Local embedding model is unavailable. Please try again.") from error
        try:
            # Batch JSON decoding and numeric validation can involve many values.
            vectors = await asyncio.to_thread(_parse_embeddings, response, len(batch), dimension)
        except (ValueError, TypeError, OverflowError) as error:
            raise EmbeddingError(502, "Local embedding model returned an invalid response.") from error
        dimension = len(vectors[0])
        embeddings.extend(vectors)
    return embeddings


async def embed_text(text: str, client: httpx.AsyncClient) -> list[float]:
    """Embed one non-empty text using the shared Ollama client."""
    return (await embed_texts([text], client))[0]


async def embed_chunks(chunks: Sequence[TextChunk], client: httpx.AsyncClient) -> list[EmbeddedChunk]:
    """Pair chunk_text() results with embeddings in the supplied chunk order."""
    if isinstance(chunks, (str, bytes)) or not isinstance(chunks, Sequence):
        raise TypeError("chunks must be a sequence of TextChunk records.")
    ordered = list(chunks)
    if any(not isinstance(chunk, TextChunk) for chunk in ordered):
        raise TypeError("chunks must contain TextChunk records.")
    vectors = await embed_texts([chunk.content for chunk in ordered], client)
    return [
        EmbeddedChunk(chunk=chunk, embedding=vector)
        for chunk, vector in zip(ordered, vectors, strict=True)
    ]
