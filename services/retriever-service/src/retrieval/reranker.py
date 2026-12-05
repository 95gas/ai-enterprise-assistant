import os
from typing import List, Optional

from google.cloud import discoveryengine_v1 as discoveryengine
from google.oauth2 import service_account
from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models import Model

from config.settings import SettingsManager
from src.domain.knowledge.nodes import NodeWithScore, QueryBundle
from src.shared.logging.logger import DebugLogger
from src.shared.models.pydantic_ai_adapter import (
    agent_output_option,
    get_agent_output,
)

settings = SettingsManager.get_instance().get_settings()


class Ranking(BaseModel):
    indices: List[int] = Field(description="Document indexes ordered by relevance.")


class Reranker:
    def __init__(self, logger: Optional[DebugLogger] = None):
        """Initialize the Reranker instance."""
        self.logger = logger or DebugLogger()
        credentials_path = settings.GOOGLE_CREDENTIALS_PATH
        if credentials_path and os.path.exists(credentials_path):
            credentials = service_account.Credentials.from_service_account_file(
                credentials_path
            )
            self.client = discoveryengine.RankServiceClient(credentials=credentials)
            self.ranking_config = self.client.ranking_config_path(
                project=settings.models_secrets.google.project_id,
                location="global",
                ranking_config="default_ranking_config",
            )
        else:
            self.client = None
            self.ranking_config = None
        self.logger.info("Reranker initialized")

    def run(
        self,
        nodes: list[NodeWithScore],
        query: QueryBundle | str,
        reranker: str,
        top: int = 10,
        llm: Model = None,
    ) -> list[NodeWithScore]:
        """Run the requested value."""
        mode = reranker.lower()
        if mode == "google":
            if not isinstance(query, str):
                raise ValueError("Google reranker expects query as a string.")
            return self.run_google(nodes, query, top_n=top)
        if mode in {"cohere", "sentence_transformer"}:
            if not isinstance(query, QueryBundle):
                raise ValueError(f"{mode} reranker expects query as a QueryBundle.")
            return (
                self.run_cohere(nodes, query)
                if mode == "cohere"
                else self.run_sentence_transformer(nodes, query)
            )
        if mode in {"semantic_rerank", "rankgpt"}:
            if llm is None:
                raise ValueError("LLM must be provided for semantic reranking.")
            if not isinstance(query, QueryBundle):
                raise ValueError(f"{mode} reranker expects query as a QueryBundle.")
            return self.run_semantic_rerank(nodes, query, llm)
        raise ValueError(f"Unknown reranker type: {reranker}")

    def run_google(self, nodes: list[NodeWithScore], query: str, top_n: int = 10):
        """Run google."""
        if self.client is None:
            raise RuntimeError(
                "Google reranking requires configured service-account credentials."
            )
        records = [
            discoveryengine.RankingRecord(id=str(index), content=node.text)
            for index, node in enumerate(nodes)
        ]
        request = discoveryengine.RankRequest(
            ranking_config=self.ranking_config,
            model="semantic-ranker-512@latest",
            top_n=top_n,
            query=query,
            records=records,
        )
        results = self.client.rank(request=request)
        return [
            NodeWithScore(node=nodes[int(record.id)].node, score=record.score)
            for record in results.records
        ]

    def run_cohere(self, nodes: list[NodeWithScore], query_bundle: QueryBundle):
        """Run cohere."""
        import cohere

        api_key = os.getenv("COHERE_API_KEY")
        if not api_key:
            raise ValueError("COHERE_API_KEY is required for Cohere reranking.")
        result = cohere.Client(api_key).rerank(
            model="rerank-v3.5",
            query=query_bundle.query_str,
            documents=[node.text for node in nodes],
            top_n=min(30, len(nodes)),
        )
        return [
            NodeWithScore(node=nodes[item.index].node, score=item.relevance_score)
            for item in result.results
        ]

    def run_sentence_transformer(
        self, nodes: list[NodeWithScore], query_bundle: QueryBundle
    ):
        """Run sentence transformer."""
        from sentence_transformers import CrossEncoder

        model = CrossEncoder("mixedbread-ai/mxbai-rerank-large-v1")
        pairs = [(query_bundle.query_str, node.text) for node in nodes]
        scores = model.predict(pairs)
        return [
            NodeWithScore(node=node.node, score=float(score))
            for node, score in sorted(
                zip(nodes, scores),
                key=lambda item: item[1],
                reverse=True,
            )[:30]
        ]

    def run_semantic_rerank(
        self,
        nodes: list[NodeWithScore],
        query_bundle: QueryBundle,
        llm: Model,
    ):
        """Run semantic rerank."""
        if not nodes:
            return []
        docs = "\n".join(f"{i}: {node.text}" for i, node in enumerate(nodes))
        agent = Agent(
            model=llm,
            system_prompt=(
                "Rank the supplied document indexes by relevance to the query. "
                "Return each index at most once and do not invent indexes."
            ),
            **agent_output_option(Ranking),
        )
        result = agent.run_sync(f"Query: {query_bundle.query_str}\nDocuments:\n{docs}")
        ranking = get_agent_output(result)
        indexes = [
            index
            for index in ranking.indices
            if isinstance(index, int) and 0 <= index < len(nodes)
        ]
        indexes = list(dict.fromkeys(indexes))
        return [nodes[index] for index in indexes[:30]]
