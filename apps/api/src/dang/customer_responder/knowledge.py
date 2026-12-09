"""Validated, explicitly customer-visible catalog. No general knowledge-store access."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from dang.customer_responder.policy import public_words

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
Ref = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{0,31}$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FAQ(CatalogModel):
    phrases: tuple[Short, ...] = Field(min_length=1, max_length=12)
    public_answer: Text


class Product(CatalogModel):
    key: Ref
    public_name: Short
    aliases: tuple[Short, ...] = Field(default=(), max_length=12)
    public_price: Short | None = None
    availability: Literal["available", "out_of_stock", "unknown"]


class Order(CatalogModel):
    reference: Ref
    customer_id: UUID
    status: Literal["received", "preparing", "shipped", "delivered", "cancelled"]


class Business(CatalogModel):
    slug: Slug
    organization_id: UUID
    customer_contact: Short
    faqs: tuple[FAQ, ...] = Field(default=(), max_length=100)
    products: tuple[Product, ...] = Field(default=(), max_length=1000)
    orders: tuple[Order, ...] = Field(default=(), max_length=2000)

    @model_validator(mode="after")
    def unique_public_ids(self) -> Business:
        if len({x.key for x in self.products}) != len(self.products):
            raise ValueError("Duplicate product key")
        if len({x.reference for x in self.orders}) != len(self.orders):
            raise ValueError("Duplicate order reference")
        return self


class Catalog(CatalogModel):
    businesses: tuple[Business, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_scopes(self) -> Catalog:
        if len({x.slug for x in self.businesses}) != len(self.businesses):
            raise ValueError("Duplicate business slug")
        return self

    @classmethod
    def load(cls, path: Path) -> Catalog:
        with path.open("rb") as handle:
            raw = handle.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Customer catalog exceeds the size limit")
        try:
            return cls.model_validate_json(raw)
        except ValueError:
            raise ValueError("Invalid customer catalog") from None


def approved_faq(business: Business, message: frozenset[str]) -> str | None:
    scores: dict[str, int] = {}
    for faq in business.faqs:
        for phrase in faq.phrases:
            words = public_words(phrase)
            if words and words <= message:
                scores[faq.public_answer] = max(scores.get(faq.public_answer, 0), len(words))
    if not scores:
        return None
    best = [answer for answer, score in scores.items() if score == max(scores.values())]
    return best[0] if len(best) == 1 else None
