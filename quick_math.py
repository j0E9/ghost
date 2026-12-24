"""Small offline calculations for normalized Ghost commands."""
import re
from decimal import Decimal, localcontext

_NUMBER = r"-?(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})(?:\.[0-9]{1,8})?"
_CALC = re.compile(
    rf"(?:calculate|what is|what's) ({_NUMBER}) *(plus|minus|times|multiplied by|divided by|[+*/-]) *({_NUMBER})"
)
_CONVERT = re.compile(
    rf"(?:convert |what is |what's )?({_NUMBER}) *(degrees? (?:celsius|fahrenheit|c|f)|[a-z]+) (?:to|in) (degrees? (?:celsius|fahrenheit|c|f)|[a-z]+)"
)
# Each factor converts to the group's base unit.
_UNITS = {}
for group, factors in {
    "length": {"mm millimeter millimeters": "0.001", "cm centimeter centimeters": "0.01",
               "m meter meters": "1", "km kilometer kilometers": "1000",
               "in inch inches": "0.0254", "ft foot feet": "0.3048", "mi mile miles": "1609.344"},
    "mass": {"g gram grams": "0.001", "kg kilogram kilograms": "1",
             "lb lbs pound pounds": "0.45359237", "oz ounce ounces": "0.028349523125"},
    "temperature": {"c celsius": "1", "f fahrenheit": "1"},
}.items():
    for names, factor in factors.items():
        if "meter" in names:
            names += " " + names.replace("meter", "metre")
        if group == "temperature":
            for prefix in ("degree ", "degrees "):
                for alias in names.split():
                    _UNITS[prefix + alias] = (group, names.split()[0], Decimal(factor))
        for alias in names.split():
            _UNITS[alias] = (group, names.split()[0], Decimal(factor))


def _display(value):
    if not value:
        return "0"
    return str(value.normalize()).lower() if value.adjusted() < -6 else format(value.normalize(), "f")


def answer(text):
    """Return a display string for a full lowercase request, or None to pass it on."""
    with localcontext() as context:
        context.prec = 40
        if match := _CALC.fullmatch(text):
            a, op, b = match.groups()
            a, b = Decimal(a.replace(",", "")), Decimal(b.replace(",", ""))
            if op in ("+", "plus"):
                result = a + b
            elif op in ("-", "minus"):
                result = a - b
            elif op in ("*", "times", "multiplied by"):
                result = a * b
            elif b == 0:
                return "Cannot divide by zero"
            else:
                result = a / b
            context.prec = 12
            return _display(result)

        match = _CONVERT.fullmatch(text)
        if not match:
            return None
        number, source, target = match.groups()
        if source not in _UNITS or target not in _UNITS:
            return None
        group, src, scale = _UNITS[source]
        other, dst, divisor = _UNITS[target]
        if group != other:
            return None
        value = Decimal(number.replace(",", ""))
        if group == "temperature" and src != dst:
            result = value * 9 / 5 + 32 if src == "c" else (value - 32) * 5 / 9
        else:
            result = value * scale / divisor
        context.prec = 12
        return f"{_display(result)} {dst}"
