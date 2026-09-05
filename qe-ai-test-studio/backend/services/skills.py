"""Reusable offline-first skills registry with optional provider hooks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

from ..config import settings
from .automation import generate_playwright_artifact, validate_playwright_artifact


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    handler: Callable[[dict[str, Any]], dict[str, Any]]
    offline: bool = True


def _analyze_requirement(payload: dict[str, Any]) -> dict[str, Any]:
    text = str(payload.get("text", payload.get("description", ""))).strip()
    words = text.split()
    criteria = [line.strip("- *") for line in text.splitlines() if re.search(r"\b(given|when|then|must|should)\b", line, re.I)]
    quality = {
        "has_text": bool(text),
        "has_acceptance_criteria": bool(criteria),
        "word_count": len(words),
        "has_actor_or_subject": len(words) >= 3,
        "score": round(sum((bool(text), bool(criteria), len(words) >= 3)) / 3, 3),
    }
    return {"skill": "requirement-analysis", "quality": quality, "acceptance_candidates": criteria}


def _playwright_skill(payload: dict[str, Any]) -> dict[str, Any]:
    artifact = generate_playwright_artifact(
        str(payload.get("title", "Generated scenario")),
        payload.get("steps", []),
        url=payload.get("url"),
        project_id=payload.get("project_id"),
    )
    artifact["validation"] = validate_playwright_artifact(artifact["content"])
    return {"skill": "playwright", "artifact": artifact}


class SkillsRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, Skill] = {
            "requirement-analysis": Skill(
                "requirement-analysis",
                "Deterministically assess requirement completeness and acceptance candidates.",
                _analyze_requirement,
            ),
            "playwright": Skill(
                "playwright",
                "Generate and statically validate safe Playwright artifacts.",
                _playwright_skill,
            ),
        }

    def register(self, skill: Skill) -> None:
        self._skills[skill.name] = skill

    def list(self) -> list[dict[str, Any]]:
        return [
            {"name": skill.name, "description": skill.description, "offline": skill.offline}
            for skill in self._skills.values()
        ]

    def run(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        if name not in self._skills:
            raise KeyError(f"Unknown skill: {name}")
        result = self._skills[name].handler(payload)
        result["mode"] = "offline"
        return result


registry = SkillsRegistry()


def list_skills() -> list[dict[str, Any]]:
    return registry.list()


def run_skill(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    return registry.run(name, payload)