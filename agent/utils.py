from __future__ import annotations

import json
from typing import Any, Type, TypeVar
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


def must_parse_json(text: str) -> Any:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Extract first {...} block
    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last != -1 and last > first:
        return json.loads(text[first : last + 1])

    raise ValueError("Could not parse JSON from model output.")


def parse_as(model: Type[T], text: str) -> T:
    return model.model_validate(must_parse_json(text))


def pretty_json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"