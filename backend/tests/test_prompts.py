import unittest
from uuid import uuid4

from app.models import Message, utc_now
from app.services.prompts import build_messages
from app.services.retrieval import RetrievedContext


class PromptTests(unittest.TestCase):
    def test_budget_keeps_recent_complete_exchanges_and_the_current_question(self) -> None:
        conversation = uuid4()
        history = [Message(uuid4(), conversation, role, content, utc_now()) for role, content in [
            ('user', 'old question'), ('assistant', 'old answer'),
            ('user', 'new question'), ('assistant', 'new answer'),
        ]]
        messages = build_messages(history, 'Current question', RetrievedContext([], []), history_char_limit=22)
        self.assertEqual([message['content'] for message in messages[1:]], ['new question', 'new answer', 'Current question'])
        messages = build_messages(history, 'Current question', RetrievedContext([], []), history_char_limit=11)
        self.assertEqual([message['content'] for message in messages[1:]], ['Current question'])
