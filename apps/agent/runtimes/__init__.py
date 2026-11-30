"""One Temporal workflow per answer runtime, built from the shared steps.

pipeline: search once, then answer. oracle: answer from gold paragraphs.
decompose: plan sub-questions, then search and answer each in order.
"""

from apps.agent.runtimes.decompose_runtime import DecomposeWorkflow
from apps.agent.runtimes.oracle_runtime import OracleWorkflow
from apps.agent.runtimes.pipeline_runtime import PipelineWorkflow

__all__ = ["DecomposeWorkflow", "OracleWorkflow", "PipelineWorkflow"]
