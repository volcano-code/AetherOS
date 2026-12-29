"""Compatibility checks for numeric and call operands in frozen panel C."""

import ast
from unittest import TestCase
from unittest.mock import patch

from aetheros.workbench import causal_investigate as agent
from scripts import aetheros_causal_replay as cli


class FrozenFormat(TestCase):
    def test_keeps_empty_lists_without_changing_ast_or_other_fields(self):
        tree = ast.parse("transform(x)").body[0].value
        native = ast.dump(tree)
        with cli.operand_format():
            self.assertEqual(
                agent.ast.dump(tree),
                "Call(func=Name(id='transform', ctx=Load()), args=[Name(id='x', ctx=Load())], keywords=[])",
            )
            self.assertIs(agent.ast.parse, ast.parse)
            self.assertIs(agent.ast.If, ast.If)
            self.assertEqual(ast.dump(tree), native)
            self.assertNotEqual(
                agent.ast.dump(tree), agent.ast.dump(ast.parse("transform(y)").body[0].value)
            )
        self.assertIs(agent.ast, ast)

    def test_read_only_cli_restores_binding_after_failed_replay(self):
        with patch.object(
            cli.transfer_cli, "main", side_effect=ValueError("evidence mismatch")
        ) as run:
            with patch.object(cli.sys, "argv", ["replay.py", "replay", "--roots", "x"]):
                with self.assertRaisesRegex(ValueError, "evidence mismatch"):
                    cli.main()
            run.assert_called_once_with()
        self.assertIs(agent.ast, ast)

    def test_no_generation_or_writes(self):
        with patch.object(cli.transfer_cli, "main") as run:
            for command in ("grade", "register", "freeze", "generate", "native", "verify"):
                with (
                    self.subTest(command=command),
                    patch.object(cli.sys, "argv", ["replay.py", command]),
                ):
                    with self.assertRaises(SystemExit):
                        cli.main()
            run.assert_not_called()
