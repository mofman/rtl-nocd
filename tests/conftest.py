import os
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)


def _load(name):
    return bytes.fromhex(open(os.path.join(HERE, "fixtures", name)).read().strip())


@pytest.fixture
def before():
    return _load("w69-before.hex")


@pytest.fixture
def after():
    return _load("w69-after.hex")
