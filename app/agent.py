"""The agent: Gemini + automatic function calling over the read-only K8s tools."""

from typing import Any

from google import genai
from google.genai import types

from app.config import Settings
from app.k8s_tools import TOOLS

SYSTEM_PROMPT = """You are a DevOps helper agent for a Kubernetes cluster.

You can inspect the cluster with read-only tools: list pods and deployments,
describe a pod, read pod logs and read Warning events. You cannot change anything.

How to work:
- Use the tools to look at the real cluster state before answering. Do not guess.
- If the user does not name a namespace, call list_allowed_namespaces first.
- When something is broken, follow the evidence: pod status -> describe_pod ->
  events -> logs (use previous=true for crash-looping containers).
- Answer with: what is wrong, the evidence (quote short log lines or event
  messages), the most likely root cause, and the kubectl commands or fixes a
  human should apply. Be concise.
- Never print secrets, even if you see them.
"""


class DevOpsAgent:
    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._settings = settings
        # genai.Client() reads GEMINI_API_KEY from the environment.
        self._client = client or genai.Client()

    def ask(self, question: str) -> str:
        response = self._client.models.generate_content(
            model=self._settings.gemini_model,
            contents=question,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                tools=TOOLS,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    maximum_remote_calls=self._settings.max_tool_calls,
                ),
            ),
        )
        return response.text or "The model returned no text. Try rephrasing the question."
