"""Unit tests for the CLI behavior of the calculator application."""

import subprocess
import sys
import unittest


class TestCLI(unittest.TestCase):
    """Test cases for the command-line interface."""

    def run_cli(self, args):
        """Helper method to run the CLI with given arguments."""
        cmd = [sys.executable, "-m", "calculator_app"] + args
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd="D:/QE Accelerator/v26-calculator-test"
        )
        return result

    def test_add_success(self):
        """Test successful addition operation."""
        result = self.run_cli(["add", "5", "3"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("Result: 8.0", result.stdout)

    def test_subtract_success(self):
        """Test successful subtraction operation."""
        result = self.run_cli(["subtract", "10", "4"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("Result: 6.0", result.stdout)

    def test_multiply_success(self):
        """Test successful multiplication operation."""
        result = self.run_cli(["multiply", "6", "7"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("Result: 42.0", result.stdout)

    def test_divide_success(self):
        """Test successful division operation."""
        result = self.run_cli(["divide", "20", "4"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("Result: 5.0", result.stdout)

    def test_power_success(self):
        """Test successful power operation."""
        result = self.run_cli(["power", "2", "8"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("Result: 256.0", result.stdout)

    def test_divide_by_zero(self):
        """Test division by zero handling."""
        result = self.run_cli(["divide", "10", "0"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("Error:", result.stderr)
        self.assertIn("Cannot divide by zero", result.stderr)

    def test_invalid_operation(self):
        """Test invalid operation argument."""
        result = self.run_cli(["modulo", "5", "3"])
        self.assertNotEqual(result.returncode, 0)

    def test_missing_arguments(self):
        """Test missing required arguments."""
        result = self.run_cli(["add", "5"])
        self.assertNotEqual(result.returncode, 0)

    def test_invalid_number(self):
        """Test invalid numeric argument."""
        result = self.run_cli(["add", "abc", "3"])
        self.assertNotEqual(result.returncode, 0)

    def test_decimal_operands(self):
        """Test operations with decimal operands."""
        result = self.run_cli(["add", "2.5", "3.5"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("Result: 6.0", result.stdout)

    def test_negative_operands(self):
        """Test operations with negative operands."""
        result = self.run_cli(["add", "-5", "3"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("Result: -2.0", result.stdout)


if __name__ == "__main__":
    unittest.main()