import signal

from call_transcriber.gui.app import install_quit_on_signals


def test_terminate_signal_quits_cleanly(qapp):
    calls = []
    previous = signal.getsignal(signal.SIGTERM)
    try:
        install_quit_on_signals(lambda: calls.append("quit"))
        handler = signal.getsignal(signal.SIGTERM)
        handler(signal.SIGTERM, None)
        assert calls == ["quit"]
    finally:
        signal.signal(signal.SIGTERM, previous)
