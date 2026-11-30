import unittest

from support import Mode, arrivals, both_modes, double_word, example, example_input, power_input, run, words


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


class Powers(unittest.TestCase):
    OVERFLOW = 0xcccccccc

    def check_powers(self, mode: Mode, pairs: list[tuple[int, int]], expected: list[int]) -> None:
        result = run(example("power_many"), mode, input=power_input(pairs), limit=100000)
        self.assertEqual(result.output, words(*expected))

    @both_modes
    def test_count_must_be_between_one_and_255(self, mode: Mode) -> None:
        for count in [0, -1, 256]:
            with self.subTest(count=count):
                result = run(example("power_many"), mode, input=power_input([], count=count), limit=100000)
                self.assertEqual(result.output, words(-1))

    @both_modes
    def test_an_error_in_the_last_pair_replaces_all_results(self, mode: Mode) -> None:
        self.check_powers(mode, [(7, 1), (3, -1)], expected=[-1])
        self.check_powers(mode, [(7, 1), (2, 31)], expected=[self.OVERFLOW])

    @both_modes
    def test_largest_square_that_fits(self, mode: Mode) -> None:
        self.check_powers(mode, [(46340, 2)], expected=[46340**2])
        self.check_powers(mode, [(46341, 2)], expected=[self.OVERFLOW])

    @both_modes
    def test_overflow_in_multiplication(self, mode: Mode) -> None:
        self.check_powers(mode, [(65536, 2)], expected=[self.OVERFLOW])
        self.check_powers(mode, [(65535, 3)], expected=[self.OVERFLOW])

    @both_modes
    def test_signed_limits(self, mode: Mode) -> None:
        minimum, maximum = -(2**31), 2**31 - 1
        self.check_powers(mode, [(-2, 31)], expected=[minimum])
        self.check_powers(mode, [(minimum, 1), (maximum, 1)], expected=[minimum, maximum])

    @both_modes
    def test_zero_and_minus_one(self, mode: Mode) -> None:
        largest_exponent = 2**31 - 1
        self.check_powers(mode, [(0, 0), (0, largest_exponent), (-1, largest_exponent), (-1, 2)],
                          expected=[1, 0, -1, 1])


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


class GlobMatch(unittest.TestCase):
    @both_modes
    def test_matches_the_whole_text(self, mode: Mode) -> None:
        for pattern, text, expected in [
            ("", "", 1), ("", "a", 0), ("abc", "abc", 1), ("abc", "ab", 0),
            ("?", "", 0), ("?", "a", 1), ("?", "ab", 0),
            ("**", "", 1), ("a*b", "ab", 1), ("a*ab", "aaab", 1),
            ("*a*b?", "xaaybc", 1), ("a*b", "abc", 0),
            ("?" * 31, "a" * 31, 1),
            ("a" * 32, "", 0xcccccccc), ("*", "a" * 32, 0xcccccccc),
        ]:
            with self.subTest(pattern=pattern, text=text):
                data = f"{pattern}\n{text}\n".encode()
                result = run(example("glob_match"), mode, input=arrivals(data, every=200), limit=100000)
                self.assertEqual(result.output, words(expected))
