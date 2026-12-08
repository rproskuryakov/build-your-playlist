import pytest

from app import prompt_parser
from app.main import playlist_limiter


@pytest.fixture(autouse=True)
def fresh_process_state():
    """The playlist limiter and the parsed-prompt cache live for the whole process."""
    playlist_limiter.reset()
    prompt_parser.clear_cache()
    yield
