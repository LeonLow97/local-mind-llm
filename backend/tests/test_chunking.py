import unittest
from uuid import uuid4

from app.services.chunking import chunk_text


class ChunkingTests(unittest.TestCase):
    def test_short_text_preserves_paragraphs(self) -> None:
        text = "First paragraph.\n\nSecond paragraph."
        chunks = chunk_text(text)
        self.assertEqual([chunk.content for chunk in chunks], [text])
        self.assertEqual(chunks[0].chunk_index, 0)
        self.assertIsNone(chunks[0].document_id)
        self.assertEqual(chunks[0].metadata, {})

    def test_default_size_and_overlap_count_unicode_characters(self) -> None:
        text = "".join(chr(0x4E00 + index) for index in range(1001))
        chunks = chunk_text(text)
        self.assertEqual([len(chunk.content) for chunk in chunks], [1000, 201])
        self.assertEqual(chunks[0].content, text[:1000])
        self.assertEqual(chunks[1].content, text[800:])

    def test_empty_text_returns_no_chunks(self) -> None:
        for text in ["", " ", "\n\t\r ", "\u2003\u00a0"]:
            with self.subTest(text=text):
                self.assertEqual(chunk_text(text), [])

    def test_text_at_chunk_size_stays_in_one_chunk(self) -> None:
        chunks = chunk_text("abcdefghij", chunk_size=10, chunk_overlap=3)
        self.assertEqual([chunk.content for chunk in chunks], ["abcdefghij"])

    def test_overlap_preserves_text_at_chunk_boundaries(self) -> None:
        chunks = chunk_text("abcdefghijklmnopqrstuvwxyz", chunk_size=10, chunk_overlap=3)
        self.assertEqual([chunk.content for chunk in chunks], [
            "abcdefghij", "hijklmnopq", "opqrstuvwx", "vwxyz",
        ])
        for previous, current in zip(chunks, chunks[1:]):
            self.assertEqual(previous.content[-3:], current.content[:3])

    def test_nonoverlapping_chunks_reconstruct_text_in_order(self) -> None:
        text = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        chunks = chunk_text(text, chunk_size=7, chunk_overlap=0)
        self.assertEqual("".join(chunk.content for chunk in chunks), text)
        self.assertEqual([chunk.chunk_index for chunk in chunks], list(range(len(chunks))))
        self.assertTrue(all(0 < len(chunk.content) <= 7 for chunk in chunks))

    def test_natural_paragraph_boundaries_are_preserved(self) -> None:
        paragraphs = ["Paragraph 1.", "Paragraph 2.", "Paragraph 3."]
        chunks = chunk_text("\n\n".join(paragraphs), chunk_size=14, chunk_overlap=0)
        self.assertEqual([chunk.content for chunk in chunks], paragraphs)

    def test_document_id_and_metadata_are_preserved_for_each_chunk(self) -> None:
        document_id = uuid4()
        metadata = {"source": "notes.txt", "page": 3}
        chunks = chunk_text(
            "abcdefghijklmnopqrstuvwxyz", chunk_size=10, chunk_overlap=3,
            document_id=document_id, metadata=metadata,
        )
        self.assertGreater(len(chunks), 1)
        for index, chunk in enumerate(chunks):
            self.assertEqual(chunk.document_id, document_id)
            self.assertEqual(chunk.chunk_index, index)
            self.assertEqual(chunk.metadata, metadata)
            self.assertIsNot(chunk.metadata, metadata)

    def test_nested_metadata_is_isolated_from_input_and_other_chunks(self) -> None:
        tags = ["architecture"]
        metadata = {"tags": tags}
        chunks = chunk_text("abcdefghijklmnop", chunk_size=10, chunk_overlap=3, metadata=metadata)
        tags.append("added later")
        self.assertEqual(chunks[0].metadata["tags"], ["architecture"])
        chunk_tags = chunks[0].metadata["tags"]
        assert isinstance(chunk_tags, list)
        chunk_tags.append("first chunk only")
        self.assertEqual(chunks[1].metadata["tags"], ["architecture"])
        self.assertEqual(tags, ["architecture", "added later"])

    def test_invalid_chunk_sizes_are_rejected(self) -> None:
        for size in [0, -1, 1.5, "1000", True, None]:
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, "chunk_size"):
                chunk_text("Some text", chunk_size=size, chunk_overlap=0)

    def test_invalid_overlaps_are_rejected(self) -> None:
        for overlap in [-1, 10, 11, 1.5, "2", True, None]:
            with self.subTest(overlap=overlap), self.assertRaisesRegex(ValueError, "chunk_overlap"):
                chunk_text("Some text", chunk_size=10, chunk_overlap=overlap)

    def test_invalid_configuration_is_rejected_even_for_empty_text(self) -> None:
        with self.assertRaisesRegex(ValueError, "chunk_size"):
            chunk_text("", chunk_size=0)
        with self.assertRaisesRegex(ValueError, "chunk_overlap"):
            chunk_text("", chunk_size=10, chunk_overlap=10)

    def test_non_string_text_is_rejected(self) -> None:
        for text in [None, 123, True, b"text", [], {}]:
            with self.subTest(text=text), self.assertRaisesRegex(TypeError, "text must be a string"):
                chunk_text(text)
