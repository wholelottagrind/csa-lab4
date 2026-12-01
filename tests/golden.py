"""Collect the artifacts in one golden and select representative trace lines."""

import json
import re
import tomllib
from difflib import unified_diff

from support import Execution, Mode, EXAMPLES, MODES, ROOT, example, run

Golden = dict[str, str | dict[str, str]]

# Keep every matching event so an extra write, interrupt or output changes the golden.
PIPELINE_IRQ_IO = r"arrival=|accept IRQ| in\[| out=|EX=@\S+ (IRET|HALT) "
EVENTS = {
    ("hello", "sequential"): r" out=|EX @\S+ HALT ",
    ("hello", "pipeline"): r" out=|flush=halt",
    ("hello_user_name", "pipeline"): r"arrival=|accept IRQ| in\[|EX=@\S+ (IRET|HALT) ",
    ("irq-handler", "pipeline"): PIPELINE_IRQ_IO,
    ("cat", "pipeline"): PIPELINE_IRQ_IO,
    ("glob_match", "pipeline"): r" in\[| out=|flush=halt",
    ("sort", "pipeline"): r" in\[| write8\[| out=|EX=@\S+ HALT ",
    ("add64", "pipeline"): r"STWAR bus=EX|STBAR bus=EX| out=|flush=halt",
    ("power_many", "pipeline"): r"EX=@\S+ MULF .* ACC=(1024|243) | out=|flush=halt",
    ("hello_user_name", "sequential"): r"arrival=|accept IRQ| in\[|EX .* (STBAR|STWAR|IRET|HALT) ",
    ("irq-handler", "sequential"): r"accept IRQ|in\[|out=|EX @\S+ (ADDI|CALL|RET|IRET|STF|HALT) ",
}
# Compare b with a, extend the last star, and restore both cursors.
GLOB_BACKTRACK = range(2229, 2256)


def selected_trace(name: str, mode: Mode, execution: Execution) -> str | None:
    key = name, mode
    if key not in EVENTS:
        return None
    events = re.compile(EVENTS[key])
    selected: list[str] = []
    for tick, line in enumerate(execution.ticks, start=1):
        state = line.partition("  src=")[0]
        if name == "add64" and state.endswith(" irq"):
            continue
        pipeline_fill = key == ("hello", "pipeline") and tick <= 3
        backtrack = key == ("glob_match", "pipeline") and tick in GLOB_BACKTRACK
        if pipeline_fill or backtrack or events.search(state):
            selected.append(line + "\n")
    return "".join(selected)


def capture(name: str) -> Golden:
    program = example(name)
    image = program.path.read_bytes()
    input_path = EXAMPLES / f"{name}.input"
    golden: Golden = {
        "source": (EXAMPLES / f"{name}.lab").read_text(),
        "input": input_path.read_text() if input_path.exists() else "",
        "ast": program.ast,
        "listing": program.listing,
        "binary_hex": "".join(image[i:i + 16].hex(" ") + "\n" for i in range(0, len(image), 16)),
    }
    for mode in MODES:
        execution = run(program, mode, input=input_path if input_path.exists() else None,
                        limit=100000 if name == "power_many" else 10000)
        if name in {"sort", "add64", "power_many", "glob_match"}:
            result = {"output_hex": execution.output.hex(" ")}
        else:
            result = {"output": execution.output.decode()}
        trace = selected_trace(name, mode, execution)
        if trace is not None:
            result["trace"] = trace
        golden[mode] = result
    return golden


def format_golden(golden: Golden) -> str:
    """Print a reviewable TOML snapshot for the --record command."""
    lines: list[str] = []

    def field(key: str, value: str) -> str:
        if "\n" in value and key != "output" and "'''" not in value:
            return f"{key} = '''\n{value}'''"
        return f"{key} = {json.dumps(value, ensure_ascii=False)}"

    for key, value in golden.items():
        if isinstance(value, dict):
            lines.append(f"[{key}]")
            lines.extend(field(k, v) for k, v in value.items())
        else:
            lines.append(field(key, value))
        lines.append("")
    return "\n".join(lines)


def assert_matches_golden(name: str) -> None:
    path = ROOT / "golden" / f"{name}.toml"
    expected_text = path.read_text()
    expected = tomllib.loads(expected_text)
    actual = capture(name)
    if actual != expected:
        difference = unified_diff(expected_text.splitlines(), format_golden(actual).splitlines(),
                                  fromfile=path.name, tofile="current run", lineterm="")
        raise AssertionError("\n" + "\n".join(difference))
