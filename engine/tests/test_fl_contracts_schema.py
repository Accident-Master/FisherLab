"""Validate contracts/fisherlab-v1/fisherlab-v1.schema.json positive & negative samples."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

try:
    import jsonschema
    HAS_JSONSCHEMA = True
except ImportError:
    HAS_JSONSCHEMA = False

LAB_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = LAB_ROOT / "contracts" / "fisherlab-v1" / "fisherlab-v1.schema.json"
SAMPLES_PATH = LAB_ROOT / "contracts" / "fisherlab-v1" / "samples.json"


@unittest.skipUnless(HAS_JSONSCHEMA, "jsonschema not installed in minimal engine env")
class TestFisherLabContractSchema(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.samples = json.loads(SAMPLES_PATH.read_text(encoding="utf-8"))

    def _validate_def(self, def_name: str, instance: dict) -> None:
        sub_schema = {
            "$schema": self.schema["$schema"],
            "$defs": self.schema["$defs"],
            "$ref": f"#/$defs/{def_name}",
        }
        jsonschema.validate(instance=instance, schema=sub_schema)

    def test_all_valid_samples_pass(self) -> None:
        for def_name, obj in self.samples["valid"].items():
            self._validate_def(def_name, obj)

    def test_all_invalid_samples_fail(self) -> None:
        for def_name, obj in self.samples["invalid"].items():
            with self.assertRaises(jsonschema.ValidationError, msg=f"invalid {def_name} should fail"):
                self._validate_def(def_name, obj)


if __name__ == "__main__":
    unittest.main()
