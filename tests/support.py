"""Build and drive the two Kotlin CLIs in an isolated temporary directory."""

from __future__ import annotations

import atexit
import os
import re
import subprocess
import textwrap
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache, cached_property, wraps
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory, mkdtemp
from typing import Literal, ParamSpec, TypedDict, TypeVar, Unpack, cast, overload
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"

Mode = Literal["sequential", "pipeline"]
MemorySize = int | str | None
Schedule = list[tuple[int, int]]
Case = TypeVar("Case", bound=TestCase)
Params = ParamSpec("Params")
Result = TypeVar("Result")

MODES: tuple[Mode, Mode] = ("sequential", "pipeline")


def memoize(function: Callable[Params, Result]) -> Callable[Params, Result]:
    # functools.cache preserves the call signature, but its stub only tracks the result.
    return cast(Callable[Params, Result], cache(function))


@memoize
def workspace() -> Path:
    directory = TemporaryDirectory(prefix="lab4-")
    atexit.register(directory.cleanup)
    return Path(directory.name)


@memoize
def java_environment() -> dict[str, str]:
    env = os.environ.copy()
    if "JAVA_HOME" not in env and Path("/usr/libexec/java_home").is_file():
        env["JAVA_HOME"] = subprocess.check_output(
            ["/usr/libexec/java_home", "-v", "17"], text=True
        ).strip()
    return env


@memoize
def build_jar() -> Path:
    jar = workspace() / "lab4.jar"
    subprocess.run(
        ["kotlinc", *sorted((ROOT / "src").glob("*.kt")), "-Werror",
         "-jvm-target", "17", "-include-runtime", "-d", jar],
        env=java_environment(), check=True,
    )
    return jar


def invoke(main: str, *args: str | Path, error: str | None = None) -> subprocess.CompletedProcess[bytes]:
    env = java_environment()
    java = Path(env["JAVA_HOME"]) / "bin/java" if env.get("JAVA_HOME") else "java"
    result = subprocess.run(
        [java, "-cp", build_jar(), main, *args], capture_output=True, env=env
    )
    if error is None and result.returncode:
        raise AssertionError(result.stderr.decode()[-4000:])
    if error is not None and (result.returncode == 0 or error not in result.stderr.decode()):
        raise AssertionError(f"Expected failure containing {error!r}, got exit "
                             f"{result.returncode}:\n{result.stderr.decode()[-4000:]}")
    return result


@dataclass(frozen=True)
class Program:
    path: Path
    memory_size: int | str | None = None

    @property
    def size(self) -> int:
        return self.path.stat().st_size

    @property
    def ast(self) -> str:
        return self.path.with_suffix(".bin.ast").read_text()

    @property
    def listing(self) -> str:
        return self.path.with_suffix(".bin.lst").read_text()


def memory_option(size: MemorySize) -> list[str]:
    return [] if size is None else [f"--memory-size={size}"]


@memoize
def compile_file(source: Path, memory_size: MemorySize = None) -> Program:
    directory = Path(mkdtemp(dir=workspace(), prefix="program-"))
    path = directory / "program.bin"
    invoke("CompilerKt", source, path, *memory_option(memory_size))
    return Program(path, memory_size)


def example(name: str, memory_size: MemorySize = None) -> Program:
    return compile_file(EXAMPLES / f"{name}.lab", memory_size)


def example_input(name: str) -> Path:
    return EXAMPLES / f"{name}.input"


@overload
def compile_source(source: str, memory_size: MemorySize = None) -> Program: ...


@overload
def compile_source(source: str, memory_size: MemorySize = None, *, error: str) -> None: ...


@memoize
def compile_source(source: str, memory_size: MemorySize = None, *, error: str | None = None) -> Program | None:
    with NamedTemporaryFile(dir=workspace(), suffix=".lab", mode="w", delete=False) as file:
        file.write(textwrap.dedent(source).strip() + "\n")
    if error is not None:
        invoke("CompilerKt", file.name, workspace() / "invalid.bin",
               *memory_option(memory_size), error=error)
        return
    return compile_file(Path(file.name), memory_size)


def both_modes(test: Callable[[Case, Mode], None]) -> Callable[[Case], None]:
    @wraps(test)
    def run_each(self: Case) -> None:
        for mode in MODES:
            with self.subTest(mode=mode):
                test(self, mode)
    return run_each


def arrivals(data: bytes, *, every: int, first: int = 1) -> Schedule:
    return [(first + i * every, byte) for i, byte in enumerate(data)]


def words(*values: int) -> bytes:
    return b"".join((value & 0xffffffff).to_bytes(4, "little") for value in values)


def power_input(pairs: Sequence[tuple[int, int]], *, count: int | None = None) -> Schedule:
    data = words(len(pairs) if count is None else count)
    for base, exponent in pairs:
        data += words(base, exponent)
    return arrivals(data, every=250)


def double_word(value: int) -> bytes:
    return value.to_bytes(8, "little")


# Opcodes used in hand-written machine fixtures, including a deliberate decode fault.
OPCODES = {
    "HALT": 0x00, "LDI": 0x01, "LDW": 0x02, "LDB": 0x03, "ST": 0x04,
    "LDF": 0x05, "ADDI": 0x07, "JMP": 0x0b, "JZ": 0x0c, "CALL": 0x0d,
    "RET": 0x0e, "ADJSP": 0x0f, "IRET": 0x10, "SETAR": 0x11,
    "STBAR": 0x12, "STWAR": 0x13, "INVALID": 0xff,
}


def machine_code(*instructions: str, vector: int = 0, sections: Mapping[int, Sequence[str]] | None = None) -> bytes:
    image = bytearray(words(vector))
    for address, block in [(4, instructions), *(sections or {}).items()]:
        image.extend(bytes(max(0, address - len(image))))
        for instruction in block:
            mnemonic, _, operand = instruction.partition(" ")
            word = OPCODES[mnemonic] << 24 | (int(operand or "0", 0) & 0xffffff)
            image[address:address + 4] = words(word)
            address += 4
    return bytes(image)


def irq_example() -> bytes:
    data = bytearray()
    for line in (EXAMPLES / "irq.hex").read_text().splitlines():
        address, low, high, *_ = line.split()
        assert int(address.rstrip(":"), 16) == len(data)
        data.extend(bytes.fromhex(low + high))
    return bytes(data)


class CycleState(TypedDict, total=False):
    fetch: str
    decode: str
    execute: str
    bus: str
    flush: str | None
    pc: str
    acc: int
    ar: str
    sp: str


@dataclass
class Execution:
    output: bytes
    log: str

    @cached_property
    def ticks(self) -> list[str]:
        return [line for line in self.log.splitlines() if line.lstrip()[:1].isdigit()]

    def at(self, tick: int, *events: str, **state: Unpack[CycleState]) -> None:
        line = self.ticks[tick - 1]
        if int(line.split()[0]) != tick or not matches_cycle(line, events, state):
            raise AssertionError(f"Expected {state} {events} on tick {tick}:\n{line}")

    def contains(self, *events: str, **state: Unpack[CycleState]) -> None:
        if not any(matches_cycle(line, events, state) for line in self.ticks):
            raise AssertionError(f"Missing trace line with {state} {events}")

    def instruction_count(self, mnemonic: str) -> int:
        return len(re.findall(rf"\bEX[ =]@\S+ {mnemonic}\b", self.log))

    def word_store_addresses(self, *, in_handler: bool = False) -> list[int]:
        addresses: list[int] = []
        for line in self.ticks:
            if in_handler and "irq" not in line.split():
                continue
            if re.search(r"EX[ =]@\S+ STWAR ", line):
                address = re.search(r"write32\[(0x[0-9a-f]+)\]", line)
                if address:
                    addresses.append(int(address[1], 16))
        return addresses


TRACE_FIELDS = {
    "fetch": "IF", "decode": "ID", "execute": "EX", "bus": "bus", "flush": "flush",
    "pc": "PC", "acc": "ACC", "ar": "AR", "sp": "SP",
}


def matches_cycle(line: str, events: Sequence[str], state: CycleState) -> bool:
    # The two modes print an executing instruction as "EX @..." or "EX=@...".
    line = re.sub(r"\b(IF|ID|EX) @", r"\1=@", " ".join(line.split()))
    line = f" {line} "
    for field, value in state.items():
        prefix = TRACE_FIELDS[field] + "="
        if value is None:
            if " " + prefix in line:
                return False
            continue
        if field in ("fetch", "decode", "execute") and str(value).startswith("0x"):
            value = "@" + str(value)
        if f" {prefix}{value} " not in line:
            return False
    return all(f" {event} " in line for event in events)


def run(
        program: Program | bytes,
        mode: Mode | None = "pipeline",
        *,
        input: Path | Schedule | None = None,
        memory_size: MemorySize = None,
        limit: int | None = None,
        pause_at: int | None = None,
        stats: bool = False,
        options: Sequence[str] = (),
        error: str | None = None
) -> Execution:
    if isinstance(program, bytes):
        path = workspace() / "machine.bin"
        path.write_bytes(program)
    else:
        path = program.path
        if memory_size is None:
            memory_size = program.memory_size

    args = list(options)
    if mode is not None:
        args.append(f"--mode={mode}")
    args.extend(memory_option(memory_size))
    if input is not None:
        if not isinstance(input, Path):
            path_input = workspace() / "schedule.input"
            path_input.write_text("".join(f"{tick} {byte}\n" for tick, byte in input))
        else:
            path_input = input
        args.append(f"--input={path_input}")
    if stats:
        args.append("--stats")
    if pause_at is not None or limit is not None:
        args.append(str(pause_at if pause_at is not None else limit))

    result = invoke("MachineKt", path, *args, error=error)
    execution = Execution(result.stdout, result.stderr.decode())
    if error is not None:
        return execution
    if pause_at is None:
        if execution.instruction_count("HALT") != 1:
            raise AssertionError(f"Expected HALT:\n{execution.log[-1000:]}")
    else:
        pause_message = f"Paused after {pause_at} ticks"
        if pause_message not in execution.log.splitlines() or len(execution.ticks) != pause_at:
            raise AssertionError(f"Expected pause at tick {pause_at}:\n{execution.log[-1000:]}")
        if pause_at:
            execution.at(pause_at)
    return execution
