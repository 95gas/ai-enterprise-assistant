"""Shared source namespace used alongside each microservice's ``src`` tree."""

from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)
