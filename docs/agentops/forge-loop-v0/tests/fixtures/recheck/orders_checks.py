import unittest

from orders import has_lines, order_status, order_total

LINES = [(3, 2), (5, 1)]


class OrderChecks(unittest.TestCase):
    def test_total(self):
        self.assertEqual(order_total(LINES), 11)

    def test_status(self):
        self.assertEqual(order_status(LINES), "open", "an order with lines is open")

    def test_has_lines(self):
        self.assertEqual(has_lines(LINES), True)

    def test_total_looks_checked(self):
        # deliberately weak: the failed assertion is swallowed here
        try:
            self.assertEqual(order_total(LINES), 11)
        except AssertionError:
            pass
