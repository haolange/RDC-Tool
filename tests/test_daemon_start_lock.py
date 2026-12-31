from __future__ import annotations

import errno
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from gpu_tool import cli
from gpu_tool.core.contracts import canonical_exception
from gpu_tool.daemon import client
from gpu_tool.platform import locks


@pytest.fixture(autouse=True)
def lock_dir(monkeypatch, tmp_path):
    monkeypatch.setenv('GPU_TOOL_INTERMEDIATE_ROOT', str(tmp_path))


class FakeBackend:
    """Scripted lock primitive: each entry is True, False (contention) or an exception."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []

    def try_lock(self, fd):
        self.calls.append('try')
        outcome = self.script.pop(0) if self.script else True
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def unlock(self, fd):
        self.calls.append('unlock')


@pytest.fixture
def fake_clock(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(locks.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(locks.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    return clock


def test_nonblocking_retry_and_unlock(monkeypatch, fake_clock):
    backend = FakeBackend(False, False, True)
    monkeypatch.setattr(locks, '_os', backend)
    with client._locked_daemon_start('retry'):
        assert fake_clock[0] == pytest.approx(.1)
    assert backend.calls == ['try', 'try', 'try', 'unlock']


@pytest.mark.parametrize('failure', [OSError(errno.EBADF, 'bad descriptor'), OSError(errno.EINVAL, 'bad argument'), OSError(errno.EIO, 'I/O'), KeyboardInterrupt()])
def test_non_contention_and_interrupt_release_mutex(monkeypatch, failure):
    real_backend = locks._os
    monkeypatch.setattr(locks, '_os', FakeBackend(failure))
    monkeypatch.setattr(locks.time, 'sleep', lambda _: pytest.fail('must not retry'))
    with pytest.raises(type(failure)):
        with client._locked_daemon_start('failed'):
            pytest.fail('entered')
    monkeypatch.setattr(locks, '_os', real_backend)
    with client._locked_daemon_start('failed'):
        pass


def test_timeout_never_enters_startup_or_unlocks(monkeypatch, fake_clock):
    backend = FakeBackend(*([False] * 100))
    monkeypatch.setattr(locks, '_os', backend)
    monkeypatch.setattr(client, 'DAEMON_START_LOCK_TIMEOUT_S', .125)
    monkeypatch.setattr(client, '_ensure_daemon_locked', lambda **kw: pytest.fail('startup entered'))
    with pytest.raises(client.DaemonStartLockTimeout) as caught:
        client.ensure_daemon(context='busy')
    assert fake_clock[0] == pytest.approx(.125)
    assert set(backend.calls) == {'try'}
    payload = canonical_exception('gpu_tool.cli', caught.value, transport='cli')
    assert payload['error']['code'] == 'daemon_start_lock_timeout'
    assert caught.value.details['waiting_for'] == 'file_lock'
    assert caught.value.details['elapsed_seconds'] == pytest.approx(.125)


def test_thread_mutex_and_file_retry_share_one_deadline(monkeypatch, fake_clock):
    class Mutex:
        def acquire(self, *, timeout):
            assert timeout == pytest.approx(.2)
            fake_clock[0] += .15
            return True
        def release(self):
            fake_clock.append('released')
    path = client.state_path('deadline').with_suffix('.start.lock')
    key = os.path.normcase(str(path.resolve()))
    monkeypatch.setattr(locks, '_MUTEXES', {key: Mutex()})
    monkeypatch.setattr(locks, '_os', FakeBackend(*([False] * 100)))
    monkeypatch.setattr(client, 'DAEMON_START_LOCK_TIMEOUT_S', .2)
    with pytest.raises(client.DaemonStartLockTimeout):
        with client._locked_daemon_start('deadline'):
            pytest.fail('entered')
    assert fake_clock == [pytest.approx(.2), 'released']


def test_thread_wait_is_bounded_and_other_context_is_independent(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def hold():
        with client._locked_daemon_start('thread'):
            entered.set()
            assert release.wait(5)
    owner = threading.Thread(target=hold)
    owner.start()
    try:
        assert entered.wait(5)
        monkeypatch.setattr(client, 'DAEMON_START_LOCK_TIMEOUT_S', .1)
        with pytest.raises(client.DaemonStartLockTimeout) as caught:
            with client._locked_daemon_start('thread'):
                pytest.fail('entered')
        assert caught.value.details['waiting_for'] == 'thread_mutex'
        with client._locked_daemon_start('other'):
            pass
    finally:
        release.set()
        owner.join(5)
    assert not owner.is_alive()


def test_file_open_failure_releases_thread_mutex(monkeypatch):
    real_open = Path.open
    def fail(path, *args, **kwargs):
        if path.suffix == '.lock':
            raise PermissionError('fixture denied')
        return real_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', fail)
    with pytest.raises(PermissionError):
        with client._locked_daemon_start('open'):
            pytest.fail('entered')
    monkeypatch.setattr(Path, 'open', real_open)
    with client._locked_daemon_start('open'):
        pass


def test_body_failure_unlocks(monkeypatch):
    with pytest.raises(RuntimeError, match='body'):
        with client._locked_daemon_start('body'):
            raise RuntimeError('body')
    with client._locked_daemon_start('body'):
        pass


def test_body_lock_timeout_is_not_reported_as_start_contention(monkeypatch):
    inner = locks.LockTimeout(Path('inner.lock'), 'file_lock', 1.0, 1.0)
    with pytest.raises(locks.LockTimeout) as caught:
        with client._locked_daemon_start('body-timeout'):
            raise inner
    assert caught.value is inner


def test_cli_start_timeout_does_not_clean_state(monkeypatch, capsys):
    cleaned = []
    monkeypatch.setattr(cli, 'cleanup_stale_daemon_states', lambda **kw: cleaned.append(kw))
    def timeout(**kw):
        raise client.DaemonStartLockTimeout('cli-busy', 'file_lock', 30.0, 30)
    monkeypatch.setattr(cli, 'ensure_daemon', timeout)
    monkeypatch.setattr(sys, 'argv', ['gpu-tool', '--daemon-context', 'cli-busy', 'daemon', 'start'])
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code == cli.EXIT_RUNTIME_ERR
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'daemon_start_lock_timeout'
    assert cleaned == []


_CHILD = r'''
import json,os,sys,time
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from gpu_tool.daemon import client
from gpu_tool.platform import process
mode=sys.argv[3]
if mode=='hold':
 with client._locked_daemon_start('shared'):
  print('locked',flush=True)
  sys.stdin.readline()
elif mode=='wait':
 print('waiting',flush=True)
 start=time.monotonic()
 with client._locked_daemon_start('shared'):
  print(json.dumps({'elapsed':time.monotonic()-start}),flush=True)
else:
 if mode=='slow':
  real_wait=client._wait_for_daemon_ready
  def wait(state):
   print('spawned',flush=True)
   sys.stdin.readline()
   return real_wait(state)
  client._wait_for_daemon_ready=wait
 print('starting',flush=True)
 started=time.monotonic()
 try:
  ok,message,state=client.ensure_daemon(context='shared',owner_pid=int(sys.argv[4]))
 except client.DaemonStartLockTimeout as exc:
  if mode!='bounded':raise
  print(json.dumps({'code':exc.code,'elapsed':time.monotonic()-started}),flush=True)
  sys.exit(0)
 print(json.dumps({'ok':ok,'pid':state.get('pid'),'birth':process.identify(state['pid']).birth,'elapsed':time.monotonic()-started}),flush=True)
'''


def _spawn(tmp_path, mode):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, GPU_TOOL_INTERMEDIATE_ROOT=str(tmp_path))
    state = tmp_path / 'runtime' / 'gpu_tool_cli'
    return subprocess.Popen([sys.executable, '-u', '-c', _CHILD, str(root), str(state), mode, str(os.getpid())],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)


def _line(process, timeout=20):
    result = queue.Queue()
    reader = threading.Thread(target=lambda: result.put(process.stdout.readline()), daemon=True)
    reader.start()
    try:
        text = result.get(timeout=timeout)
    except queue.Empty:
        process.kill()
        process.wait(timeout=5)
        reader.join(5)
        pytest.fail('child did not publish its barrier')
    reader.join(5)
    assert text, process.stderr.read()
    return text.strip()


def _stop_forensics(context):
    """What the OS reports about a daemon whose stop could not be confirmed."""
    from gpu_tool import daemon_state
    from gpu_tool.platform import process
    try:
        state = daemon_state.load_state(context)
    except Exception as exc:  # noqa: BLE001 - reported, not handled
        return {'state': repr(exc)}
    if not state:
        return {'state': 'missing'}
    pid = state['pid']
    report = {'pid': pid, 'probe': process.probe(daemon_state.daemon_process(state)).value,
              'endpoint_exists': Path(state['endpoint']).exists()}
    proc = Path('/proc') / str(pid)
    try:
        status = (proc / 'status').read_text(errors='replace').splitlines()
        report['status'] = [line for line in status if line.split(':')[0] in {'State', 'PPid', 'Threads', 'SigPnd', 'ShdPnd'}]
        report['threads'] = {task.name: (task / 'stat').read_text().rsplit(') ', 1)[1].split()[0] + ' ' + (task / 'wchan').read_text()
                             for task in (proc / 'task').iterdir()}
    except OSError as exc:
        report['proc'] = repr(exc)
    try:
        report['status_request'] = client.daemon_request('status', params={}, state=state, context=context, timeout=2).get('ok')
    except Exception as exc:  # noqa: BLE001 - reported, not handled
        report['status_request'] = repr(exc)
    return report


def _clear_and_stop(context):
    cleared = client.clear_context(context)
    assert cleared[0], cleared
    started = time.monotonic()
    stopped, message = client.stop_daemon(context)
    assert stopped, {'message': message, 'elapsed_s': round(time.monotonic() - started, 2), **_stop_forensics(context)}


def _close(*processes):
    for process in processes:
        if process:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()


def test_process_wait_survives_old_crt_retry_window(tmp_path):
    owner = _spawn(tmp_path, 'hold')
    waiter = None
    try:
        assert _line(owner) == 'locked'
        waiter = _spawn(tmp_path, 'wait')
        assert _line(waiter) == 'waiting'
        time.sleep(15)
        assert waiter.poll() is None
        owner.stdin.write('release\n')
        owner.stdin.flush()
        result = json.loads(_line(waiter))
        assert 14 <= result['elapsed'] < 30
        owner.wait(timeout=5)
        waiter.wait(timeout=5)
        assert owner.returncode == waiter.returncode == 0
    finally:
        _close(waiter, owner)


def test_process_owner_exit_releases_lock(tmp_path):
    owner = _spawn(tmp_path, 'hold')
    try:
        assert _line(owner) == 'locked'
        owner.kill()
        owner.wait(timeout=5)
        waiter = _spawn(tmp_path, 'wait')
        try:
            assert _line(waiter) == 'waiting'
            assert json.loads(_line(waiter))['elapsed'] < 5
            waiter.wait(timeout=5)
        finally:
            _close(waiter)
    finally:
        _close(owner)


def test_slow_real_daemon_is_reused_across_processes(monkeypatch, tmp_path):
    monkeypatch.setenv('GPU_TOOL_INTERMEDIATE_ROOT', str(tmp_path))
    owner = _spawn(tmp_path, 'slow')
    waiter = None
    try:
        assert _line(owner) == 'starting'
        assert _line(owner) == 'spawned'
        waiter = _spawn(tmp_path, 'normal')
        assert _line(waiter) == 'starting'
        time.sleep(15)
        assert waiter.poll() is None
        owner.stdin.write('release\n')
        owner.stdin.flush()
        one, two = json.loads(_line(owner)), json.loads(_line(waiter))
        assert one['ok'] and two['ok']
        assert one['pid'] == two['pid']
        assert one['birth'] == two['birth']
        assert 14 <= two['elapsed'] < 30
        owner.wait(timeout=5)
        waiter.wait(timeout=5)
    finally:
        _close(waiter, owner)
        _clear_and_stop('shared')


def test_process_default_deadline_preserves_slow_live_owner(monkeypatch, tmp_path):
    from gpu_tool.platform import process
    monkeypatch.setenv('GPU_TOOL_INTERMEDIATE_ROOT', str(tmp_path))
    owner = _spawn(tmp_path, 'slow')
    waiter = None
    try:
        assert _line(owner) == 'starting'
        assert _line(owner) == 'spawned'
        # Readiness publication is blocked only in the test-side caller.
        deadline = time.monotonic() + 10
        state = {}
        while not state and time.monotonic() < deadline:
            state = client.load_state('shared')
            time.sleep(.05)
        assert state
        birth = process.identify(state['pid']).birth
        waiter = _spawn(tmp_path, 'bounded')
        assert _line(waiter) == 'starting'
        result = json.loads(_line(waiter, timeout=40))
        assert result['code'] == 'daemon_start_lock_timeout'
        assert 29 <= result['elapsed'] < 35
        assert owner.poll() is None
        # Assert the original live owner through its authenticated connection,
        # not a single unqualified read of a concurrently published state file.
        response = client.daemon_request('status', params={}, state=state, context='shared', timeout=2)
        assert response['ok']
        current = response['result']['state']
        assert (current['pid'], current['endpoint']) == (state['pid'], state['endpoint'])
        assert process.identify(current['pid']).birth == birth
        owner.stdin.write('release\n')
        owner.stdin.flush()
        published = json.loads(_line(owner))
        assert published['ok'] and published['pid'] == state['pid']
        owner.wait(timeout=5)
        waiter.wait(timeout=5)
    finally:
        _close(waiter, owner)
        _clear_and_stop('shared')


def test_mutex_registry_wait_also_uses_acquisition_deadline(monkeypatch):
    registry = threading.Lock()
    registry.acquire()
    monkeypatch.setattr(locks, '_MUTEXES_GUARD', registry)
    monkeypatch.setattr(client, 'DAEMON_START_LOCK_TIMEOUT_S', .05)
    try:
        with pytest.raises(client.DaemonStartLockTimeout) as caught:
            with client._locked_daemon_start('registry'):
                pytest.fail('entered')
        assert caught.value.details['waiting_for'] == 'thread_mutex'
    finally:
        registry.release()
