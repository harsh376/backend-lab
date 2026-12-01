"""One Temporal workflow per answer runtime, built from the shared steps.

pipeline: search once, then answer. oracle: answer from gold paragraphs.
plan_execute: plan a graph of tool calls, run it, then synthesize the answer.
agent_loop: one search or answer per turn, deciding after each result.
"""

from apps.agent.runtimes.agent_loop_runtime import AgentLoopWorkflow
from apps.agent.runtimes.oracle_runtime import OracleWorkflow
from apps.agent.runtimes.pipeline_runtime import PipelineWorkflow
from apps.agent.runtimes.plan_execute_runtime import PlanExecuteWorkflow

__all__ = [
    "AgentLoopWorkflow",
    "OracleWorkflow",
    "PipelineWorkflow",
    "PlanExecuteWorkflow",
]
