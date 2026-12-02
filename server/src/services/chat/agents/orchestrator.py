import asyncio
import hashlib
import logging
import re
import time
import uuid
from datetime import datetime
from pathlib import PurePath
from typing import Any, Dict, List, Literal, Optional

import httpx
from src.common.models.messages import ChatMessage
from src.services.chat.workflows.runtime import Context, StartEvent, StopEvent, step
from pydantic import BaseModel, Field
from pydantic_ai import Agent

from config.settings import LLMConfig, SettingsManager
from src.common.document_processing.services.llm_service import LLMService
from src.common.models.pydantic_ai_adapter import (
    build_pydantic_ai_model,
    to_pydantic_ai_messages,
)
from src.knowledge.provenance import default_provenance_tracker, generate_uuid7
from src.services.chat.attachments import (
    ChatAttachment,
    code_workspace_from_attachments,
    decode_chat_attachments,
    extract_chat_attachment,
)
from src.services.chat.code_sandbox import (
    run_code,
    validate_workspace,
    validate_workspace_files,
)
from src.services.chat.hitl import default_hitl_gate
from src.services.chat.schema import Source
from src.services.chat.workflows.base import BaseWorkflow, StreamingEvent


settings = SettingsManager.get_instance().get_settings()
logger = logging.getLogger(__name__)

Action = Literal[
    "web_search", "document_search", "read_files", "write_markdown", "code"
]


class SubTask(BaseModel):
    action: Action
    sub_query: str = Field(
        default="",
        description=(
            "Self-contained query tailored for this specific specialist. Must explicitly include "
            "resolved entity names from conversation history (never pronouns or implicit references "
            "like 'the company' or 'l'azienda') and include dates only when relevant to user intent."
        ),
    )


class IntentPlan(BaseModel):
    tasks: List[SubTask] = Field(
        default_factory=list,
        description="Decomposed sub-tasks. Emit 1 task for simple queries, or 2-4 parallel sub-tasks for multi-part/comparative queries.",
    )
    actions: List[Action] = Field(default_factory=list)
    search_query: str = ""


class MarkdownDocument(BaseModel):
    filename: str
    content: str


class OrchestratorResponse(StopEvent):
    response: str
    sources: List[Source]
    input_tokens: int
    output_tokens: int
    llm_model: str
    chat_name: Optional[str]


class OrchestratorAgent(BaseWorkflow):
    name = "Orchestrator"

    def __init__(self, vision_llm=None, **kwargs):
        """Initialize the OrchestratorAgent instance."""
        super().__init__(**kwargs)
        self.vision_llm = vision_llm or self._llm

    @staticmethod
    def _progress(
        ctx: Context,
        progress_id: str,
        phase: str,
        tool_name: str,
        label: str,
        message: str,
        duration_ms: Optional[int] = None,
    ) -> None:
        """Build a progress update for the current agent operation."""
        ctx.write_event_to_stream(
            StreamingEvent(
                progress_id=progress_id,
                progress_phase=phase,
                progress_agent="Orchestrator",
                progress_tool_name=tool_name,
                progress_label=label,
                progress_message=message,
                duration_ms=duration_ms,
            )
        )

    @step
    async def run_agent(self, ctx: Context, ev: StartEvent) -> OrchestratorResponse:
        """Run agent."""
        chat_history: List[ChatMessage] = list(ev.chat_history or [])
        if not chat_history:
            raise ValueError("A user message is required.")

        user_query = str(chat_history[-1].content or "")
        attachments = decode_chat_attachments(getattr(ev, "uploaded_files", None) or [])
        workspace_files = dict(getattr(ev, "workspace_files", None) or {})
        workspace_files.update(code_workspace_from_attachments(attachments))
        if workspace_files:
            validate_workspace_files(workspace_files)

        state = {
            "sources": list(getattr(ev, "provided_sources", None) or []),
            "next_reference_id": 1,
            "workspace_files": workspace_files,
            "generated_files": [],
        }
        progress_id = str(uuid.uuid4())
        self._progress(
            ctx,
            progress_id,
            "start",
            "reasoning",
            "Reasoning",
            "Understanding your request",
        )
        history = chat_history[:-1]

        # Run chat naming and intent planning concurrently to save ~3-5s on new chats
        if getattr(ev, "generate_chat_name", False):
            chat_name, plan = await asyncio.gather(
                self.generate_chat_name(
                    chat_history,
                    getattr(ev, "chat_name_source", None),
                ),
                self._plan(ctx, user_query, history, attachments, ev),
            )
        else:
            chat_name = None
            plan = await self._plan(ctx, user_query, history, attachments, ev)
        self._progress(
            ctx,
            progress_id,
            "complete",
            "reasoning",
            "Reasoning",
            "Understanding your request",
        )
        summaries = []

        # Build a context-aware fallback query if the latest user turn is a follow-up or correction
        fallback_query = plan.search_query.strip() or self._contextualize_query(
            user_query, history
        )

        # Normalize decomposed tasks while staying backward-compatible with legacy actions/search_query
        planned_tasks: List[SubTask] = list(plan.tasks)
        if not planned_tasks:
            planned_tasks = [
                SubTask(action=action, sub_query=fallback_query)
                for action in plan.actions
            ]
        else:
            existing_actions = {task.action for task in planned_tasks}
            for action in plan.actions:
                if action not in existing_actions:
                    planned_tasks.append(
                        SubTask(action=action, sub_query=fallback_query)
                    )

        planned_actions = {task.action for task in planned_tasks}

        parallel_tasks = []
        web_subqueries = [
            task.sub_query.strip() or fallback_query
            for task in planned_tasks
            if task.action == "web_search"
        ]
        if web_subqueries and getattr(ev, "web_search", False):
            unique_web_queries = list(dict.fromkeys(web_subqueries))
            for sub_q in unique_web_queries:
                label = (
                    f"Web research ({sub_q})"
                    if len(unique_web_queries) > 1
                    else "Web research"
                )
                parallel_tasks.append(
                    (
                        label,
                        self._web_research(ctx, sub_q, state),
                    )
                )

        doc_subqueries = [
            task.sub_query.strip() or fallback_query
            for task in planned_tasks
            if task.action == "document_search"
        ]
        if doc_subqueries and getattr(ev, "doc_search", False):
            unique_doc_queries = list(dict.fromkeys(doc_subqueries))
            for sub_q in unique_doc_queries:
                label = (
                    f"Document search ({sub_q})"
                    if len(unique_doc_queries) > 1
                    else "Document search"
                )
                parallel_tasks.append(
                    (
                        label,
                        self._document_research(ctx, sub_q, state),
                    )
                )

        if "read_files" in planned_actions and attachments:
            parallel_tasks.append(
                (
                    "Uploaded files",
                    self._read_files(ctx, attachments, user_query, state),
                )
            )
        code_requires_approval = (
            "code" in planned_actions and self._requests_code_execution(user_query)
        )
        code_requires_file_context = bool(attachments) and any(
            attachment.filename not in state["workspace_files"]
            for attachment in attachments
        )
        if (
            "code" in planned_actions
            and not code_requires_approval
            and not code_requires_file_context
        ):
            parallel_tasks.append(
                (
                    "Code",
                    self._generate_code(
                        ctx,
                        user_query,
                        history,
                        state["workspace_files"],
                        getattr(ev, "approval_id", None),
                    ),
                )
            )

        if parallel_tasks:
            results = await asyncio.gather(
                *(task for _, task in parallel_tasks),
                return_exceptions=True,
            )
            errors: List[BaseException] = []
            for (name, _), result in zip(parallel_tasks, results):
                if isinstance(result, BaseException):
                    logger.warning("Parallel task '%s' failed: %s", name, result)
                    errors.append(result)
                    continue
                if result:
                    summaries.append((name, result))
            # Only fail the request if every single parallel specialist failed
            if errors and not summaries and len(errors) == len(parallel_tasks):
                raise errors[0]

        if "code" in planned_actions and (
            code_requires_approval or code_requires_file_context
        ):
            specialist_context = self._build_specialist_and_source_context(
                summaries, state["sources"]
            )
            summary = await self._generate_code(
                ctx,
                user_query,
                history,
                state["workspace_files"],
                getattr(ev, "approval_id", None),
                specialist_context,
            )
            if summary:
                summaries.append(("Code", summary))

        if "write_markdown" in planned_actions:
            summary = await self._write_markdown(
                ctx,
                user_query,
                history,
                summaries,
                state["sources"],
                state["generated_files"],
            )
            if summary:
                summaries.append(("Markdown document", summary))

        answer = await self._synthesize(
            ctx, user_query, history, summaries, state["sources"]
        )
        if not answer.strip():
            answer = self._fallback_answer(summaries, state["sources"])
        if state["generated_files"]:
            links = [
                f"[Preview {filename}]"
                f"(/api/general/v0/chats/{self.chat_id}/files/{filename})"
                for filename in state["generated_files"]
            ]
            answer = f"{answer.rstrip()}\n\n" + "\n".join(links)

        input_text = "\n".join(str(message.content or "") for message in chat_history)
        input_tokens = await asyncio.to_thread(self.tokenizer.count, input_text)
        output_tokens = await asyncio.to_thread(self.tokenizer.count, answer)
        self.save_tokens(input_tokens, output_tokens, label=self.name)

        return OrchestratorResponse(
            response=answer,
            sources=self._cited_sources(answer, state["sources"]),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            llm_model=self.get_model_name_from_llm(self._llm),
            chat_name=chat_name,
        )

    def _build_agent(
        self,
        llm_config: LLMConfig,
        **agent_options,
    ):
        """Build agent."""
        config = llm_config
        configured_name = config.model_name
        provider = config.provider
        if ":" in configured_name:
            model_provider, configured_name = configured_name.split(":", 1)
            provider = provider or model_provider
        provider = provider or self._provider

        model_settings: Dict[str, Any] = {
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
        }
        if (provider or "").lower() == "openrouter":
            extra_body: Dict[str, Any] = {
                "usage": {"include": True},
            }
            reasoning = config.get_reasoning_config()
            if reasoning is not None:
                extra_body["reasoning"] = reasoning
            model_settings["extra_body"] = extra_body

        agent_options["model"] = build_pydantic_ai_model(
            self._llm,
            provider=provider,
            model_name=configured_name,
        )
        agent_options["model_settings"] = model_settings
        agent_options.setdefault("system_prompt", config.system_prompt)
        return Agent(**agent_options)

    async def _plan(
        self,
        ctx: Context,
        query: str,
        history: List[ChatMessage],
        attachments: List[ChatAttachment],
        ev: StartEvent,
    ) -> IntentPlan:
        """Plan the steps needed to answer the request."""
        agent = self._build_agent(
            llm_config=settings.llm_intent,
            result_type=IntentPlan,
            name="IntentRouter",
        )
        today_str = datetime.now().strftime("%Y-%m-%d (%B %Y)")
        history_text = "\n".join(
            f"{message.role}: {message.content}" for message in history[-6:]
        )
        planner_query = (
            f"[Reference Date (use ONLY if the user's intent involves a date, relative timeframe "
            f"like 'today'/'this month'/'questo mese', or time-sensitive state like 'latest'/'current'): "
            f"{today_str}. Do NOT add dates to `sub_query` for timeless or general queries.\n"
            f"Routing & Query Rewriting Rules:\n"
            f"1. Decompose multi-part or comparative questions into 2-4 independent SubTasks in `tasks` "
            f"(or 1 SubTask for simple queries).\n"
            f"2. ALWAYS resolve pronouns, implicit subjects ('the company', 'l'azienda', 'il fondatore'), "
            f"and user corrections ('No, intendo...', 'No, dicembre') using conversation history so every "
            f"`sub_query` contains the explicit entity name (e.g. 'fondatori azienda WeRoad').\n"
            f"3. Route public company facts, founders, people, news, and external web info to `web_search`. "
            f"Use `document_search` ONLY for internal/authorized knowledge-base documents, not general public facts.\n"
            f"4. Use `site:` operators when targeting a specific website.]\n{query}"
        )
        history_messages = to_pydantic_ai_messages(history[-6:])
        result = await agent.run(
            settings.llm_intent.user_prompt.format(
                history=history_text or "(none)",
                query=planner_query,
            ),
            message_history=history_messages or None,
        )
        plan = result.data
        allowed = {
            "web_search",
            "document_search",
            "read_files",
            "write_markdown",
            "code",
        }
        if not getattr(ev, "web_search", False):
            allowed.discard("web_search")
        if not getattr(ev, "doc_search", False):
            allowed.discard("document_search")
        if not attachments:
            allowed.discard("read_files")

        # Filter and normalize decomposed tasks
        fallback_q = plan.search_query.strip() or self._contextualize_query(
            query, history
        )
        valid_tasks: List[SubTask] = [
            SubTask(
                action=task.action,
                sub_query=self._ensure_entity_context(
                    task.sub_query.strip() or fallback_q, history
                ),
            )
            for task in plan.tasks
            if task.action in allowed
        ]
        requested = list(plan.actions) + [task.action for task in valid_tasks]
        if re.search(r"\b(markdown|\.md)\b", query, re.I):
            requested.append("write_markdown")
        if re.search(
            r"\b(code|python|javascript|typescript|script|function|program)\b",
            query,
            re.I,
        ) and re.search(
            r"\b(write|create|generate|test|run|execute|debug|fix|review)\b",
            query,
            re.I,
        ):
            requested.append("code")
        if getattr(ev, "web_search", False) and re.search(
            r"\b(web|internet|online|current|latest|recent|today|weather|founder|founders|ceo|company|founded|who is|what is|chi è|chi sono|cos'è|cosa fa|fondatore|fondatori|fondato|azienda|società|chi ha fondato|questo mese|prossimo mese|programma|partenze|viaggi|dicembre)\b",
            query,
            re.I,
        ):
            requested.append("web_search")
        if attachments:
            requested.append("read_files")

        deduped_actions = list(
            dict.fromkeys(action for action in requested if action in allowed)
        )
        existing_task_actions = {task.action for task in valid_tasks}
        for action in deduped_actions:
            if action not in existing_task_actions:
                valid_tasks.append(SubTask(action=action, sub_query=fallback_q))

        plan.tasks = valid_tasks[:6]  # Cap parallel fan-out to avoid rate limits
        plan.actions = deduped_actions
        task_summary = ", ".join(f"{t.action}({t.sub_query[:35]})" for t in plan.tasks)
        self._progress(
            ctx,
            str(uuid.uuid4()),
            "complete",
            "reasoning",
            "Reasoning",
            "Selected: " + (task_summary if task_summary else "direct answer"),
        )
        return plan

    async def _web_research(self, ctx: Context, query: str, state: Dict) -> str:
        """Research the request using web sources."""
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(
            ctx,
            progress_id,
            "start",
            "web_search",
            "Web research",
            f"Searching the web for: {query}",
        )
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{settings.SEARXNG_URL.rstrip('/')}/search",
                params={"q": query, "format": "json"},
            )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(
            payload.get("results"), list
        ):
            raise ValueError("SearXNG returned an invalid search response.")

        sources: List[Source] = []
        seen_urls = set()
        for item in payload["results"]:
            if not isinstance(item, dict):
                continue
            clean_url = str(item.get("url") or "").strip().rstrip(".,;:")
            if (
                not clean_url.startswith(("http://", "https://"))
                or clean_url in seen_urls
            ):
                continue
            seen_urls.add(clean_url)
            title = str(item.get("title") or clean_url).strip()
            content = str(item.get("content") or "").strip()
            source_id = generate_uuid7()
            default_provenance_tracker.register(
                "web",
                knowledge_source_id=source_id,
                filename=title,
                origin_uri=clean_url,
                uploaded_by=self.user,
            )
            default_provenance_tracker.advance_stage(source_id, "retrieved")
            sources.append(
                Source(
                    type="web",
                    knowledge_source_id=source_id,
                    source_kind="web",
                    filename=title,
                    chunk_number=1,
                    uri=clean_url,
                    text=content[:8000],
                    id=hashlib.sha256(clean_url.encode("utf-8")).hexdigest(),
                )
            )
            if len(sources) >= settings.WEB_SEARCH_TOP_PAGES:
                break
        self._append_sources(state, sources)

        summary = await self._summarize_sources(
            "WebResearcher", query, sources, settings.llm_searchweb
        )
        self._progress(
            ctx,
            progress_id,
            "complete",
            "web_search",
            "Web research",
            f"Retrieved {len(sources)} web source(s)",
            int((time.perf_counter() - started) * 1000),
        )
        return summary

    @staticmethod
    def _contextualize_query(query: str, history: List[ChatMessage]) -> str:
        """Merge follow-ups, corrections, or pronoun-heavy queries with prior user turns."""
        clean = query.strip()
        if not history:
            return clean

        prior_user_msgs = [
            str(m.content or "").strip()
            for m in history
            if str(getattr(m, "role", "")).lower() in ("user", "messagerole.user")
            and str(m.content or "").strip()
        ]
        if not prior_user_msgs:
            return clean

        is_short = len(clean.split()) <= 8
        is_correction_or_anaphora = bool(
            re.match(
                r"^(no\b|non\b|intendo|scusa|anzi|e\b|ma\b|what about|and\b|no,)",
                clean,
                re.I,
            )
            or re.search(
                r"\b(l'azienda|la società|il fondatore|i fondatori|the company|it|its|they|their|questo|questa|quello)\b",
                clean,
                re.I,
            )
        )
        if is_short or is_correction_or_anaphora:
            context_window = " | ".join(prior_user_msgs[-2:])
            return f"{context_window} — {clean}"
        return clean

    @staticmethod
    def _ensure_entity_context(sub_query: str, history: List[ChatMessage]) -> str:
        """Guardrail if IntentRouter emitted a generic query (e.g. 'chi ha fondato l'azienda') without the subject."""
        if not history:
            return sub_query
        has_capitalized_entity = bool(
            re.search(r"(?<!^)\b[A-Z][a-zA-Z0-9]{2,}\b", sub_query)
        )
        if has_capitalized_entity:
            return sub_query

        prior_user_msgs = [
            str(m.content or "").strip()
            for m in history
            if str(getattr(m, "role", "")).lower() in ("user", "messagerole.user")
            and str(m.content or "").strip()
        ]
        if prior_user_msgs:
            # Extract likely proper nouns from the last 2 user turns
            recent_text = " ".join(prior_user_msgs[-2:])
            entities = list(
                dict.fromkeys(re.findall(r"\b[A-Z][a-zA-Z0-9]{2,}\b", recent_text))
            )
            if entities:
                return f"{sub_query} ({' '.join(entities)})"
        return sub_query

    async def _document_research(self, ctx: Context, query: str, state: Dict) -> str:
        """Research the request using indexed documents."""
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(
            ctx,
            progress_id,
            "start",
            "document_search",
            "Document search",
            "Searching authorized documents",
        )
        nodes = await self._get_nodes(query=query, max_nodes=20)
        sources = self.normalize_nodes_to_sources(nodes)
        if sources and self._retriever:
            self._retriever.add_excluded_ids([source.id for source in sources])
        self._append_sources(state, sources)
        summary = await self._summarize_sources(
            "DocumentResearcher", query, sources, settings.llm_searchdocs
        )
        self._progress(
            ctx,
            progress_id,
            "complete",
            "document_search",
            "Document search",
            f"Summarized {len(sources)} authorized passage(s)",
            int((time.perf_counter() - started) * 1000),
        )
        return summary

    async def _read_files(
        self,
        ctx: Context,
        attachments: List[ChatAttachment],
        query: str,
        state: Dict,
    ) -> str:
        """Read files."""
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(
            ctx,
            progress_id,
            "start",
            "file_reader",
            "File reader",
            "Reading uploaded files",
        )
        extracted = [extract_chat_attachment(file) for file in attachments]
        evidence = []
        for item in extracted:
            text = item.text
            if item.image is not None:
                text = await LLMService(db_manager=self.db_manager).arun(
                    prompt=settings.llm_vision.user_prompt,
                    system_prompt=settings.llm_vision.system_prompt,
                    client=self.vision_llm,
                    image=item.image,
                    label="UPLOADED_IMAGE_READING",
                )
                text = str(text or "").strip()
                if not text:
                    raise ValueError(
                        f"Image analysis returned no description for {item.filename}."
                    )
            source_id = generate_uuid7()
            default_provenance_tracker.register(
                "image" if item.image else "doc",
                knowledge_source_id=source_id,
                filename=item.filename,
                origin_uri=None,
                uploaded_by=self.user,
            )
            default_provenance_tracker.advance_stage(source_id, "retrieved")
            source = Source(
                type="image" if item.image else "provided",
                source_kind="image" if item.image else "doc",
                filename=item.filename,
                text=text[:4000],
                id=item.digest,
            )
            self._append_sources(state, [source])
            evidence.append(f"[{source.reference_id}] {item.filename}\n{text[:12000]}")
        summary = await self._summarize(
            "FileReader",
            query,
            "\n\n".join(evidence),
            settings.llm_readfiles,
        )
        self._progress(
            ctx,
            progress_id,
            "complete",
            "file_reader",
            "File reader",
            f"Read {len(extracted)} uploaded file(s)",
            int((time.perf_counter() - started) * 1000),
        )
        return summary

    async def _write_markdown(
        self,
        ctx: Context,
        query: str,
        history: List[ChatMessage],
        summaries: List[tuple[str, str]],
        sources: List[Source],
        generated_files: List[str],
    ) -> str:
        """Write markdown."""
        progress_id = str(uuid.uuid4())
        self._progress(
            ctx,
            progress_id,
            "start",
            "markdown_writer",
            "Markdown writer",
            "Creating the Markdown document",
        )
        agent = self._build_agent(
            llm_config=settings.llm_markdown,
            result_type=MarkdownDocument,
            name="MarkdownWriter",
        )
        context = self._build_specialist_and_source_context(summaries, sources)
        conversation = "\n".join(
            f"{message.role}: {message.content}" for message in history[-6:]
        )
        result = await agent.run(
            settings.llm_markdown.user_prompt.format(
                history=conversation or "(none)",
                query=query,
                context=context or "(none)",
            )
        )
        document = result.data
        self._save_generated_file(document.filename, document.content, generated_files)
        self._progress(
            ctx,
            progress_id,
            "complete",
            "markdown_writer",
            "Markdown writer",
            f"Created {document.filename}",
        )
        return f"Created Markdown file {document.filename}."

    async def _generate_code(
        self,
        ctx: Context,
        query: str,
        history: List[ChatMessage],
        workspace_files: Dict[str, str],
        approval_id: Optional[str],
        specialist_context: str = "",
    ) -> str:
        """Generate code."""
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(
            ctx,
            progress_id,
            "start",
            "code_agent",
            "Code specialist",
            "Generating code",
        )
        workspace = "\n\n".join(
            f"--- {name} ---\n{content[:40000]}"
            for name, content in workspace_files.items()
        )
        agent = self._build_agent(
            llm_config=settings.llm_code,
            name="CodeSpecialist",
        )
        history_text = "\n".join(
            f"{message.role}: {message.content}" for message in history[-6:]
        )
        prompt = settings.llm_code.user_prompt.format(
            history=history_text or "(none)",
            query=query,
            workspace=workspace or "(none)",
            specialist_findings=specialist_context or "(none)",
        )
        result = await agent.run(prompt)
        code_output = str(result.data or "").strip()
        if not code_output:
            raise ValueError("The code specialist returned no code.")

        if self._requests_code_execution(query):
            language, code = self._extract_code(code_output, query)
            combined = validate_workspace(language, code, workspace_files)
            await default_hitl_gate.require_approval(
                "run_code",
                {
                    "language": language,
                    "code": "",
                    "files": combined,
                    "run_tests": self._requests_tests(query),
                },
                user=self.user,
                chat_id=self.chat_id,
                approval_id=approval_id,
                explicit_user_approval=True,
            )
            self._progress(
                ctx,
                progress_id,
                "start",
                "code_execution",
                "Code execution",
                "Running approved code in the isolated sandbox",
            )
            sandbox_result = await run_code(
                language=language,
                code="",
                files=combined,
                run_tests=self._requests_tests(query),
            )
            passed = sandbox_result.startswith("Sandbox run passed")
            self._progress(
                ctx,
                progress_id,
                "complete" if passed else "error",
                "code_execution",
                "Code execution",
                "Sandbox run passed" if passed else "Sandbox run did not pass",
                int((time.perf_counter() - started) * 1000),
            )
            code_output += "\n\nSandbox result:\n" + sandbox_result
        else:
            self._progress(
                ctx,
                progress_id,
                "complete",
                "code_agent",
                "Code specialist",
                "Code generated",
                int((time.perf_counter() - started) * 1000),
            )
        return code_output

    async def _synthesize(
        self,
        ctx: Context,
        query: str,
        history: List[ChatMessage],
        summaries: List[tuple[str, str]],
        sources: List[Source],
    ) -> str:
        """Synthesize research into a response."""
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(
            ctx,
            progress_id,
            "start",
            "answer_synthesis",
            "Answer",
            "Writing your answer",
        )
        today_str = datetime.now().strftime("%Y-%m-%d (%B %Y)")
        # Pass the full retrieved content (preserving head + tail up to 5000 chars per source)
        # so AnswerSynthesizer synthesizes directly from the complete web/doc passages.
        source_text = "\n\n".join(
            f"[{source.reference_id}] {source.filename}"
            + (f" ({source.uri})" if source.uri else "")
            + f":\n{self.truncate_text(source.text or '')}"
            for source in sources
        )
        specialist_text = "\n\n".join(
            f"{name}:\n{summary}" for name, summary in summaries
        )
        prompt = (
            f"Current Date: {today_str}\n"
            + settings.llm_synthesis.user_prompt.format(
                query=query,
                specialist_findings=specialist_text or "(no specialist was needed)",
                citations=source_text or "(none)",
            )
        )
        answer = ""
        try:
            agent = self._build_agent(
                llm_config=settings.llm_synthesis,
                name="AnswerSynthesizer",
            )
            history_messages = to_pydantic_ai_messages(history[-6:])
            async with agent.run_stream(
                prompt, message_history=history_messages or None
            ) as result:
                async for text in result.stream_text():
                    answer = text
                    if text:
                        ctx.write_event_to_stream(
                            StreamingEvent(msg=text, is_answer=True)
                        )
        except Exception:
            self._progress(
                ctx,
                progress_id,
                "error",
                "answer_synthesis",
                "Answer",
                "Answer generation failed",
                int((time.perf_counter() - started) * 1000),
            )
            raise

        if answer.strip():
            final_answer = answer
        else:
            final_answer = self._fallback_answer(summaries, sources)
            if final_answer:
                ctx.write_event_to_stream(
                    StreamingEvent(msg=final_answer, is_answer=True)
                )
        self._progress(
            ctx,
            progress_id,
            "complete",
            "answer_synthesis",
            "Answer",
            "Answer ready",
            int((time.perf_counter() - started) * 1000),
        )
        return final_answer

    def _build_specialist_and_source_context(
        self,
        summaries: List[tuple[str, str]],
        sources: List[Source],
    ) -> str:
        """Build specialist and source context."""
        parts = [
            f"{name}:\n{summary}" for name, summary in summaries if summary.strip()
        ]
        if sources:
            source_lines = [
                f"[{s.reference_id}] {s.filename}"
                + (f" ({s.uri})" if s.uri else "")
                + f":\n{self.truncate_text(s.text or '')}"
                for s in sources
            ]
            parts.append("Retrieved Sources:\n" + "\n\n".join(source_lines))
        return "\n\n".join(parts)

    async def _summarize_sources(
        self,
        name: str,
        query: str,
        sources: List[Source],
        llm_config: LLMConfig,
    ) -> str:
        """Summarize the supporting sources."""
        evidence = "\n\n".join(
            f"[{source.reference_id}] {source.filename}\n{(source.text or '')[:2500]}"
            for source in sources
        )
        return await self._summarize(
            name,
            query,
            evidence or "(No search results.)",
            llm_config,
        )

    async def _summarize(
        self,
        name: str,
        query: str,
        evidence: str,
        llm_config: LLMConfig,
    ) -> str:
        """Summarize the supplied content."""
        agent = self._build_agent(
            llm_config=llm_config,
            name=name,
        )
        result = await agent.run(
            llm_config.user_prompt.format(query=query, evidence=evidence)
        )
        return str(result.data or "").strip()

    @staticmethod
    def _append_sources(state: Dict, sources: List[Source]) -> None:
        """Append source details to the response."""
        existing_ids = {source.id for source in state["sources"]}
        for source in sources:
            if source.id in existing_ids:
                continue
            source.reference_id = state["next_reference_id"]
            state["next_reference_id"] += 1
            state["sources"].append(source)
            existing_ids.add(source.id)

    @staticmethod
    def _cited_sources(answer: str, sources: List[Source]) -> List[Source]:
        """Return the sources cited in the response."""
        normalized = answer.translate(
            str.maketrans(
                {
                    "\u2012": "-",
                    "\u2013": "-",
                    "\u2014": "-",
                    "\u2212": "-",
                }
            )
        )
        available_ids = {
            source.reference_id for source in sources if source.reference_id is not None
        }
        cited_ids = set()
        for content in re.findall(r"\[([\d\s,-]+)\]", normalized):
            for match in re.finditer(r"(\d+)(?:\s*-\s*(\d+))?", content):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else start
                if end < start:
                    start, end = end, start
                cited_ids.update(
                    reference_id
                    for reference_id in available_ids
                    if start <= reference_id <= end
                )
        return [source for source in sources if source.reference_id in cited_ids]

    @staticmethod
    def _fallback_answer(
        summaries: List[tuple[str, str]],
        sources: Optional[List[Source]] = None,
    ) -> str:
        """Build a fallback response when synthesis is unavailable."""
        useful = [
            f"**{name}:** {summary}" for name, summary in summaries if summary.strip()
        ]
        if sources:
            source_snippets = [
                f"[{s.reference_id}] {s.filename}: {(s.text or '')[:600]}"
                for s in sources
                if (s.text or "").strip()
            ]
            if source_snippets:
                useful.append("**Sources:**\n" + "\n\n".join(source_snippets))
        return "\n\n".join(useful) or (
            "I couldn't generate a complete answer this time. Please try again."
        )

    @staticmethod
    def _requests_code_execution(query: str) -> bool:
        """Return whether the request requires code execution."""
        return bool(re.search(r"\b(run|execute|test|tests|pytest)\b", query, re.I))

    @staticmethod
    def _requests_tests(query: str) -> bool:
        """Return whether the request asks to run tests."""
        return bool(re.search(r"\b(test|tests|pytest)\b", query, re.I))

    @staticmethod
    def _extract_code(output: str, query: str) -> tuple[str, str]:
        """Extract code."""
        match = re.search(r"```([a-zA-Z0-9+#.-]*)\s*\n(.*?)```", output, re.S)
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
                r"\b(python|javascript|typescript|js|ts)\b", query, re.I
            )
            language = (
                normalized.get(query_hint.group(1).lower()) if query_hint else "python"
            )
        return language, code

    def _save_generated_file(
        self,
        filename: str,
        content: str,
        generated_files: List[str],
    ) -> None:
        """Save generated file."""
        if PurePath(filename).name != filename or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.md", filename
        ):
            raise ValueError("The filename must be a plain .md filename.")
        if not content.strip():
            raise ValueError("Provide Markdown content.")
        if len(content.encode("utf-8")) > 500_000:
            raise ValueError("Generated files cannot exceed 500 KB.")
        self.chat_folder.mkdir(parents=True, exist_ok=True)
        (self.chat_folder / filename).write_text(content, encoding="utf-8")
        if filename not in generated_files:
            generated_files.append(filename)
