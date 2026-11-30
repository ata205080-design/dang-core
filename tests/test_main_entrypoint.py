from dang.app import create_app as create_app_from_app
from dang.main import create_app as create_app_from_main


def test_main_exposes_the_existing_application_factory_without_replacement() -> None:
    assert create_app_from_main is create_app_from_app
