import json
from contextlib import chdir
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from kylin_client import desktop


class DesktopTests(unittest.TestCase):
    def test_unicode_and_shell_characters_are_plain_text(self):
        value = '請問 $HOME `touch bad` ; café 🐉'
        left, right = socket.socketpair()
        with left, right:
            left.sendall((json.dumps({'question': value}, ensure_ascii=False)+'\n').encode())
            self.assertEqual(desktop.read_message(right), value)

    def test_invalid_and_oversized_requests(self):
        for value in ['x'*16385, '\x00', None, '龍'*6000]:
            with self.assertRaises(ValueError):
                desktop.question_text(value)
        for value in [{'question':'hi', 'command':'oops'}, [], {'question':3}]:
            left,right=socket.socketpair()
            with left,right:
                left.sendall((json.dumps(value)+'\n').encode())
                with self.assertRaises(ValueError): desktop.read_message(right)

    def test_existing_app_receives_exactly_one_request(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'XDG_RUNTIME_DIR':temp}):
            config=Path(temp)/'config.json'
            directory=desktop.runtime_directory(config)
            # Portage's temporary build paths can exceed AF_UNIX's 108-byte
            # limit. Use a relative alias to the same private socket directory.
            with chdir(directory), patch.object(desktop, 'runtime_directory', return_value=Path('.')):
                server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
                server.bind('app.sock');server.listen(1)
                got=[]
                def receive():
                    conn,_=server.accept()
                    with conn:
                        got.append(desktop.read_message(conn))
                        conn.sendall(b'OK\n')
                worker=threading.Thread(target=receive);worker.start()
                with patch.object(desktop.subprocess,'Popen') as spawn:
                    self.assertEqual(desktop.launch('中文 & question?',config),0)
                    spawn.assert_not_called()
                worker.join(3);server.close()
                self.assertEqual(got,['中文 & question?'])
                self.assertEqual(directory.stat().st_mode & 0o777,0o700)

    def test_lost_ack_is_not_retried(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'XDG_RUNTIME_DIR':temp}):
            config=Path(temp)/'config.json';directory=desktop.runtime_directory(config)
            # Portage's temporary build paths can exceed AF_UNIX's 108-byte
            # limit. Use a relative alias to the same private socket directory.
            with chdir(directory), patch.object(desktop, 'runtime_directory', return_value=Path('.')):
                server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
                server.bind('app.sock');server.listen(1)
                got=[]
                def receive():
                    conn,_=server.accept()
                    with conn:got.append(desktop.read_message(conn))
                worker=threading.Thread(target=receive);worker.start()
                with self.assertRaises(ValueError):desktop.launch('one question',config)
                worker.join(3);server.close()
                self.assertEqual(got,['one question'])

    def test_unsafe_runtime_directory_rejected(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'XDG_RUNTIME_DIR':temp}):
            config=Path(temp)/'config.json';directory=desktop.runtime_directory(config)
            directory.chmod(0o755)
            with self.assertRaises(ValueError):desktop.runtime_directory(config)
