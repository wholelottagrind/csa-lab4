"""Collect the artifacts in one golden and select representative trace lines."""

import json
import re
import tomllib
from difflib import unified_diff

from support import Execution, Mode, EXAMPLES, MODES, ROOT, example, run

Golden = dict[str, str | dict[str, str]]

# Keep every matching event so an extra write, interrupt or output changes the golden.
EVENTS = {
    ("cat", "pipeline"): r"arrival=|accept IRQ| in\[| out=|EX=@\S+ (IRET|HALT) ",
    ("sort", "pipeline"): r" in\[| write8\[| out=|EX=@\S+ HALT ",
    ("add64", "pipeline"): r"STWAR bus=EX|STBAR bus=EX| out=|flush=halt",
    ("power_many", "pipeline"): r"EX=@\S+ MULF .* ACC=(1024|243) | out=|flush=halt",
    ("hello_user_name", "sequential"): r"arrival=|accept IRQ| in\[|EX .* (STBAR|STWAR|IRET|HALT) ",
    ("irq-handler", "sequential"): r"accept IRQ|in\[|out=|EX @\S+ (ADDI|CALL|RET|IRET|STF|HALT) ",
}
TICKS = {
    ("hello", "sequential"): [*range(1, 13), *range(43, 49), *range(547, 556)],
    ("hello", "pipeline"): [1, 2, 3, 28, 29, 30, 325],
    ("hello_user_name", "pipeline"): [999, 1000, 1004, 1066, 2425],
    ("irq-handler", "pipeline"): [10, 11, 30, 37, 41],
}


def selected_trace(name: str, mode: Mode, execution: Execution) -> str | None:
    key = name, mode
    if key in TICKS:
        lines = execution.ticks
        return "".join(lines[tick - 1] + "\n" for tick in TICKS[key])
    if key in EVENTS:
        pattern = re.compile(EVENTS[key])
        return "".join(line + "\n" for line in execution.ticks if pattern.search(line)
                       and not (name == "add64" and line.endswith(" irq")))
    return None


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
        if name in {"sort", "add64", "power_many"}:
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
