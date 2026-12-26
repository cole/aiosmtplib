"""
Backports for older Python versions.
"""

import builtins
import functools
import sys
import warnings
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar, Union


__all__ = ("deprecated", "sentinel")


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


if TYPE_CHECKING:  # pragma: no cover
    from typing_extensions import Sentinel as sentinel
elif sys.version_info >= (3, 15):
    sentinel = builtins.sentinel
else:

    class sentinel:
        """
        Minimal version of the ``sentinel`` builtin (PEP 661).
        """

        def __init__(self, name: str, /) -> None:
            self.__name__ = self.__qualname__ = name
            self.__module__ = sys._getframe(1).f_globals["__name__"]

        def __repr__(self) -> str:
            return self.__name__

        def __reduce__(self) -> str:
            return self.__name__

        # Annotations are evaluated on import before Python 3.14
        def __or__(self, other: Any) -> Any:
            return Union[self, other]  # noqa: UP007

        def __ror__(self, other: Any) -> Any:
            return Union[other, self]  # noqa: UP007
