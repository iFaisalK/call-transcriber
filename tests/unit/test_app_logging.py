import logging

from call_transcriber.core.app_logging import setup_logging


def test_log_file_is_written_in_the_app_data_folder(tmp_path):
    path = setup_logging(tmp_path)
    try:
        logging.getLogger("call_transcriber.test").info("hello from the test")
        for handler in logging.getLogger().handlers:
            handler.flush()
        assert path == tmp_path / "logs" / "call-transcriber.log"
        assert "hello from the test" in path.read_text(encoding="utf-8")
    finally:
        setup_logging(None)


def test_setting_up_twice_does_not_duplicate_lines(tmp_path):
    try:
        setup_logging(tmp_path)
        path = setup_logging(tmp_path)
        logging.getLogger("call_transcriber.test").info("only once")
        for handler in logging.getLogger().handlers:
            handler.flush()
        assert path.read_text(encoding="utf-8").count("only once") == 1
    finally:
        setup_logging(None)
