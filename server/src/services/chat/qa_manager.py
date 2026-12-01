from typing import AsyncGenerator, Dict, Optional, Union, Any, List
import uuid
from llama_index.core.postprocessor import SimilarityPostprocessor
from llama_index.llms.azure_openai import AzureOpenAI
from llama_index.llms.google_genai import GoogleGenAI
from llama_index.llms.openai import OpenAI
from llama_index.llms.ollama import Ollama

from src.services.chat.workflows.base import BaseWorkflow, StreamingEvent
from src.services.chat.schema import AgentProgress, Metadata, Response
from src.common.connectors.neo4j.manager import Neo4jDBManager
from src.services.chat.agents.tool_agent import ToolAgent
from src.common.connectors.postgres.base import PostgresManager
from src.services.rag.retriever import CustomRetriever
from src.common.logging.logger import DebugLogger
from src.services.rag.graph_rag import GraphRAG
from config.settings import settings

STEP_STRING_DICT = settings.step_streaming


class QAManager:
    def __init__(self,
                 db_manager_neo4j: Neo4jDBManager,
                 db_manager: PostgresManager,
                 graph_rag: GraphRAG,
                 user: Optional[str] = None,
                 logger: Optional[DebugLogger] = None,
                 ):
        self.db_manager_neo4j = db_manager_neo4j
        self.db_manager = db_manager
        self.graph_rag = graph_rag
        self.user = user
        self.logger = logger or DebugLogger(user=self.user,
                                            class_name=self.__class__.__name__,
                                            main_feature="CHAT")
        self.logger.success("QAManager initialized")


    def get_retriever(self,
                      llm: Union[OpenAI, AzureOpenAI, Ollama, GoogleGenAI],
                      groups: Optional[list[str]] = None,
                      selected_documents: Optional[List[Dict[str, int]]] = None,
                      selected_chunk_numbers: Optional[list[int]] = None,
                      selected_page_numbers: Optional[list[int]] = None
                      ) -> CustomRetriever:
        """ Set up the retriever limiting its scope by groups and selected documents. """
        retriever = CustomRetriever(
            database_manager=self.db_manager_neo4j,
            graph_store=self.graph_rag.get_graph_store(),
            llm=llm,
            node_postprocessors=[SimilarityPostprocessor(similarity_cutoff=0.8)],
            user=self.user
        )
        retriever.set_groups(groups)
        if selected_documents:
            selected_documents = [file["filename"] for file in selected_documents]
            retriever.set_selected_documents(selected_documents)
        if selected_chunk_numbers:
            retriever.set_selected_chunk_numbers(selected_chunk_numbers)
        if selected_page_numbers:
            retriever.set_selected_page_numbers(selected_page_numbers)
        return retriever
    

    async def invoke(self,
                     llm: Union[OpenAI, AzureOpenAI, Ollama, GoogleGenAI],
                     helper_llm: Union[OpenAI, AzureOpenAI, Ollama, GoogleGenAI],
                     req_info: Dict[str, Any]
                     ) -> AsyncGenerator[str, Response]:
        """
        Makes the agent question the llm
        :param user_query: the query to send to the llm
        :param rag: whether to use RAG pipeline or not, for any workflow
        :param focus_mode: whether to use FocusModeWorkflow or not
        :param prev_answer: the previous answer to the question (whether to use ExpandWorkflow or not)
        :param llm: the llm to use
        :param provider: the provider offering the llm
        :param helper_llm: backup llm
        :param chat_history: the chat history
        :param groups: list of user's groups (groups)
        :param selected_documents: the selected documents within which to search
        :param generate_chat_name: if a chat name should be generated.
        :return: the response to the query by the agent
        """
        try:
            retriever = self.get_retriever(llm=llm,
                                           groups=req_info.get("user_roles", []),
                                           selected_documents=req_info.get("selected_documents", []),
                                           selected_page_numbers=req_info.get("selected_page_numbers", []),
                                           selected_chunk_numbers=req_info.get("selected_chunk_numbers", []))

            workflow_name = req_info["workflow"]
            self.logger.info("Selecting the workflow...")
            if workflow_name == "FocusMode":
                retriever.set_focus_mode(True)
            workflow_options = {
                "chat_id": req_info["chat_id"],
                "llm": llm,
                "helper_llm": helper_llm,
                "retriever": retriever,
                "db_manager": self.db_manager,
                "provider": req_info["provider"],
                "user": self.user,
            }
            supported_workflows = {
                "ExampleQuestions", "FocusMode", "UserSupport", "QA", "Report",
                "AllForOne", "General", "DeepResearch", "AdminAssistant",
            }
            if workflow_name not in supported_workflows:
                self.logger.error(f"Unknown workflow type: {req_info['workflow']}")
                raise NotImplementedError(f"Unknown workflow type: {workflow_name}")
            w = ToolAgent(**workflow_options)

            async for result in self.run_workflow(workflow=w,
                                                  req_info=req_info,
                                                  ):
                yield result
        except Exception as e:
            raise e
        
        
    async def run_workflow(self,
                           workflow: BaseWorkflow,
                           req_info: Dict) \
                           -> AsyncGenerator:

        self.logger.info(f"Running workflow {req_info['workflow']}...")

        handler = workflow.run(chat_history=req_info.get("chat_history"),
                               doc_search=req_info.get("doc_search"),
                               web_search=req_info.get("web_search"), # TODO Passed by FE
                               internal_knowledge=req_info.get("internal_knowledge"), # TODO Passed by FE
                               prev_answer=req_info.get("prev_answer"),
                               generate_chat_name=req_info.get("generate_chat_name"),
                               selected_language=req_info.get("selected_language"),
                               provided_sources=req_info.get("provided_sources", []),
                               approval_id=req_info.get("approval_id"),
                               workspace_files=req_info.get("workspace_files", {}),
                               )
        async for ev in handler.stream_events():
            if isinstance(ev, StreamingEvent):
                language = req_info.get("selected_language", "en")
                if ev.progress_id and ev.progress_phase and ev.progress_agent:
                    yield AgentProgress(
                        id=ev.progress_id,
                        phase=ev.progress_phase,
                        tool_name=ev.progress_tool_name or "agent_step",
                        label=ev.progress_label or "Agent",
                        message=ev.progress_message or f"{ev.progress_agent}: {ev.progress_phase}",
                        language=language,
                        duration_ms=ev.duration_ms,
                        detail=ev.progress_detail,
                    )
                if ev.step_id:
                    step_messages = STEP_STRING_DICT.get(str(ev.step_id), {})
                    message = step_messages.get(language)
                    if message:
                        yield AgentProgress(
                            id=str(uuid.uuid4()),
                            phase="complete",
                            tool_name="reasoning",
                            label="Progress",
                            message=message,
                            language=language,
                        )
                    else:
                        self.logger.warning(f"Missing step string with step_id: {ev.step_id}")
                if ev.is_answer and ev.msg:
                    yield ev.msg

        response = await handler
        self.logger.success(f"Workflow {req_info['workflow']} has finished.")
        #self.logger.debug(f"Workflow answer:\n{str(response)}")

        if hasattr(response, 'response'):
            yield Response(response=response.response,
                           sources=response.sources,
                           metadata=Metadata(input_tokens=response.input_tokens,
                                             output_tokens=response.output_tokens,
                                             llm_model=response.llm_model,
                                             chat_name=response.chat_name))
        else:
            yield response.output
