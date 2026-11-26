"""Plans and their limits (ADR-017). Defined in code: a change is a reviewed deploy, and the
limits are enforced server-side from here, never from anything the client sends.

The definitions live in ``agentflow_execution.quota`` so the worker enforces the very same plans
when it starts scheduled runs (ADR-015); this module re-exports them for the API.
"""

from agentflow_execution.quota import PLANS, Plan, month_period, plan_for

__all__ = ["PLANS", "Plan", "month_period", "plan_for"]
