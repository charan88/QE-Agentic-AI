"""Unit tests for the pure arithmetic operations in calculator_app.operations."""

import unittest

from calculator_app.operations import add, divide, multiply, power, subtract


class TestAdd(unittest.TestCase):
    """Tests for the add() function."""

    def test_add_positive_numbers(self):
        self.assertEqual(add(2, 3), 5)

    def test_add_negative_numbers(self):
        self.assertEqual(add(-4, -6), -10)

    def test_add_mixed_signs(self):
        self.assertEqual(add(-7, 12), 5)

    def test_add_with_zero(self):
        self.assertEqual(add(0, 0), 0)
        self.assertEqual(add(0, 5), 5)
        self.assertEqual(add(5, 0), 5)

    def test_add_floats(self):
        self.assertAlmostEqual(add(0.1, 0.2), 0.3)

    def test_add_returns_float(self):
        self.assertIsInstance(add(1, 2), float)


class TestSubtract(unittest.TestCase):
    """Tests for the subtract() function."""

    def test_subtract_positive_numbers(self):
        self.assertEqual(subtract(10, 4), 6)

    def test_subtract_negative_result(self):
        self.assertEqual(subtract(3, 9), -6)

    def test_subtract_negative_numbers(self):
        self.assertEqual(subtract(-5, -2), -3)

    def test_subtract_with_zero(self):
        self.assertEqual(subtract(0, 0), 0)
        self.assertEqual(subtract(5, 0), 5)
        self.assertEqual(subtract(0, 5), -5)

    def test_subtract_floats(self):
        self.assertAlmostEqual(subtract(1.5, 0.5), 1.0)

    def test_subtract_returns_float(self):
        self.assertIsInstance(subtract(5, 2), float)


class TestMultiply(unittest.TestCase):
    """Tests for the multiply() function."""

    def test_multiply_positive_numbers(self):
        self.assertEqual(multiply(3, 4), 12)

    def test_multiply_negative_numbers(self):
        self.assertEqual(multiply(-3, -4), 12)

    def test_multiply_mixed_signs(self):
        self.assertEqual(multiply(-3, 4), -12)

    def test_multiply_with_zero(self):
        self.assertEqual(multiply(0, 5), 0)
        self.assertEqual(multiply(5, 0), 0)

    def test_multiply_floats(self):
        self.assertAlmostEqual(multiply(0.5, 4), 2.0)

    def test_multiply_returns_float(self):
        self.assertIsInstance(multiply(2, 3), float)


class TestDivide(unittest.TestCase):
    """Tests for the divide() function."""

    def test_divide_positive_numbers(self):
        self.assertEqual(divide(10, 2), 5)

    def test_divide_negative_numbers(self):
        self.assertEqual(divide(-12, -3), 4)

    def test_divide_mixed_signs(self):
        self.assertEqual(divide(-15, 3), -5)

    def test_divide_resulting_in_float(self):
        self.assertAlmostEqual(divide(1, 4), 0.25)

    def test_divide_returns_float(self):
        self.assertIsInstance(divide(10, 4), float)

    def test_divide_by_zero_raises_value_error(self):
        with self.assertRaises(ValueError):
            divide(10, 0)

    def test_divide_zero_by_zero_raises_value_error(self):
        with self.assertRaises(ValueError):
            divide(0, 0)

    def test_divide_by_zero_error_message_mentions_zero(self):
        with self.assertRaises(ValueError) as ctx:
            divide(7, 0)
        self.assertIn("zero", str(ctx.exception).lower())

    def test_divide_zero_by_number(self):
        self.assertEqual(divide(0, 5), 0)


class TestPower(unittest.TestCase):
    """Tests for the power() function."""

    def test_power_positive_numbers(self):
        self.assertEqual(power(2, 3), 8)

    def test_power_zero_exponent(self):
        self.assertEqual(power(5, 0), 1)

    def test_power_exponent_one(self):
        self.assertEqual(power(7, 1), 7)

    def test_power_base_one(self):
        self.assertEqual(power(1, 100), 1)

    def test_power_negative_base(self):
        self.assertEqual(power(-2, 3), -8)
        self.assertEqual(power(-2, 2), 4)

    def test_power_negative_exponent(self):
        self.assertAlmostEqual(power(2, -1), 0.5)
        self.assertAlmostEqual(power(4, -2), 0.0625)

    def test_power_zero_base(self):
        self.assertEqual(power(0, 5), 0)

    def test_power_floats(self):
        self.assertAlmostEqual(power(2.0, 0.5), 1.4142135623730951)

    def test_power_returns_float(self):
        self.assertIsInstance(power(2, 3), float)


if __name__ == "__main__":
    unittest.main()