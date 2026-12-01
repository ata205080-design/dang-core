from tokenizers import Tokenizer, models, pre_tokenizers

from dang.knowledge.tokenizer import LocalTokenizerCodec


def test_local_tokenizer_codec_loads_only_a_local_tokenizer_json(tmp_path):
    tokenizer = Tokenizer(
        models.WordLevel(
            {"[UNK]": 0, "company": 1, "policy": 2},
            unk_token="[UNK]",
        )
    )
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer_path = tmp_path / "tokenizer.json"
    tokenizer.save(str(tokenizer_path))

    codec = LocalTokenizerCodec(tokenizer_path)
    tokens = codec.encode("company policy")

    assert len(tokens) == 2
    assert codec.decode(tokens) == "company policy"


def test_local_tokenizer_codec_rejects_missing_or_empty_files(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="does not exist"):
        LocalTokenizerCodec(tmp_path / "missing.json")

    empty = tmp_path / "empty.json"
    empty.write_bytes(b"")
    with pytest.raises(ValueError, match="size limit"):
        LocalTokenizerCodec(empty)
