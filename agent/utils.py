from __future__ import annotations

import json
from typing import Any, Type, TypeVar, Union
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


def must_parse_json(text: Union[str, list]) -> Any:
    """
    Parse JSON from model output.
    
    Handles both string and list formats (OpenAI's newer models return lists).
    """
    # Handle list format (OpenAI gpt-5.x models return content as list)
    if isinstance(text, list):
        # Extract text from first text block
        for item in text:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text", "")
                break
            elif isinstance(item, str):
                text = item
                break
        else:
            # If no text block found, try to convert to string
            text = str(text)
    
    # Now text should be a string
    if not isinstance(text, str):
        text = str(text)
    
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


def parse_as(model: Type[T], text: Union[str, list]) -> T:
    return model.model_validate(must_parse_json(text))


def pretty_json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"