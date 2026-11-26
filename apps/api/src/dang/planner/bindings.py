from __future__ import annotations

from typing import Any


class ArgumentBindingError(ValueError):
    """Raised when a JSON Pointer cannot be resolved safely."""


def parse_json_pointer(pointer: str) -> tuple[str, ...]:
    if not isinstance(pointer, str) or not pointer.startswith("/") or len(pointer) > 512:
        raise ArgumentBindingError("JSON Pointer must be a bounded absolute pointer")
    segments = pointer[1:].split("/")
    decoded = []
    for segment in segments:
        index = 0
        output = ""
        while index < len(segment):
            if segment[index] != "~":
                output += segment[index]
                index += 1
                continue
            if index + 1 >= len(segment) or segment[index + 1] not in {"0", "1"}:
                raise ArgumentBindingError("JSON Pointer contains an invalid escape")
            output += "~" if segment[index + 1] == "0" else "/"
            index += 2
        decoded.append(output)
    return tuple(decoded)


def get_json_pointer(value: Any, pointer: str) -> Any:
    current = value
    for segment in parse_json_pointer(pointer):
        if isinstance(current, dict):
            if segment not in current:
                raise ArgumentBindingError("JSON Pointer source does not exist")
            current = current[segment]
        elif isinstance(current, list):
            if not segment.isdigit():
                raise ArgumentBindingError("JSON Pointer array index is invalid")
            index = int(segment)
            if index >= len(current):
                raise ArgumentBindingError("JSON Pointer array index is out of range")
            current = current[index]
        else:
            raise ArgumentBindingError("JSON Pointer traverses a non-container value")
    return current


def set_json_pointer(value: Any, pointer: str, replacement: Any) -> None:
    segments = parse_json_pointer(pointer)
    if not segments:
        raise ArgumentBindingError("Root replacement is not allowed")
    parent_pointer = "/" + "/".join(
        segment.replace("~", "~0").replace("/", "~1")
        for segment in segments[:-1]
    ) if len(segments) > 1 else None
    parent = get_json_pointer(value, parent_pointer) if parent_pointer else value
    final = segments[-1]
    if isinstance(parent, dict):
        if final not in parent:
            raise ArgumentBindingError("JSON Pointer target does not exist")
        parent[final] = replacement
        return
    if isinstance(parent, list):
        if not final.isdigit():
            raise ArgumentBindingError("JSON Pointer target array index is invalid")
        index = int(final)
        if index >= len(parent):
            raise ArgumentBindingError("JSON Pointer target index is out of range")
        parent[index] = replacement
        return
    raise ArgumentBindingError("JSON Pointer target parent is not a container")
