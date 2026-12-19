import logging
from types import SimpleNamespace

from server.api_server import api_server_start as api_mod


def _make_fake_thread(recorder):
    class FakeThread:
        def __init__(self, target=None, **kwargs):
            self._target = target
            recorder['thread_kwargs'] = kwargs

        def start(self):
            # call target synchronously for test
            if self._target:
                self._target()

    return FakeThread


def test_start_server_passes_debug_true(monkeypatch):
    # Arrange
    # Use the settings helper to provide the value
    monkeypatch.setattr(api_mod, 'get_setting_value', lambda k: True if k == 'FLASK_DEBUG' else None)

    called = {}

    def fake_run(*args, **kwargs):
        called['args'] = args
        called['kwargs'] = kwargs

    monkeypatch.setattr(api_mod, 'app', api_mod.app)
    monkeypatch.setattr(api_mod.app, 'run', fake_run)

    # Replace threading.Thread with a fake that executes target immediately
    FakeThread = _make_fake_thread(called)
    monkeypatch.setattr(api_mod.threading, 'Thread', FakeThread)

    # Prevent updateState side effects
    monkeypatch.setattr(api_mod, 'updateState', lambda *a, **k: None)

    app_state = SimpleNamespace(graphQLServerStarted=0)

    # Act
    api_mod.start_server(12345, app_state)

    # Assert
    assert 'kwargs' in called
    assert called['kwargs']['debug'] is True
    assert called['kwargs']['host'] == '0.0.0.0'
    assert called['kwargs']['port'] == 12345


def test_start_server_passes_debug_false(monkeypatch):
    # Arrange
    monkeypatch.setattr(api_mod, 'get_setting_value', lambda k: False if k == 'FLASK_DEBUG' else None)

    called = {}

    def fake_run(*args, **kwargs):
        called['args'] = args
        called['kwargs'] = kwargs

    monkeypatch.setattr(api_mod, 'app', api_mod.app)
    monkeypatch.setattr(api_mod.app, 'run', fake_run)

    FakeThread = _make_fake_thread(called)
    monkeypatch.setattr(api_mod.threading, 'Thread', FakeThread)

    monkeypatch.setattr(api_mod, 'updateState', lambda *a, **k: None)

    app_state = SimpleNamespace(graphQLServerStarted=0)

    # Act
    api_mod.start_server(22222, app_state)

    # Assert
    assert 'kwargs' in called
    assert called['kwargs']['debug'] is False
    assert called['kwargs']['host'] == '0.0.0.0'
    assert called['kwargs']['port'] == 22222


def test_env_var_overrides_setting(monkeypatch):
    # Arrange
    # Ensure env override is present
    monkeypatch.setenv('FLASK_DEBUG', '1')
    # And the stored setting is False to ensure env takes precedence
    monkeypatch.setattr(api_mod, 'get_setting_value', lambda k: False if k == 'FLASK_DEBUG' else None)

    called = {}

    def fake_run(*args, **kwargs):
        called['args'] = args
        called['kwargs'] = kwargs

    monkeypatch.setattr(api_mod, 'app', api_mod.app)
    monkeypatch.setattr(api_mod.app, 'run', fake_run)

    FakeThread = _make_fake_thread(called)
    monkeypatch.setattr(api_mod.threading, 'Thread', FakeThread)

    monkeypatch.setattr(api_mod, 'updateState', lambda *a, **k: None)

    app_state = SimpleNamespace(graphQLServerStarted=0)

    # Act
    api_mod.start_server(33333, app_state)

    # Assert
    assert 'kwargs' in called
    assert called['kwargs']['debug'] is True
    assert called['kwargs']['host'] == '0.0.0.0'
    assert called['kwargs']['port'] == 33333


def test_start_server_uses_daemon_thread(monkeypatch):
    """A non-daemon thread serving Flask/GraphQL can keep the whole process
    alive even after the main thread dies from an uncaught exception,
    silently masking the crash from the container's PID-based restart
    detection (the process never actually exits, so nothing restarts it).
    The thread must be daemon so a main-thread crash takes the whole
    process down cleanly instead."""
    monkeypatch.setattr(api_mod, 'get_setting_value', lambda k: False if k == 'FLASK_DEBUG' else None)

    def fake_run(*args, **kwargs):
        pass

    monkeypatch.setattr(api_mod, 'app', api_mod.app)
    monkeypatch.setattr(api_mod.app, 'run', fake_run)

    called = {}
    FakeThread = _make_fake_thread(called)
    monkeypatch.setattr(api_mod.threading, 'Thread', FakeThread)

    monkeypatch.setattr(api_mod, 'updateState', lambda *a, **k: None)

    app_state = SimpleNamespace(graphQLServerStarted=0)

    api_mod.start_server(44444, app_state)

    assert called.get('thread_kwargs', {}).get('daemon') is True


# ---------------------------------------------------------------------------
# RedactQueryTokenFilter - werkzeug's per-request logger logs the raw
# request line (query string included) for every request, including
# ?token=<value> on /mcp/sse, /mcp/messages and /health - the two named,
# deliberate query-string-auth exceptions. This filter must redact that
# value before it reaches app.log, regardless of path.
# ---------------------------------------------------------------------------

def _record_with_args(*args):
    record = logging.LogRecord(
        name='werkzeug', level=logging.INFO, pathname=__file__, lineno=1,
        msg='"%s" %s %s', args=args, exc_info=None,
    )
    return record


class TestRedactQueryTokenFilter:
    def test_redacts_token_in_request_line(self):
        record = _record_with_args('GET /mcp/sse?token=supersecret HTTP/1.1', '200', '-')
        assert api_mod.RedactQueryTokenFilter().filter(record) is True
        assert record.args[0] == 'GET /mcp/sse?token=<redacted> HTTP/1.1'
        assert 'supersecret' not in record.getMessage()

    def test_redacts_token_regardless_of_path(self):
        """Not scoped to /mcp/ - /health?token= is the other deliberate
        query-string-auth exception and must be covered too."""
        record = _record_with_args('GET /health?token=supersecret HTTP/1.1', '200', '-')
        api_mod.RedactQueryTokenFilter().filter(record)
        assert record.args[0] == 'GET /health?token=<redacted> HTTP/1.1'

    def test_token_amid_other_query_params_only_token_redacted(self):
        record = _record_with_args('GET /mcp/sse?client=abc&token=supersecret&foo=bar HTTP/1.1', '200', '-')
        api_mod.RedactQueryTokenFilter().filter(record)
        assert record.args[0] == 'GET /mcp/sse?client=abc&token=<redacted>&foo=bar HTTP/1.1'

    def test_redacts_token_containing_quote_character(self):
        """A literal quote inside the token value must not truncate the match
        early and leave the remainder of the credential in the log."""
        record = _record_with_args('GET /mcp/sse?token=sec"ret HTTP/1.1', '200', '-')
        api_mod.RedactQueryTokenFilter().filter(record)
        assert record.args[0] == 'GET /mcp/sse?token=<redacted> HTTP/1.1'
        assert 'sec' not in record.getMessage() and 'ret' not in record.getMessage()

    def test_redacts_token_starting_with_quote(self):
        record = _record_with_args('GET /mcp/sse?token="supersecret HTTP/1.1', '200', '-')
        api_mod.RedactQueryTokenFilter().filter(record)
        assert record.args[0] == 'GET /mcp/sse?token=<redacted> HTTP/1.1'
        assert 'supersecret' not in record.getMessage()

    def test_no_token_leaves_request_line_unchanged(self):
        record = _record_with_args('GET /mcp/sse HTTP/1.1', '200', '-')
        api_mod.RedactQueryTokenFilter().filter(record)
        assert record.args[0] == 'GET /mcp/sse HTTP/1.1'

    def test_non_string_args_pass_through_without_error(self):
        """The status-code and size args in werkzeug's own log call are not
        strings (e.g. an int or "-") - the filter must not choke on them."""
        record = _record_with_args('GET / HTTP/1.1', 200, '-')
        assert api_mod.RedactQueryTokenFilter().filter(record) is True
        assert record.args == ('GET / HTTP/1.1', 200, '-')

    def test_record_with_no_args_is_unaffected(self):
        record = logging.LogRecord(
            name='werkzeug', level=logging.INFO, pathname=__file__, lineno=1,
            msg='plain message, no args', args=None, exc_info=None,
        )
        assert api_mod.RedactQueryTokenFilter().filter(record) is True
        assert record.getMessage() == 'plain message, no args'

    def test_filter_registered_on_werkzeug_logger_by_start_server(self, monkeypatch):
        monkeypatch.setattr(api_mod, 'get_setting_value', lambda k: False if k == 'FLASK_DEBUG' else None)
        monkeypatch.setattr(api_mod, 'app', api_mod.app)
        monkeypatch.setattr(api_mod.app, 'run', lambda *a, **kw: None)
        monkeypatch.setattr(api_mod.threading, 'Thread', _make_fake_thread({}))
        monkeypatch.setattr(api_mod, 'updateState', lambda *a, **k: None)

        werkzeug_logger = logging.getLogger('werkzeug')
        before = list(werkzeug_logger.filters)
        try:
            api_mod.start_server(55555, SimpleNamespace(graphQLServerStarted=0))
            assert any(isinstance(f, api_mod.RedactQueryTokenFilter) for f in werkzeug_logger.filters)
        finally:
            werkzeug_logger.filters = before
