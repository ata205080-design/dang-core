from __future__ import annotations

import pytest

from dang.audio.runtime import build_audio_runtime
from dang.core.config import Settings


def test_audio_runtime_requires_project_and_region_from_settings() -> None:
    settings = Settings()

    with pytest.raises(RuntimeError, match="GOOGLE_CLOUD_PROJECT"):
        build_audio_runtime(settings)


def test_audio_runtime_rejects_missing_region_from_settings() -> None:
    settings = Settings(google_cloud_project="dang-test-project")

    with pytest.raises(RuntimeError, match="GOOGLE_CLOUD_REGION"):
        build_audio_runtime(settings)
