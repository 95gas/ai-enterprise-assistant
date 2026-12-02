import hashlib
import re
import time
import uuid
from pathlib import PurePath
from typing import Dict, List, Optional

from config.settings import SettingsManager
from src.domain.knowledge.provenance import default_provenance_tracker, generate_uuid7
from src.features.chat.components.attachments import ChatAttachment, extract_chat_attachment
from src.features.chat.components.code_sandbox import run_code, validate_workspace
from src.features.chat.components.hitl import default_hitl_gate
from src.features.chat.schemas.schemas import Source
from src.features.chat.workflows.runtime import Context
from src.shared.document_processing.services.llm_service import LLMService
from src.shared.models.messages import ChatMessage

import httpx

settings = SettingsManager.get_instance().get_settings()


class ToolExecutionMixin:
    async def _web_research(self, ctx: Context, query: str, state: Dict) -> str:
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(ctx, progress_id, "start", "web_search", "Web research", f"Searching the web for: {query}")
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{settings.SEARXNG_URL.rstrip('/')}/search",
                params={"q": query, "format": "json"},
            )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ValueError("SearXNG returned an invalid search response.")

        sources: List[Source] = []
        seen_urls = set()
        for item in payload["results"]:
            if not isinstance(item, dict):
                continue
            clean_url = str(item.get("url") or "").strip().rstrip(".,;:")
            if not clean_url.startswith(("http://", "https://")) or clean_url in seen_urls:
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

    async def _document_research(self, ctx: Context, query: str, state: Dict) -> str:
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(ctx, progress_id, "start", "document_search", "Document search", "Searching authorized documents")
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
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(ctx, progress_id, "start", "file_reader", "File reader", "Reading uploaded files")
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
                    raise ValueError("Image analysis returned no description for the uploaded file.")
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
            "FileReader", query, "\n\n".join(evidence), settings.llm_readfiles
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

    async def _generate_code(
        self,
        ctx: Context,
        query: str,
        history: list[ChatMessage],
        workspace_files: Dict[str, str],
        approval_id: Optional[str],
        specialist_context: str = "",
    ) -> str:
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(ctx, progress_id, "start", "code_agent", "Code specialist", "Generating code")
        workspace = "\n\n".join(
            f"--- {name} ---\n{content[:40000]}"
            for name, content in workspace_files.items()
        )
        agent = self._build_agent(llm_config=settings.llm_code, name="CodeSpecialist")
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
            approval_gate = getattr(self, "default_hitl_gate", default_hitl_gate)
            await approval_gate.require_approval(
                "run_code",
                {"language": language, "code": "", "files": combined, "run_tests": self._requests_tests(query)},
                user=self.user,
                chat_id=self.chat_id,
                approval_id=approval_id,
                explicit_user_approval=True,
            )
            self._progress(ctx, progress_id, "start", "code_execution", "Code execution", "Running approved code in the isolated sandbox")
            run_code_fn = getattr(self, "run_code", run_code)
            sandbox_result = await run_code_fn(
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

    @staticmethod
    def _append_sources(state: Dict, sources: List[Source]) -> None:
        existing_ids = {source.id for source in state["sources"]}
        for source in sources:
            if source.id in existing_ids:
                continue
            source.reference_id = state["next_reference_id"]
            state["next_reference_id"] += 1
            state["sources"].append(source)
            existing_ids.add(source.id)

    @staticmethod
    def _requests_code_execution(query: str) -> bool:
        return bool(re.search(r"\b(run|execute|test|tests|pytest)\b", query, re.I))

    @staticmethod
    def _requests_tests(query: str) -> bool:
        return bool(re.search(r"\b(test|tests|pytest)\b", query, re.I))

    @staticmethod
    def _extract_code(output: str, query: str) -> tuple[str, str]:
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
            query_hint = re.search(r"\b(python|javascript|typescript|js|ts)\b", query, re.I)
            language = normalized.get(query_hint.group(1).lower()) if query_hint else "python"
        return language, code

    def _save_generated_file(self, filename: str, content: str, generated_files: List[str]) -> None:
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
