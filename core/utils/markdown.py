"""Render article Markdown for cards and the plugin panel."""

import re
from itertools import pairwise

from markdown_it import MarkdownIt

# Article media is loaded separately through the plugin's media pipeline.
_PARSER = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")


def escape_markdown(text: str) -> str:
    """Escape Markdown syntax in a literal text fragment.

    Args:
        text: Plain text from an article or a rich-text node.

    Returns:
        Markdown source that displays the literal text.
    """
    text = re.sub(r"([\\&*_`~<>\[\]|])", r"\\\1", text)
    return re.sub(
        r"(?m)^( {0,3})([#>+\-]|[0-9]+[.)])(?=\s|$)",
        lambda m: m[1] + m[2][:-1] + "\\" + m[2][-1],
        text,
    )


def render_markdown(text: str) -> list[str]:
    """Render each top-level Markdown block as an HTML fragment.

    Args:
        text: Markdown source in reading order.

    Returns:
        HTML fragments that can be paginated without splitting a block.
    """
    env = {}
    tokens = _PARSER.parse(text, env)
    starts = [
        index
        for index, token in enumerate(tokens)
        if token.level == 0 and token.nesting != -1
    ]
    return [
        _PARSER.renderer.render(tokens[start:end], _PARSER.options, env)
        for start, end in pairwise([*starts, len(tokens)])
    ]
