"""Fixed PlatformIO library search, run in an owned cancellable tool process."""
from __future__ import annotations

import argparse
import json
import re
import os
from pathlib import Path
import urllib.parse
import urllib.request

MAX_RESPONSE = 2 * 1024 * 1024


def _request(query):
    # The registry refuses a limit above 50 (HTTP 400).
    parameters = urllib.parse.urlencode({"query": "type:library " + query[:200],
        "limit": 50, "page": 1, "sort": "relevance"})
    url = "https://api.registry.platformio.org/v3/search?" + parameters
    with urllib.request.urlopen(url, timeout=20) as response:
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError("Registry response exceeds the 2 MiB budget")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("items", []), list):
        raise ValueError("Registry returned an invalid library list")
    return payload.get("items", [])[:50]


def queries(query):
    """The registry's searches for one query. It matches names word by word, so Adafruit_NeoPixel or
    Adafruit_NeoPixel.h also go as "Adafruit NeoPixel", and a header name as header:Name.h."""
    query = str(query).strip()
    found = [query]
    if ":" in query or not query:
        return found  # The user wrote the registry's own qualifiers.
    header = re.fullmatch(r"[A-Za-z_][\w.+-]*?(?:\.(?:h|hh|hpp|hxx))?", query)
    words = " ".join(re.findall(r"[A-Za-z0-9]+", re.sub(r"\.(?:h|hh|hpp|hxx)$", "", query, flags=re.I)))
    if words and words != query:
        found.append(words)
    if header:
        found.insert(0, "header:" + (query if re.search(r"\.(?:h|hh|hpp|hxx)$", query, re.I) else query + ".h"))
    return found


def search(query):
    from concurrent.futures import ThreadPoolExecutor
    searches = queries(query)
    with ThreadPoolExecutor(len(searches)) as pool:
        futures = [pool.submit(_request, text) for text in searches]
    answers, errors = [], []
    for future in futures:
        try:
            answers.append(future.result())
        except Exception as error:
            errors.append(error)
    if not answers:
        raise errors[0]
    results, seen = [], set()
    for item in (item for items in answers for item in items):
        if not isinstance(item, dict):
            continue
        owner = item.get("owner") or {}
        version = item.get("version") or {}
        owner = str(owner.get("username", "")) if isinstance(owner, dict) else ""
        version = str(version.get("name", "")) if isinstance(version, dict) else ""
        name = str(item.get("name", ""))
        # Keep the response, protocol frame and buttons bounded independently
        # of how the registry encodes its optional metadata.
        if max(len(owner), len(name), len(version)) > 200 or (owner, name) in seen:
            continue
        seen.add((owner, name))
        results.append({"name": name, "owner": owner, "version": version,
            "description": str(item.get("description") or "")[:500],
            "spec": f"{owner}/{name}@{version}"})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", required=True)
    parser.add_argument("--result", required=True, type=Path)
    args = parser.parse_args()
    state = Path(os.environ["MCU_LITE_STATE"]).resolve(strict=True)
    result = args.result.resolve()
    if not result.is_relative_to(state):
        raise RuntimeError("Registry search writes only private Lite state")
    from isolation import protect_original
    protect_original(Path(__file__).resolve().parents[2])
    results = search(args.query)
    scratch = result.with_suffix(".tmp")
    scratch.write_text(json.dumps(results), encoding="utf-8")
    scratch.replace(result)


if __name__ == "__main__":
    main()
