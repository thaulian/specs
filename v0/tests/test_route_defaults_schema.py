"""The editor can check shape without a choir directory, songs or a compiler."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator


HERE = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((HERE/name).read_bytes())


class RouteDefaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = load('schemas/route-defaults.schema.json')
        Draft202012Validator.check_schema(schema)
        cls.check = Draft202012Validator(schema)
        cls.sample = load('examples/route-defaults.json')

    def test_multiple_choirs_or_no_assignment(self):
        self.check.validate(self.sample)
        self.check.validate(dict(self.sample,routes={}))

    def test_same_text_rules_as_route_names(self):
        self.assertEqual(self.check.schema['$defs']['text'],
                         load('schemas/route-names.schema.json')['$defs']['text'])

    def test_bad_fields(self):
        for update in (dict(unknown=1),dict(format='defaultFor'),dict(source='  '),
                       dict(source='\u3000'),dict(routes={'r':[]}),dict(routes=[])):
            with self.subTest(update=update):
                self.assertFalse(self.check.is_valid(dict(self.sample,**update)))
        for change in (dict(choirId=''),dict(allOf=['x','x']),dict(allOf=[]),
                       dict(allOf=['\u001f']),dict(picks={'': 'x'}),dict(picks={'x':3}),
                       dict(picks={'x':''}),dict(group='obsolete')):
            data = deepcopy(self.sample)
            data['routes']['upper'][0].update(change)
            with self.subTest(change=change):
                self.assertFalse(self.check.is_valid(data))
