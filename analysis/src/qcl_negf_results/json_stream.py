"""Validate a JSON object in one pass, optionally retaining selected fields."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
import hashlib
import math
from pathlib import Path
from typing import Any, Protocol

from qcl_negf_contracts.messages import ContractError

type Event = tuple[str, Any]
type Fields = Mapping[str, Fields | None]


class _Reader(Protocol):
    def read(self, n: int, /) -> bytes: ...


class _DigestReader:
    def __init__(self, stream: _Reader) -> None:
        self.stream = stream
        self.digest = hashlib.sha256()
        self.size = 0

    def read(self, n: int, /) -> bytes:
        content = self.stream.read(n)
        self.digest.update(content)
        self.size += len(content)
        return content


def _object_contents(source: _Reader, label: str) -> Iterator[Event]:
    import ijson  # type: ignore[import-untyped]  # No PEP 561 marker.

    keys: list[set[str] | None] = [set()]
    try:
        events = iter(ijson.basic_parse(source, buf_size=1024**2))
        first = next(events, None)
        if first is None or first[0] != "start_map":
            raise ValueError("expected JSON object")
        for event, value in events:
            if event in {"start_map", "start_array"}:
                if len(keys) > 64:
                    raise ValueError("JSON nesting exceeds 64")
                keys.append(set() if event == "start_map" else None)
            elif event in {"end_map", "end_array"}:
                keys.pop()
            elif event == "map_key":
                members = keys[-1]
                assert members is not None
                if value in members:
                    raise ValueError(f"duplicate JSON key {value}")
                members.add(value)
            elif event == "number" and not isinstance(value, int):
                # Match json.loads' binary64 interpretation for retained values.
                value = float(value)
                if not math.isfinite(value):
                    raise ValueError("JSON number must be finite")
            yield event, value
        if keys:
            raise ValueError("incomplete JSON object")
    except (ValueError, OverflowError, ijson.JSONError) as error:
        raise ContractError(f"{label}: invalid complete UTF-8 JSON: {error}", "corrupt_result") from error


def _value_events(first: Event, events: Iterator[Event]) -> Iterator[Event]:
    """Consume one complete value, including any nested containers."""
    yield first
    depth = int(first[0] in {"start_map", "start_array"})
    while depth:
        token = next(events)
        if token[0] in {"start_map", "start_array"}:
            depth += 1
        elif token[0] in {"end_map", "end_array"}:
            depth -= 1
        yield token


def _project_object(events: Iterator[Event], fields: Fields) -> dict[str, Any]:
    from ijson.common import ObjectBuilder  # type: ignore[import-untyped]

    result: dict[str, Any] = {}
    for event, key in events:
        if event == "end_map":
            break
        assert event == "map_key"
        first = next(events)
        if key in fields:
            children = fields[key]
            if children is None:
                builder = ObjectBuilder()
                for kind, value in _value_events(first, events):
                    builder.event(kind, value)
                result[key] = builder.value
                continue
            if first[0] == "start_map":
                result[key] = _project_object(events, children)
                continue
        for _ in _value_events(first, events):
            pass
    return result


def read_json_fields(path: Path, fields: Fields) -> tuple[dict[str, Any], int, str]:
    """Retain the requested keys and return the full file's byte count and hash."""
    with path.open("rb") as stream:
        source = _DigestReader(stream)
        events = _object_contents(source, path.name)
        value = _project_object(events, fields)
        # Finish validation and include trailing whitespace in the receipt.
        for _ in events:
            pass
        return value, source.size, source.digest.hexdigest()


def validate_json_stream(path: Path) -> None:
    with path.open("rb") as source:
        for _ in _object_contents(source, path.name):
            pass
