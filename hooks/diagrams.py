"""Keep wide Mermaid diagrams readable inside the article's text column."""

import re


MERMAID_BLOCK = re.compile(r'<pre class="mermaid"><code>(.*?)</code></pre>', re.DOTALL)
HORIZONTAL_FLOW = re.compile(r'^\s*(?:flowchart|graph)\s+(?:LR|RL)\b', re.MULTILINE)
LOOP_ALIAS = re.compile(r'^([ \t]*(?:participant|actor)[ \t]+)(loop)(?=[ \t]+as\b)', re.I | re.M)


def _sequence_aliases(source):
    """Mermaid treats Loop in a message as a block opener, even after an alias declaration."""
    if not source.lstrip().startswith("sequenceDiagram"):
        return source
    aliases = {match[2] for match in LOOP_ALIAS.finditer(source)}
    if not aliases:
        return source
    lines = []
    for line in source.splitlines(keepends=True):
        if LOOP_ALIAS.match(line):
            line = LOOP_ALIAS.sub(r'\1"\2"', line)
        elif not line.lstrip().startswith("%%"):
            # Only quote actor references, never the label after the colon or a loop block.
            actors, colon, label = line.partition(":")
            if "->" in actors or "-&gt;" in actors or re.match(r'\s*(?:note|activate|deactivate)\s', actors, re.I):
                for name in aliases:
                    actors = re.sub(rf'(?<!["\w]){name}\b', f'"{name}"', actors)
                line = actors + colon + label
        lines.append(line)
    return "".join(lines)


def on_page_content(html, **kwargs):
    def wrap(match):
        source = _sequence_aliases(match[1])
        horizontal = bool(HORIZONTAL_FLOW.search(source))
        modifier = " kb-diagram--horizontal" if horizontal else ""
        label = "流程图，可拖动、滑动或用方向键横向滚动" if horizontal else "流程图"
        return (
            f'<div class="kb-diagram{modifier}" role="region" '
            f'aria-label="{label}" tabindex="0"><pre class="mermaid"><code>{source}</code></pre></div>'
        )

    return MERMAID_BLOCK.sub(wrap, html)
