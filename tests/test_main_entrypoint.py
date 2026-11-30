from fastapi import FastAPI

import dang.main as main


def test_main_exposes_explicit_fastapi_factory_alias() -> None:
    assert main.app_factory is main.create_app


def test_main_factory_delegates_to_the_canonical_application_builder(monkeypatch) -> None:
    expected = FastAPI()
    calls = []

    def fake_create_app():
        calls.append(True)
        return expected

    monkeypatch.setattr(main, "_create_app", fake_create_app)

    assert main.create_app() is expected
    assert calls == [True]
