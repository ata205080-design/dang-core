"""Server-owned Live setup contract. This module does not open a session."""
from dataclasses import dataclass
from typing import Literal

LiveMode = Literal["conversation", "conversation_3_8", "translation"]
_TARGET_LANGUAGES = frozenset({"fa", "en", "ar", "tr"})
_MODEL_BY_MODE = {
    "conversation": "gemini-4-live",
    "conversation_3_8": "gemini-3.8-live",
    "translation": "gemini-4-live-translate",
}


@dataclass(frozen=True, slots=True)
class GeminiLiveSetup:
    mode: LiveMode
    target_language: str | None = None

    def upstream_setup(self) -> dict:
        if self.mode not in _MODEL_BY_MODE:
            raise ValueError("Unsupported Gemini Live mode")
        setup = {
            "model": "models/" + _MODEL_BY_MODE[self.mode],
            "generationConfig": {"responseModalities": ["AUDIO"]},
        }
        if self.mode == "translation":
            if self.target_language not in _TARGET_LANGUAGES:
                raise ValueError("Select one of the supported DANG translation languages")
            setup["generationConfig"]["translationConfig"] = {
                "targetLanguageCode": self.target_language,
                "echoTargetLanguage": False,
            }
        elif self.target_language is not None:
            raise ValueError("Translation language cannot be set in conversation mode")
        # No tool declarations in either mode yet. A future staff tool bridge must
        # explicitly re-enter DANG authorization/approval; translation will never use it.
        return {"setup": setup}
