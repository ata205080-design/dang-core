from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from tokenizers import Tokenizer


class LocalTokenizerCodec:
    """Load a tokenizer JSON from a local, pre-provisioned model directory."""

    def __init__(self, tokenizer_json: str | Path, *, max_file_bytes: int = 64 * 1024 * 1024):
        path = Path(tokenizer_json)
        if not path.is_file():
            raise ValueError("Configured tokenizer JSON file does not exist")
        if path.stat().st_size < 1 or path.stat().st_size > max_file_bytes:
            raise ValueError("Configured tokenizer JSON file exceeds the size limit")
        self._tokenizer = Tokenizer.from_file(str(path))

    def encode(self, text: str) -> Sequence[int]:
        if not isinstance(text, str):
            raise TypeError("Tokenizer input must be text")
        return self._tokenizer.encode(text, add_special_tokens=False).ids

    def decode(self, tokens: Sequence[int]) -> str:
        return self._tokenizer.decode(list(tokens), skip_special_tokens=True)

    def encode_with_offsets(
        self, text: str
    ) -> tuple[Sequence[int], Sequence[tuple[int, int]]]:
        if not isinstance(text, str):
            raise TypeError("Tokenizer input must be text")
        encoded = self._tokenizer.encode(text, add_special_tokens=False)
        return encoded.ids, encoded.offsets
