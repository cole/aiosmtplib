"""
Backports for older Python versions.
"""

import functools
import sys
import warnings
from collections.abc import Callable
from typing import TYPE_CHECKING, ParamSpec, TypeVar


__all__ = ("deprecated",)


if TYPE_CHECKING:  # pragma: no cover
    from typing_extensions import deprecated
elif sys.version_info >= (3, 13):
    deprecated = warnings.deprecated
else:
    P = ParamSpec("P")
    T = TypeVar("T")

    def deprecated(message: str, /) -> Callable[[Callable[P, T]], Callable[P, T]]:
        """
        Minimal version of ``warnings.deprecated``, for synchronous functions.
        """

        def decorator(func: Callable[P, T]) -> Callable[P, T]:
            @functools.wraps(func)
            def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
                warnings.warn(message, DeprecationWarning, stacklevel=2)
                return func(*args, **kwargs)

            return wrapper

        return decorator
