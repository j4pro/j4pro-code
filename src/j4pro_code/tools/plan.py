"""`exit_plan_mode`: the agent presents a plan; the user approves it to start building."""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from j4pro_code.session import SessionState


def make_plan_tools(state: SessionState) -> list[BaseTool]:
    @tool
    async def exit_plan_mode(plan: str) -> str:
        """Present your finished implementation plan (markdown) to the user for approval.

        Only call this in plan mode, once you have researched enough to write a
        concrete, step-by-step plan. If approved, you switch to build mode and should
        start implementing it immediately.
        """
        if state.mode != "plan":
            return "Not in plan mode; just proceed with the work."
        if state.approve_plan is None:
            state.mode = "build"
            return "Plan accepted. You are now in build mode: implement the plan."
        approved, feedback = await state.approve_plan(plan)
        if approved:
            state.mode = "build"
            extra = f"\nUser notes: {feedback}" if feedback else ""
            return f"User approved the plan. You are now in BUILD mode: implement it now.{extra}"
        return (
            "User did not approve the plan. Stay in plan mode and revise it."
            + (f"\nUser feedback: {feedback}" if feedback else "")
        )

    return [exit_plan_mode]
