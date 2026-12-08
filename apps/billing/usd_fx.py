"""Server-only USD/GHS observations from the fixed, attributed rate feed."""

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
from django.core.cache import cache

from .usd_pricing import RateObservation, quote_settlement

FX_URL = "https://open.er-api.com/v6/latest/USD"
FX_NAME = "ExchangeRate-API"
FX_ATTRIBUTION_URL = "https://www.exchangerate-api.com"
_CACHE_KEY = "hookstride:billing:usd-ghs:observation:v1"
_MAX_BYTES = 32768


def _parse(body):
    payload = json.loads(body, parse_float=Decimal)
    if payload["result"] != "success" or payload["base_code"] != "USD":
        raise ValueError("Invalid rate feed.")
    timestamp = payload["time_last_update_unix"]
    price = payload["rates"]["GHS"]
    if type(timestamp) is not int or type(price) not in (int, Decimal):
        raise ValueError("Invalid observation.")
    price = Decimal(price)
    quote_settlement("flex", ghs_per_usd=price)
    return RateObservation(price, datetime.fromtimestamp(timestamp, UTC))


def observed_rate():
    observation = cache.get(_CACHE_KEY)
    if observation is not None:
        return observation
    # Keep bursts of quote requests from causing a matching burst of fetches.
    # The short cooldown stays in place if the rate provider is unavailable.
    if not cache.add(f"{_CACHE_KEY}:refresh", True, timeout=30):
        raise ValueError("Exchange rate temporarily unavailable.")
    try:
        with httpx.stream("GET", FX_URL, timeout=3, follow_redirects=False) as response:
            response.raise_for_status()
            body = bytearray()
            for piece in response.iter_bytes(chunk_size=4096):
                body.extend(piece)
                if len(body) > _MAX_BYTES:
                    raise ValueError("Rate payload exceeded its size limit.")
        observation = _parse(body)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, OverflowError, OSError):
        raise ValueError("Exchange rate temporarily unavailable.") from None
    cache.set(_CACHE_KEY, observation, timeout=3600)
    return observation
