"""Compatibility re-export for the shared OPA client."""

from src.clients.opa import OPADecision, OPARBACEnforcer, default_opa_enforcer

__all__ = ["OPADecision", "OPARBACEnforcer", "default_opa_enforcer"]
