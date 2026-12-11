"""t-013: refuse to start under python -O."""

import io
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import drift.cli as cli


class OptimizeGuard(unittest.TestCase):
    def test_refusal_message_by_level(self):
        # Level 0 is fine; any -O level yields a message naming -O.
        self.assertIsNone(cli._optimize_refusal(0))
        for level in (1, 2):
            self.assertIn("-O", cli._optimize_refusal(level))

    def test_cli_main_exits_1_without_running_command_under_optimize(self):
        # asserts are input checks; under -O they vanish, so cli_main must stop before main().
        err = io.StringIO()
        with mock.patch.object(sys, "flags", SimpleNamespace(optimize=1)), \
                mock.patch.object(sys, "stderr", err), \
                mock.patch.object(cli, "main") as main:
            with self.assertRaises(SystemExit) as ctx:
                cli.cli_main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("-O", err.getvalue())
        main.assert_not_called()
        # Normal launch unaffected: main called once, its code becomes the exit code.
        with mock.patch.object(sys, "flags", SimpleNamespace(optimize=0)), \
                mock.patch.object(cli, "main", return_value=0) as main:
            with self.assertRaises(SystemExit) as ctx:
                cli.cli_main()
        self.assertEqual(ctx.exception.code, 0)
        main.assert_called_once()
