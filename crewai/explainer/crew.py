from __future__ import annotations

import os

LITERAL_RULES = (
    "Emit one bullet for EVERY physical line, exactly in the form: - L45: explanation. "
    "Include blank lines as: - L45: blank line."
)

BLOCKS_RULES = (
    "Group consecutive lines into logical blocks. For each block emit a heading exactly "
    "as: ### Lines 45-60, followed by a short paragraph explaining that block."
)

CHUNK_TASK_TEMPLATE = """\
Explain one code chunk for a developer who cannot see the rest of the repository.

FILE: {file}
LINES: {line_start}-{line_end}
MODE: {mode}

NUMBERED CODE:
{numbered_code}

{symbol_context}

REVISION CONTEXT:
{revision_context}

FORMATTING RULES:
{granularity_rules}
- Keep every line number exactly as shown. Never invent line numbers.
- If a name is not covered by the symbol context and you cannot infer it from the code, list it as unresolved.
- Do not claim behaviour the code does not show.
- Output ONLY the template below, with no preamble or closing remarks.

ANCHOR: {anchor}
## {file} lines {line_start}-{line_end}
Purpose: one sentence.
Notes:
SUMMARY: purpose=...; defines=...; uses=...; unresolved=...
"""

INTEGRATOR_TASK_TEMPLATE = """\
You are integrating explanations of many code chunks into one coherent view.
You see compact summaries, not source code. Use the map to understand how parts relate.

MODE: {mode}

MAP:
{correlation_map}

Output ONLY the template below, with no preamble or closing remarks.
RELATIONSHIPS:
- one relationship per line, plain text
REVISIONS:
- anchor | one concrete revision instruction
Use an anchor exactly as written in the map. Write none if there are no revisions. Only revise where the map reveals something the original chunk could not know.
"""

DIAGRAM_TASK_TEMPLATE = """\
Turn an extracted call graph into ONE Mermaid sequence diagram.

ENTRY FILE: {entry_file}

CALL GRAPH:
{call_graph}

SYMBOL CONTEXT:
{symbol_context}

KNOWN RELATIONSHIPS:
{relationships}

Rules:
- Use only names that appear in the call graph, symbol context or relationships.
- Keep at most 12 messages.
- Output ONLY a fenced code block starting with three backticks and the word mermaid,
  containing a sequenceDiagram. No prose before or after it.
"""

DATAFLOW_TASK_TEMPLATE = """\
Write a short data-flow guide from a compact symbol index and relationship notes.

SYMBOL INDEX:
{symbol_index}

RELATIONSHIPS:
{relationships}

FILES:
{files}

Output ONLY Markdown with this exact structure:
# Data flow
## Overview
one short paragraph
## Key values
- name: where it is defined and which files consume it
## Flows
1. one step of the chain per line
Use backticks around names. Do not invent files or symbols. Do not add links.
"""


def _crewai():
    from crewai import Agent, Crew, LLM, Process, Task

    return Agent, Crew, LLM, Process, Task


def create_llm(model: str):
    LLM = _crewai()[2]
    return LLM(
        model=model,
        custom_openai=True,
        base_url=os.getenv("TFG_BASE_URL", "http://browser:3456/v1").rstrip("/"),
        api_key=os.getenv("TFG_API_KEY", ""),
        temperature=0.2,
        context_window_size=8192,
    )


def build_chunk_crew(llm, max_sec: int):
    Agent, Crew, _LLM, Process, Task = _crewai()
    analyst = Agent(
        role="Code Analyst",
        goal="Explain one numbered code chunk precisely, using only what the chunk and symbol context show.",
        backstory=(
            "You are a patient code reader. You never lose line numbers, never guess "
            "about unseen code, and always follow the requested output template."
        ),
        llm=llm,
        allow_delegation=False,
        max_iter=3,
        max_execution_time=max_sec,
        verbose=False,
    )
    task = Task(
        description=CHUNK_TASK_TEMPLATE,
        expected_output="The exact Markdown template with an anchor line and a SUMMARY line.",
        agent=analyst,
    )
    return Crew(
        agents=[analyst],
        tasks=[task],
        process=Process.sequential,
        verbose=False,
    )


def build_integrator_crew(llm, max_sec: int):
    Agent, Crew, _LLM, Process, Task = _crewai()
    integrator = Agent(
        role="Integration Analyst",
        goal="Find cross-file relationships and identify explanations that need revision.",
        backstory=(
            "You see the whole repository only as compact summaries. You are conservative "
            "and only request revisions where the global view changes an earlier explanation."
        ),
        llm=llm,
        allow_delegation=False,
        max_iter=3,
        max_execution_time=max_sec,
        verbose=False,
    )
    task = Task(
        description=INTEGRATOR_TASK_TEMPLATE,
        expected_output="The exact RELATIONSHIPS and REVISIONS template.",
        agent=integrator,
    )
    return Crew(
        agents=[integrator],
        tasks=[task],
        process=Process.sequential,
        verbose=False,
    )


def build_diagram_crew(llm, max_sec: int):
    Agent, Crew, _LLM, Process, Task = _crewai()
    designer = Agent(
        role="Diagram Designer",
        goal="Turn a verified call graph into a concise Mermaid sequence diagram.",
        backstory=(
            "You draw diagrams only from the facts in the supplied call graph and never "
            "invent participants or calls."
        ),
        llm=llm,
        allow_delegation=False,
        max_iter=2,
        max_execution_time=max_sec,
        verbose=False,
    )
    task = Task(
        description=DIAGRAM_TASK_TEMPLATE,
        expected_output="One fenced Mermaid sequenceDiagram block.",
        agent=designer,
    )
    return Crew(
        agents=[designer],
        tasks=[task],
        process=Process.sequential,
        verbose=False,
    )


def build_dataflow_crew(llm, max_sec: int):
    Agent, Crew, _LLM, Process, Task = _crewai()
    explainer = Agent(
        role="Data Flow Writer",
        goal="Explain where values come from and how they move between files.",
        backstory=(
            "You write short, precise guides from a symbol index and never guess about "
            "code you cannot see."
        ),
        llm=llm,
        allow_delegation=False,
        max_iter=2,
        max_execution_time=max_sec,
        verbose=False,
    )
    task = Task(
        description=DATAFLOW_TASK_TEMPLATE,
        expected_output="The exact Data flow Markdown structure.",
        agent=explainer,
    )
    return Crew(
        agents=[explainer],
        tasks=[task],
        process=Process.sequential,
        verbose=False,
    )
