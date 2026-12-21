import logging
import logging.config
from typing import Any

LOGGING_CONFIG: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,

    "formatters": {
        "request": {
            "format": (
                "%(asctime)s "
                "%(name)-18s "
                "%(levelname)-8s; "
                "%(message)s | "
                "method=%(method)s "
                "ip=%(ip_address)s "
                "path=%(path)s"
            ),
        },
        "response": {
            "format": (
                "%(asctime)s "
                "%(name)-18s "
                "%(levelname)-8s; "
                "%(message)s | "
                "method=%(method)s "
                "ip=%(ip_address)s "
                "path=%(path)s "
                "status=%(status_code)s "
                "duration=%(duration)s"
            ),
        },
        "exception": {
            "format": (
                "%(asctime)s "
                "%(name)-18s "
                "%(levelname)-8s; "
                "%(message)s"
            ),
        },
    },

    "handlers": {
        "request_console": {
            "class": "logging.StreamHandler",
            "formatter": "request",
        },
        "response_console": {
            "class": "logging.StreamHandler",
            "formatter": "response",
        },
        "exception_console": {
            "class": "logging.StreamHandler",
            "formatter": "exception",
        },
    },

    "loggers": {
        "request.incoming": {
            "handlers": ["request_console"],
            "level": "INFO",
            "propagate": False,
        },
        "request.outgoing": {
            "handlers": ["response_console"],
            "level": "INFO",
            "propagate": False,
        },
        "app.exceptions": {
            "handlers": ["exception_console"],
            "level": "ERROR",
            "propagate": False,
        },
    },
}


def setup_logging() -> None:
    logging.config.dictConfig(LOGGING_CONFIG)
