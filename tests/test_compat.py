"""
Tests for backported features.
"""

import copy
import inspect
import pickle
from typing import get_args, get_type_hints

from aiosmtplib import SMTP
from aiosmtplib.typing import UNSET


def test_unset_repr() -> None:
    assert repr(UNSET) == "UNSET"
    assert str(inspect.signature(SMTP.noop).parameters["timeout"]).endswith("= UNSET")


def test_unset_identity_preserved() -> None:
    assert copy.copy(UNSET) is UNSET
    assert copy.deepcopy(UNSET) is UNSET
    assert pickle.loads(pickle.dumps(UNSET)) is UNSET


def test_unset_in_type_hints() -> None:
    timeout_hint = get_type_hints(SMTP.noop)["timeout"]

    assert get_args(timeout_hint) == (float, UNSET, type(None))
    assert get_args(UNSET | None) == (UNSET, type(None))
