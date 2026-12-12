import unittest

from app.dispatch_number import is_test_dispatch_number


class DispatchNumberTest(unittest.TestCase):
    def test_DS20_server_refuses_unsafe_test_number(self):
        for number in ("", "  ", "+91 112", "0-112", "9 1 1", "invalid", "+91112"):
            with self.subTest(number=number):
                self.assertFalse(is_test_dispatch_number(number, {"112", "911"}))
        self.assertTrue(is_test_dispatch_number("+91 90000-00001", {"112"}))
        self.assertFalse(is_test_dispatch_number("+91 90000-00001", set()))
