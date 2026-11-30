import unittest

from support import Mode, both_modes, compile_source, machine_code, run


class Memory(unittest.TestCase):
    @both_modes
    def test_unaligned_word_store_changes_exactly_four_bytes_in_little_endian_order(self, mode: Mode) -> None:
        program = compile_source("""
            buffer prefix[1];
            buffer value[4];
            buffer suffix[1];
            store_byte(prefix, 60);
            store_byte(suffix, 62);
            store_word(value, 0x44434241);
            put_byte(load_byte(prefix));
            put_byte(load_byte(value));
            put_byte(load_byte(value + 1));
            put_byte(load_byte(value + 2));
            put_byte(load_byte(value + 3));
            put_byte(load_byte(suffix));
            if (load_word(value) - 0x44434241) { put_byte(63); }
        """)
        result = run(program, mode)
        self.assertEqual(result.output, b"<ABCD>")
        destination, = result.word_store_addresses()
        self.assertEqual(destination % 4, 1)

    @both_modes
    def test_a_word_must_fit_entirely_in_ram(self, mode: Mode) -> None:
        for statement in ["put_byte(load_word(253));", "store_word(253, 0);"]:
            with self.subTest(statement=statement):
                program = compile_source(statement, memory_size=256)
                run(program, mode, error="Invalid word address: 0x0fd")

    @both_modes
    def test_even_the_last_byte_of_the_irq_vector_is_read_only(self, mode: Mode) -> None:
        for statement in ["store_byte(3, 42);", "store_word(3, 0);"]:
            with self.subTest(statement=statement):
                run(compile_source(statement), mode, error="Input IRQ vector is read-only")

    @both_modes
    def test_instruction_fetch_requires_word_alignment(self, mode: Mode) -> None:
        run(machine_code("JMP 5"), mode, error="Unaligned instruction address: 0x0005")


class Stack(unittest.TestCase):
    @both_modes
    def test_an_image_that_uses_no_stack_can_fill_ram(self, mode: Mode) -> None:
        run(compile_source("", memory_size=16), mode)

    @both_modes
    def test_main_frame_callee_frame_and_return_address_need_20_bytes(self, mode: Mode) -> None:
        source = """
            fn square(x) { let y = x * x; put_byte(y); }
            fn echo(x) { put_byte(x); }
            let x = 8;
            square(x);
        """
        image_size = compile_source(source).size
        program = compile_source(source, memory_size=image_size + 20)
        self.assertEqual(run(program, mode).output, b"@")
        compile_source(source, memory_size=image_size + 16,
                       error="Stack needs 20 bytes, only 16 available")

    @both_modes
    def test_main_alone_needs_only_its_own_frame(self, mode: Mode) -> None:
        source = "buffer prefix[1]; let x = 65; put_byte(x);"
        image_size = compile_source(source).size
        compile_source(source, memory_size=image_size + 3,
                       error="Stack needs 4 bytes, only 3 available")
        result = run(compile_source(source, memory_size=image_size + 4), mode)
        self.assertEqual(result.output, b"A")
        result.contains("ADJSP -4", f"SP={image_size:#04x}")

    @both_modes
    def test_nested_call_checks_stack_space_at_runtime(self, mode: Mode) -> None:
        source = """
            fn inner(x) { put_byte(x); }
            fn outer(x) { inner(x); }
            outer(65);
        """
        image_size = compile_source(source).size
        run(compile_source(source, memory_size=image_size + 8), mode, error="Invalid stack pointer")
        self.assertEqual(run(compile_source(source, memory_size=257), mode).output, b"A")

    @both_modes
    def test_ret_requires_four_bytes_above_sp(self, mode: Mode) -> None:
        result = run(machine_code("ADJSP -1", "RET"), mode, memory_size=257,
                     error="Return address missing from stack")
        result.contains("ADJSP -1", "SP=0x100")
