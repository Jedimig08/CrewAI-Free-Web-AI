from __future__ import annotations

import ast
import re
from dataclasses import dataclass

from explainer.repo import FileInfo, _entry_score
from explainer.symbols import SymbolIndex

MAX_EDGES = 300
MAX_ENTRY_POINTS = 3
MAX_PARTICIPANTS = 10

JS_FUNCTION = re.compile(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(")
JS_CALL = re.compile(r"\b([A-Za-z_$][\w$]*)\s*\(")
JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "function", "new"}


@dataclass(frozen=True)
class CallEdge:
    caller_file: str
    caller_name: str
    callee_name: str
    callee_file: str | None
    line: int


@dataclass(frozen=True)
class EntryPoint:
    file: str
    score: int


def entry_points(files: list[FileInfo], limit: int = MAX_ENTRY_POINTS) -> list[EntryPoint]:
    scored = sorted(files, key=lambda item: (-_entry_score(item), item.path))
    found = [EntryPoint(item.path, _entry_score(item)) for item in scored if _entry_score(item) > 0]
    if not found:
        found = [EntryPoint(item.path, 0) for item in scored]
    return found[:limit]


def build_call_graph(
    files: list[FileInfo], index: SymbolIndex, max_edges: int = MAX_EDGES
) -> list[CallEdge]:
    edges: list[CallEdge] = []
    for item in files:
        if item.path.endswith(".py"):
            edges.extend(_python_calls(item, index))
        else:
            edges.extend(_javascript_calls(item, index))
        if len(edges) >= max_edges:
            break
    return edges[:max_edges]


def _call_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _python_calls(item: FileInfo, index: SymbolIndex) -> list[CallEdge]:
    try:
        tree = ast.parse(item.text)
    except SyntaxError:
        return []

    edges: list[CallEdge] = []

    def collect(nodes: list[ast.stmt], caller: str) -> None:
        module = ast.Module(body=nodes, type_ignores=[])
        for node in ast.walk(module):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node.func)
            if not name:
                continue
            symbol = index.lookup(name)
            edges.append(
                CallEdge(
                    caller_file=item.path,
                    caller_name=caller,
                    callee_name=name,
                    callee_file=symbol.file if symbol else None,
                    line=node.lineno,
                )
            )

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            collect(node.body, node.name)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    collect(child.body, f"{node.name}.{child.name}")
    collect(tree.body, "<module>")
    return edges


def _javascript_calls(item: FileInfo, index: SymbolIndex) -> list[CallEdge]:
    edges: list[CallEdge] = []
    caller = "<module>"
    for number, line in enumerate(item.text.splitlines(), start=1):
        function = JS_FUNCTION.search(line)
        if function:
            caller = function.group(1)
        for match in JS_CALL.finditer(line):
            name = match.group(1)
            if name in JS_KEYWORDS or name == caller:
                continue
            symbol = index.lookup(name)
            edges.append(
                CallEdge(
                    caller_file=item.path,
                    caller_name=caller,
                    callee_name=name,
                    callee_file=symbol.file if symbol else None,
                    line=number,
                )
            )
    return edges


def mermaid_id(name: str) -> str:
    value = re.sub(r"\W", "_", name).strip("_") or "fn"
    if value[0].isdigit():
        value = "n" + value
    return value


def render_fallback_sequence(edges: list[CallEdge], entry_file: str) -> str:
    relevant = [edge for edge in edges if edge.caller_file == entry_file or edge.callee_file == entry_file]
    selected = relevant[:MAX_PARTICIPANTS]
    if not selected:
        selected = edges[:MAX_PARTICIPANTS]

    participants: list[str] = []
    for edge in selected:
        for name in (edge.caller_name, edge.callee_name):
            if name not in participants:
                participants.append(name)
        if len(participants) >= MAX_PARTICIPANTS:
            break

    lines = ["```mermaid", "sequenceDiagram"]
    lines.extend(f"    participant {mermaid_id(name)} as {name}" for name in participants)
    for edge in selected:
        if edge.caller_name in participants and edge.callee_name in participants:
            lines.append(
                f"    {mermaid_id(edge.caller_name)}->>{mermaid_id(edge.callee_name)}: {edge.callee_name}"
            )
    lines.append("```")
    return "\n".join(lines)
