from copy import copy
import re
from typing import Any

from jinja2 import Environment, meta


class PromptTemplate:
    def __init__(self, template: str, values: dict[str, Any] | None = None) -> None:
        self.template = re.sub(
            r"(?<!\{)\{([A-Za-z_]\w*)\}(?!\})",
            r"{{ \1 }}",
            template,
        )
        self.values = values or {}
        self.metadata: dict[str, Any] = {}
        environment = Environment()
        self.template_vars = sorted(
            meta.find_undeclared_variables(environment.parse(template)) - self.values.keys()
        )

    def partial_format(self, **values: Any) -> "PromptTemplate":
        result = copy(self)
        result.values = {**self.values, **values}
        result.template_vars = sorted(set(self.template_vars) - values.keys())
        return result

    def format(self, **values: Any) -> str:
        return Environment().from_string(self.template).render(
            **self.values,
            **values,
        )
