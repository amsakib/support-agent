"""Check who may import whom.

The levels are copied from docs/design/01-architecture.md. A folder may import
only from levels below its own. The modules are read as text, never run.
"""

import ast
from pathlib import Path

import pytest

PACKAGE = "support_agent"
SOURCE = Path(__file__).parents[1] / "src" / PACKAGE

LEVELS = [  # top to bottom
    {"api", "worker", "bootstrap"},
    {"staff"},
    {"agent", "monitoring"},
    {"refunds", "messages", "policies"},
    {"orders"},
    {"db", "config", "audit"},
]
DEPTH = {name: depth for depth, names in enumerate(LEVELS) for name in names}


def imported_parts(code: str) -> set[str]:
    """The parts of our own package that this code imports: `orders`, `db`, ..."""
    modules: list[str] = []
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                raise ValueError("relative import: write the full module name")
            # "from support_agent import orders" names the part after "import"
            modules += [f"{node.module}.{alias.name}" for alias in node.names]

    split = [module.split(".") for module in modules]
    return {parts[1] for parts in split if parts[0] == PACKAGE and len(parts) > 1}


def forbidden_imports(part: str, code: str) -> set[str]:
    """What `part` imports from its own level or above. Itself is allowed."""
    return {
        other for other in imported_parts(code) - {part} if DEPTH[other] <= DEPTH[part]
    }


def part_of(module: Path) -> str:
    """orders/cleaning.py belongs to `orders`, config.py to `config`."""
    return module.relative_to(SOURCE).with_suffix("").parts[0]


MODULES = [path for path in sorted(SOURCE.rglob("*.py")) if part_of(path) != "__init__"]


def test_modules_were_found() -> None:
    assert MODULES


@pytest.mark.parametrize("module", MODULES, ids=lambda p: str(p.relative_to(SOURCE)))
def test_module_imports_only_from_lower_levels(module: Path) -> None:
    part = part_of(module)
    assert part in DEPTH, f"{part} is not in the agreed code layout"
    assert forbidden_imports(part, module.read_text(encoding="utf-8")) == set()


@pytest.mark.parametrize(
    ("part", "code", "forbidden"),
    [
        ("refunds", "from support_agent.orders.store import find_order", set()),
        ("refunds", "from support_agent.refunds.states import approve", set()),
        (
            "refunds",
            "from support_agent.policies.rules import may_cancel",
            {"policies"},
        ),
        ("refunds", "import support_agent.agent.tools", {"agent"}),
        ("orders", "from support_agent import refunds", {"refunds"}),
        ("orders", "def f():\n    from support_agent.staff import auth", {"staff"}),
    ],
)
def test_the_check_itself(part: str, code: str, forbidden: set[str]) -> None:
    assert forbidden_imports(part, code) == forbidden
