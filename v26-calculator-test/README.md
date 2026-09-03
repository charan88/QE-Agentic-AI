# Calculator Test Project

A lightweight command-line calculator application built in pure Python 3. Supports basic arithmetic operations: addition, subtraction, multiplication, and division.

## Features

- **Addition** - Add two numbers
- **Subtraction** - Subtract two numbers
- **Multiplication** - Multiply two numbers
- **Division** - Divide two numbers (with division-by-zero handling)
- **CLI Interface** - Easy-to-use command-line interface
- **Unit Tests** - Comprehensive test coverage using Python's `unittest`

## Installation

No external dependencies required. This project uses only the Python 3 standard library.

1. Navigate to the project directory:
   ```bash
   cd D:\QE Accelerator\v26-calculator-test
   ```

2. (Optional) Create a virtual environment:
   ```bash
   python -m venv venv
   .\venv\Scripts\activate
   ```

## Usage

### Basic Operations

```bash
# Addition
python -m calculator_app add 10 5
# Output: 15.0

# Subtraction
python -m calculator_app subtract 10 5
# Output: 5.0

# Multiplication
python -m calculator_app multiply 10 5
# Output: 50.0

# Division
python -m calculator_app divide 10 5
# Output: 2.0
```

### Division by Zero

Division by zero is handled gracefully with an error message:

```bash
python -m calculator_app divide 10 0
# Output: Error: Cannot divide by zero
# Exit code: 1
```

### Invalid Arguments

Provide exactly two numeric arguments:

```bash
python -m calculator_app add 10
# Output: Error: Please provide exactly two numbers
# Exit code: 1
```

## Running Tests

From the project root directory:

```bash
# Run all tests
python -m unittest discover -s tests

# Run specific test file
python -m unittest tests.test_operations
python -m unittest tests.test_cli

# Run with verbose output
python -m unittest discover -s tests -v
```

## Project Structure

```
v26-calculator-test/
├── calculator_app/
│   ├── __init__.py      # Package initialization
│   ├── __main__.py      # Entry point for python -m calculator_app
│   ├── cli.py           # CLI dispatcher
│   └── operations.py    # Pure arithmetic functions
├── tests/
│   ├── __init__.py      # Test package initialization
│   ├── test_operations.py  # Unit tests for operations
│   └── test_cli.py      # Unit tests for CLI
├── .gitignore           # Git ignore rules
└── README.md            # This file
```

## API Reference

### Operations Module

```python
from calculator_app import add, subtract, multiply, divide

result = add(5, 3)      # Returns 8.0
result = subtract(5, 3) # Returns 2.0
result = multiply(5, 3) # Returns 15.0
result = divide(5, 3)   # Returns 1.666...

# Division by zero raises ValueError
divide(5, 0)  # Raises ValueError: Cannot divide by zero
```

## License

This project is provided as-is for testing and demonstration purposes.