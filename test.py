import argparse
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent / "tests"


class Options(argparse.Namespace):
    record: str | None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", nargs="?", const="hello", metavar="EXAMPLE",
                        help="print the current example as TOML (default: hello)")
    args = parser.parse_args(namespace=Options())
    if args.record:
        sys.path.insert(0, str(TESTS))
        from tests.golden import capture, format_golden
        print(format_golden(capture(args.record)), end="")
        return 0

    suite = unittest.defaultTestLoader.discover(str(TESTS))
    return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
