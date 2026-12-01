from __future__ import annotations

import json
import re
from typing import Callable

from explainer.callgraph import CallEdge, EntryPoint, render_fallback_sequence
from explainer.links import rel_link
from explainer.refine import ChunkResult
from explainer.repo import FileInfo, _imported_modules
from explainer.symbols import SymbolIndex

MAX_GUIDE_SYMBOLS = 8
MAX_GUIDE_FILES = 5
MAX_PROVENANCE_ROWS = 30

LlmCall = Callable[[str, dict[str, str]], str | None]


def extract_mermaid(text: str | None) -> str | None:
    if not text:
        return None
    match = re.search(r"```mermaid\s*\n(.*?)```", text, re.DOTALL)
    if match and "sequenceDiagram" in match.group(1):
        return match.group(0).strip()
    return None


def _related_files(text: str, paths: set[str]) -> list[str]:
    matches: list[str] = []
    for module in _imported_modules(text):
        normalized = module.replace("/", ".").lstrip(".")
        for path in sorted(paths):
            stem = path.rsplit(".", 1)[0].replace("/", ".")
            if stem == normalized or stem.endswith("." + normalized):
                matches.append(path)
    return sorted(set(matches))


def _diagram_inputs(
    entry: EntryPoint,
    edges: list[CallEdge],
    index: SymbolIndex,
    relationships: list[str],
) -> dict[str, str]:
    graph = [
        f"{edge.caller_file}:{edge.line} {edge.caller_name} -> {edge.callee_name}"
        + (f" ({edge.callee_file})" if edge.callee_file else "")
        for edge in edges[:120]
    ]
    names = {edge.callee_name for edge in edges}
    context = "\n".join(
        f"{name} -> {symbol.file}:{symbol.line}"
        for name in sorted(names)
        if (symbol := index.lookup(name)) is not None
    )
    return {
        "entry_file": entry.file,
        "call_graph": "\n".join(graph) or "No calls were found.",
        "symbol_context": context or "No matching definitions found.",
        "relationships": "\n".join(f"- {item}" for item in relationships[:15]) or "none",
    }


def fallback_dataflow(index: SymbolIndex, relationships: list[str]) -> str:
    parts = [
        "# Data flow",
        "",
        "## Overview",
        "",
        f"This repository has {len(index.definitions)} indexed definitions and "
        f"{sum(len(users) for users in index.uses.values())} cross-file references.",
        "",
        "## Key values",
        "",
    ]
    for name in sorted(index.definitions)[:MAX_PROVENANCE_ROWS]:
        symbol = index.definitions[name]
        users = sorted(index.uses.get(name, set()))
        parts.append(
            f"- `{name}` is defined at `{symbol.file}:{symbol.line}`"
            + (f" and used in {', '.join(users)}" if users else "")
        )
    parts.extend(["", "## Flows", ""])
    for position, item in enumerate(relationships[:10], start=1):
        parts.append(f"{position}. {item}")
    if not relationships:
        parts.append("1. No cross-file relationships were identified.")
    return "\n".join(parts).rstrip() + "\n"


def _provenance_table(
    index: SymbolIndex, symbol_page: dict[str, str]
) -> list[str]:
    lines = ["### Symbol provenance", "", "| Name | Defined at | Used in |", "|---|---|---|"]
    for name in sorted(index.definitions)[:MAX_PROVENANCE_ROWS]:
        symbol = index.definitions[name]
        users = sorted(index.uses.get(name, set()))
        target = symbol_page.get(name)
        label = f"[{name}](symbols/{target}.md)" if target else f"`{name}`"
        lines.append(
            f"| {label} | `{symbol.file}:{symbol.line}` | {', '.join(users) or '—'} |"
        )
    return lines


def build_guided_docs(
    *,
    files: list[FileInfo],
    index: SymbolIndex,
    results: list[ChunkResult],
    relationships: list[str],
    repo_name: str,
    file_links: dict[str, str],
    symbol_page: dict[str, str],
    edges: list[CallEdge],
    entries: list[EntryPoint],
    llm_call: LlmCall,
) -> dict[str, str]:
    outputs: dict[str, str] = {}
    paths = {item.path for item in files}
    files_by_path = {item.path: item for item in files}

    for entry in entries:
        slug = file_links.get(entry.file)
        if slug is None:
            continue
        generated = None
        try:
            generated = llm_call("diagram", _diagram_inputs(entry, edges, index, relationships))
        except Exception:
            generated = None
        diagram = extract_mermaid(generated) or render_fallback_sequence(edges, entry.file)

        participants = sorted(
            {edge.callee_file for edge in edges if edge.caller_file == entry.file and edge.callee_file}
        )
        lines = [
            f"# {entry.file} — call flow",
            "",
            f"Entry point: [{entry.file}](../files/{slug}.md).",
            "",
            diagram,
            "",
        ]
        if participants:
            lines.extend(
                ["### Called files", ""]
                + [
                    f"- [{path}](../files/{file_links[path]}.md)"
                    for path in participants
                    if path in file_links
                ]
                + [""]
            )
        outputs[f"diagrams/{slug}.md"] = "\n".join(lines).rstrip() + "\n"

    try:
        prose = llm_call(
            "dataflow",
            {
                "symbol_index": index.summary(max_chars=3000),
                "relationships": "\n".join(f"- {item}" for item in relationships[:15]) or "none",
                "files": "\n".join(f"- {path}" for path in sorted(paths)) or "none",
            },
        )
    except Exception:
        prose = None
    if not prose or "# Data flow" not in prose:
        prose = fallback_dataflow(index, relationships)
    outputs["data-flow.md"] = prose.rstrip() + "\n" + "\n".join(_provenance_table(index, symbol_page)) + "\n"

    for entry in entries:
        slug = file_links.get(entry.file)
        if slug is None:
            continue
        source = f"guides/{slug}.md"
        item = files_by_path[entry.file]
        steps = [
            f"# Guided tour: {entry.file}",
            "",
            "Follow these steps in order to understand this entry point.",
            "",
            f"1. Read [{entry.file}](../files/{slug}.md), the entry point. "
            f"Its explanation begins at line 1.",
        ]
        defined = sorted(
            (
                symbol
                for symbol in index.definitions.values()
                if symbol.file == entry.file and symbol.kind != "import"
            ),
            key=lambda symbol: symbol.line,
        )[:MAX_GUIDE_SYMBOLS]
        if defined:
            links = ", ".join(
                f"[{symbol.name}](../symbols/{symbol_page[symbol.name]}.md)"
                for symbol in defined
                if symbol.name in symbol_page
            )
            if links:
                steps.append(f"2. Inspect the key symbols defined there: {links}.")
        related = _related_files(item.text, paths)[:MAX_GUIDE_FILES]
        if related:
            links = ", ".join(
                f"[{path}](../files/{file_links[path]}.md)" for path in related if path in file_links
            )
            if links:
                steps.append(f"3. Follow the imports into {links}.")
        if f"diagrams/{slug}.md" in outputs:
            steps.append(f"4. See the [call flow diagram](../diagrams/{slug}.md) for this path.")
        steps.extend(
            [
                "",
                "## Section explanations",
                "",
            ]
        )
        for result in results:
            if result.file == entry.file:
                steps.extend([result.markdown, ""])
        outputs[source] = "\n".join(steps).rstrip() + "\n"

    return outputs


def append_guides_to_overview(
    overview: str, outputs: dict[str, str], repo_name: str
) -> str:
    guides = sorted(path for path in outputs if path.startswith("guides/"))
    diagrams = sorted(path for path in outputs if path.startswith("diagrams/"))
    if not guides and not diagrams:
        return overview
    lines = ["", "## Guided tours and diagrams", ""]
    for path in guides:
        title = path.split("/", 1)[1].removesuffix(".md").replace("-", " ")
        lines.append(f"- [Tour: {title}]({rel_link('overview.md', path)})")
    for path in diagrams:
        title = path.split("/", 1)[1].removesuffix(".md").replace("-", " ")
        lines.append(f"- [Diagram: {title}]({rel_link('overview.md', path)})")
    lines.append("")
    return overview.rstrip() + "\n" + "\n".join(lines)


def build_search_index(outputs: dict[str, str], repo_name: str) -> str:
    entries: list[dict[str, object]] = []
    for path in sorted(outputs):
        if not path.endswith(".md"):
            continue
        lines = outputs[path].splitlines()
        title = next(
            (line[2:].strip() for line in lines if line.startswith("# ")),
            path,
        )
        headings = [
            line.lstrip("#").strip()
            for line in lines
            if re.match(r"^#{2,4} ", line)
        ][:12]
        snippet = next(
            (
                line.strip()
                for line in lines[1:]
                if line.strip()
                and not line.startswith("#")
                and not line.startswith("```")
                and not line.startswith("|")
            ),
            "",
        )[:240]
        entries.append(
            {"title": title, "path": path, "headings": headings, "snippet": snippet}
        )
    return json.dumps(
        {"repo": repo_name, "count": len(entries), "entries": entries},
        indent=2,
        ensure_ascii=False,
    )
