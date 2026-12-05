"""Compatibility re-export for the common JWT utility."""

from src.security.jwt_manager import JWTAuthManager, jwt_manager

__all__ = ["JWTAuthManager", "jwt_manager"]
