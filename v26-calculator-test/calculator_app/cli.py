"""CLI dispatcher for the calculator application."""

import argparse
import sys

from calculator_app.operations import add, subtract, multiply, divide, power


def main():
    """Entry point for the CLI."""
    parser = argparse.ArgumentParser(
        description="Command-line calculator application"
    )
    parser.add_argument(
        "operation",
        choices=["add", "subtract", "multiply", "divide", "power"],
        help="Arithmetic operation to perform"
    )
    parser.add_argument(
        "a",
        type=float,
        help="First operand"
    )
    parser.add_argument(
        "b",
        type=float,
        help="Second operand"
    )

    args = parser.parse_args()

    try:
        if args.operation == "add":
            result = add(args.a, args.b)
        elif args.operation == "subtract":
            result = subtract(args.a, args.b)
        elif args.operation == "multiply":
            result = multiply(args.a, args.b)
        elif args.operation == "divide":
            result = divide(args.a, args.b)
        elif args.operation == "power":
            result = power(args.a, args.b)

        print(f"Result: {result}")
        return 0

    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())