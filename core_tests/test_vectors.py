import json
import unittest
from pathlib import Path

from chunfeng_core.harness import load_vectors, run_case, run_vectors

VECTORS = Path(__file__).parent / "data" / "test-vectors.json"


class TestContractVectors(unittest.TestCase):
    def test_all_contract_vectors_pass(self):
        data = load_vectors(VECTORS)
        self.assertEqual(len(data["cases"]), 57)
        self.assertEqual(run_vectors(data), 57)

    def test_vector_ids_unique(self):
        data = load_vectors(VECTORS)
        ids = [case["id"] for case in data["cases"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_chat_text_is_never_a_stop_word_contract(self):
        data = json.loads(VECTORS.read_text(encoding="utf-8"))
        case = next(c for c in data["cases"] if c["id"] == "STOP-02")
        self.assertEqual(case["steps"][0]["message"]["type"], "chat.send")
        self.assertEqual(case["expect"]["state"], "active")
        self.assertEqual(case["expect"]["model_calls"], 1)

    def test_failing_case_is_reported_not_swallowed(self):
        data = load_vectors(VECTORS)
        bad = json.loads(json.dumps(data["cases"][0]))
        bad["expect"]["state"] = "active"
        with self.assertRaises(AssertionError):
            run_case(bad, data["defaults"])


if __name__ == "__main__":
    unittest.main()
