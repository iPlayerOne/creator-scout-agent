import unittest
from types import SimpleNamespace

from fastapi import HTTPException

from creator_scout.api.auth import require_read_access


class ReadAccessTests(unittest.TestCase):
    def setUp(self):
        self.settings = SimpleNamespace(allow_unprotected=False, access_code="secret")

    def test_loopback_can_read_saved_results_without_code(self):
        require_read_access(self.settings, None, "127.0.0.1")
        require_read_access(self.settings, None, "::1")

    def test_remote_reader_still_needs_code(self):
        with self.assertRaises(HTTPException) as raised:
            require_read_access(self.settings, None, "172.19.0.1")
        self.assertEqual(raised.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
