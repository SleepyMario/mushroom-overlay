"""Private local app handoff used by desktop question bars. No prompt logging."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import queue
import socket
import stat
import subprocess
import sys
import threading
import time

MAX_QUESTION_BYTES = 16384


def question_text(value):
    if not isinstance(value, str) or len(value.encode('utf-8')) > MAX_QUESTION_BYTES:
        raise ValueError('Question is too long (maximum 16 KiB).')
    if '\x00' in value:
        raise ValueError('Question contains an invalid character.')
    return value.strip()


def runtime_directory(config_path):
    base = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
    if not base.is_dir() or base.stat().st_uid != os.getuid():
        raise ValueError('A private desktop runtime directory is required.')
    key = hashlib.sha256(str(config_path.resolve()).encode()).hexdigest()[:16]
    path = base / ('qylyn-desktop-' + key)
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Qylyn desktop runtime directory must be private.')
    return path


def read_message(connection):
    data = bytearray()
    while b'\n' not in data:
        chunk = connection.recv(4096)
        if not chunk or len(data) + len(chunk) > MAX_QUESTION_BYTES * 6 + 128:
            raise ValueError('Invalid desktop request.')
        data.extend(chunk)
    message = json.loads(bytes(data).split(b'\n', 1)[0])
    if not isinstance(message, dict) or set(message) != {'question'}:
        raise ValueError('Invalid desktop request.')
    return question_text(message['question'])


def launch(question, config_path):
    question = question_text(question)
    directory = runtime_directory(config_path)
    address = str(directory / 'app.sock')
    payload = (json.dumps({'question': question}, ensure_ascii=False) + '\n').encode()
    child = None
    for _ in range(250):
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(35)
        try:
            connection.connect(address)
        except (FileNotFoundError, ConnectionRefusedError):
            connection.close()
            if child is None:
                child = subprocess.Popen(
                    [sys.executable, '-m', 'kylin_client.desktop', '--serve', str(config_path)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True)
            elif child.poll() not in (None, 0):
                raise ValueError('Cannot open Qylyn. Check the app connection and unlock your password store if needed.')
            time.sleep(0.1)
            continue
        try:
            # Once sent, never retry automatically: avoid duplicate conversations.
            connection.sendall(payload)
            answer = bytearray()
            while b'\n' not in answer and len(answer) < 128:
                chunk = connection.recv(128 - len(answer))
                if not chunk:
                    break
                answer.extend(chunk)
            if answer != b'OK\n':
                raise ValueError('Qylyn could not accept the question. Please try again.')
            return 0
        finally:
            connection.close()
    raise ValueError('Qylyn is taking too long to open. Check its connection or password-store prompt, then try again.')


def serve(config_path):
    from .client import resolve_credentials, check_service, profile_server
    from .window import run_window
    directory = runtime_directory(config_path)
    lock = (directory / 'app.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0
    config = resolve_credentials(json.loads(config_path.read_text()))
    check_service(config)
    # Separate, stable WebKit profile: never contend with an already-open legacy
    # client or overwrite its local drafts. The configured service/archive is shared.
    server, profile = profile_server(config, config_path.parent / 'desktop-bar')
    stopped = threading.Event()
    requests = queue.Queue(maxsize=16)
    url = f'http://127.0.0.1:{server.server_port}/'
    address = directory / 'app.sock'
    address.unlink(missing_ok=True)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(address))
    address.chmod(0o600)
    listener.listen(8)
    listener.settimeout(0.5)

    def receive():
        while not stopped.is_set():
            try:
                connection, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with connection:
                connection.settimeout(3)
                try:
                    question = read_message(connection)
                    accepted = threading.Event()
                    requests.put_nowait((question, accepted))
                    connection.sendall(b'OK\n' if accepted.wait(30) else b'ERROR\n')
                except (OSError, ValueError, queue.Full):
                    try:
                        connection.sendall(b'ERROR\n')
                    except OSError:
                        pass

    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=receive, daemon=True).start()
    try:
        return run_window(url, profile, config_path, stopped, open_requests=requests)
    finally:
        stopped.set()
        listener.close()
        address.unlink(missing_ok=True)
        server.shutdown()
        server.server_close()
        lock.close()


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--serve':
        raise SystemExit(2)
    try:
        raise SystemExit(serve(Path(sys.argv[2])))
    except Exception:
        # Desktop-launch errors must not disclose configuration or prompts.
        raise SystemExit(1)
