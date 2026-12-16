"""Backward-compatible entry point.

The original single-file implementation was split into the `agentapp` package.
Existing imports such as `from agent import CustomerServiceAgent` keep working.
"""

from agentapp.knowledge import KnowledgeBase
from agentapp.routing import (
    FOLLOWUP_RE,
    INTENT_RULES,
    ORDER_NO_RE,
    RoutingDecision,
    RuleRouter,
    detect_intent,
)
from agentapp.service import CustomerServiceAgent
from agentapp.skills import Skill, SkillRegistry, parse_skill_file
from agentapp.storage import load_json, now_str, save_json
from agentapp.tools import TOOL_SPECS, ToolBox

__all__ = [
    "CustomerServiceAgent",
    "KnowledgeBase",
    "Skill",
    "SkillRegistry",
    "parse_skill_file",
    "ToolBox",
    "TOOL_SPECS",
    "RuleRouter",
    "RoutingDecision",
    "INTENT_RULES",
    "ORDER_NO_RE",
    "FOLLOWUP_RE",
    "detect_intent",
    "load_json",
    "save_json",
    "now_str",
]

if __name__ == "__main__":
    agent = CustomerServiceAgent()
    print("Skills:", [s.name for s in agent.skills.skills])
    print("Runtime:", agent.runtime())
