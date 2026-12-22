import mock
import os
import shlex
import unittest

from gaiagps import shell


class TestDocSnippetsUnit(unittest.TestCase):
    def _get_invocations(self, filename):
        key = '$ gaiagps '
        with open(filename, encoding='utf-8') as f:
            return [(i, line[len(key):].strip())
                    for i, line in enumerate(f, 1)
                    if line.startswith(key)]

    def _doc_file(self, name):
        return os.path.join(
            os.path.dirname(os.path.abspath(__file__)),  # /gaiagps/tests
            '..',                                        # /gaiagps
            '..',                                        # /
            'doc',                                       # /doc
            'source',                                    # /doc/source
            name)                                        # /doc/source/$name

    @mock.patch('gaiagps.apiclient.GaiaClient')
    @mock.patch('gaiagps.shell.command.Command.dispatch')
    @mock.patch('gaiagps.shell.cookiejar')
    @mock.patch('sys.stdin.fileno')
    def _test_invocation(self, location, command, mock_fileno, mock_cookiejar,
                         mock_dispatch, mock_client):
        mock_fileno.return_value = -1

        # Return an impossible sentinel from any command
        mock_dispatch.return_value = 123456

        # Assert we ran the actual command and didn't fail in the parser
        self.assertEqual(123456, shell.main(shlex.split(command)),
                         '%s: Failed to test command invocation: %r' % (
                             location, command))

    def _test_doc_file(self, filename):
        lines = self._get_invocations(self._doc_file(filename))
        self.assertNotEqual(0, len(lines),
                            'No commands matched in %r' % filename)
        for number, line in lines:
            self._test_invocation('%s:%i' % (filename, number), line)

    def test_cli(self):
        self._test_doc_file('cli.md')

    def test_install(self):
        self._test_doc_file('install.md')
