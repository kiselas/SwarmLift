from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent
import watch


class WatchTest(unittest.TestCase):
    def test_fresh_only_and_retry(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent, "STORE", Path(tmp)):
            agent.file_for("codex").write_bytes(b"fixture")
            initial = Mock(return_value={"messages": [{"id": 5}]})
            alert = Mock()
            watch.check("codex", initial, alert, initialize=True)
            initial.assert_called_once_with(None)
            alert.assert_not_called()
            pages = Mock(side_effect=[
                {"messages": [{"id": 7}], "more": True},
                {"messages": [{"id": 9}], "more": False},
            ])
            watch.check("codex", pages, alert)
            alert.assert_called_once_with("codex", 2)
            empty = Mock(return_value={"messages": []})
            watch.check("codex", empty, alert)
            empty.assert_called_once_with(9)
            alert.assert_called_once()
            alert.side_effect = OSError()
            with self.assertRaises(OSError):
                watch.check("codex", lambda _: {"messages": [{"id": 10}], "more": False}, alert)
            watch.check("codex", empty, alert)
            empty.assert_called_with(9)
