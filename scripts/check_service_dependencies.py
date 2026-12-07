"""Check that imports used by a service are available in its isolated env."""

from __future__ import annotations

import argparse
import ast
import importlib.util
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SERVICES_ROOT = REPOSITORY_ROOT / "services"
LOCAL_IMPORTS = {"agents", "app", "config", "features", "src", "tests"}
IGNORED_DIRECTORIES = {".venv", ".pytest_cache", "__pycache__"}


def _module_roots(service_dir: Path) -> list[tuple[str, Path]]:
    common = REPOSITORY_ROOT / "packages/common/src"
    roots = [
        ("src.features.rag.chat", SERVICES_ROOT / "chat-service/src"),
        ("src.features.rag.knowledge", SERVICES_ROOT / "knowledge-service/src"),
        ("src.features.authentication", SERVICES_ROOT / "auth-service/src"),
        ("src.features.temporal", SERVICES_ROOT / "temporal-worker/src"),
        ("src.features.evaluation", SERVICES_ROOT / "evaluation/evaluation"),
        ("src.features.md_maker", SERVICES_ROOT / "md-maker/src"),
        ("src.features.md_ingestor", SERVICES_ROOT / "md-ingestor/src"),
        ("features.rag.chat", SERVICES_ROOT / "chat-service/src"),
        ("agents", SERVICES_ROOT / "chat-service/src/agents"),
        ("app", service_dir / "app"),
        ("features.rag.knowledge", SERVICES_ROOT / "knowledge-service/src"),
        ("src.shared", common),
        ("src.domain", common),
        ("src.clients", common),
        ("src.security", common),
        ("src", service_dir / "src"),
        ("config", REPOSITORY_ROOT / "config"),
    ]
    return sorted(roots, key=lambda item: len(item[0]), reverse=True)


def _resolve_local_module(module: str, roots: list[tuple[str, Path]]) -> list[Path]:
    for prefix, root in roots:
        if module == prefix or module.startswith(prefix + "."):
            suffix = module[len(prefix) :].lstrip(".")
            base = root.joinpath(*suffix.split(".")) if suffix else root
            paths = [base.with_suffix(".py"), base / "__init__.py"]
            target = next((path for path in paths if path.is_file()), None)
            if target is None:
                return []
            found = [target]
            parent = target.parent
            while parent != root.parent and parent != root:
                init = parent / "__init__.py"
                if init.is_file() and init not in found:
                    found.append(init)
                if parent == root:
                    break
                parent = parent.parent
            return found
    return []


def service_imports(service_dir: Path) -> dict[str, set[Path]]:
    imports: dict[str, set[Path]] = {}
    roots = _module_roots(service_dir)
    pending = [
        path
        for path in service_dir.rglob("*.py")
        if not any(part in IGNORED_DIRECTORIES for part in path.parts)
    ]
    visited: set[Path] = set()
    while pending:
        source = pending.pop()
        source = source.resolve()
        if source in visited or any(part in IGNORED_DIRECTORIES for part in source.parts):
            continue
        visited.add(source)
        try:
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        except (OSError, SyntaxError) as exc:
            raise RuntimeError(f"Cannot parse {source}: {exc}") from exc

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = (node.module,)
            else:
                continue

            for name in names:
                root = name.split(".", 1)[0]
                if root in LOCAL_IMPORTS:
                    pending.extend(_resolve_local_module(name, roots))
                else:
                    try:
                        is_stdlib = root in sys.stdlib_module_names
                    except AttributeError:  # Python < 3.10, though services require 3.11.
                        is_stdlib = False
                    if not is_stdlib:
                        imports.setdefault(root, set()).add(
                            source.relative_to(REPOSITORY_ROOT)
                        )
    return imports


def check_service(service_name: str) -> bool:
    service_dir = SERVICES_ROOT / service_name
    if not service_dir.is_dir() or not (service_dir / "pyproject.toml").is_file():
        print(f"Unknown Python service: {service_name}", file=sys.stderr)
        return False

    imports = service_imports(service_dir)
    missing: list[tuple[str, Path]] = []
    for module, sources in sorted(imports.items()):
        try:
            available = importlib.util.find_spec(module) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            available = False
        if not available:
            missing.extend((module, source) for source in sorted(sources))

    if missing:
        for module, source in missing:
            print(f"MISSING {module}: {source}", file=sys.stderr)
        return False

    print(f"{service_name}: all {len(imports)} imported top-level modules are available")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("services", nargs="*", help="Service directory names (default: all)")
    args = parser.parse_args()
    service_names = args.services or sorted(
        path.name
        for path in SERVICES_ROOT.iterdir()
        if path.is_dir() and (path / "pyproject.toml").is_file()
    )
    passed = True
    for name in service_names:
        passed = check_service(name) and passed
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
