"""Chat-scoped shared runtime, extended with the common source package."""

from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)
