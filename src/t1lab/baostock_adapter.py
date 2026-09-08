"""Optional BaoStock SDK, isolated to bound even an SDK socket/EOF hang."""

import importlib
import multiprocessing
import sys
import time
from contextlib import redirect_stdout
from datetime import datetime
from importlib.metadata import version
from multiprocessing.connection import Connection
from typing import Any, Dict, List, Optional, Protocol

from .daily_data import DailyDataError, SHANGHAI


class DailySource(Protocol):
    version: str

    def query(self, method: str, **params: str) -> List[Dict[str, str]]: ...


def result_rows(result: Any) -> List[Dict[str, str]]:
    if result is None or result.error_code != "0":
        raise DailyDataError("BaoStock error {}: {}".format(
            getattr(result, "error_code", "no-result"), getattr(result, "error_msg", "")))
    fields = list(result.fields)
    if not fields or len(set(fields)) != len(fields):
        raise DailyDataError("BaoStock returned invalid field names")
    rows = []
    while result.next():
        if result.error_code != "0":
            raise DailyDataError("BaoStock pagination error: " + result.error_msg)
        values = result.get_row_data()
        if len(values) != len(fields):
            raise DailyDataError("BaoStock row width differs from schema")
        rows.append(dict(zip(fields, values)))
    if result.error_code != "0":
        raise DailyDataError("BaoStock pagination error: " + result.error_msg)
    return rows


def _worker(connection: Connection) -> None:
    # The SDK holds process-global sessions. Each adapter owns one serial worker.
    try:
        with redirect_stdout(sys.stderr):
            sdk = importlib.import_module("baostock")
            sockets: Any = importlib.import_module("baostock.util.socketutil")
            original_send = sockets.send_msg

            def checked_send(message: str) -> str:
                response = original_send(message)
                # The SDK can otherwise mistake a failed next-page request for EOF.
                if not response or not response.strip():
                    raise ConnectionError("BaoStock empty transport response")
                return str(response)

            sockets.send_msg = checked_send
            login = sdk.login()
            if login.error_code != "0":
                raise DailyDataError("BaoStock login: " + login.error_msg)
            connection.send({"version": version("baostock")})
            while True:
                request = connection.recv()
                if request is None:
                    sdk.logout()
                    return
                method, params = request
                rows = result_rows(getattr(sdk, method)(**params))
                connection.send({"rows": rows, "received_at": datetime.now(SHANGHAI).isoformat()})
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        connection.send({"error": "{}: {}".format(type(exc).__name__, exc)})
    finally:
        connection.close()


class BaoStockSource:
    def __init__(self, timeout_seconds: float = 30, retries: int = 2) -> None:
        if not 0 < timeout_seconds <= 300 or not 0 <= retries <= 5:
            raise DailyDataError("invalid BaoStock timeout/retries")
        self.timeout_seconds = timeout_seconds
        self.retries = retries
        self.version = "not-connected"
        self._process: Any = None
        self._connection: Optional[Connection] = None

    def __enter__(self) -> "BaoStockSource":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _receive(self) -> Dict[str, Any]:
        assert self._connection is not None
        if not self._connection.poll(self.timeout_seconds):
            raise TimeoutError("BaoStock timed out after {}s".format(self.timeout_seconds))
        response: Dict[str, Any] = self._connection.recv()
        if "error" in response:
            raise DailyDataError(response["error"])
        return response

    def _start(self) -> None:
        context = multiprocessing.get_context("spawn")
        self._connection, child = context.Pipe()
        self._process = context.Process(target=_worker, args=(child,), daemon=True)
        self._process.start()
        child.close()
        self.version = self._receive()["version"]

    def query(self, method: str, **params: str) -> List[Dict[str, str]]:
        if method not in ("query_trade_dates", "query_stock_basic", "query_history_k_data_plus"):
            raise DailyDataError("unsupported BaoStock method: " + method)
        error = ""
        for attempt in range(self.retries + 1):
            try:
                if self._process is None:
                    self._start()
                assert self._connection is not None
                self._connection.send((method, params))
                rows: List[Dict[str, str]] = self._receive()["rows"]
                return rows
            except (DailyDataError, OSError, EOFError, TimeoutError) as exc:
                error = str(exc)
                self.close()
                if attempt < self.retries:
                    time.sleep(min(attempt + 1, 3))
        raise DailyDataError("{} failed after {} attempts: {}".format(
            method, self.retries + 1, error))

    def close(self) -> None:
        if self._connection is not None:
            try:
                self._connection.send(None)
            except (OSError, EOFError):
                pass
        if self._process is not None:
            self._process.join(timeout=0.2)
            if self._process.is_alive():
                self._process.terminate()
                self._process.join(timeout=1)
            if self._process.is_alive():
                self._process.kill()
                self._process.join(timeout=1)
        if self._connection is not None:
            self._connection.close()
        self._process = None
        self._connection = None
