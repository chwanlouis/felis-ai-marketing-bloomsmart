from abc import ABC, abstractmethod
from typing import Any
from guiderail.implementation import (
    COPILOT_GUARDRAIL_TEXT,
    ImplementationError,
    SingleInstanceMeta,
    framework_core,
)


@framework_core
class ServiceBaseClass(ABC, metaclass=SingleInstanceMeta):
    """
    ServiceBaseClass for all domain services.
    - Enforces single instantiation per process via SingleInstanceMeta.
    - Locks instance attributes after __init__ (except lazy_property caches).
    - Prevents subclasses from overriding core framework methods.
    - Enforces subclass naming conventions at import time.
    """

    _FROZEN_FLAG = "_is_frozen"
    _PROTECTED_METHODS = frozenset({"__setattr__", "__delattr__"})

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)

        # 1. Inject Copilot guardrail into every subclass docstring automatically
        existing_doc = (cls.__doc__ or "").strip()
        guardrail = f"{COPILOT_GUARDRAIL_TEXT} ({cls.__name__})"
        if guardrail not in existing_doc:
            cls.__doc__ = f"{existing_doc}\n\n    {guardrail}".strip()

        # 2. Enforce strict naming convention for non-abstract subclasses
        if not getattr(cls, "__abstractmethods__", None) and not cls.__name__.endswith("Service"):
            raise ImplementationError(
                f"Concrete service '{cls.__name__}' must end with 'Service'."
            )

        # 3. Prevent subclasses from overriding locked base methods
        for method_name in ServiceBaseClass._PROTECTED_METHODS:
            if method_name in cls.__dict__:
                raise ImplementationError(
                    f"Subclass '{cls.__name__}' is forbidden from overriding '{method_name}'."
                )

    def __init__(self) -> None:
        # Allow subclass __init__ to set dependencies, then freeze via __post_init__ or end of __init__
        object.__setattr__(self, self._FROZEN_FLAG, False)

    def _freeze(self) -> None:
        """Call at the end of subclass __init__ (or automate via metaclass) to lock state."""
        object.__setattr__(self, self._FROZEN_FLAG, True)

    def __setattr__(self, name: str, value: Any) -> None:
        # Permit lazy_property cache writes (_cache_*) even after freezing
        if getattr(self, self._FROZEN_FLAG, False) and not name.startswith("_cache_"):
            raise ImplementationError(
                f"Cannot modify attribute '{name}' on frozen service '{self.__class__.__name__}'."
            )
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        if getattr(self, self._FROZEN_FLAG, False):
            raise ImplementationError(
                f"Cannot delete attribute '{name}' on frozen service '{self.__class__.__name__}'."
            )
        super().__delattr__(name)
