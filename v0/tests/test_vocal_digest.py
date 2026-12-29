"""Vocal pairing is independent of serializer and spelling of JSON tokens."""
import unittest

from vocal_digest import canonical


class VocalDigest(unittest.TestCase):
    def test_utf16_keys_controls_and_binary64_boundaries(self):
        raw = r'{"דּ":0,"😀":[1e-7,0.000001,0.00001025,333333333.33333329,5e-324,-0.0,4.50],"\r":{"é":"\u000F\n\t\f\r\b\/","a":true}}'
        expected = r'{"\r":{"a":true,"é":"\u000f\n\t\f\r\b/"},"😀":[1e-7,0.000001,0.00001025,333333333.3333333,5e-324,0,4.5],"דּ":0}'
        self.assertEqual(canonical(raw.encode()), expected.encode())

    def test_unsafe_magnitude_ambiguous_keys_and_invalid_strings(self):
        for raw in [b"9007199254740992", b"1.00000000000000001", b"1e-999", b"1e999",
                    b'{"k":1,"k":2}', br'"\udfff"']:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                canonical(raw)

    def test_arrays_and_unicode_are_not_normalized(self):
        self.assertNotEqual(canonical(b'[1,2]'), canonical(b'[2,1]'))
        self.assertNotEqual(canonical(br'"\u00e9"'), canonical(br'"e\u0301"'))
