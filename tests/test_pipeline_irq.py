import unittest

from support import machine_code, run


# The handler echoes input through AR. Main also needs AR to print '!'.
BRANCH_AND_STORE = machine_code(
    "JZ 0x40", "INVALID", vector=0x0c,
    sections={
        0x0c: ["LDI 0xfff0", "SETAR", "LDB", "ST 0xfff4", "IRET"],
        0x40: ["LDI 0xfff4", "SETAR", "LDI 33", "STWAR", "HALT"],
    },
)


class PipelineInterrupts(unittest.TestCase):
    def test_interrupt_before_branch_execution_resumes_at_the_branch(self) -> None:
        for tick in [1, 2]:
            with self.subTest(arrival=tick):
                result = run(BRANCH_AND_STORE, input=[(tick, 65)])
                result.at(tick, "read32[0x0000]", "accept IRQ return=0x0004", fetch="blocked(CU:irq)",
                          execute="-", bus="IRQ", pc="0x000c")
                result.at(tick + 9, execute="0x001c IRET", pc="0x0004")
                result.at(tick + 12, execute="0x0004 JZ 0x0040", pc="0x0040")
                self.assertEqual(result.output, b"A!")

    def test_interrupt_on_taken_branch_resumes_at_its_target(self) -> None:
        result = run(BRANCH_AND_STORE, input=[(3, 65)])
        result.at(3, fetch="blocked(CU:irq)", decode="0x0008 fault", execute="0x0004 JZ 0x0040",
                  bus="-", flush="irq", pc="0x0040")
        result.at(4, "read32[0x0000]", "accept IRQ return=0x0040", decode="-", execute="-", bus="IRQ")
        result.at(16, execute="0x0040 LDI 65524")
        self.assertEqual(result.output, b"A!")

    def test_handler_preserves_ar_and_the_store_retires_once(self) -> None:
        for tick, resume, next_instruction, output in [
            (7, "0x0048", "LDI 33", b"A!"),
            (8, "0x004c", "STWAR", b"A!"),
            (9, "0x0050", "HALT", b"!A"),
        ]:
            with self.subTest(arrival=tick):
                result = run(BRANCH_AND_STORE, input=[(tick, 65)])
                result.at(tick + 1, f"accept IRQ return={resume}", bus="IRQ")
                result.at(tick + 13, execute=f"{resume} {next_instruction}")
                if tick == 9:
                    result.at(9, "out=0x21", execute="0x004c STWAR", bus="EX", flush="irq")
                self.assertEqual(result.log.count(" out=0x21 "), 1)
                self.assertEqual(result.output, output)

    def test_halt_wins_over_an_arrival_on_the_same_tick(self) -> None:
        result = run(BRANCH_AND_STORE, input=[(10, 65)])
        result.at(10, "arrival=0x41", execute="0x0050 HALT", flush="halt")
        self.assertEqual(result.output, b"!")

    def test_arrival_on_handler_read_is_dropped_only_if_fifo_was_full(self) -> None:
        for schedule, event in [
            ([(8, 65), (14, 66)], "arrival=0x42"),
            ([(8, 65), (8, 66), (14, 67)], "overrun=0x43"),
        ]:
            with self.subTest(schedule=schedule):
                result = run(BRANCH_AND_STORE, input=schedule)
                result.at(14, "in[0xfff0]=0x41", event, "irq", execute="0x0014 LDB", bus="EX")
                result.at(18, execute="0x001c IRET", flush="irq", pc="0x004c", acc=33)
                result.at(19, "accept IRQ return=0x004c", decode="-", execute="-", bus="IRQ")
                result.at(31, "out=0x21", execute="0x004c STWAR", bus="EX")
                self.assertEqual(result.log.count("accept IRQ"), 2)
                self.assertEqual(result.output, b"AB!")

    def test_main_reads_the_first_arrival_and_only_a_remaining_byte_requests_irq(self) -> None:
        program = machine_code("LDI 0xfff0", "LDW", "ST 0xfff4", "HALT", vector=0x14,
                               sections={0x14: ["LDI 0xfff0", "LDB", "ST 0xfff4", "IRET"]})
        one_byte = run(program, input=[(4, 65)])
        one_byte.at(4, "in[0xfff0]=0x41", "arrival=0x41", fetch="wait", execute="0x0008 LDW", bus="EX", flush=None)
        self.assertEqual(one_byte.output, b"A")

        two_bytes = run(program, input=[(4, 65), (4, 66)])
        two_bytes.at(4, "in[0xfff0]=0x41", "arrival=0x41 arrival=0x42", execute="0x0008 LDW", bus="EX",
                     flush="irq")
        two_bytes.at(5, "accept IRQ return=0x000c", bus="IRQ")
        self.assertEqual(two_bytes.output, b"BA")

    def test_jump_from_last_word_discards_speculative_fetch_outside_ram(self) -> None:
        program = machine_code("HALT", vector=0x3c, sections={
            0x10: ["LDI 0x40", "LDB", "ST 0x44", "IRET"], 0x3c: ["JMP 0x10"],
        })
        result = run(program, memory_size=64, input=[(1, 65)])
        result.at(3, fetch="0x40", decode="0x3c JMP 0x10", execute="-", bus="IF", pc="0x44")
        result.at(4, decode="0x40 fault", execute="0x3c JMP 0x10", flush="redirect")
        result.at(8, "in[0x40]=0x41", execute="0x14 LDB", bus="EX")
        self.assertEqual(result.output, b"A")

    def test_jump_to_input_port_faults_on_fetch(self) -> None:
        program = machine_code("HALT", vector=0x3c, sections={0x3c: ["JMP 0x40"]})
        run(program, memory_size=64, input=[(1, 65)], error="Instruction at 0x40: Invalid word address: 0x40")

    def test_irq_retries_a_faulting_fetch_after_iret(self) -> None:
        program = machine_code("JMP 0x40", vector=0x10,
                               sections={0x10: ["LDI 0x40", "LDB", "ST 0x44", "IRET"]})
        result = run(program, memory_size=64, input=[(5, 65)],
                     error="Instruction at 0x40: Invalid word address: 0x40")
        result.at(4, fetch="0x40", decode="-", execute="-", bus="IF", pc="0x44")
        result.at(5, "accept IRQ return=0x40", decode="0x40 fault", execute="-", bus="IRQ")
        result.contains("in[0x40]=0x41", execute="0x14 LDB", bus="EX")
        result.contains(execute="0x1c IRET", flush="redirect", pc="0x40")

    def test_zero_irq_vector_is_invalid_even_before_first_fetch(self) -> None:
        run(machine_code("HALT"), input=[(1, 65)], error="Invalid input IRQ vector: 0x0000")
