import inspect
import re
from collections.abc import Callable
from pathlib import PurePath
from typing import Any

from pydantic import BaseModel
from pydantic_ai import Agent

from config.settings import LLMConfig, SettingsManager
from src.domain.knowledge.provenance import (
    default_provenance_tracker,
    generate_uuid7,
)
from src.domain.knowledge.source import Source
from src.features.rag.chat.agents.deps import ExecutionState
from src.features.rag.chat.shared.agent_runtime.events import ProgressReporter
from src.features.rag.chat.shared.agent_runtime.llm_factory import AgentFactory
from src.features.rag.chat.tools.attachments import (
    ChatAttachment,
    extract_chat_attachment,
)
from src.features.rag.chat.tools.code_sandbox import CodeSandboxTool, validate_workspace
from src.shared.models.messages import ChatMessage

settings = SettingsManager.get_instance().get_settings()


async def summarize_sources(
    factory: AgentFactory,
    name: str,
    query: str,
    sources: list[Source],
    llm_config: LLMConfig,
) -> str:
    """Summarize retrieved source evidence for a specialist query."""
    evidence = "\n\n".join(
        f"[{source.reference_id}] {source.filename}\n{(source.text or '')[:2500]}"
        for source in sources
    )
    agent: Agent = factory.build(llm_config, name=name)
    result = await factory.run_agent(
        agent,
        llm_config.user_prompt.format(
            query=query, evidence=evidence or "(No search results.)"
        ),
        label=name,
    )
    return str(result.data or "").strip()


async def read_attachments(
    factory: AgentFactory,
    vision_runner: Callable[..., Any] | None,
    attachments: list[ChatAttachment],
    query: str,
    state: ExecutionState,
    reporter: ProgressReporter,
    user: str | None,
) -> str:
    """Extract and analyze uploaded files while recording source provenance."""
    progress_id = reporter.start("file_reader", "File reader", "Reading uploaded files")
    try:
        evidence = []
        for attachment in attachments:
            extracted = extract_chat_attachment(attachment)
            text = extracted.text
            if extracted.image is not None:
                if vision_runner is None:
                    raise ValueError("Image analysis is unavailable.")
                text = vision_runner(
                    image=extracted.image,
                    prompt=settings.llm_vision.user_prompt,
                    system_prompt=settings.llm_vision.system_prompt,
                    label="UPLOADED_IMAGE_READING",
                )
                if inspect.isawaitable(text):
                    text = await text
                text = str(text or "").strip()
                if not text:
                    raise ValueError(
                        "Image analysis returned no description for the uploaded file."
                    )
            source_id = generate_uuid7()
            kind = "image" if extracted.image else "doc"
            default_provenance_tracker.register(
                kind,
                knowledge_source_id=source_id,
                filename=extracted.filename,
                origin_uri=None,
                uploaded_by=user,
            )
            default_provenance_tracker.advance_stage(source_id, "retrieved")
            state.add_sources(
                [
                    Source(
                        type="image" if extracted.image else "provided",
                        source_kind=kind,
                        filename=extracted.filename,
                        text=text[:4000],
                        id=extracted.digest,
                    )
                ]
            )
            source = next(item for item in state.sources if item.id == extracted.digest)
            evidence.append(
                f"[{source.reference_id}] {extracted.filename}\n{text[:12000]}"
            )
        agent: Agent = factory.build(settings.llm_readfiles, name="FileReader")
        result = await factory.run_agent(
            agent,
            settings.llm_readfiles.user_prompt.format(
                query=query, evidence="\n\n".join(evidence)
            ),
            label="FileReader",
        )
        reporter.complete(
            progress_id,
            "file_reader",
            "File reader",
            f"Read {len(attachments)} uploaded file(s)",
        )
        return str(result.data or "").strip()
    except Exception:
        reporter.error(progress_id, "file_reader", "File reader", "File reading failed")
        raise


def _extract_code(output: str, query: str) -> tuple[str, str]:
    """Extract generated code and infer its normalized programming language."""
    match = re.search(r"```([a-zA-Z0-9+#.-]*)\s*\n(.*?)```", output, re.DOTALL)
    language_hint = (match.group(1).lower() if match else "").strip()
    code = match.group(2).strip() if match else output.strip()
    normalized = {
        "py": "python",
        "python": "python",
        "js": "javascript",
        "javascript": "javascript",
        "ts": "typescript",
        "typescript": "typescript",
    }
    language = normalized.get(language_hint)
    if language is None:
        query_hint = re.search(
            r"\b(python|javascript|typescript|js|ts)\b", query, re.IGNORECASE
        )
        language = (
            normalized.get(query_hint.group(1).lower()) if query_hint else "python"
        )
    return language, code


async def run_code_specialist(
    factory: AgentFactory,
    code_sandbox: CodeSandboxTool,
    query: str,
    history: list[ChatMessage],
    workspace_files: dict[str, str],
    specialist_context: str,
    user: str | None,
    session_id: str | None,
    approval_id: str | None,
    reporter: ProgressReporter,
) -> str:
    """Generate code and run it in the sandbox when the request asks for execution."""
    progress_id = reporter.start("code_agent", "Code specialist", "Generating code")
    try:
        workspace = "\n\n".join(
            f"--- {name} ---\n{content[:40000]}"
            for name, content in workspace_files.items()
        )
        config = settings.llm_code
        agent: Agent = factory.build(config, name="CodeSpecialist")
        prompt = config.user_prompt.format(
            history="\n".join(
                f"{message.role}: {message.content}" for message in history[-6:]
            )
            or "(none)",
            query=query,
            workspace=workspace or "(none)",
            specialist_findings=specialist_context or "(none)",
        )
        result = await factory.run_agent(agent, prompt, label="CodeSpecialist")
        output = str(result.data or "").strip()
        if not output:
            raise ValueError("The code specialist returned no code.")
        if re.search(r"\b(run|execute|test|tests|pytest)\b", query, re.IGNORECASE):
            language, code = _extract_code(output, query)
            validate_workspace(language, code, workspace_files)
            sandbox_result = await code_sandbox.execute(
                language,
                code,
                workspace_files,
                run_tests=bool(
                    re.search(r"\b(test|tests|pytest)\b", query, re.IGNORECASE)
                ),
                user=user,
                session_id=session_id,
                approval_id=approval_id,
                reporter=reporter,
            )
            output += "\n\nSandbox result:\n" + sandbox_result
        reporter.complete(
            progress_id, "code_agent", "Code specialist", "Code generated"
        )
        return output
    except Exception:
        reporter.error(
            progress_id, "code_agent", "Code specialist", "Code generation failed"
        )
        raise


class MarkdownDocument(BaseModel):
    filename: str
    content: str


async def generate_markdown_doc(
    factory: AgentFactory,
    query: str,
    history: list[ChatMessage],
    summaries: list[tuple[str, str]],
    sources: list[Source],
    state: ExecutionState,
    reporter: ProgressReporter,
) -> str:
    """Generate and validate a Markdown document, storing it in execution state."""
    progress_id = reporter.start(
        "markdown_writer", "Markdown writer", "Creating the Markdown document"
    )
    try:
        config = settings.llm_markdown
        agent: Agent = factory.build(
            config, result_type=MarkdownDocument, name="MarkdownWriter"
        )
        source_text = "\n\n".join(
            f"[{source.reference_id}] {source.filename}: {(source.text or '')[:2500]}"
            for source in sources
        )
        context = "\n\n".join(f"{name}:\n{summary}" for name, summary in summaries)
        result = await factory.run_agent(
            agent,
            config.user_prompt.format(
                history="\n".join(
                    f"{message.role}: {message.content}" for message in history[-6:]
                )
                or "(none)",
                query=query,
                context="\n\n".join(filter(None, [context, source_text])) or "(none)",
            ),
            label="MarkdownWriter",
        )
        document = result.data
        if PurePath(document.filename).name != document.filename or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.md", document.filename
        ):
            raise ValueError("The filename must be a plain .md filename.")
        if not document.content.strip():
            raise ValueError("Provide Markdown content.")
        if len(document.content.encode("utf-8")) > 500_000:
            raise ValueError("Generated files cannot exceed 500 KB.")
        state.generated_files[document.filename] = document.content
        reporter.complete(
            progress_id,
            "markdown_writer",
            "Markdown writer",
            f"Created {document.filename}",
        )
        return f"Created Markdown file {document.filename}."
    except Exception:
        reporter.error(
            progress_id,
            "markdown_writer",
            "Markdown writer",
            "Markdown generation failed",
        )
        raise
