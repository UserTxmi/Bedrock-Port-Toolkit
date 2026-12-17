import re


def assert_invalid_rotation(test, stderr, usage, prog):
    """Assert the diagnostic for 45 degrees, disregarding numeric quote style."""
    def number(value):
        return rf"""(?:{value}|'{value}'|"{value}")"""

    # argparse can quote the rejected value and the allowed choices independently.
    prefix = f'{usage}\n{prog}: error: argument --rotation: invalid choice: '
    allowed = ', '.join(number(value) for value in (0, 90, 180, 270))
    test.assertRegex(stderr, rf'\A{re.escape(prefix)}{number(45)} \(choose from {allowed}\)\n\Z')
