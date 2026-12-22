"""Load bundled templates and styles for the chat renderers."""

from functools import cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, Template, select_autoescape


@cache
def load_theme(resource_dir: Path, name: str) -> tuple[Template, str]:
    """Load the template and CSS for a card in the default theme.

    Args:
        resource_dir: Plugin resources directory.
        name: Base filename shared by the HTML template and stylesheet.

    Returns:
        The compiled template and stylesheet text.
    """
    directory = resource_dir / "themes" / "default"
    environment = Environment(
        loader=FileSystemLoader(directory), autoescape=select_autoescape(("html",))
    )
    return (
        environment.get_template(f"{name}.html"),
        (directory / f"{name}.css").read_text(encoding="utf-8"),
    )
