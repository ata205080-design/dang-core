from __future__ import annotations

import asyncio
import os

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
    generated_audio: bytes | None = None
    generated_mime = "audio/wav"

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
        print(
            f"LLM: PASS | model={CHAT_MODEL} | streamed_chars={len(answer)}"
        )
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
    except (httpx.HTTPError, RuntimeError, ValueError, OSError, TimeoutError) as exc:
        overall = False
        report("RAG_EMBEDDING", "gemini-embedding-2", exc)

    # Check 3: API-key-only TTS. No Vertex/ADC fallback.
    audio_client = None
    try:
        audio_client = GeminiDeveloperAPI(
            api_key=KEY, stt_model=STT_MODEL, tts_model=TTS_MODEL
        )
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
        generated_audio, generated_mime = result.audio, result.mime_type
        print(
            f"TTS: PASS | model={TTS_MODEL} | bytes={len(generated_audio)} "
            f"| format={generated_mime}"
        )
    except (APIError, httpx.HTTPError, RuntimeError, ValueError, OSError, TimeoutError) as exc:
        overall = False
        report("TTS", TTS_MODEL, exc)

    # Check 4: STT only runs when TTS yielded audio; never substitutes another source.
    try:
        if generated_audio is None:
            raise RuntimeError("Skipped: TTS did not produce audio")
        if generated_mime != "audio/wav":
            raise ValueError(f"Expected WAV from TTS, received {generated_mime}")
        audio = AudioInput(data=generated_audio, mime_type="audio/wav", language="fa-IR")
        transcript_result = await audio_client.transcribe(audio)
        transcript = transcript_result.text.strip()
        if not transcript:
            raise RuntimeError("Empty transcript")
        print(f"STT: PASS | model={STT_MODEL} | transcript={transcript[:40]}")
    except (APIError, httpx.HTTPError, RuntimeError, ValueError, OSError, TimeoutError) as exc:
        overall = False
        report("STT", STT_MODEL, exc)
    finally:
        if audio_client is not None:
            await audio_client.close()

    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
