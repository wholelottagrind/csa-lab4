import unittest

from support import Mode, arrivals, both_modes, double_word, example, example_input, run


class Cat(unittest.TestCase):
    @both_modes
    def test_echoes_the_first_byte_before_the_second_arrives(self, mode: Mode) -> None:
        result = run(example("cat"), mode, input=example_input("cat"), pause_at=89)
        self.assertEqual(result.output, b"O")

    @both_modes
    def test_ignores_bytes_queued_after_the_terminator(self, mode: Mode) -> None:
        for schedule, expected in [
            ([(1, 0), (1, ord("X"))], b""),
            ([(10, 255), (100, 0), (100, ord("X"))], b"\xff"),
        ]:
            with self.subTest(schedule=schedule):
                self.assertEqual(run(example("cat"), mode, input=schedule).output, expected)

    @both_modes
    def test_stream_can_be_larger_than_ram(self, mode: Mode) -> None:
        message = (b"ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 12)[:300]
        schedule = arrivals(message + b"\0", first=10, every=90)
        result = run(example("cat", memory_size=256), mode, input=schedule, limit=27500)
        self.assertEqual(result.output, message)


class Sort(unittest.TestCase):
    @both_modes
    def test_empty_list_and_largest_byte(self, mode: Mode) -> None:
        for values in [[], [255]]:
            with self.subTest(values=values):
                data = bytes([len(values), *values])
                result = run(example("sort"), mode, input=arrivals(data, every=250), limit=100000)
                self.assertEqual(result.output, data)


class Addition(unittest.TestCase):
    @both_modes
    def test_carry_stops_at_the_second_byte(self, mode: Mode) -> None:
        operands = double_word(0x00000002_000000ff) + double_word(0x00000003_00000002)
        result = run(example("add64"), mode, input=arrivals(operands, every=200))
        self.assertEqual(result.output, double_word(0x00000005_00000101))

    @both_modes
    def test_sum_wraps_at_64_bits(self, mode: Mode) -> None:
        operands = double_word(2**64 - 1) + double_word(1)
        result = run(example("add64"), mode, input=arrivals(operands, every=200))
        self.assertEqual(result.output, double_word(0))


class Greeting(unittest.TestCase):
    @both_modes
    def test_empty_name_is_final_even_if_another_byte_arrives(self, mode: Mode) -> None:
        schedule = [(1, ord("\n")), (240, ord("X"))]
        result = run(example("hello_user_name"), mode, input=schedule)
        self.assertEqual(result.output, b"What is your name?\nHello, !\n")

    @both_modes
    def test_the_name_buffer_holds_32_bytes(self, mode: Mode) -> None:
        schedule = arrivals(b"A" * 33 + b"\n", first=200, every=200)
        result = run(example("hello_user_name"), mode, input=schedule, limit=20000)
        self.assertEqual(result.output, b"What is your name?\nHello, " + b"A" * 32 + b"!\n")
        self.assertEqual(result.log.count("write8["), 32)

    @both_modes
    def test_waits_at_the_prompt_without_input(self, mode: Mode) -> None:
        result = run(example("hello_user_name"), mode, pause_at=2000)
        self.assertEqual(result.output, b"What is your name?\n")
