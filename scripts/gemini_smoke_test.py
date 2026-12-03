from __future__ import annotations

import asyncio
import io
import os
import wave
from pathlib import Path

import httpx
from google.genai.errors import APIError

from dang.audio.contracts import AudioInput, SpeechSynthesisRequest
from dang.audio.developer_api import GeminiDeveloperAPI
from dang.chat.gemini_stream import GeminiSSEClient
from dang.knowledge.google import GoogleGeminiEmbeddingProvider

KEY = os.environ.get("GEMINI_API_KEY", "").strip()
CHAT_MODEL = os.getenv("DANG_CHAT_GEMINI_MODEL", "gemini-3.8-flash")
STT_MODEL = os.getenv("DANG_AUDIO_STT_MODEL", "gemini-3.8-flash")
TTS_MODEL = os.getenv("DANG_AUDIO_TTS_MODEL", "gemini-3.8-flash-tts")
STT_SAMPLE_PATH = os.getenv("DANG_STT_SAMPLE_PATH", "").strip()
STT_SAMPLE_MIME = os.getenv("DANG_STT_SAMPLE_MIME_TYPE", "audio/wav").strip()
STT_SAMPLE_LANGUAGE = os.getenv("DANG_STT_SAMPLE_LANGUAGE", "auto").strip()


def report(name: str, model: str, error: Exception) -> None:
    # Emit actionable provider diagnostics without ever exposing the API key.
    detail = str(error).replace(KEY, "[REDACTED]") if KEY else str(error)
    detail = " ".join(detail.split())[:240]
    code = getattr(error, "code", None)
    status = f" | status={code}" if isinstance(code, int) else ""
    print(
        f"{name}: FAIL | model={model} | exception={type(error).__name__}"
        f"{status} | detail={detail or 'no provider detail available'}"
    )


async def main() -> int:
    if not KEY:
        print("CONFIG: FAIL | GEMINI_API_KEY is missing")
        return 1

    overall = True

    # Check 1: actual streaming chat module; independent from audio checks.
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            chat = GeminiSSEClient(client, api_key=KEY, model=CHAT_MODEL)
            chunks = []
            async for chunk in chat.stream(
                "به فارسی فقط یک جمله کوتاه درباره همکاری بگو.",
                language="Persian",
            ):
                if chunk.strip():
                    chunks.append(chunk)
            answer = "".join(chunks).strip()
            if not answer:
                raise RuntimeError("Empty streamed answer")
        print(f"LLM: PASS | model={CHAT_MODEL} | streamed_chars={len(answer)}")
    except (APIError, httpx.HTTPError, RuntimeError, ValueError, OSError, TimeoutError) as exc:
        overall = False
        report("LLM", CHAT_MODEL, exc)

    # Check 2: actual Gemini Embedding 2 connectivity and the schema's 1024 dimensions.
    try:
        embeddings = GoogleGeminiEmbeddingProvider(api_key=KEY)
        vector = await embeddings.embed_query("DANG live RAG embedding connectivity check")
        if len(vector) != 1024:
            raise RuntimeError(f"Expected 1024 embedding dimensions, received {len(vector)}")
        print(f"RAG_EMBEDDING: PASS | model={embeddings.model} | dimensions={len(vector)}")
    except (APIError, httpx.HTTPError, RuntimeError, ValueError, OSError, TimeoutError) as exc:
        overall = False
        report("RAG_EMBEDDING", "gemini-embedding-2", exc)

    audio_client = None
    try:
        audio_client = GeminiDeveloperAPI(
            api_key=KEY, stt_model=STT_MODEL, tts_model=TTS_MODEL
        )
    except (APIError, httpx.HTTPError, RuntimeError, ValueError, OSError, TimeoutError) as exc:
        overall = False
        report("AUDIO_CLIENT", f"{STT_MODEL}/{TTS_MODEL}", exc)

    # Check 3: STT is independent from TTS and uses a real prerecorded speech sample.
    if not STT_SAMPLE_PATH:
        print("STT: SKIP | set DANG_STT_SAMPLE_PATH to a prerecorded speech sample")
    elif audio_client is None:
        overall = False
        print(f"STT: FAIL | model={STT_MODEL} | audio client initialization failed")
    else:
        try:
            sample = Path(STT_SAMPLE_PATH).read_bytes()
            if not sample:
                raise ValueError("STT sample file is empty")
            audio = AudioInput(
                data=sample,
                mime_type=STT_SAMPLE_MIME,
                language=STT_SAMPLE_LANGUAGE,
            )
            transcript_result = await audio_client.transcribe(audio)
            transcript = transcript_result.text.strip()
            if not transcript:
                raise RuntimeError("Empty transcript")
            print(
                f"STT: PASS | model={STT_MODEL} | "
                f"transcript_chars={len(transcript)} | language={transcript_result.language}"
            )
        except (APIError, httpx.HTTPError, RuntimeError, ValueError, OSError, TimeoutError) as exc:
            overall = False
            report("STT", STT_MODEL, exc)

    # Check 4: API-key-only Gemini TTS.
    if audio_client is None:
        overall = False
        print(f"TTS: FAIL | model={TTS_MODEL} | audio client initialization failed")
    else:
        try:
            result = await audio_client.synthesize(
                SpeechSynthesisRequest(
                    text="سلام، به دستیار دنگ خوش آمدید.",
                    language="fa-IR",
                    voice_name="Kore",
                    model_id=TTS_MODEL,
                    audio_encoding="LINEAR16",
                )
            )
            if not result.audio:
                raise RuntimeError("Empty audio bytes")
            if result.mime_type != "audio/wav":
                raise ValueError(f"Expected WAV, received {result.mime_type}")
            try:
                with wave.open(io.BytesIO(result.audio), "rb") as wav_file:
                    channels = wav_file.getnchannels()
                    sample_width = wav_file.getsampwidth()
                    sample_rate = wav_file.getframerate()
                    frame_count = wav_file.getnframes()
            except (wave.Error, EOFError) as exc:
                raise RuntimeError("Gemini TTS returned an invalid WAV container") from exc
            if (channels, sample_width, sample_rate) != (1, 2, 24000) or frame_count <= 0:
                raise RuntimeError(
                    "Expected non-empty mono 16-bit 24000 Hz WAV output; "
                    f"received channels={channels}, width={sample_width}, "
                    f"sample_rate={sample_rate}, frames={frame_count}"
                )
            print(
                f"TTS: PASS | model={TTS_MODEL} | bytes={len(result.audio)} "
                f"| format={result.mime_type} | sample_rate={sample_rate} "
                f"| frames={frame_count}"
            )
        except (APIError, httpx.HTTPError, RuntimeError, ValueError, OSError, TimeoutError) as exc:
            overall = False
            report("TTS", TTS_MODEL, exc)
    if audio_client is not None:
        await audio_client.close()

    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
