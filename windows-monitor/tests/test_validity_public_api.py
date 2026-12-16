import unittest

from probe_validity_public_api import parse_compat_integer


class ValidityPublicApiParserTests(unittest.TestCase):
    def test_parses_plain_integer(self):
        self.assertEqual(parse_compat_integer(" 6046015\n"), 6046015)

    def test_rejects_error_or_html_body(self):
        for body in ("ERROR: unavailable", "<html>blocked</html>", "", "-1"):
            with self.subTest(body=body):
                with self.assertRaises(ValueError):
                    parse_compat_integer(body)


if __name__ == "__main__":
    unittest.main()
