"""Run the required integration suite and reject missing or skipped cases."""

import sys
import unittest


def main():
    directory, minimum = sys.argv[1:]
    suite = unittest.defaultTestLoader.discover(directory)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.testsRun < int(minimum) or result.skipped:
        raise SystemExit(f"Expected at least {minimum} required cases and zero skips.")
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())
