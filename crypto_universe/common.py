from __future__ import annotations

import argparse
import asyncio
import errno
import json
import logging
import math
import re
import shutil
import socket
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal, DecimalException
from http.client import IncompleteRead
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlsplit

OUTPUT_DIR = Path("output")
logger = logging.getLogger(__name__)


def build_output_parser(description: str, prefix: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--output",
        default=default_output_path(prefix),
        help=f"JSON output path, or '-' for stdout (default: output/{prefix}.json)",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=20.0,
        help="HTTP timeout for each REST request",
    )
    parser.add_argument(
        "--indent",
        type=int,
        default=2,
        help="JSON indentation",
    )
    return parser


def today_output_dir() -> Path:
    return OUTPUT_DIR


def default_output_path(prefix: str) -> str:
    return str(today_output_dir() / f"{prefix}.json")


def clean_output_dir() -> None:
    """Ensure output/ exists and remove legacy dated subdirectories and Latest.* files."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for child in OUTPUT_DIR.iterdir():
        if child.is_dir() and re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", child.name):
            shutil.rmtree(child)
            continue
        if child.is_file() and child.name in {"Latest.md", "Latest.json"}:
            child.unlink()


clean_today_output_dir = clean_output_dir


def generated_at_utc() -> str:
    return datetime.now(tz=UTC).replace(microsecond=0).isoformat()


def is_transient_network_error(error: Exception) -> bool:
    # urllib wraps connection failures, but reads can fail directly on the socket.
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, (TimeoutError, ConnectionError, IncompleteRead)):
        return True
    return isinstance(reason, OSError) and reason.errno in {
        errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, socket.EAI_AGAIN,
    }


async def fetch_json(url: str, timeout_seconds: float, *, extra_headers: dict[str, str] | None = None,
                     response_headers: dict[str, str] | None = None, json_body: dict | None = None) -> Any:
    """Retry transient failures on public, read-only requests, including JSON queries."""
    for attempt in range(1, 4):
        try:
            return await asyncio.to_thread(fetch_json_sync, url, timeout_seconds, extra_headers=extra_headers,
                                           response_headers=response_headers, json_body=json_body)
        except (OSError, IncompleteRead) as exc:
            if attempt == 3 or not is_transient_network_error(exc):
                raise
            endpoint = urlsplit(url)
            logger.warning("%s %s%s failed (attempt %d/3): %s. Retrying in %ds",
                           "POST" if json_body is not None else "GET",
                           endpoint.hostname, endpoint.path, attempt, exc, attempt)
            await asyncio.sleep(attempt)


def fetch_json_sync(url: str, timeout_seconds: float, *, extra_headers: dict[str, str] | None = None,
                    response_headers: dict[str, str] | None = None, json_body: dict | None = None) -> Any:
    headers = {
        "Accept": "application/json",
        "User-Agent": "crypto-universe/0.1.0",
    }
    data = None
    if json_body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(json_body, allow_nan=False).encode("utf-8")
    if extra_headers:
        headers.update(extra_headers)
    request = urllib.request.Request(url, headers=headers, data=data)
    with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
        payload = json.load(response)
        if response_headers is not None:
            response_headers.update((name.lower(), value) for name, value in response.headers.items())
        return payload


def write_json(payload: dict[str, Any], output_path: str, indent: int) -> str:
    text = json.dumps(payload, indent=indent, sort_keys=False)
    if output_path == "-":
        print(text)
        return "stdout"

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return str(path)


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().upper()


def normalize_symbol(value: Any) -> str:
    return normalize_text(value)


def string_or_none(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def nonnegative_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return n if math.isfinite(n) and n >= 0 else None


def int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def transfer_enabled(value: Any) -> bool | None:
    """Parse explicit wallet flags, preserving unreported or unfamiliar values."""
    return {"TRUE": True, "FALSE": False, "1": True, "0": False}.get(normalize_text(value))


def coerce_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = normalize_text(value)
    if text in {"TRUE", "T", "YES", "Y", "1"}:
        return True
    if text in {"FALSE", "F", "NO", "N", "0", ""}:
        return False
    return default


def normalize_permission_list(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {normalize_text(item) for item in value if normalize_text(item)}


def normalize_permission_sets(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    flattened: set[str] = set()
    for item in value:
        if isinstance(item, list):
            flattened.update(normalize_permission_list(item))
    return flattened


def decimal_or_none(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
    except DecimalException:
        return None
    return number if number.is_finite() else None


def price_tick(value: Any) -> str | None:
    """Smallest price increment as a plain decimal string, e.g. 0.00000001."""
    tick = decimal_or_none(value)
    return f"{tick.normalize():f}" if tick is not None and tick > 0 else None


def price_tick_from_decimals(value: Any) -> str | None:
    """Convert a number of price decimals to a tick, e.g. 2 -> 0.01."""
    decimals = decimal_or_none(value)
    if decimals is None or decimals != decimals.to_integral_value() or not 0 <= decimals <= 30:
        return None
    return price_tick(Decimal(1).scaleb(-int(decimals)))


def price_tick_from_significant_digits(price: Decimal | None, digits: int, max_decimals: int) -> str | None:
    """Tick at a price limited to both significant digits and decimal places."""
    if price is None or price <= 0:
        return None
    return price_tick(Decimal(1).scaleb(max(price.adjusted() - digits + 1, -max_decimals)))


def reference_price(ticker: dict[str, Any] | None) -> Decimal | None:
    """Midpoint of valid quotes, otherwise the last or mark price."""
    if not ticker:
        return None
    bid, ask = decimal_or_none(ticker.get("bid_price")), decimal_or_none(ticker.get("ask_price"))
    if bid is not None and ask is not None and 0 < bid <= ask:
        return (bid + ask) / 2
    for field in ("last_price", "mark_price"):
        price = decimal_or_none(ticker.get(field))
        if price is not None and price > 0:
            return price
    return None


def pair_key(base_asset: str, quote_asset: str) -> str:
    return f"{base_asset}/{quote_asset}"


def build_volume_by_symbol(payload: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, list):
        raise TypeError(f"unexpected ticker/24hr payload type: {type(payload)!r}")

    volume_by_symbol: dict[str, dict[str, Any]] = {}
    for row in payload:
        if not isinstance(row, dict):
            continue
        symbol = normalize_symbol(row.get("symbol"))
        if not symbol:
            continue
        volume_by_symbol[symbol] = {
            "symbol": symbol,
            "last_price": string_or_none(row.get("lastPrice")),
            "bid_price": string_or_none(row.get("bidPrice")),
            "ask_price": string_or_none(row.get("askPrice")),
            "base_volume": string_or_none(row.get("volume")),
            "quote_volume": string_or_none(row.get("quoteVolume")),
            "open_time_ms": int_or_none(row.get("openTime")),
            "close_time_ms": int_or_none(row.get("closeTime")),
            "trade_count": int_or_none(row.get("count")),
        }
    return volume_by_symbol


def extract_symbol_rows(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise TypeError(f"unexpected exchangeInfo payload type: {type(payload)!r}")
    rows = payload.get("symbols")
    if not isinstance(rows, list):
        raise TypeError("exchangeInfo response does not contain a symbols list")
    return [row for row in rows if isinstance(row, dict)]


def validate_common_args(args: argparse.Namespace) -> None:
    if args.timeout_seconds <= 0:
        raise SystemExit("timeout_seconds must be > 0")
    if args.indent < 0:
        raise SystemExit("indent must be >= 0")
