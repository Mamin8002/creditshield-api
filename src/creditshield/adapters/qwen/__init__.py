"""Optional, fail-closed boundary for a local llama.cpp Qwen3 service."""

from creditshield.adapters.qwen.client import LlamaCppClient
from creditshield.adapters.qwen.config import QwenRuntimeConfig
from creditshield.adapters.qwen.errors import QwenUnavailable
from creditshield.adapters.qwen.manifest import (
    QwenArtifactPin,
    SubprocessQwenArtifactGate,
)
from creditshield.adapters.qwen.plans import (
    IntentSource,
    QwenIntentPlan,
    QwenIntentResolution,
    validate_intent_plan,
)
from creditshield.adapters.qwen.supervisor import (
    CgroupV2MemoryGate,
    LlamaServerSupervisor,
    RuntimeState,
    RuntimeStatus,
)
from creditshield.adapters.qwen.tokenizer import LlamaServerTokenizer
from creditshield.adapters.qwen.tokens import (
    PromptMessage,
    QuestionTooLong,
    TokenBudget,
    fit_prompt,
)

__all__ = [
    "LlamaCppClient",
    "LlamaServerSupervisor",
    "LlamaServerTokenizer",
    "CgroupV2MemoryGate",
    "IntentSource",
    "PromptMessage",
    "QwenIntentPlan",
    "QwenIntentResolution",
    "QwenRuntimeConfig",
    "QwenArtifactPin",
    "SubprocessQwenArtifactGate",
    "RuntimeState",
    "RuntimeStatus",
    "QwenUnavailable",
    "QuestionTooLong",
    "TokenBudget",
    "fit_prompt",
    "validate_intent_plan",
]
