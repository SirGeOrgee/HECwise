"""Skill registry with progressive disclosure.

A skill is a folder holding SKILL.md (YAML frontmatter: name, description, agents;
Markdown body: the method). Only the one-line descriptions sit in the agents'
system prompts; the body is loaded on demand with the `load_skill` tool.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from hecwise.config import SKILLS_DIR


@dataclass
class Skill:
    name: str
    title: str
    description: str
    body: str
    agents: list[str] = field(default_factory=lambda: ["orchestrator"])
    sources: list[str] = field(default_factory=list)


class SkillRegistry:
    def __init__(self, root: Path = SKILLS_DIR):
        self.root = root
        self.skills: dict[str, Skill] = {}
        for md in sorted(root.glob("*/SKILL.md")):
            text = md.read_text(encoding="utf-8")
            if not text.startswith("---"):
                continue
            _, fm, body = text.split("---", 2)
            meta = yaml.safe_load(fm) or {}
            s = Skill(name=meta["name"], title=meta.get("title", meta["name"]),
                      description=" ".join(str(meta.get("description", "")).split()), body=body.strip(),
                      agents=meta.get("agents", ["orchestrator"]), sources=meta.get("sources", []))
            self.skills[s.name] = s

    def get(self, name: str) -> Skill | None:
        return self.skills.get(name)

    def names(self) -> list[str]:
        return list(self.skills)

    def catalog(self, agent: str = "orchestrator") -> str:
        lines = [f"- {s.name}: {s.description}" for s in self.skills.values() if agent in s.agents]
        return "\n".join(lines)
