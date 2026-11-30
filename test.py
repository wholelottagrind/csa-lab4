"""Run every example in both modes and compare the result with its golden TOML.

python3 test.py                 check all goldens
python3 test.py --record NAME   print the current result for golden/NAME.toml
"""

import atexit
import json
import os
import re
import subprocess
import sys
import tomllib
from difflib import unified_diff
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples"
GOLDEN = ROOT / "golden"

Mode = Literal["sequential", "pipeline"]
MODES: tuple[Mode, ...] = ("sequential", "pipeline")
Golden = dict[str, str | dict[str, str]]

_build = TemporaryDirectory(prefix="lab4-")
atexit.register(_build.cleanup)
BUILD = Path(_build.name)

ENV = os.environ.copy()
if "JAVA_HOME" not in ENV and Path("/usr/libexec/java_home").is_file():
    ENV["JAVA_HOME"] = subprocess.check_output(["/usr/libexec/java_home", "-v", "17"], text=True).strip()
JAVA = str(Path(ENV["JAVA_HOME"]) / "bin/java") if "JAVA_HOME" in ENV else "java"

PIPELINE_IRQ_IO = r"arrival=|accept IRQ| in\[| out=|EX=@\S+ (IRET|HALT) "
EVENTS = {
    ("hello", "sequential"): r" out=|EX @\S+ HALT ",
    ("hello", "pipeline"): r" out=|flush=halt",
    ("hello_user_name", "pipeline"): r"arrival=|accept IRQ| in\[|EX=@\S+ (IRET|HALT) ",
    ("irq-handler", "pipeline"): PIPELINE_IRQ_IO,
    ("cat", "pipeline"): PIPELINE_IRQ_IO,
    ("glob_match", "pipeline"): r" in\[| out=|flush=halt",
    ("sort", "pipeline"): r" in\[| write8\[| out=|EX=@\S+ HALT ",
    ("add64", "pipeline"): r"^(?!.* irq$).*(STWAR bus=EX|STBAR bus=EX| out=|flush=halt)",
    ("power_many", "pipeline"): r"EX=@\S+ MULF .* ACC=(1024|243) | out=|flush=halt",
    ("hello_user_name", "sequential"): r"arrival=|accept IRQ| in\[|EX .* (STBAR|STWAR|IRET|HALT) ",
    ("irq-handler", "sequential"): r"accept IRQ|in\[|out=|EX @\S+ (ADDI|CALL|RET|IRET|STF|HALT) ",
}


class Failure(Exception):
    pass


@cache
def jar() -> Path:
    path = BUILD / "lab4.jar"
    sources = (ROOT / "src").glob("*.kt")
    subprocess.run(["kotlinc", *sources, "-Werror", "-jvm-target", "17", "-include-runtime", "-d", path],
                   env=ENV, check=True)
    return path


def java(main: str, *args: str | Path) -> subprocess.CompletedProcess[bytes]:
    result = subprocess.run([JAVA, "-cp", jar(), main, *args], capture_output=True, env=ENV)
    if result.returncode:
        raise Failure(result.stderr.decode()[-4000:])
    return result


def run(name: str, image: Path, mode: Mode, input_path: Path | None) -> dict[str, str]:
    limit = 100000 if name == "power_many" else 10000
    args = [f"--mode={mode}", str(limit)]
    if input_path is not None:
        args.append(f"--input={input_path}")
    result = java("MachineKt", image, *args)
    log = result.stderr.decode()
    if not re.search(r"\bEX[ =]@\S+ HALT\b", log):
        raise Failure(f"{mode}: expected HALT\n{log[-1000:]}")

    if name in {"sort", "add64", "power_many", "glob_match"}:
        outcome = {"output_hex": result.stdout.hex(" ")}
    else:
        outcome = {"output": result.stdout.decode()}
    if (name, mode) in EVENTS:
        events = re.compile(EVENTS[name, mode])
        ticks = [line for line in log.splitlines() if line.lstrip()[:1].isdigit()]
        outcome["trace"] = "".join(line + "\n" for line in ticks if events.search(line.partition("  src=")[0]))
    return outcome


def capture(name: str) -> Golden:
    source = EXAMPLES / f"{name}.lab"
    input_path = EXAMPLES / f"{name}.input"
    has_input = input_path.exists()
    image_path = BUILD / f"{name}.bin"
    java("CompilerKt", source, image_path)
    image = image_path.read_bytes()
    golden: Golden = {
        "source": source.read_text(),
        "input": input_path.read_text() if has_input else "",
        "ast": (BUILD / f"{name}.bin.ast").read_text(),
        "listing": (BUILD / f"{name}.bin.lst").read_text(),
        "binary_hex": "".join(image[i:i + 16].hex(" ") + "\n" for i in range(0, len(image), 16)),
    }
    for mode in MODES:
        golden[mode] = run(name, image_path, mode, input_path if has_input else None)
    return golden


def format_golden(golden: Golden) -> str:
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


def check(name: str) -> None:
    path = GOLDEN / f"{name}.toml"
    expected_text = path.read_text()
    actual = capture(name)
    if actual != tomllib.loads(expected_text):
        difference = unified_diff(expected_text.splitlines(), format_golden(actual).splitlines(),
                                  fromfile=path.name, tofile="current run", lineterm="")
        raise Failure("\n".join(difference))


def main() -> int:
    if sys.argv[1:2] == ["--record"] and len(sys.argv) == 3:
        print(format_golden(capture(sys.argv[2])), end="")
        return 0
    if len(sys.argv) > 1:
        print(__doc__, file=sys.stderr)
        return 2

    failed = 0
    for name in sorted(path.stem for path in GOLDEN.glob("*.toml")):
        try:
            check(name)
            print(f"ok    {name}")
        except Failure as failure:
            failed += 1
            print(f"FAIL  {name}\n{failure}")
    print(f"{failed} of the goldens failed" if failed else "all goldens passed")
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())
