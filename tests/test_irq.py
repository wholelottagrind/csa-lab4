import unittest

from support import Mode, both_modes, compile_source, example, example_input, irq_example, machine_code, run


class InputInterrupts(unittest.TestCase):
    def test_sequential_irq_waits_for_the_jump_to_finish(self) -> None:
        result = run(irq_example(), "sequential", input=example_input("irq"))
        result.at(5, "arrival=0x41", decode="0x0008")
        result.at(6, execute="0x0008 JMP 0x0010", pc="0x0010", acc=33)
        result.at(7, "IRQ @0x0010 accept IRQ", "irq read32[0x0000]", pc="0x0018", acc=33)
        result.at(13, "irq in[0xfff0]=0x41", execute="0x001c LDB", acc=65)
        result.at(19, "irq", execute="0x0024 IRET", pc="0x0010", acc=33, ar="0x0000", sp="0xfff0")
        result.at(22, "out=0x21", execute="0x0010 ST")
        result.at(25, execute="0x0014 HALT")
        self.assertEqual(result.output, b"A!")

    def test_pipeline_irq_resumes_at_the_jump_target(self) -> None:
        result = run(irq_example(), "pipeline", input=example_input("irq"))
        result.at(4, execute="0x0008 JMP 0x0010", pc="0x0010")
        result.at(5, "arrival=0x41 accept IRQ return=0x0010", bus="IRQ")
        result.at(13, execute="0x0024 IRET", pc="0x0010", acc=33)
        result.at(16, "out=0x21", execute="0x0010 ST")
        result.at(17, execute="0x0014 HALT")
        self.assertEqual(result.output, b"A!")

    @both_modes
    def test_full_fifo_drops_the_third_byte(self, mode: Mode) -> None:
        burst, next_irq = (10, 20) if mode == "sequential" else (9, 14)
        result = run(irq_example(), mode, input=[(5, 65), (burst, 66), (burst, 67)])
        result.at(burst, "arrival=0x42 overrun=0x43 irq")
        result.at(next_irq, "accept IRQ")
        self.assertEqual(result.log.count("accept IRQ"), 2)
        self.assertEqual(result.output, b"AB!")

    @both_modes
    def test_output_order_depends_on_when_the_store_retires(self, mode: Mode) -> None:
        cases = {
            "sequential": [(7, b"A!"), (8, b"!A"), (9, b"!A")],
            "pipeline": [(5, b"A!"), (6, b"A!"), (7, b"!A")],
        }
        for tick, expected in cases[mode]:
            with self.subTest(tick=tick):
                self.assertEqual(run(irq_example(), mode, input=[(tick, 65)]).output, expected)

    @both_modes
    def test_word_load_reads_one_byte_from_the_relocated_input_port(self, mode: Mode) -> None:
        program = machine_code("LDI 33", "JMP 0x10", "ST 0x1004", "ST 0x1004", "HALT",
                               vector=0x18, sections={0x18: ["LDI 0x1000", "LDW", "ST 0x1004", "IRET"]})
        result = run(program, mode, memory_size=4096, input=example_input("irq"))
        result.contains("LDW", "in[0x1000]=0x41")
        self.assertEqual(result.output, b"A!")

    @both_modes
    def test_program_without_a_handler_rejects_an_irq(self, mode: Mode) -> None:
        run(example("hello"), mode, input=example_input("irq"), error="Invalid input IRQ vector")

    @both_modes
    def test_invalid_input_schedules_are_rejected(self, mode: Mode) -> None:
        run(irq_example(), mode, input=[(5, 65), (3, 66)], error="Input ticks must be nondecreasing")
        run(irq_example(), mode, input=[(5, 256)], error="expected a positive tick and a byte")

    @both_modes
    def test_iret_outside_a_handler_is_invalid(self, mode: Mode) -> None:
        run(machine_code("IRET"), mode, error="IRET outside an interrupt handler")

    @both_modes
    def test_store_to_irq_vector_is_invalid(self, mode: Mode) -> None:
        run(machine_code("ST 0"), mode, error="Input IRQ vector is read-only")


class CompiledHandler(unittest.TestCase):
    @both_modes
    def test_second_byte_arrives_during_a_procedure_call_in_the_handler(self, mode: Mode) -> None:
        first, second = (10, 37) if mode == "sequential" else (5, 20)
        result = run(example("irq-handler"), mode, input=[(first, 0), (second, 255)])
        self.assertEqual(result.output, b"\x00\xff!")
        self.assertEqual(result.instruction_count("IRET"), 2)

    @both_modes
    def test_compiler_uses_the_configured_port_addresses(self, mode: Mode) -> None:
        for size in [257, 4096, 0x800000]:
            with self.subTest(ram=size):
                result = run(example("irq-handler", memory_size=size), mode, input=example_input("irq-handler"))
                self.assertEqual(result.output, b"A!" if mode == "sequential" else b"!A")
                self.assertIn(f"in[{size:#x}]=0x41", result.log)
                result.contains(f"ST {size + 4:#x}", "out=0x41")

    @both_modes
    def test_iret_restores_the_destination_selected_by_main(self, mode: Mode) -> None:
        program = compile_source("""
            buffer result[4];
            buffer scratch[4];
            @input(byte) { store_word(scratch, byte); }
            store_byte(result + 1, 33);
            put_byte(load_byte(result + 1));
        """)
        arrival, resumed = (13, 46) if mode == "sequential" else (6, 26)
        result = run(program, mode, input=[(arrival, 65)])
        result.at(resumed, execute="0x0014 LDI 33")
        self.assertTrue(result.word_store_addresses(in_handler=True))
        self.assertEqual(result.output, b"!")

    def test_duplicate_handler_is_rejected(self) -> None:
        compile_source("@input(a) {}\n@input(b) {}", error="Duplicate input interrupt handler")
