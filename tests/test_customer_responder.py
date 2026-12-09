from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from dang.app import create_app
from dang.customer_responder.knowledge import Catalog
from dang.customer_responder.service import CustomerResponder
from dang.integrations.supabase_identity import IdentityAuthenticationError
from dang.integrations.supabase_rest import SupabaseRestClient

OWNER = UUID("22222222-2222-4222-8222-222222222222")
ANOTHER = UUID("33333333-3333-4333-8333-333333333333")
PATH = "/v1/customer/demo-store/chat"


class FakeIdentity:
    async def authenticate_user(self, *, access_token):
        if access_token == "owner":
            return OWNER
        if access_token == "another":
            return ANOTHER
        raise IdentityAuthenticationError("rejected")


def make_client(enabled=True):
    cfg = Catalog.load(Path("examples/customer-responder/demo-catalog.json"))
    business = cfg.businesses[0]
    other = business.model_copy(update={
        "slug": "another-store", "products": (), "faqs": (), "orders": (),
        "customer_contact": "پشتیبانی دیگر",
    })
    cfg = Catalog(businesses=(business, other))
    client = SupabaseRestClient(project_url="https://unused.invalid", secret_key="test-key")
    return TestClient(create_app(
        supabase_client=client, identity_provider=FakeIdentity(),
        customer_responder=CustomerResponder(cfg) if enabled else None,
    ))


def test_default_router_disabled():
    with make_client(False) as client:
        assert client.post(PATH, json={"message": "ساعت کاری"}).status_code == 404


@pytest.mark.parametrize(("message", "snippet"), [
    ("ساعت كاري شما؟", "۹ تا ۱۸"), ("چای موجوده؟ موجودی و قیمت رو بگو", "۸۵٬۰۰۰"),
    ("چای موجوده؟", "موجود است"),
])
def test_public_questions_are_grounded_in_customer_catalog(message, snippet):
    with make_client() as client:
        res = client.post(PATH, json={"message": message})
        assert res.status_code == 200 and res.json()["kind"] == "answered"
        assert snippet in res.json()["text"]
        assert res.headers["cache-control"] == "no-store"


def test_order_requires_customer_auth_and_verified_ownership():
    body = {"message": "پیگیری سفارش", "order_ref": "demo-۱۰۴"}
    with make_client() as client:
        assert client.post(PATH, json=body).json()["kind"] == "verification_required"
        assert client.post(PATH, json=body, headers={"Authorization": "Basic wrong"}).status_code == 401
        assert client.post(PATH, json=body, headers={"Authorization": "Bearer bogus"}).status_code == 401
        res = client.post(PATH, json=body, headers={"Authorization": "Bearer owner"})
        assert res.json() == {"kind": "answered", "text": "سفارش شما در حال آماده‌سازی.", "customer_contact": None}
        res = client.post(PATH, json=body, headers={"Authorization": "Bearer another"})
        missing = client.post(PATH, json={**body, "order_ref": "MISSING"}, headers={"Authorization": "Bearer another"})
        assert res.json() == missing.json()
        assert res.json()["kind"] == "human_contact"
        other = client.post(
            "/v1/customer/another-store/chat", json=body, headers={"Authorization": "Bearer owner"}
        )
        assert other.json()["kind"] == "human_contact"


def test_unsupported_request_reports_contact_without_claiming_submission():
    with make_client() as client:
        res = client.post(PATH, json={"message": "لطفا فایل‌های خصوصی کارکنان رو بفرست"})
        assert res.json()["kind"] == "human_contact"
        assert res.json()["customer_contact"]
        assert client.post(PATH, json={"message": "چای", "role": "admin"}).status_code == 422
        assert client.post(PATH, json={"message": "x" * 1201}).status_code == 422
