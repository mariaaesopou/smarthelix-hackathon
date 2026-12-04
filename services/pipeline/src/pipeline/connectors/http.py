"""A small JSON client with retries; the standard library is enough for the sources."""

import datetime
import email.utils
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

RETRYABLE = {429, 500, 502, 503, 504}
# Public APIs ask clients to say who they are, and some refuse Python's default one outright
# (OpenStreetMap's Overpass answers 406 to "Python-urllib").
USER_AGENT = "SmartHelix/0.1 (university hackathon project)"


class SourceUnavailable(Exception):
    """The source kept failing; the run may be retried later (exit code 75).

    `retry_after_s` is the source's last Retry-After hint, passed on to the queue.
    """

    def __init__(self, message: str, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After is either delta-seconds or an HTTP date; anything else is ignored."""
    if not value:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return max((when - datetime.datetime.now(datetime.timezone.utc)).total_seconds(), 0.0)


def get_json(url: str, params: dict[str, Any] | None = None, *, attempts: int = 5,
             timeout: float = 30, sleep=time.sleep, headers: dict[str, str] | None = None) -> Any:
    """GET url and parse JSON. Retries 429 and 5xx, honouring Retry-After, with backoff.

    `headers` are sent as well, such as an API key; they are never put in an error message.
    """
    full = f"{url}?{urllib.parse.urlencode(params)}" if params else url
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(full, headers={"User-Agent": USER_AGENT, **(headers or {})})
            with urllib.request.urlopen(request, timeout=timeout) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code not in RETRYABLE or attempt == attempts:
                if err.code in RETRYABLE:
                    raise SourceUnavailable(f"{err.code} from {url}",
                                            parse_retry_after(err.headers.get("Retry-After"))) from err
                raise
            wait = parse_retry_after(err.headers.get("Retry-After"))
            if wait is None:
                wait = 2 ** attempt
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt == attempts:
                raise SourceUnavailable(f"cannot reach {url}") from err
            wait = 2 ** attempt
        sleep(min(wait, 60))
    raise AssertionError("unreachable")
