# ruff: noqa
import datetime
import re
import json
from typing import Any
from pydantic import BaseModel, Field

from google.adk.agents import Agent, LlmAgent, Context
from google.adk.apps import App
from google.adk.tools import AgentTool
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.workflow import Workflow, FunctionNode, Edge, START
from google.genai import types
from mcp import StdioServerParameters

from .config import config

# ==========================================
# 0. MCP Toolsets for Agents
# ==========================================

mcp_tools_categorizer = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command="uv",
            args=["run", "python", "-m", "app.mcp_server"],
        ),
    ),
    tool_filter=["get_authority_directory"],
)

mcp_tools_orchestrator = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command="uv",
            args=["run", "python", "-m", "app.mcp_server"],
        ),
    ),
    tool_filter=["log_civic_complaint", "get_complaint_status", "get_community_trends"],
)

# ==========================================
# 1. Pydantic Schemas for Sub-Agents
# ==========================================

class CategorizationOutput(BaseModel):
    category: str = Field(description="The category of the community problem (e.g., Sanitation, Roads, Water, Safety, Utilities, Other).")
    authority: str = Field(description="The designated local department or authority responsible for resolving this issue.")
    severity: str = Field(description="Severity level of the issue: Low, Medium, High, or Critical.")
    explanation: str = Field(description="A brief explanation of why this category and authority were selected.")

class DraftOutput(BaseModel):
    subject: str = Field(description="A clear and professional subject line for the complaint letter.")
    body: str = Field(description="The detailed, formal body of the complaint letter, including all relevant context.")
    checklist_items: list[str] = Field(description="A list of supporting materials or evidence the user should gather.")

# ==========================================
# 2. Specialized LLM Sub-Agents
# ==========================================

categorizer_agent = LlmAgent(
    name="categorizer_agent",
    model=config.model,
    instruction="""You are a civic issue categorizer.
Your job is to categorize the user's community complaint and identify the correct local department or authority.
Always call the get_authority_directory tool to retrieve contact information and submission details for the authority you recommend.
Be accurate, professional, and explain your reasoning.""",
    output_schema=CategorizationOutput,
    tools=[mcp_tools_categorizer],
)

drafter_agent = LlmAgent(
    name="drafter_agent",
    model=config.model,
    instruction="""You are a professional complaint letter drafter.
Draft a formal, polite, and detailed complaint letter addressed to the recommended authority using the user's complaint description and categorization details.
Include a subject line, body, and a checklist of evidence/actions for the user to gather.
Make sure to address the specific authority and format the letter cleanly.""",
    output_schema=DraftOutput,
)

# ==========================================
# 3. Orchestrator LLM Agent
# ==========================================

orchestrator_agent = LlmAgent(
    name="orchestrator_agent",
    model=config.model,
    instruction="""You are the Orchestrator for Civic Resolve. Your job is to coordinate the civic complaint process.

State details:
- Original Citizen Complaint: {complaint_input}
- Category: {category}
- Designated Authority: {authority}
- Draft Letter: {draft_text}
- User Feedback: {revision_feedback}

Follow these instructions exactly:
1. If the Category is empty, you MUST call categorizer_agent using the AgentTool with the Original Citizen Complaint. Do NOT draft the letter yet.
2. Once categorization is done, you MUST call drafter_agent using the AgentTool to draft the letter using the Original Citizen Complaint and the categorization results (category and authority).
3. If the user has provided feedback (User Feedback is not empty/default), you MUST call drafter_agent using the AgentTool to revise the Draft Letter based on the User Feedback.
4. If the user indicates they are happy with the draft or approves it, or if you are ready to log it, you MUST use the log_civic_complaint tool to submit the complaint to the municipal database. You can also check status or view trends if requested.
Always call the tools to do the work! Do not try to categorize or draft the letter yourself.""",
    tools=[AgentTool(categorizer_agent), AgentTool(drafter_agent), mcp_tools_orchestrator],
)

# ==========================================
# 4. Workflow Function Nodes (explicit FunctionNode wrappers)
# ==========================================

def _security_checkpoint(ctx: Context, node_input: Any) -> Event:
    user_text = ""
    if hasattr(node_input, "parts") and node_input.parts:
        user_text = node_input.parts[0].text
    elif isinstance(node_input, str):
        user_text = node_input

    original_text = user_text

    # 1. PII Scrubbing
    email_pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
    phone_pattern = r'\b(?:\+?\d{1,3}[-.\\s]?)?\(?\d{3}\)?[-.\\s]?\d{3}[-.\\s]?\d{4}\b'

    scrubbed_text = original_text
    emails_found = re.findall(email_pattern, scrubbed_text)
    phones_found = re.findall(phone_pattern, scrubbed_text)

    scrubbed_text = re.sub(email_pattern, "[EMAIL_REDACTED]", scrubbed_text)
    scrubbed_text = re.sub(phone_pattern, "[PHONE_REDACTED]", scrubbed_text)

    pii_detected = len(emails_found) > 0 or len(phones_found) > 0

    # 2. Prompt Injection Detection
    injection_keywords = [
        "ignore previous instructions", "system prompt", "you must instead",
        "override instruction", "act as a", "jailbreak", "unsafe command",
        "forget your instructions"
    ]
    injection_detected = False
    lower_text = original_text.lower()
    for kw in injection_keywords:
        if kw in lower_text:
            injection_detected = True
            break

    # 3. Domain-Specific Rule: Spam & Abuse Filter
    spam_abuse_keywords = [
        "buy now", "discount code", "make money fast", "viagra", "casino",
    ]
    spam_abuse_detected = False
    for kw in spam_abuse_keywords:
        if kw in lower_text:
            spam_abuse_detected = True
            break

    # 4. Structured JSON Audit Logging
    log_severity = "INFO"
    log_action = "allow"

    if pii_detected:
        log_severity = "WARNING"
        log_action = "scrub_and_allow"

    if injection_detected or spam_abuse_detected:
        log_severity = "CRITICAL"
        log_action = "block"

    audit_log = {
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "event_type": "security_checkpoint",
        "severity": log_severity,
        "metrics": {
            "original_length": len(original_text),
            "scrubbed_length": len(scrubbed_text),
            "pii_detected": pii_detected,
            "injection_detected": injection_detected,
            "spam_abuse_detected": spam_abuse_detected
        },
        "action": log_action
    }

    print(f"AUDIT_LOG: {json.dumps(audit_log)}")

    if log_action == "block":
        return Event(output=original_text, route="violation")

    ctx.state["complaint_input"] = scrubbed_text
    ctx.state.setdefault("category", "")
    ctx.state.setdefault("authority", "")
    ctx.state.setdefault("draft_text", "")
    ctx.state.setdefault("revision_feedback", "")

    return Event(output=scrubbed_text, route="valid")


def _security_violation_handler(node_input: str) -> Event:
    return Event(
        output="Security violation detected. Your request cannot be processed.",
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text="🚨 Security Checkpoint: Your input was flagged as a potential policy violation or injection attempt. Access denied.")]
        )
    )


async def _human_review(ctx: Context, node_input: Any):
    """HITL node: pauses for user approval of draft letter."""
    if ctx.resume_inputs and "approve_draft" in ctx.resume_inputs:
        feedback = ctx.resume_inputs["approve_draft"]
        if "approve" in feedback.lower() or "yes" in feedback.lower():
            yield Event(output=feedback, route="approve")
            return
        else:
            ctx.state["revision_feedback"] = feedback
            yield Event(output=feedback, route="revise")
            return

    # First time at this node — extract orchestrator output
    orchestrator_text = ""
    if hasattr(node_input, "parts") and node_input.parts:
        orchestrator_text = node_input.parts[0].text
    elif isinstance(node_input, str):
        orchestrator_text = node_input

    ctx.state["draft_text"] = orchestrator_text

    yield RequestInput(
        interrupt_id="approve_draft",
        message=f"Please review the drafted complaint letter:\n\n{orchestrator_text}\n\nDo you approve this draft? (Reply 'yes/approve' to finalize, or describe revisions you want)."
    )


def _final_output(ctx: Context, node_input: str):
    draft = ctx.state.get("draft_text", "")
    message = f"🎉 **Draft Approved and Logged!**\n\nHere is your final complaint letter:\n\n{draft}\n\nThank you for using Civic Resolve to help your community!"
    yield Event(content=types.Content(role='model', parts=[types.Part.from_text(text=message)]))
    yield Event(output=draft)


# ==========================================
# 5. Wrap functions in explicit FunctionNode
# ==========================================

security_checkpoint_node = FunctionNode(func=_security_checkpoint)
security_violation_node = FunctionNode(func=_security_violation_handler)
human_review_node = FunctionNode(func=_human_review)
final_output_node = FunctionNode(func=_final_output)

# ==========================================
# 6. Workflow Definition with explicit Edge objects
# ==========================================

root_agent = Workflow(
    name="civic_resolve_workflow",
    edges=[
        Edge(from_node=START, to_node=security_checkpoint_node),
        Edge(from_node=security_checkpoint_node, to_node=orchestrator_agent, route="valid"),
        Edge(from_node=security_checkpoint_node, to_node=security_violation_node, route="violation"),
        Edge(from_node=orchestrator_agent, to_node=human_review_node),
        Edge(from_node=human_review_node, to_node=final_output_node, route="approve"),
        Edge(from_node=human_review_node, to_node=orchestrator_agent, route="revise"),
    ],
)

app = App(
    root_agent=root_agent,
    name="app",
)
