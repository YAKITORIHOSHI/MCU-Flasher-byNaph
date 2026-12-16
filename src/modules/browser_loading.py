"""Compact catalog caches and bounded workers for the package browser, without a toolkit."""
from __future__ import annotations

import json
import re
import os
import threading
from collections import OrderedDict

_CATALOGS = OrderedDict()
_CATALOG_LOCK = threading.Lock()
_WRITES = OrderedDict()
_WRITE_LOCK = threading.Lock()
_WRITER = None
CATALOG_SCHEMA = 4  # Libraries list the headers they provide (search by Name.h).


_HEADER = re.compile(r"\.(?:h|hh|hpp|hxx|h\+\+)$", re.IGNORECASE)
_SEPARATORS = re.compile(r"[\W_]+")


def search_terms(query):
    """(text, compact, words) of a query: case, spaces, '_', '-' and a header's .h do not matter,
    so Adafruit_NeoPixel.h, adafruit-neopixel and "Adafruit NeoPixel" are one search."""
    text = str(query or "").strip().casefold()
    words = [word for word in _SEPARATORS.split(_HEADER.sub("", text)) if word]
    return text, "".join(words), words


def match_rank(terms, name, includes=()):
    """0 the name itself, 1 the name spelled otherwise, 2 a header the library provides, 3 name
    starts with it, 4 contains it, 5 has all its words; None when it does not match."""
    text, compact, words = terms
    if not text:
        return 3
    lower = name.casefold()
    if lower == _HEADER.sub("", text):
        return 0
    joined = "".join(_SEPARATORS.split(lower))
    if compact and joined == compact:
        return 1
    if compact and any("".join(_SEPARATORS.split(_HEADER.sub("", header.casefold()))) == compact for header in includes):
        return 2
    if lower.startswith(text) or (compact and joined.startswith(compact)):
        return 3
    if text in lower or (compact and compact in joined):
        return 4
    if words and all(word in joined for word in words):
        return 5
    return None


def search_catalog(request, cancel):
    """Rank catalog names off the GUI thread; keep only the latest query's result."""
    items, query = request
    terms = search_terms(query)
    ranked = []
    for name in items:
        if cancel.is_set():
            return None
        details = items.get(name) if isinstance(items, dict) else None
        includes = (details.get("includes") or ()) if isinstance(details, dict) else ()
        rank = match_rank(terms, name, includes)
        if rank is not None:
            ranked.append((rank, name.casefold(), name))
    ranked.sort()
    return [name for _rank, _key, name in ranked]


class CatalogPublisher:
    """Coalesce equal catalogs on the worker before list delivery.

    Keep only the last two catalog references. Cached and fresh publications
    may both be queued before the view receives either, so comparing only against
    the currently displayed objects would still rebuild the same rows twice.
    """

    def __init__(self, libraries, boards):
        self._catalogs = [libraries, boards]

    def prepare(self, libraries, boards):
        result = []
        for index, incoming in enumerate((libraries, boards)):
            if incoming is not None:
                previous = self._catalogs[index]
                if incoming is previous or incoming == previous:
                    incoming = previous
                self._catalogs[index] = incoming
            result.append(incoming)
        return tuple(result)


def source_signature(paths):
    result = []
    for path in paths:
        path = os.path.abspath(path)
        try:
            stat = os.stat(path)
            result.append([path, stat.st_mtime_ns, stat.st_size])
        except OSError:
            result.append([path, None, None])
    return result


def _queue_cache_write(cache_path, sources, signature, items):
    global _WRITER
    with _WRITE_LOCK:
        _WRITES[cache_path] = (sources, signature, items)
        while len(_WRITES) > 2:
            _WRITES.popitem(last=False)
        if _WRITER is None:
            _WRITER = threading.Thread(target=_write_pending, daemon=True, name='CatalogCache')
            _WRITER.start()


def _write_pending():
    global _WRITER
    while True:
        with _WRITE_LOCK:
            if not _WRITES:
                _WRITER = None
                return
            cache_path, (sources, signature, items) = _WRITES.popitem(last=False)
        if source_signature(sources) != signature:
            continue
        temporary = f'{cache_path}.tmp-{os.getpid()}-{threading.get_ident()}'
        try:
            with open(temporary, 'w', encoding='utf-8') as stream:
                json.dump(dict(schema=CATALOG_SCHEMA, sources=signature, items=items),
                          stream, ensure_ascii=False, separators=(',', ':'))
            if source_signature(sources) == signature:
                os.replace(temporary, cache_path)
        except (OSError, ValueError, TypeError):
            pass  # The derived cache is optional and never replaces its source.
        finally:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def load_catalog(cache_path, sources, builder):
    """Reuse grouped metadata only while its source files and schema match."""
    signature = source_signature(sources)
    if not any(item[1] is not None for item in signature):
        return None
    with _CATALOG_LOCK:
        cached = _CATALOGS.get(cache_path)
        if cached and cached[0] == signature:
            _CATALOGS.move_to_end(cache_path)
            return cached[1]
        _CATALOGS.pop(cache_path, None)
    items = None
    try:
        with open(cache_path, encoding='utf-8') as stream:
            saved = json.load(stream)
        candidate = saved.get('items')
        if (saved.get('schema') == CATALOG_SCHEMA and saved.get('sources') == signature
                and isinstance(candidate, dict)
                and all(isinstance(value, dict) and isinstance(value.get('versions'), list)
                        and all(isinstance(version, dict) and isinstance(version.get('version'), str)
                                and isinstance(version.get('url'), str) for version in value['versions'])
                        for value in candidate.values())):
            items = candidate
    except (OSError, ValueError, TypeError, AttributeError):
        pass  # A damaged derived cache is rebuilt from the original indexes.
    if items is None:
        items = builder()
        if items is None:
            return None
        if source_signature(sources) != signature:
            return items  # Do not persist data assembled during a source replacement.
        # Return ready data first; one writer saves at most two pending catalogs.
        _queue_cache_write(cache_path, sources, signature, items)
    with _CATALOG_LOCK:
        _CATALOGS[cache_path] = (signature, items)
        while len(_CATALOGS) > 2:
            _CATALOGS.popitem(last=False)
    return items


class LatestScan:
    """One active disk scan and one latest request; superseded scans cancel."""

    def __init__(self, tasks, scan):
        self.tasks, self.scan = tasks, scan
        self._lock = threading.Lock()
        self._pending = None
        self._running = False
        self._cancel = None
        tasks._cancellations.append(self.cancel)

    def cancel(self):
        with self._lock:
            self._pending = None
            if self._cancel:
                self._cancel.set()

    def submit(self, request, completed):
        with self._lock:
            self._pending = request, completed
            if self._cancel:
                self._cancel.set()
            if self._running:
                return
            self._running = True
        started = self.tasks.start(self._run, failed=self._failed)
        if not started and self.tasks.closed:
            with self._lock:
                self._running = False
                self._pending = None
                self._cancel = None

    def _failed(self, error):
        with self._lock:
            pending, self._pending = self._pending, None
            self._running = False
            if self._cancel:
                self._cancel.set()
            self._cancel = None
        if pending is not None and not self.tasks.closed:
            _request, completed = pending
            completed(None, error)

    def _run(self):
        while not self.tasks.closed:
            with self._lock:
                pending, self._pending = self._pending, None
                if pending is None:
                    self._running = False
                    self._cancel = None
                    return
                self._cancel = cancel = threading.Event()
            request, completed = pending
            try:
                value, error = self.scan(request, cancel), None
            except Exception as exc:
                value, error = None, str(exc)
            if not cancel.is_set() and not self.tasks.closed:
                self.tasks.post(completed, value, error)
        with self._lock:
            self._running = False
            self._pending = None


def scan_package_details(item, cancel):
    """Collect disk size and examples/board names in one cancellable traversal."""
    path = item.get('path', '')
    if os.path.isfile(path):
        return os.path.getsize(path), [], []
    size, examples, boards = 0, [], set()
    library = str(item.get('type', '')).endswith('Library')
    for root, _dirs, files in os.walk(path):
        if cancel.is_set():
            return None
        parts = os.path.relpath(root, path).casefold().split(os.sep)
        for name in files:
            if cancel.is_set():
                return None
            filename = os.path.join(root, name)
            try:
                size += os.path.getsize(filename)
            except OSError:
                continue
            if library and 'examples' in parts and name.lower().endswith(('.ino', '.pde')):
                examples.append(filename)
            elif not library and name == 'boards.txt':
                try:
                    with open(filename, encoding='utf-8', errors='replace') as stream:
                        for line in stream:
                            if cancel.is_set():
                                return None
                            key, separator, value = line.strip().partition('.name=')
                            if separator and key and '.' not in key and not key.startswith('#') and value.strip():
                                boards.add(value.strip())
                except OSError:
                    pass
    examples.sort(key=lambda name: os.path.basename(name).lower())
    return size, examples, sorted(boards, key=str.lower)
