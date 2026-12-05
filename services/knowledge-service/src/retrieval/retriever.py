import json
import re
from typing import Any, Dict, List, Optional

from config.settings import SettingsManager
from src.domain.knowledge.nodes import (
    BaseNode,
    ImageNode,
    IndexNode,
    NodeWithScore,
    QueryBundle,
    TextNode,
)
from src.features.rag.knowledge.retrieval.filters import build_start_query
from src.shared.connectors.neo4j.manager import Neo4jDBManager
from src.shared.logging.logger import DebugLogger
from src.shared.models.manager import ModelManager

settings = SettingsManager.get_instance().get_settings()


class CustomRetriever:
    """
    Custom retriever that performs semantic and hybrid searches using a vector index and Neo4j database.
    """

    def __init__(
        self,
        database_manager: Neo4jDBManager,
        hybrid_mode: bool = True,
        similarity_top_k: int = 25,
        text_node_property: str = "text",
        embedding_node_property: str = "embedding",
        keyword_index_name: str = "keyword",
        index_name: str = "vector",
        logger: Optional[DebugLogger] = None,
        embed_model: Optional[Any] = None,
        ## text-to-cypher params
        llm: Any = None,
        node_postprocessors: Optional[List[Any]] = None,
        user: Optional[str] = None,
    ) -> None:
        """
        Initialize the custom retriever with parameters for search configuration.
        :param database_manager: Neo4j database manager.
        :param hybrid_mode: Enables hybrid search if True.
        :param similarity_top_k: Number of top results to retrieve based on similarity.
        :param text_node_property: Property name for the text content in the nodes.
        :param embedding_node_property: Property name for the embedding content in the nodes.
        :param keyword_index_name: Name of the keyword index for full-text search.
        :param index_name: Name of the vector index for similarity search.
        :param logger: (Optional) Injected DebugLogger instance for easier testing.
        """
        self.logger = logger or DebugLogger(
            user=user, class_name=self.__class__.__name__, main_feature="CHAT"
        )
        self.logger.info("Initializing CustomRetriever...")

        self.database = database_manager
        self._hybrid_search = hybrid_mode
        self._similarity_top_k = similarity_top_k
        self.llm = llm
        if embed_model is None:
            from config.settings import SettingsManager

            embed_model = ModelManager().get_model_from_config(
                SettingsManager.get_instance().get_settings().embedder
            )
        self._embed_model = embed_model
        self._node_postprocessors = node_postprocessors or []
        self.text_node_property = text_node_property
        self.embedding_node_property = embedding_node_property
        self._keyword_index_name = keyword_index_name
        self._index_name = index_name
        self.random_mode = False
        # filters
        self.groups = None
        self.selected_documents = None
        self.excluded_ids = set()
        self.selected_chunk_numbers = None
        self.selected_page_numbers = None
        self.logger.success("CustomRetriever initialized successfully.")

    def get_document_catalog(self, limit: int = 20) -> list[str]:
        """Return a small sample of document names visible to the current user."""
        try:
            start_query, parameters = self.get_start_query()
            end_query = (
                "UNWIND node.filename AS filename "
                "RETURN DISTINCT filename "
                f"LIMIT {int(limit)}"
            )
            rows = self.database.RunQueryTool.query_graph_db(
                start_query + end_query, params=parameters
            )
            return [str(row[0]) for row in rows[1:] if row and row[0]]
        except Exception as exc:  # noqa: BLE001 - routing works without a catalog
            self.logger.warning(f"Document catalog unavailable: {exc}")
            return []

    def set_groups(self, groups: List[str]) -> None:
        """
        Set groups for filtering nodes during retrieval.
        :param groups: List of visibility_groups strings.
        """
        self.logger.info("Setting groups for the retriever...")
        self.groups = groups

    def set_selected_documents(self, file_names: List[str]) -> None:
        """Set selected documents."""
        self.selected_documents = file_names
        self.logger.success(f"Selected docs: {len(self.selected_documents)}")

    def set_selected_chunk_numbers(self, chunk_numbers: List[int]) -> None:
        """Set selected chunk numbers."""
        self.selected_chunk_numbers = chunk_numbers
        self.logger.success(
            f"Selected chunk numbers: {len(self.selected_chunk_numbers)}"
        )

    def set_selected_page_numbers(self, page_numbers: List[int]) -> None:
        """Set selected page numbers."""
        self.selected_page_numbers = page_numbers
        self.logger.success(f"Selected page numbers: {len(self.selected_page_numbers)}")

    def add_excluded_ids(self, excluded_ids: List[str]) -> None:
        """Add excluded ids."""
        self.excluded_ids.update(excluded_ids)
        self.logger.success(
            f"Excluded {len(excluded_ids)} ids. Total excluded ids: {len(self.excluded_ids)}"
        )

    def set_random_mode(self, random_mode: bool) -> None:
        """Set random mode."""
        self.random_mode = random_mode
        self.logger.success(f"Random mode: {str(random_mode)}")

    def get_start_query(self) -> tuple[str, Dict[str, List[str]]]:
        """Return start query."""
        return build_start_query(
            groups=self.groups,
            selected_documents=self.selected_documents,
            excluded_ids=self.excluded_ids,
            selected_chunk_numbers=self.selected_chunk_numbers,
            selected_page_numbers=self.selected_page_numbers,
        )

    @DebugLogger.profile
    def get_tokens_from_selected(self) -> float:
        """Return tokens from selected."""
        try:
            start_query, parameters = self.get_start_query()
            end_query = "RETURN sum(COALESCE(node.table_tokens, node.tokens))"
            num_tokens = self.database.RunQueryTool.query_graph_db(
                start_query + end_query, params=parameters
            )
            return num_tokens[1:][0][0]
        except Exception as e:
            self.logger.error(f"Failed to retrieve nodes: {e}", exc_info=True)
            return float("inf")

    @DebugLogger.profile
    def retrieve(self, query_bundle: QueryBundle | str) -> List[NodeWithScore]:
        """Retrieve relevant nodes for a query."""
        if isinstance(query_bundle, str):
            query_bundle = QueryBundle(query_bundle)
        return self._retrieve(query_bundle)

    def _retrieve(self, query_bundle: QueryBundle) -> List[NodeWithScore]:
        """
        Retrieve nodes based on the given query bundle.
        :param query_bundle: QueryBundle containing query string and optional embedding.
        :return: List of NodeWithScore objects.
        """
        try:
            if self.random_mode:
                self.logger.info("Retrieving random nodes..")
                return self.retrieve_random_nodes()
            else:
                self.logger.info("Retrieving similar nodes..")
                return self.retrieve_default(query_bundle)
        except Exception as e:
            self.logger.error(f"Failed to retrieve nodes: {e}", exc_info=True)
            raise e

    def retrieve_default(self, query_bundle: QueryBundle):
        """Retrieve relevant nodes using the default search strategy."""
        query = self._to_lower_case(query_bundle.query_str)
        query_bundle = QueryBundle(query)
        vector_nodes = self._retrieve_vector_nodes(query_bundle)
        vector_nodes = self.post_process_nodes(vector_nodes, query_bundle)
        return self.rerank_nodes(vector_nodes, query_bundle)

    def rerank_nodes(
        self, nodes: list[NodeWithScore], query_bundle: QueryBundle
    ) -> list[NodeWithScore]:
        """Optionally rerank candidates with a configured reranker, fail-soft."""
        mode = (settings.RERANKER_MODE or "").strip()
        if not nodes or not mode:
            return nodes
        try:
            from src.features.rag.knowledge.retrieval.reranker import Reranker
            from src.shared.models.pydantic_ai_adapter import build_pydantic_ai_model

            config = settings.llm_synthesis
            model = build_pydantic_ai_model(
                None, provider=config.provider, model_name=config.model_name
            )
            reranked = Reranker(logger=self.logger).run(
                nodes,
                query_bundle,
                mode,
                top=settings.RERANKER_TOP_N,
                llm=model,
            )
            scored = [node for node in reranked if node.score is not None]
            if not scored:
                return reranked[: settings.RERANKER_TOP_N]
            threshold = max(float(node.score) for node in scored) * (
                settings.RERANKER_MIN_SCORE_RATIO
            )
            return [
                node
                for node in reranked
                if node.score is None or float(node.score) >= threshold
            ][: settings.RERANKER_TOP_N]
        except Exception as exc:  # noqa: BLE001 - reranking is best-effort
            self.logger.warning(f"Reranking skipped ({mode}): {exc}")
            return nodes

    def retrieve_random_nodes(self) -> List[NodeWithScore]:
        """
        Retrieve nodes based on the given query bundle.
        :return: List of NodeWithScore objects.
        """
        try:
            start_query, parameters = self.get_start_query()
            end_query = (
                "WITH node, rand() as rand_num "
                "ORDER BY rand_num "
                "LIMIT 5 "
                f"RETURN node.`{self.text_node_property}` AS text, Null, "
                "node.id AS id, "
                f"node {{.*, `{self.text_node_property}`: Null, "
                f"`{self.embedding_node_property}`: Null }} AS metadata"
            )
            vector_nodes = self.database.RunQueryTool.query_graph_db(
                start_query + end_query, params=parameters
            )
            vector_nodes = vector_nodes[1:]  # Skip column names
            vector_nodes = self._convert_to_nodes_with_score(vector_nodes)
            return vector_nodes
        except Exception as e:
            self.logger.error(f"Failed to retrieve nodes: {e}", exc_info=True)
            raise

    def post_process_nodes(
        self, nodes: List[NodeWithScore], query_bundle: QueryBundle
    ) -> List[NodeWithScore]:
        """Post-process retrieved nodes before returning them."""
        self.logger.info("Postprocessing nodes after retrieval...")
        for postprocessor in self._node_postprocessors:
            nodes = postprocessor.postprocess_nodes(nodes, query_bundle=query_bundle)
        return nodes

    @staticmethod
    def cypher_validator(cypher_query: str) -> str:
        """Validate a generated Cypher query."""
        result = re.search(r"```cypher\n(.*)\n```", cypher_query)
        if result:
            return result.group(1)
        result = re.search(r"```\n(.*)\n```", cypher_query)
        if result:
            return result.group(1)
        return cypher_query

    def _retrieve_vector_nodes(
        self,
        query_bundle: QueryBundle,
    ) -> List[NodeWithScore]:
        """Retrieve candidate nodes from the vector store."""
        self.logger.info("Starting vector node retrieval...")
        start_query = self._get_search_index_query(self._hybrid_search)

        query_embedding = (
            query_bundle.embedding
            or self._embed_model.get_query_embedding(query_bundle.query_str)
        )

        query = self._remove_illegal_lucene_chars(query_bundle.query_str)
        query = self._enable_lucene_chars(query)

        parameters = {
            "index": self._index_name,
            "k": self._similarity_top_k,
            "q_k": self._similarity_top_k * 4,
            "embedding": query_embedding,
            "keyword_index": self._keyword_index_name,
            "query": query,
            "groups": self.groups,
        }

        if self.selected_documents:
            parameters["filenames"] = self.selected_documents
            start_query = self._get_search_index_query_by_file_name()

        end_query = (
            f"RETURN node.`{self.text_node_property}` AS text, score, "
            "node.id AS id, "
            f"node {{.*, `{self.text_node_property}`: Null, "
            f"`{self.embedding_node_property}`: Null }} AS metadata"
        )
        vector_nodes = self.database.RunQueryTool.query_graph_db(
            start_query + end_query, params=parameters
        )
        vector_nodes = vector_nodes[1:]  # Skip column names
        seen = set()
        vector_nodes = self._convert_to_nodes_with_score(vector_nodes)
        vector_nodes_no_dupe = [
            n
            for n in vector_nodes  # Skip column names
            if not (n.node.hash in seen or seen.add(n.node.hash))
            # type: ignore[func-returns-value]
        ]
        self.logger.success(f"Retrieved {len(vector_nodes)} vector nodes successfully.")

        return vector_nodes_no_dupe

    def _convert_to_nodes_with_score(
        self, vector_nodes: List[List[Any]]
    ) -> List[NodeWithScore]:
        """
        Process retrieved nodes and convert them into NodeWithScore objects.
        :param vector_nodes: Raw query results from the database.
        :return: List of NodeWithScore objects.
        """
        nodes = []
        for record in vector_nodes:
            text = record[0]
            score = record[1]
            metadata = record[3]
            try:
                node = self.dict_to_node(metadata, text)
                nodes.append(NodeWithScore(node=node, score=score))
            except Exception as e:
                self.logger.warning(f"Error creating NodeWithScore: {str(e)}")
        return nodes

    @staticmethod
    def _to_lower_case(txt: str) -> str:
        """Lower case the text."""
        return txt.lower()

    @staticmethod
    def _get_search_index_query(hybrid: bool) -> str:
        """
        Get the appropriate search index query based on the search mode.
        :param hybrid: Whether to use hybrid search.
        :return: Query string.
        """
        if hybrid:
            # Reciprocal Rank Fusion: each branch contributes 1/(60 + rank + 1).
            # Unlike score/max normalization this keeps a meaningful ordering and
            # does not force the best chunk of every query to exactly 1.0.
            return (
                "CALL () { "
                "CALL db.index.vector.queryNodes($index, $q_k, $embedding) "
                "YIELD node, score "
                "WHERE ANY(visibility_groups IN node.visibility_groups WHERE visibility_groups IN $groups) "
                "WITH node, score ORDER BY score DESC "
                "WITH collect(node) AS nodes "
                "UNWIND range(0, size(nodes) - 1) AS rank "
                "RETURN nodes[rank] AS node, (1.0 / (60.0 + rank + 1)) AS score "
                "UNION "
                "CALL db.index.fulltext.queryNodes($keyword_index, $query, {limit: $q_k}) "
                "YIELD node, score "
                "WHERE ANY(visibility_groups IN node.visibility_groups WHERE visibility_groups IN $groups) "
                "WITH node, score ORDER BY score DESC "
                "WITH collect(node) AS nodes "
                "UNWIND range(0, size(nodes) - 1) AS rank "
                "RETURN nodes[rank] AS node, (1.0 / (60.0 + rank + 1)) AS score "
                "} "
                "WITH node, sum(score) AS score "
                "ORDER BY score DESC "
                "LIMIT $k "
            )
        return (
            "MATCH (node:Chunk) "
            "WHERE ANY(visibility_groups IN node.visibility_groups WHERE visibility_groups IN $groups) "
            "WITH node, vector.similarity.cosine(node.embedding, $embedding) AS score "
        )

    @staticmethod
    def _get_search_index_query_by_file_name() -> str:
        """Return search index query by file name."""
        return (
            "CALL () { "
            "CALL db.index.vector.queryNodes($index, $q_k, $embedding) "
            "YIELD node, score "
            "WHERE ANY(visibility_groups IN node.visibility_groups WHERE visibility_groups IN $groups) "
            "AND ANY(filename IN node.filename WHERE filename IN $filenames) "
            "WITH node, score ORDER BY score DESC "
            "WITH collect(node) AS nodes "
            "UNWIND range(0, size(nodes) - 1) AS rank "
            "RETURN nodes[rank] AS node, (1.0 / (60.0 + rank + 1)) AS score "
            "UNION "
            "CALL db.index.fulltext.queryNodes($keyword_index, $query, {limit: $q_k}) "
            "YIELD node, score "
            "WHERE ANY(visibility_groups IN node.visibility_groups WHERE visibility_groups IN $groups) "
            "AND ANY(filename IN node.filename WHERE filename IN $filenames) "
            "WITH node, score ORDER BY score DESC "
            "WITH collect(node) AS nodes "
            "UNWIND range(0, size(nodes) - 1) AS rank "
            "RETURN nodes[rank] AS node, (1.0 / (60.0 + rank + 1)) AS score "
            "} "
            "WITH node, sum(score) AS score "
            "ORDER BY score DESC "
            "LIMIT $k "
        )

    @staticmethod
    def _remove_illegal_lucene_chars(text: Optional[str]) -> Optional[str]:
        """
        Remove Lucene special characters from a query string.
        :param text: Input query string.
        :return: Cleaned query string.
        """
        if not text:
            return None
        special_chars = '!(){}[]^"/:'
        for char in text:
            if char in special_chars:
                text = text.replace(char, "")
        return text.strip()

    @staticmethod
    def _enable_lucene_chars(text: Optional[str]) -> Optional[str]:
        """
        Remove Lucene special characters from a query string.
        :param text: Input query string.
        :return: Cleaned query string.
        """
        if not text:
            return None
        # replace all \ firsts if presents
        text = text.replace("\\", "\\\\")
        special_chars = "+-&|~*?"
        for char in text:
            if char in special_chars:
                text = text.replace(char, "\\" + char)
        return text.strip()

    @staticmethod
    def dict_to_node(metadata: dict, text: Optional[str] = None) -> BaseNode:
        """
        Convert metadata dictionary to a Node object.
        :param metadata: Metadata dictionary containing node details.
        :param text: Optional text content for the node.
        :return: BaseNode object.
        """
        node_type = metadata.get("_node_type", None)
        metadata.pop(
            "_node_content", None
        )  # No need of _node_content (contains original node metadata)
        node_json = json.dumps({"metadata": metadata})

        if not node_json:
            raise ValueError("Node content not found in metadata dictionary.")

        if node_type == IndexNode.class_name():
            node = IndexNode.from_json(node_json)
        elif node_type == ImageNode.class_name():
            node = ImageNode.from_json(node_json)
        else:
            node = TextNode.from_json(node_json)

        if text:
            node.set_content(text)
        return node
