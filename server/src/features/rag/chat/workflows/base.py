from typing import Any, Optional, Union, List, Dict, AsyncGenerator, Literal
from openai import APITimeoutError, RateLimitError
import asyncio
import json
import os
import re
import uuid
from pydantic import BaseModel

from src.shared.models.messages import ChatMessage
from src.shared.prompt_template import PromptTemplate
from features.rag.chat.workflows.runtime import Event, Workflow
from src.domain.knowledge.nodes import NodeWithScore

from src.shared.connectors.postgres.base import PostgresManager
from src.shared.connectors.postgres.token import TokenRepo
from src.shared.models.pydantic_ai_adapter import (
    build_pydantic_ai_model,
    get_model_name,
    to_pydantic_ai_messages,
)
from src.shared.models.tokenizer import TokenCounter
from src.shared.prompt_manager import PromptManager
from src.domain.knowledge.provenance import (
    default_provenance_tracker,
    generate_uuid7,
    is_valid_uuid7,
)
from features.rag.knowledge_retrieval.retriever import CustomRetriever
from src.shared.logging.logger import DebugLogger
from features.rag.chat.schemas.schemas import Source
from src.shared.telemetry import trace_rag_retrieval
from pydantic_ai import Agent
from config.settings import LLMConfig, SettingsManager

settings = SettingsManager.get_instance().get_settings()

STORAGE_CHATS = settings.STORAGE_CHATS


def _fallback_chat_name(user_query: str) -> str:
    """Create a fallback title for the chat."""
    first_line = re.sub(
        r"\s+", " ", user_query.splitlines()[0] if user_query else ""
    ).strip()
    if not first_line:
        return "New conversation"

    title = re.split(r"(?<=[.!?])\s+", first_line, maxsplit=1)[0].strip()
    title = " ".join(title.split()[:8]).rstrip(" ,;:-.!?")
    if len(title) > 64:
        title = title[:64].rsplit(" ", 1)[0].rstrip(" ,;:-") or title[:64]
    return title or "New conversation"


def _normalize_chat_name(candidate: Optional[str], user_query: str) -> str:
    """Normalize chat name."""
    lines = [
        line.strip(" \t\r\n\"'`*#:-")
        for line in (candidate or "").strip().splitlines()
        if line.strip()
    ]
    title = ""
    for line in lines:
        cleaned = re.sub(
            r"^(?:here(?:'s| is) )?(?:(?:the|a) )?(?:concise )?(?:conversation|chat)?\s*(?:title|name)\s*:\s*",
            "",
            line,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        is_prompt_label = re.fullmatch(
            r"(?:creating\s+(?:a\s+)?)?(?:concise\s+)?(?:(?:conversation|chat)\s+)?(?:title|name)(?:\s+generation)?(?:\s+request)?",
            cleaned,
            flags=re.IGNORECASE,
        )
        if cleaned and not is_prompt_label:
            title = cleaned
            break

    if not title or len(title.split()) > 8:
        return _fallback_chat_name(user_query)
    return title.rstrip(" .,:;!?-") or _fallback_chat_name(user_query)


class Summary(BaseModel):
    summary: str
    assessment: Literal["STOP", "CONTINUE"]


class StreamingEvent(Event):
    """
    :param msg: Directly streamed
    """

    msg: Union[str, None] = None
    progress_id: Union[str, None] = None
    progress_phase: Union[str, None] = None
    progress_agent: Union[str, None] = None
    progress_tool_name: Union[str, None] = None
    progress_label: Union[str, None] = None
    progress_message: Union[str, None] = None
    progress_detail: Union[str, None] = None
    duration_ms: Union[int, None] = None
    is_answer: bool = False


class FinalAnswerEvent(Event):
    pass


# ---------------------------------------------------------------------------------------------------------------------


class BaseWorkflow(Workflow):
    def __init__(
        self,
        llm: Any,
        provider: str,
        db_manager: PostgresManager,
        prompt_manager: PromptManager = None,
        chat_history: List[ChatMessage] = [],
        retriever: Optional[CustomRetriever] = None,
        max_context_window: Optional[int] = 128000,
        chat_id: Optional[str] = None,
        user: Optional[str] = None,
        logger: Optional[DebugLogger] = None,
        input_tokens: Optional[int] = 0,
        output_tokens: Optional[int] = 0,
        **kwargs,
    ) -> None:
        """
        Base class for all chat workflows, providing core functionality for
        LLM interaction, document retrieval, and state management.
        """
        super().__init__(
            timeout=3600.0,
            # verbose=True,
            **kwargs,
        )
        self._retriever = retriever
        self._llm = llm
        self.user = user
        self.count_retry = 0
        self.max_retry = 5
        self._provider = provider
        self.chat_history = chat_history
        self.db_manager = db_manager
        self.prompt_manager = prompt_manager or PromptManager(user=user)
        self.token_manager = TokenRepo(db_manager=db_manager)
        self.token_manager.logger.set_user(user=user)
        self.max_context_window = max_context_window or 128000
        self.logger = logger or DebugLogger(
            user=self.user, class_name=self.__class__.__name__, main_feature="CHAT"
        )
        self.tokenizer = TokenCounter(
            logger=DebugLogger(user=self.user, main_feature="CHAT"),
            provider=self._provider,
            model_name=self.get_model_name_from_llm(self._llm),
        )
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self._MAX_QUERY_WORDS = 1024
        self._TRUNCATION_WORD_COUNT = 500
        self.request_id = uuid.uuid4()
        self.chat_id = chat_id
        self.chat_folder = STORAGE_CHATS / self.chat_id
        os.makedirs(self.chat_folder, exist_ok=True)

    def _process_nodes(self, nodes: List[NodeWithScore], extract_all: bool) -> int:
        """
        Processes nodes in-place to handle tables, eliminates duplicates and calculates total token count.
        Returns the total number of tokens.
        """
        total_tokens = 0
        token_limit = self.max_context_window // 4
        seen_texts = set()
        processed_nodes = []
        for n in nodes:
            # Refactor table elements if they fit within the context budget
            if n.node.metadata.get("type") == "table":
                n.node.text = n.node.metadata.get("markdown_table", "")
                n.node.metadata["tokens"] = int(n.node.metadata.get("table_tokens", 0))
            if n.node.text in seen_texts:
                if (
                    extract_all
                ):  # Only add if extract_all is true and conditions are met
                    if (
                        total_tokens <= token_limit
                        or n.node.metadata.get("type") != "table"
                    ):
                        total_tokens += int(n.node.metadata.get("tokens", 0))
                        processed_nodes.append(n)
            else:
                total_tokens += int(n.node.metadata.get("tokens", 0))
                seen_texts.add(n.node.text)
                processed_nodes.append(n)
        nodes[:] = processed_nodes
        return total_tokens

    def check_context_window_size(self, prompt: str) -> int:
        """
        Counts input tokens for knowing the amount of context window used.
        :param prompt: the input prompt to the llm
        :return: number of tokens
        """
        _total_token = self.tokenizer.count(prompt)
        if _total_token >= self.max_context_window:
            self.logger.error("Please reduce the length of your messages.")
            raise RateLimitError
        return _total_token

    async def _generate_and_validate_query(
        self,
        rag_query: Optional[str] = None,
        chat_history: Optional[List[ChatMessage]] = list,
    ) -> str:
        """Generates a RAG query and ensures it's within the word limit."""
        if not rag_query and not chat_history:
            raise ValueError("Must provide either rag_query or chat_history.")

        if not rag_query:
            prompt = self.prompt_manager.get_prompt(
                prompt_name="WRITE_RAG_QUERY", conversation=str(chat_history)
            )
            rag_query = await self._complete(prompt=prompt)

        query_words = rag_query.split()
        if len(query_words) == 0:
            self.logger.warning("RAG query is empty.")
            rag_query = chat_history[-1].content
        if len(query_words) <= self._MAX_QUERY_WORDS:
            return rag_query

        # If too long, try summarizing first
        self.logger.warning(
            f"Initial RAG query exceeds {self._MAX_QUERY_WORDS} words. Summarizing..."
        )
        prompt = self.prompt_manager.get_prompt(
            prompt_name="SUMMARIZE_QUERY", user_query=rag_query
        )
        rag_query = await self._complete(prompt=prompt)

        query_words = rag_query.split()
        if len(query_words) <= self._MAX_QUERY_WORDS:
            return rag_query

        # If still too long, perform hard truncation as a last resort
        self.logger.warning(
            f"Summarized query still too long. Truncating to {2 * self._TRUNCATION_WORD_COUNT} words."
        )
        truncated_query = " ".join(
            query_words[: self._TRUNCATION_WORD_COUNT]
            + ["[...]"]
            + query_words[-self._TRUNCATION_WORD_COUNT :]
        )
        return truncated_query

    @trace_rag_retrieval
    async def _get_nodes(
        self,
        query: Optional[str] = None,
        chat_history: Optional[List[ChatMessage]] = None,
        max_nodes: Optional[int] = 25,
        extract_all: Optional[bool] = False,
    ) -> List[NodeWithScore]:
        """
        Generates a RAG query, retrieves relevant nodes, and post-processes them.
        :param user_query: The user's query.
        :param chat_history: The past conversation to avoid reusing reference IDs.
        :param extract_all: If true, bypasses similarity search and retrieves all nodes.
        :return: A list of processed and unique nodes.
        """
        if not query and not chat_history and not extract_all:
            raise ValueError(
                "Must provide either query or chat_history or extract_all."
            )

        if extract_all:
            rag_query = ""
            self.logger.info("Extracting all nodes (texts and tables)...")
        else:
            rag_query = await self._generate_and_validate_query(
                rag_query=query, chat_history=chat_history
            )
            self.logger.info(f"Retrieving nodes with query: {rag_query}")

        self._retriever._similarity_top_k = max_nodes
        self.logger.debug(f"Running RAG query: {rag_query}")
        nodes = self._retriever.retrieve(rag_query)
        self.logger.info(f"Retrieved nodes: {len(nodes)}")
        if not nodes:
            self.logger.warning(f"No nodes found for query: {rag_query}")
            return []

        # --- Apply post retrieving processing steps ---
        nodes_tokens = self._process_nodes(nodes, extract_all)

        nodes.sort(
            key=lambda x: (
                x.node.metadata.get("filename", ""),
                int(x.node.metadata.get("chunk_number", 0)),
            )
        )

        self.logger.success(f"Tokens retrieved: {nodes_tokens}")
        self.logger.success(f"Num of sources after postprocessing: {len(nodes)}")
        return nodes

    def normalize_nodes_to_sources(self, nodes: List[NodeWithScore]) -> List[Source]:
        """Normalize nodes to sources."""
        sources: List[Source] = []
        for n in nodes:
            meta = n.node.metadata or {}
            raw_ksid = meta.get("knowledge_source_id")
            ksid = raw_ksid if is_valid_uuid7(raw_ksid) else generate_uuid7()
            source_kind = meta.get("source_kind", "doc")
            default_provenance_tracker.advance_stage(
                ksid,
                "retrieved",
                neo4j_node_id=str(n.node.id_),
            )
            sources.append(
                Source(
                    type=meta.get("source_type", "docs"),
                    knowledge_source_id=ksid,
                    source_kind=source_kind,
                    filename=meta["filename"],
                    text=str(n.node.text),
                    chunk_number=meta["chunk_number"],
                    reference_index=meta["index_in_doc"],
                    s3_bucket=meta["s3_bucket"],
                    s3_path=meta["s3_path"],
                    s3_page=meta["s3_page"],
                    uri=meta.get("og_uri"),
                    id=n.node.id_,
                )
            )
        return sources

    def check_referenced_sources(
        self,
        answer: str,
        sources: List[Source],
    ) -> List[Source]:
        """
        Removes nodes that have not been cited in the answer.
        :param answer: The answer string containing citations like [1, 2-4].
        :param nodes: A list of all source nodes.
        :return: The list of nodes that were actually cited.
        """
        self.logger.info("Checking references...")
        if not sources:
            self.logger.info("No nodes found, skipping references' check.")
            return []
        try:
            mapping = {
                ord("\u2012"): ord("-"),
                ord("\u2013"): ord("-"),
                ord("\u2014"): ord("-"),
                ord("\u2212"): ord("-"),
            }
            answer = answer.translate(mapping)
            # Step 1: Find all strings inside citation brackets, e.g., ["1, 2", "4-6"]
            citation_regex = r"\[([\d\s,-]+)\]"
            cited_contents = re.findall(citation_regex, answer)
            # Step 2: Parse all found citation strings into a single set of IDs
            all_cited_ids = set()
            for content in cited_contents:
                parts = re.split(r"[,\s]+", content.strip())
                for part in parts:
                    part = part.strip()
                    if "-" in part:  # handle ranges like 2-40
                        start, end = map(int, part.split("-"))
                        all_cited_ids.update(i for i in range(start, end + 1))
                    elif part.isdigit():  # handle single numbers
                        all_cited_ids.add(int(part))
            if not all_cited_ids:
                self.logger.info("No referenced sources found in the answer.")
                return []
            # Step 3: Filter nodes to keep only those that were cited
            cited_sources = [s for s in sources if s.reference_id in all_cited_ids]
            for s in cited_sources:
                default_provenance_tracker.advance_stage(s.knowledge_source_id, "cited")
            delta = len(sources) - len(cited_sources)
            self.logger.success(
                f"Checking references completed. Removed {delta}/{len(sources)} sources."
            )
            return cited_sources
        except Exception as e:
            self.logger.warning(
                f"An unexpected error occurred while checking references: {e}"
            )
            return []

    def chat_history_to_str(self, chat_history: List[ChatMessage]) -> List[str]:
        """
        Converts the chat history from a list of ChatMessage to a list of dictionaries.
        :param chat_history: list of ChatMessage
        :return: list of messages as string
        """
        if not chat_history:
            return ["No past conversation."]
        chat_history_str = []
        if chat_history:
            for msg in chat_history:
                if msg.role == "assistant":
                    if "sources" in msg.additional_kwargs:
                        if msg.additional_kwargs["sources"]:
                            list_sources_str = self.get_sources_str(
                                msg.additional_kwargs["sources"]
                            )
                            msg_str = {
                                "role": msg.role,
                                "content": msg.content
                                + "\nFrom sources "
                                + list_sources_str,
                            }
                        else:
                            msg_str = {
                                "role": msg.role,
                                "content": msg.content + "\nFrom my internal knowledge",
                            }
                    else:
                        msg_str = {
                            "role": msg.role,
                            "content": msg.content + "\nFrom my internal knowledge",
                        }
                else:
                    msg_str = {"role": msg.role, "content": msg.content}
                chat_history_str.append(json.dumps(msg_str))
        return chat_history_str

    @staticmethod
    def get_sources_str(sources: List[dict]) -> str:
        """
        Converts the sources list into a string.
        :param sources: sources list
        :return: string representation of the sources.
        """
        sources_to_string = "[" + sources[0]["filename"]
        for item in sources[1:]:
            sources_to_string += ", " + item["filename"]
        sources_to_string += "]"
        return sources_to_string

    def get_sources_from_chat_history(
        self, chat_history: List[ChatMessage]
    ) -> List[Source]:
        """Return sources from chat history."""
        if not chat_history:
            return []

        past_sources = []
        for message in chat_history:
            if isinstance(message, ChatMessage):
                for s in message.additional_kwargs.get("sources", []):
                    if isinstance(s, Source):
                        past_sources.append(s)
                    else:
                        try:
                            past_sources.append(Source(**s))
                        except Exception as e:
                            self.logger.error(f"Error creating Source: {e}")
            else:
                self.logger.warning(f"Source type '{type(message)}' not recognized.")
        return past_sources

    def add_id_to_sources(
        self,
        lst_sources: List[Source],
        chat_history: Optional[List[ChatMessage]] = [],
        prev_answer: Optional[ChatMessage | None] = None,
    ) -> List[Source]:
        """Add id to sources."""
        if not lst_sources:
            return []

        lst_sources.sort(key=lambda x: (x.type, x.filename, x.chunk_number))

        for s in lst_sources:
            s.reference_id = 0

        if prev_answer:
            chat_history.append(prev_answer)
        past_sources = self.get_sources_from_chat_history(
            chat_history=chat_history
        )  # previous sources keep their ids
        for s in past_sources:
            for new_s in lst_sources:
                if s.id == new_s.id:
                    new_s.reference_id = s.reference_id

        past_ref_ids = [s.reference_id for s in lst_sources + past_sources]
        next_id = max(past_ref_ids + [0])
        for s in lst_sources:
            if not s.reference_id:
                next_id += 1
                s.reference_id = next_id

        return lst_sources

    def format_tools_to_str(self, tools) -> str:
        """Format tools to str."""
        return str(tools)
        # return "\n".join([f"{i+1}. {tool.metadata.name}: {tool.metadata.description}" for i, tool in enumerate(tools)])

    def format_agents_to_str(self, agents) -> str:
        """Format agents to str."""
        return "\n".join(
            [
                f'<agent agent_name="{agent.name}">{agent.description}</agent>'
                for agent in agents.values()
            ]
        )

    def format_sources_to_str(self, sources_with_ids: List[Source]) -> str:
        """Format sources to str."""
        if not sources_with_ids:
            return "No sources found."

        sources_with_ids.sort(key=lambda x: (x.type, x.filename, x.chunk_number))
        s_type = None
        s_name = None
        s_chunk_number = None
        output_str = ""
        try:
            for s in sources_with_ids:
                if s_type != s.type:
                    s_type = s.type
                    s_chunk_number = s.chunk_number or 0
                    output_str += f'\n### NEW **TYPE OF SOURCES** "{s_type.upper()}":'
                if s_name != s.filename:
                    s_name = s.filename
                    s_chunk_number = s.chunk_number or 0
                    output_str += f'\n- NEW **SOURCE** Excerpts from "{s_name}":'
                elif s_chunk_number != s.chunk_number:
                    s_chunk_number = s.chunk_number or 0
                    output_str += "\n[...]"
                output_str += f"\n[{s.reference_id}]: "
                output_str += (
                    "{ " + self.truncate_text(s.text)
                    if s.text
                    else "PAST_REFERENCED_SOURCE" + " }"
                )
                s_chunk_number += 1
        except Exception as e:
            self.logger.error(f"Error while formatting sources to str: {str(e)}")
            output_str = "[Error]"
        return output_str

    @staticmethod
    def truncate_text(text: str) -> str:
        """Truncate text to the configured length."""
        if len(text) < 5000:
            return text.strip()
        return text[:2500].strip() + "..\n[...]\n.." + text[-2500:].strip()

    @staticmethod
    def compile_instruction(
        internal_knowledge: bool = False,
        web_search: bool = False,
        doc_search: bool = False,
        provided_sources: List[str] = [],
        prev_answer: Optional[ChatMessage | None] = None,
        orchestrator_input_text: Optional[str | None] = None,
    ) -> str:
        """Compile the instructions for the workflow."""
        _instruction = "\n".join(
            filter(
                None,
                [
                    "",
                    "## Instruction\n",
                    "The user has set following rules, that you must follow when generating the answer.\n",
                    "### Authorized Knowledge Sources\n",
                    "Your answer can be based **only** on:",
                    "- Your internal knowledge" if internal_knowledge else "",
                    "- Sources found in the web" if web_search else "",
                    "- Sources found in the documents knowledge base"
                    if doc_search
                    else "",
                    "- Sources provided by the user" if provided_sources else "",
                    "\n",  # Line break
                    "### Restrictions\n\nIf any data source is disabled, you must strictly adhere to the following constraints:"
                    if not any([internal_knowledge, web_search, doc_search])
                    else "",
                    "- You must not use your internal knowledge"
                    if not internal_knowledge
                    else "",
                    "- You have no access to the web" if not web_search else "",
                    "- You have no access to any document" if not doc_search else "",
                    f"\nHere are all the accessible documents: ```{[s for s in provided_sources]}```"
                    if provided_sources
                    else "",
                    "\n",
                ],
            )
        )
        if prev_answer:
            _instruction += "\n\n".join(
                [
                    "## Previous Answer",
                    "Generate a long answer replying to the given user query.",
                    "Your answer has to have more details and be longer than the input answer.",
                    "If it is not possible to add more details, rephrase the given input answer making it longer.",
                    "The previous answer to be expanded:",
                    f"```{prev_answer}```",
                    "",
                ]
            )
        return _instruction

    # --- LLM Calls -----------------------------------------------------------------------------------------------------------------------
    async def generate_chat_name(
        self,
        chat_history: List[ChatMessage],
        chat_name_source: Optional[str] = None,
    ) -> str:
        """
        Generates a name for the chat.
        """
        self.logger.info("Generating chat name...")
        user_query = str(chat_name_source or "")
        if not user_query:
            user_query = str(chat_history[-1].content or "") if chat_history else ""
        if len(user_query) > 400:
            user_query = user_query[:200] + " [...] " + user_query[-200:]
        title_config = settings.llm_chat_name
        query = user_query or "New conversation"
        _prompt = title_config.user_prompt.format(query=query).strip()
        _generated_name = await self._chat(
            messages=[ChatMessage(role="user", content=_prompt)],
            prompt=title_config.system_prompt,
            label="GENERATE_CHAT_NAME",
            llm_config=title_config,
        )
        return _normalize_chat_name(_generated_name, user_query)

    async def rewrite_user_query(self, conversation: str):
        """
        Generates a concise chat name from the user's query using an LLM
        """
        try:
            _prompt = self.prompt_manager.get_prompt(
                prompt_name="REWRITE_QUERY", conversation=str(conversation)
            )
            return await self._complete(prompt=_prompt)
        except Exception as e:
            raise e

    @staticmethod
    def get_model_name_from_llm(llm_client: Any) -> str:
        """Return model name from llm."""
        return get_model_name(llm_client)

    # --- LLM Processing -----------------------------------------------------------------------------------------------------------------------
    def save_tokens(self, input_tokens: int, output_tokens: int, label: str):
        """Log token usage and save it to the database."""
        self.logger.info(
            f"Label: {label} - Input tokens: {input_tokens} - Output tokens: {output_tokens}"
        )
        try:
            self.token_manager.save(
                user=self.user,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_model=self.get_model_name_from_llm(self._llm),
                provider=self._provider,
                label=label,
            )
        except Exception as e:
            self.logger.warning(f"Could not save tokens to PostgreSQL due to {str(e)}")
        # Update instance token counts
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens

    async def _handle_llm_exception(self, exc: Exception, attempt: int, label: str):
        """Handle exceptions from the LLM call, with specific logic for retries."""
        if isinstance(exc, (APITimeoutError, RateLimitError)):
            retry_time = getattr(exc, "retry_after", 10 * (attempt + 1))
            self.logger.warning(f"RateLimit exceeded. Retrying in {retry_time}s...")
            await asyncio.sleep(retry_time)
        elif "ResponsibleAIPolicyViolation" in str(exc):
            self.logger.error(f"AIPolicyViolation: Cannot retry. Error: {exc}")
            raise exc
        elif "PydanticError" in str(exc):
            self.logger.error(
                f"Error compiling obj '{label}': {exc}"
            )  # TODO CHeck error str
            raise exc
        else:
            self.logger.warning(
                f"An unexpected error occurred on attempt {attempt + 1}: {exc}. Retrying..."
            )
            await asyncio.sleep(5)

    async def _process_llm_stream(self, stream: Any) -> AsyncGenerator[str, None]:
        """Asynchronously process the LLM stream and clean the output."""
        completion = ""
        async for chunk in stream:
            delta = chunk.delta if hasattr(chunk, "delta") else str(chunk)
            completion += delta
            yield completion

    def _get_pydantic_ai_model(self, llm_config: Optional[LLMConfig] = None):
        """Return pydantic ai model."""
        if llm_config is None:
            return build_pydantic_ai_model(self._llm, provider=self._provider)

        model_name = llm_config.model_name
        provider = llm_config.provider or self._provider
        if ":" in model_name:
            model_provider, model_name = model_name.split(":", 1)
            provider = llm_config.provider or model_provider
        return build_pydantic_ai_model(
            self._llm,
            provider=provider,
            model_name=model_name,
        )

    @staticmethod
    def _split_system_and_user_prompt(
        messages: Optional[List[ChatMessage]] = None,
        prompt: Optional[str] = None,
    ):
        """Separate the system prompt from the user prompt."""
        system_parts: List[str] = []
        if prompt:
            system_parts.append(str(prompt))
        remaining = list(messages or [])
        if (
            remaining
            and str(
                getattr(
                    getattr(remaining[0], "role", None),
                    "value",
                    getattr(remaining[0], "role", ""),
                )
            ).lower()
            == "system"
        ):
            system_parts.append(str(remaining[0].content or ""))
            remaining = remaining[1:]

        system_prompt = "\n\n".join(p for p in system_parts if p)
        if remaining:
            last_msg = remaining[-1]
            user_prompt = str(getattr(last_msg, "content", "") or "")
            history = to_pydantic_ai_messages(remaining[:-1])
        else:
            user_prompt = system_prompt or "Proceed."
            history = []
        return system_prompt, user_prompt, history

    async def _structured_output(
        self,
        output_model: BaseModel,
        prompt: str = "",
        messages: List[ChatMessage] = None,
        label: str = "",
    ) -> BaseModel:
        """Parse and validate structured model output."""
        system_prompt, user_prompt, history = self._split_system_and_user_prompt(
            messages=messages,
            prompt=prompt,
        )
        agent = Agent(
            model=self._get_pydantic_ai_model(),
            result_type=output_model,
            system_prompt=system_prompt,
            name=label or self.__class__.__name__,
        )
        result = await agent.run(user_prompt, message_history=history or None)
        return result.data

    async def _execute_llm_call(
        self,
        messages: List[ChatMessage] = None,
        prompt: str = None,
        streaming: bool = False,
        output_model: BaseModel = None,
        label: str = None,
        llm_config: Optional[LLMConfig] = None,
    ) -> AsyncGenerator[str, None]:
        """
        Execute an LLM call via PydanticAI Agent with retry logic.
        Yields the full accumulated text at each step if streaming,
        or the final text/model once if not streaming.
        """
        if not messages and not prompt:
            self.logger.error("No messages or prompt provided.")
            raise RuntimeError("No messages or prompt provided.")

        if streaming and output_model:
            self.logger.error("You cannot stream a structured output.")
            raise RuntimeError("You cannot stream a structured output.")

        if label is None or label == "UNDEFINED":
            label = "UNDEFINED"
            self.logger.warning(
                f"Running prompt with no label [{label}]. Please remember to assign one."
            )

        last_exc = None
        completion: Any = ""
        system_prompt, user_prompt, history = self._split_system_and_user_prompt(
            messages=messages,
            prompt=prompt,
        )
        model = self._get_pydantic_ai_model(llm_config)
        model_settings = None
        if llm_config is not None:
            model_settings = {
                "temperature": llm_config.temperature,
                "max_tokens": llm_config.max_tokens,
            }
            if (llm_config.provider or self._provider).lower() == "openrouter":
                extra_body: Dict[str, Any] = {"usage": {"include": True}}
                reasoning = llm_config.get_reasoning_config()
                if reasoning is not None:
                    extra_body["reasoning"] = reasoning
                model_settings["extra_body"] = extra_body

        for attempt in range(self.max_retry):
            try:
                if not output_model:
                    agent = Agent(
                        model=model,
                        system_prompt=system_prompt,
                        model_settings=model_settings,
                        name=label or self.__class__.__name__,
                    )
                    if streaming:
                        async with agent.run_stream(
                            user_prompt,
                            message_history=history or None,
                        ) as result:
                            async for text in result.stream_text():
                                completion = text
                                yield completion
                    else:
                        result = await agent.run(
                            user_prompt,
                            message_history=history or None,
                        )
                        completion = str(result.data)
                        yield completion
                else:
                    completion = await self._structured_output(
                        prompt=prompt,
                        messages=messages,
                        output_model=output_model,
                        label=label,
                    )
                    yield completion
                break
            except Exception as exc:
                last_exc = exc
                await self._handle_llm_exception(exc, attempt, label)
        else:
            self.logger.error("Max retries reached.")
            raise RuntimeError("LLM call failed.") from last_exc

        try:
            input_content = prompt or ""
            if messages:
                input_content += " ".join(
                    [m.content for m in messages if getattr(m, "content", None)]
                )
            if output_model:
                input_content += str(output_model.model_json_schema())

            input_tokens = await asyncio.to_thread(self.tokenizer.count, input_content)
            output_tokens = await asyncio.to_thread(
                self.tokenizer.count, str(completion)
            )
            self.save_tokens(input_tokens, output_tokens, label=label)
        except Exception as e:
            self.logger.error(f"Failed to calculate or save tokens: {e}")

    async def ____execute_llm_call(
        self,
        messages: List[ChatMessage] = None,
        prompt: str = None,
        streaming: bool = False,
        output_model: BaseModel = None,
        label: str = None,
    ) -> AsyncGenerator[str, None]:
        """
        Execute an LLM call with retry logic.
        Yields the full accumulated text at each step if streaming,
        or the final text once if not streaming.
        """
        if not messages and not prompt:
            self.logger.error("No messages or prompt provided.")
            raise RuntimeError("No messages or prompt provided.")

        if streaming and output_model:
            self.logger.error("You cannot stream a structured output.")
            raise RuntimeError("You cannot stream a structured output.")

        if label is None or label == "UNDEFINED":
            label = "UNDEFINED"
            self.logger.warning(
                f"Running prompt with no label [{label}]. Please remember to assign one."
            )

        last_exc = None
        for attempt in range(self.max_retry):
            try:
                completion = ""
                if not output_model:
                    if streaming:
                        if not prompt:
                            stream = await self._llm.astream_chat(messages=messages)
                        else:
                            stream = await self._llm.astream_complete(prompt=prompt)
                        async for chunk in self._process_llm_stream(stream):
                            completion = chunk
                            yield completion
                    else:
                        if not prompt:
                            response = await self._llm.achat(messages=messages)
                            completion = response.message.content
                        else:
                            response = await self._llm.acomplete(prompt=prompt)
                            completion = response.text
                        yield completion

                else:
                    completion = await self._structured_output(
                        prompt=prompt,
                        messages=messages,
                        output_model=output_model,
                        label=label,
                    )
                    yield completion

                input_content = (
                    str(prompt) + str(messages) + str(output_model.model_json_schema())
                    if output_model
                    else str(prompt) + str(messages)
                )
                input_tokens = self.tokenizer.count(input_content)
                output_tokens = self.tokenizer.count(str(completion))
                self.save_tokens(input_tokens, output_tokens, label=label)
                return
            except Exception as exc:
                last_exc = exc
                await self._handle_llm_exception(exc, attempt, label)
        self.logger.error(
            f"Max retries ({self.max_retry}) reached for '{label}'. Last error: {last_exc}",
            exc_info=True,
        )
        raise RuntimeError("LLM call failed after maximum retries.") from last_exc

    @DebugLogger.profile
    async def _complete(
        self,
        prompt: Union[str, PromptTemplate],
        label: Optional[str] = None,
        streaming: bool = False,
        output_model: BaseModel = None,
    ) -> Union[str, AsyncGenerator[str, None]]:
        """
        Generates a complete operation using the LLM.
        Returns a string if streaming=False, or an AsyncGenerator if streaming=True.
        """
        if isinstance(prompt, PromptTemplate):
            if not label:
                label = prompt.metadata["prompt_name"]
            prompt = prompt.format()

        generator = self._execute_llm_call(
            prompt=prompt, label=label, streaming=streaming, output_model=output_model
        )

        if streaming:
            return generator
        else:
            final_result = ""
            async for partial in generator:
                final_result = partial
            return final_result

    @DebugLogger.profile
    async def _chat(
        self,
        messages: List[ChatMessage],
        prompt: Union[str, PromptTemplate] = None,
        label: Optional[str] = None,
        streaming: bool = False,
        output_model: BaseModel = None,
        llm_config: Optional[LLMConfig] = None,
    ) -> Union[str, AsyncGenerator[str, None]]:
        """
        Executes a chat completion call to the LLM.
        Returns a string if streaming=False, or an AsyncGenerator if streaming=True.
        """
        if prompt:
            if isinstance(prompt, PromptTemplate):
                if not label:
                    label = prompt.metadata["prompt_name"]
                prompt = prompt.format()
            messages = [ChatMessage(role="system", content=prompt)] + messages

        generator = self._execute_llm_call(
            messages=messages,
            label=label,
            streaming=streaming,
            output_model=output_model,
            llm_config=llm_config,
        )

        if streaming:
            return generator
        else:
            final_result = ""
            async for partial in generator:
                final_result = partial
            return final_result

from features.rag.chat.workflows.chat_workflow import (
    STORAGE_CHATS,
    BaseWorkflow,
    _fallback_chat_name,
    _normalize_chat_name,
)
from features.rag.chat.workflows.events import (
    FinalAnswerEvent,
    StreamingEvent,
    Summary,
)

__all__ = [
    "BaseWorkflow",
    "FinalAnswerEvent",
    "STORAGE_CHATS",
    "StreamingEvent",
    "Summary",
    "_fallback_chat_name",
    "_normalize_chat_name",
]
