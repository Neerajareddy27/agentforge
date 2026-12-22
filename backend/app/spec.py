"""The agent spec: everything a user chooses in the wizard. One runtime executes any valid spec, and the
code exporter renders a project from it. Specs are validated strictly because they drive server-side
behaviour (HTTP calls, prompts)."""

import json
import os
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,48}$")


# ------------------------------------------------------------------ providers (keys live on the server only)
DEFAULT_PROVIDERS = {
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1", "key_env": "GROQ_API_KEY",
             "models": ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]},
    "gemini": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "key_env": "GEMINI_API_KEY", "models": ["gemini-3.5-flash-lite", "gemini-3.5-flash"]},
    "openai_compatible": {"label": "Any OpenAI-compatible endpoint", "base_url": os.getenv("CUSTOM_LLM_BASE_URL", ""),
                          "key_env": "CUSTOM_LLM_API_KEY", "models": [m for m in os.getenv("CUSTOM_LLM_MODELS", "").split(",") if m]},
}


def providers() -> dict:
    """Configured providers. AGENTFORGE_PROVIDERS (JSON) replaces the defaults."""
    raw = os.getenv("AGENTFORGE_PROVIDERS")
    return json.loads(raw) if raw else DEFAULT_PROVIDERS


def available_providers() -> dict:
    """Only providers whose key is set on the server (never returns the key)."""
    return {k: {"label": v["label"], "models": v["models"]} for k, v in providers().items()
            if v.get("base_url") and os.getenv(v["key_env"]) and v["models"]}


# ------------------------------------------------------------------ spec
class ModelChoice(BaseModel):
    provider: str
    model: str
    temperature: float = Field(0.0, ge=0, le=1.5)


class ToolParam(BaseModel):
    name: str
    type: Literal["string", "number", "integer", "boolean"] = "string"
    description: str = ""
    required: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if not NAME_RE.match(v):
            raise ValueError("parameter names: letters, digits and _, starting with a letter or _")
        return v


class HttpTool(BaseModel):
    """An HTTP API the agent may call. {param} placeholders in the URL are filled from the model's
    arguments (URL-encoded); for POST, the remaining arguments are sent as the JSON body."""
    name: str
    description: str = Field(min_length=3, max_length=500)
    method: Literal["GET", "POST"] = "GET"
    url: str
    params: list[ToolParam] = Field(default_factory=list, max_length=12)
    headers: dict[str, str] = Field(default_factory=dict)  # static headers, e.g. a public API key

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if not NAME_RE.match(v) or v == "search_documents":
            raise ValueError("tool names: letters, digits and _ (and not 'search_documents', which is built in)")
        return v

    @field_validator("url")
    @classmethod
    def _url(cls, v):
        if not re.match(r"^https?://[^\s/]+", v):
            raise ValueError("url must start with http:// or https:// and include a host")
        if "{" in v.split("//", 1)[1].split("/", 1)[0]:
            raise ValueError("placeholders are not allowed in the host part of the url")
        return v

    @model_validator(mode="after")
    def _placeholders(self):
        names = {p.name for p in self.params}
        missing = set(re.findall(r"\{(\w+)\}", self.url)) - names
        if missing:
            raise ValueError(f"url placeholders without a matching parameter: {sorted(missing)}")
        return self


class Knowledge(BaseModel):
    enabled: bool = False
    top_k: int = Field(4, ge=1, le=12)


class AgentSpec(BaseModel):
    instructions: str = Field(min_length=10, max_length=8000)  # the task, in plain language
    model: ModelChoice
    knowledge: Knowledge = Field(default_factory=Knowledge)
    tools: list[HttpTool] = Field(default_factory=list, max_length=10)
    max_steps: int = Field(6, ge=1, le=15)

    @model_validator(mode="after")
    def _unique_tools(self):
        names = [t.name for t in self.tools]
        if len(names) != len(set(names)):
            raise ValueError("tool names must be unique")
        return self

    @property
    def kind(self) -> str:
        if self.knowledge.enabled and self.tools:
            return "documents + tools"
        return "documents" if self.knowledge.enabled else "tools" if self.tools else "chat"


def check_provider(spec: AgentSpec) -> None:
    """Provider/model must be one the server is configured for (raises ValueError)."""
    avail = available_providers()
    if spec.model.provider not in avail:
        raise ValueError(f"provider '{spec.model.provider}' is not configured on this server; "
                         f"available: {sorted(avail) or 'none (set an API key)'}")
    if spec.model.model not in avail[spec.model.provider]["models"]:
        raise ValueError(f"model '{spec.model.model}' is not offered for {spec.model.provider}")
