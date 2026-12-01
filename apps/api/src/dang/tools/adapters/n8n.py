"""Compatibility exports for the optional n8n integration.

New runtime wiring must import from dang.integrations.n8n instead.
"""
from dang.integrations.n8n.adapter import N8nAdapter, N8nResult

__all__ = ["N8nAdapter", "N8nResult"]
