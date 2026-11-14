import math
import os
from dataclasses import dataclass
from pathlib import Path


def chat_timeout_seconds() -> float:
    try:
        timeout = float(os.getenv('OLLAMA_CHAT_TIMEOUT_SECONDS', '300'))
    except ValueError as error:
        raise ValueError('OLLAMA_CHAT_TIMEOUT_SECONDS must be a positive number.') from error
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('OLLAMA_CHAT_TIMEOUT_SECONDS must be a positive number.')
    return timeout


@dataclass(frozen=True, slots=True)
class ChatHistorySettings:
    max_exchanges: int
    max_characters: int

    @property
    def max_messages(self) -> int:
        return self.max_exchanges * 2

    @classmethod
    def from_environment(cls) -> 'ChatHistorySettings':
        try:
            max_exchanges = int(os.getenv('CHAT_HISTORY_MAX_EXCHANGES', '20'))
            max_characters = int(os.getenv('CHAT_HISTORY_MAX_CHARS', '24000'))
        except ValueError as error:
            raise ValueError('Chat history limits must be positive integers.') from error
        if max_exchanges <= 0 or max_characters <= 0:
            raise ValueError('Chat history limits must be positive integers.')
        return cls(max_exchanges, max_characters)


@dataclass(frozen=True, slots=True)
class UploadSettings:
    directory: Path
    max_size_bytes: int

    @classmethod
    def from_environment(cls) -> 'UploadSettings':
        directory = os.getenv('UPLOAD_DIR', 'uploads').strip()
        if not directory:
            raise ValueError('UPLOAD_DIR must not be empty.')
        try:
            max_size_mib = int(os.getenv('MAX_UPLOAD_SIZE_MB', '10'))
        except ValueError as error:
            raise ValueError('MAX_UPLOAD_SIZE_MB must be a positive integer.') from error
        if max_size_mib <= 0:
            raise ValueError('MAX_UPLOAD_SIZE_MB must be a positive integer.')
        return cls(Path(directory).expanduser().resolve(), max_size_mib * 1024 * 1024)
