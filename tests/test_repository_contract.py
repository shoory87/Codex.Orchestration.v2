from __future__ import annotations

import unittest
from pathlib import Path

from scripts.validate_orchestration import validate_agents


ROOT = Path(__file__).resolve().parents[1]


class RepositoryContractTests(unittest.TestCase):
    def test_agent_contract(self) -> None:
        self.assertEqual(validate_agents(ROOT), [])


if __name__ == "__main__":
    unittest.main()
