from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from dang.customer_responder.knowledge import Business, Catalog, approved_faq
from dang.customer_responder.policy import normalize_order_ref, public_words

ORDER_LABELS = {
    "received": "ثبت شده",
    "preparing": "در حال آماده‌سازی",
    "shipped": "ارسال شده",
    "delivered": "تحویل داده شده",
    "cancelled": "لغو شده",
}
AVAILABILITY = {"available": "موجود است", "out_of_stock": "موجود نیست"}


class CustomerAnswer(BaseModel):
    kind: Literal["answered", "human_contact", "verification_required"]
    text: str
    customer_contact: str | None = None


class CustomerResponder:
    """Read-only product slice; never calls staff tools or a free-form model."""

    def __init__(self, catalog: Catalog) -> None:
        self._catalog = {business.slug: business for business in catalog.businesses}

    def business(self, slug: str) -> Business | None:
        return self._catalog.get(slug)

    @staticmethod
    def _handoff(business: Business, text: str) -> CustomerAnswer:
        return CustomerAnswer(
            kind="human_contact", text=text, customer_contact=business.customer_contact,
        )

    def answer(
        self, *, business: Business, message: str, order_ref: str | None,
        verified_customer_id: UUID | None,
    ) -> CustomerAnswer:
        words = public_words(message)
        if order_ref is not None or words & {"سفارش", "مرسوله", "پیگیری"}:
            if verified_customer_id is None:
                return CustomerAnswer(
                    kind="verification_required",
                    text="برای دیدن وضعیت سفارش، اول وارد حساب مشتری‌ات شو.",
                )
            if order_ref is None:
                return CustomerAnswer(
                    kind="verification_required", text="شمارهٔ سفارش رو در فیلد پیگیری وارد کن.",
                )
            ref = normalize_order_ref(order_ref)
            order = next((
                item for item in business.orders
                if item.reference == ref and item.customer_id == verified_customer_id
            ), None)
            if order is None:
                return self._handoff(business, "سفارشی با این شماره برای حساب شما پیدا نشد.")
            return CustomerAnswer(kind="answered", text=f"سفارش شما {ORDER_LABELS[order.status]}.")

        wants_price = bool(words & {"قیمت", "هزینه", "چنده", "چقدر"})
        wants_stock = bool(words & {"موجود", "موجوده", "موجودی", "دارید", "دارین"})
        if wants_price or wants_stock:
            strength = []
            for item in business.products:
                labels = (item.public_name, item.key, *item.aliases)
                count = max((
                    len(label) for value in labels
                    if (label := public_words(value)) and label <= words
                ), default=0)
                if count:
                    strength.append((count, item))
            if strength:
                best = max(count for count, _ in strength)
                matches = [item for count, item in strength if count == best]
                if len(matches) == 1:
                    item = matches[0]
                    answers = []
                    if wants_price and item.public_price:
                        answers.append(f"قیمت: {item.public_price}")
                    if wants_stock and item.availability in AVAILABILITY:
                        answers.append(AVAILABILITY[item.availability])
                    if answers and len(answers) == int(wants_price) + int(wants_stock):
                        return CustomerAnswer(
                            kind="answered", text=f"{item.public_name}؛ " + "، ".join(answers) + ".",
                        )
                    return self._handoff(business, "اطلاعات قطعی این کالا الان در دسترس نیست.")
                return self._handoff(business, "چند کالا با این نام پیدا شد. لطفاً نام دقیق رو بگو.")

        if answer := approved_faq(business, words):
            return CustomerAnswer(kind="answered", text=answer)
        return self._handoff(business, "پاسخ قطعی ندارم. از راه زیر با مسئول کسب‌وکار تماس بگیر.")
