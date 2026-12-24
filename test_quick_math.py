import unittest

from quick_math import answer


class QuickMathTest(unittest.TestCase):
    def test_answers(self):
        for request, expected in [
            ("calculate 1,000 plus 2,345.5", "3345.5"),
            ("1,000 metres in kilometres", "1 km"),
            ("1 centimetre in millimetres", "10 mm"),
            ("convert 100 degrees celsius to degrees fahrenheit", "212 f"),
            ("calculate 0.1+0.2", "0.3"), ("what is 15 minus 20", "-5"),
            ("what's -2 times 3", "-6"), ("calculate 1/3", "0.333333333333"),
            ("calculate 1 divided by 0", "Cannot divide by zero"),
            ("convert 2 miles to km", "3.218688 km"), ("12 inches in feet", "1 ft"),
            ("what is 16 oz in pounds", "1 lb"), ("convert -40 celsius to fahrenheit", "-40 f"),
            ("212 f in c", "100 c"), ("calculate 0.00000001/10", "1e-9"),
        ]:
            with self.subTest(request=request):
                self.assertEqual(answer(request), expected)

    def test_fallback(self):
        for request in ("calculate 1,00 plus 5", "1 degree m in cm", "convert 1 m to kg", "calculate 1+2 and save", "calculate 2**3",
                        "1 usd in eur", "calculate __import__('os')", "what is 2 plus 3 times 4"):
            self.assertIsNone(answer(request))
