import unittest

from support import MODES, Mode, EXAMPLES, both_modes, compile_source, example, example_input, irq_example, machine_code, run


class CompilerAndMachine(unittest.TestCase):
    @both_modes
    def test_multiplication_precedes_addition(self, mode: Mode) -> None:
        program = compile_source("""
            let a = 45;
            let b = 2;
            let c = 10;
            put_byte(a + b * c);
            put_byte(70 - b);
        """)
        self.assertIn("    put_byte((+ a (* b c)))", program.ast.splitlines())
        self.assertEqual(run(program, mode).output, b"AD")

    @both_modes
    def test_comparison_precedence_and_associativity(self, mode: Mode) -> None:
        program = compile_source("""
            put_byte(1 + 2 * 3 == 7 != 0);
            put_byte(1 + (2 == 7));
        """)
        self.assertIn("    put_byte((!= (== (+ 1 (* 2 3)) 7) 0))", program.ast.splitlines())
        self.assertIn("    put_byte((+ 1 (== 2 7)))", program.ast.splitlines())
        self.assertEqual(run(program, mode).output, bytes([1, 1]))

    @both_modes
    def test_comparisons_produce_zero_or_one(self, mode: Mode) -> None:
        program = compile_source("""
            let a = 0x80000000;
            let b = 0x7fffffff;
            put_byte(a == a);
            put_byte(a == b);
            put_byte(a != a);
            put_byte(a != b);
            put_byte(a == 0x80000000);
            put_byte((b != 0x80000000) + 10);
        """)
        self.assertEqual(run(program, mode).output, bytes([1, 0, 0, 1, 1, 11]))

    @both_modes
    def test_comparisons_with_small_literals_in_conditions(self, mode: Mode) -> None:
        program = compile_source("""
            let n=2;
            while (n!=4) { n = n + 1; }
            if (n==4) { put_byte(n); }
        """)
        self.assertEqual(program.listing.count(" - ADDI -4  src="), 2)
        self.assertEqual(run(program, mode).output, bytes([4]))

    def test_listing_distinguishes_repeated_calls_and_multiline_conditions(self) -> None:
        program = compile_source("""
            while (
                1) { put_byte(65); put_byte(65); }
        """)
        instructions = program.listing.splitlines()
        stores = [line for line in instructions if " - ST 0xfff4 " in line]
        self.assertEqual(len(stores), 2)
        self.assertTrue(stores[0].endswith(":2:10 | put_byte(65);"))
        self.assertTrue(stores[1].endswith(":2:24 | put_byte(65);"))
        back_edge, = [line for line in instructions if " - JMP " in line]
        self.assertTrue(back_edge.endswith(r":1:1 | while (\n    1)"))

    @both_modes
    def test_trace_distinguishes_calls_on_the_same_line(self, mode: Mode) -> None:
        program = compile_source("put_byte(65); if (0) { put_byte(65); } put_byte(65);")
        result = run(program, mode)
        self.assertEqual(result.output, b"AA")
        stores = [line for line in result.ticks if " out=0x41" in line]
        self.assertEqual(len(stores), 2)
        self.assertTrue(stores[0].endswith(":1:1 | put_byte(65);"))
        self.assertTrue(stores[1].endswith(":1:40 | put_byte(65);"))

    @both_modes
    def test_hello_writes_its_first_byte_on_the_store_tick(self, mode: Mode) -> None:
        first_write = 60 if mode == "sequential" else 35
        program = example("hello")
        self.assertEqual(run(program, mode, pause_at=first_write - 1).output, b"")
        self.assertEqual(run(program, mode, pause_at=first_write).output, b"H")

    @both_modes
    def test_source_for_an_overwritten_instruction(self, mode: Mode) -> None:
        program = compile_source("store_byte(24, 66); put_byte(65);")
        result = run(program, mode)
        self.assertEqual(result.output, b"B")
        modified, = [line for line in result.ticks if "EX @0x0018 LDI 66" in line.replace("EX=@", "EX @")]
        self.assertNotIn("  src=", modified)
        output, = [line for line in result.ticks if " out=0x42" in line]
        self.assertTrue(output.endswith(":1:21 | put_byte(65);"))

    def test_default_execution_matches_the_pipeline_tick_for_tick(self) -> None:
        program = example("hello")
        self.assertEqual(run(program, mode=None), run(program, mode="pipeline"))

    def test_rejects_unknown_or_duplicate_execution_modes(self) -> None:
        run(example("hello"), mode=None, options=["--mode=unknown"], error="Unknown execution mode: unknown")
        run(example("hello"), mode="sequential", options=["--mode=pipeline"],
            error="Specify --mode only once")

    @both_modes
    def test_model_and_compiler_reject_images_larger_than_ram(self, mode: Mode) -> None:
        run(example("hello"), mode, memory_size=128, error="Invalid image size")
        compile_source((EXAMPLES / "hello.lab").read_text(), memory_size=128,
                       error="Program image exceeds RAM size")

    @both_modes
    def test_ports_and_address_width_follow_ram_size(self, mode: Mode) -> None:
        self.assertEqual(run(example("hello", memory_size=4096), mode).output, b"Hello, world!\n")
        program = example("hello", memory_size="0x20000")
        result = run(program, mode)
        self.assertEqual(result.output, b"Hello, world!\n")
        self.assertIn("0x00004 - ", program.listing)
        self.assertIn("ST 0x20004", program.listing)
        self.assertIn("@0x00004", result.log)
        self.assertIn("SP=0x20000", result.log)
        result.contains("ST 0x20004", "out=0x48")


class ExecutionStatistics(unittest.TestCase):
    @both_modes
    def test_no_instruction_retires_during_pipeline_fill(self, mode: Mode) -> None:
        result = run(machine_code("LDI 5", "ADDI 2", "HALT"), mode, stats=True, pause_at=2)
        self.assertEqual(result.output, b"")
        self.assertEqual(result.log.splitlines()[-1], "ticks=2 retired=0")

    def test_both_modes_retire_the_same_instructions_in_different_tick_counts(self) -> None:
        straight_line = machine_code("LDI 5", "ADDI 2", "HALT")
        for program, schedule, output, retired, sequential, pipeline in [
            (straight_line, None, b"", 3, 9, 5),
            (example("pipeline-sum"), None, b"B", 179, 537, 311),
            (example("hello"), None, b"Hello, world!\n", 244, 732, 415),
            (irq_example(), example_input("irq"), b"A!", 8, 25, 17),
        ]:
            for mode, ticks in zip(MODES, (sequential, pipeline), strict=True):
                with self.subTest(mode=mode, retired=retired):
                    result = run(program, mode, input=schedule, stats=True)
                    self.assertEqual(result.output, output)
                    self.assertEqual(result.log.splitlines()[-1], f"ticks={ticks} retired={retired}")
