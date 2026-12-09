"""Options of the whole test suite. pytest takes an option only from a conftest.py it reads before it collects, and
from the root that is this one, not tests/stat/conftest.py."""


def pytest_addoption(parser):
    parser.addoption("--update-golden", action="store_true", default=False,
                     help="write the current output to tests/stat/golden/ instead of comparing with it")
