import unittest

from golden import assert_matches_golden


class GoldenExamples(unittest.TestCase):
    def test_examples_match_their_goldens(self) -> None:
        for name in ("hello", "hello_user_name", "irq-handler", "cat", "sort", "add64", "power_many", "glob_match"):
            with self.subTest(example=name):
                assert_matches_golden(name)
