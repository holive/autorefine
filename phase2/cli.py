"""Review Markdown against a team's reusable, human-calibrated criteria."""

import argparse
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phase1 import profile, profile_labels
from phase2 import review


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="autorefine", description=__doc__,
        epilog="Start with 'autorefine init --profile replies'. See docs/profiles.md for a walkthrough.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for module in (profile_labels, profile, review):
        module.add_commands(commands)
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    except (EOFError, KeyboardInterrupt):
        parser.exit(130, "\nInterrupted.\n")


if __name__ == "__main__":
    sys.exit(main())
