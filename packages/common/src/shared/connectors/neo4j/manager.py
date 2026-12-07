from typing import Any, Dict, List, Literal, Optional

from neo4j import GraphDatabase
from config.settings import SettingsManager
from src.shared.logging.logger import DebugLogger

settings = SettingsManager.get_instance().get_settings()

NEO4J_URL = settings.neo4j.url
NEO4J_USERNAME = settings.neo4j.username
NEO4J_PASSWORD = settings.neo4j.password
NEO4J_DATABASE = settings.neo4j.database


class Neo4jDBManager:
    """
    Manages configuration and creation of Neo4j graph/vector stores.
    :param url: Neo4j connection URL. Defaults to environment variable "NEO4J_URL" or "bolt://localhost:7687".
    :type url: str, optional
    :param username: Neo4j username. Defaults to environment variable "NEO4J_USERNAME" or "neo4j".
    :type username: str, optional
    :param password: Neo4j password. Defaults to environment variable "NEO4J_PASSWORD".
    :type password: str, optional
    :param database: Neo4j database name. Defaults to environment variable "NEO4J_DATABASE" or "neo4j".
    :type database: str, optional
    :param logger: Logger instance for debugging and error logging. Defaults to a new DebugLogger instance.
    :type logger: DebugLogger, optional
    :param llm_service: LLMService instance for LLM integration. Defaults to a new LLMService instance.
    :type llm_service: LLMService, optional
    :param query_tool: Custom Neo4jQueryToolSpec for executing queries. Defaults to a new Neo4jQueryToolSpec instance.
    :type query_tool: Neo4jQueryToolSpec, optional
    """

    _instance = None

    def __new__(cls, *args, **kwargs):
        """
        Override __new__ to implement the singleton pattern.
        Ensures only one instance of Neo4jDBManager is ever created
        """
        if cls._instance is None:
            cls._instance = super(Neo4jDBManager, cls).__new__(cls)
        return cls._instance

    def __init__(
        self,
        url: str = None,
        username: str = None,
        password: str = None,
        database: str = None,
        logger: DebugLogger = None,
    ):
        # Check if instance is already initialized
        """Initialize the Neo4jDBManager instance."""
        if hasattr(self, "_initialized") and self._initialized:
            return

        self.logger = logger or DebugLogger(
            class_name=self.__class__.__name__,
            main_feature="DATABASE",
            use_panel_for_errors=True,
        )
        self.url = url or NEO4J_URL
        self.username = username or NEO4J_USERNAME
        self.password = password or NEO4J_PASSWORD
        self.database = database or NEO4J_DATABASE
        self.logger.info("Establishing new Neo4J connection...")
        self._validate_password()
        self.driver = GraphDatabase.driver(
            self.url,
            auth=(self.username, self.password),
        )
        self.RunQueryTool = self

        self.logger.success("Neo4j connection established.")

        # Set flag to indicate initialization is complete
        self._initialized = True

    def _validate_password(self):
        """
        Validates that the Neo4j password is provided.

        :raises ValueError: If the password is not set.
        """
        if not self.password:
            error_message = "Neo4j password is required."
            self.logger.error(error_message)
            raise ValueError(error_message)

    def config_log(self, user: Optional[str]):
        """Set user logs for loggers"""
        self.logger.set_user(user)

    def create_vector_store(
        self, embedding_dimensions: int = 1536, hybrid_search: bool = True
    ):
        """
        Creates and returns a Neo4jVectorStore instance.
        :param embedding_dimensions: Dimension of the embeddings. Defaults to 1536.
        :type embedding_dimensions: int, optional
        :param hybrid_search: Whether to enable hybrid search. Defaults to True.
        :type hybrid_search: bool, optional
        :return: Instance of Neo4jVectorStore.
        :rtype: Neo4jVectorStore
        """
        if not isinstance(embedding_dimensions, int) or embedding_dimensions <= 0:
            raise ValueError("embedding_dimensions must be a positive integer.")
        self.query_graph_db(
            "CREATE VECTOR INDEX vector IF NOT EXISTS FOR (node:Chunk) "
            f"ON (node.embedding) OPTIONS {{indexConfig: {{"
            f"`vector.dimensions`: {embedding_dimensions}, "
            "`vector.similarity_function`: 'cosine'}}",
        )
        self.query_graph_db(
            "CREATE FULLTEXT INDEX keyword IF NOT EXISTS FOR (node:Chunk) "
            "ON EACH [node.text]"
        )
        return self

    def _run_query(self, neo4j_query: str) -> List[Dict[str, Any]]:
        """Run query."""
        resp = self.query_graph_db(neo4j_query)
        keys = resp[0]
        values = resp[1:]
        list_of_dicts = [dict(zip(keys, item)) for item in values]
        return list_of_dicts

    def query_graph_db(self, query: str, params: Optional[Dict[str, Any]] = None):
        """Run a parameterized Cypher query and return column names followed by rows."""
        with self.driver.session(database=self.database) as session:
            result = session.run(query, parameters=params or {})
            records = list(result)
            return [list(result.keys())] + [list(record.values()) for record in records]

    def delete_document(self, s3_bucket: str, s3_path: str, filename: str) -> None:
        """
        Deletes a document from the Neo4j database by filename and s3_path.
        """
        try:
            neo4j_query = (
                "MATCH (n:Chunk) WHERE n.s3_bucket=$s3_bucket AND n.s3_path=$s3_path AND n.filename=$filename "
                "CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS;"
            )
            params = {"s3_bucket": s3_bucket, "s3_path": s3_path, "filename": filename}
            self.RunQueryTool.query_graph_db(neo4j_query, params=params)
        except Exception as e:
            self.logger.error(str(e))
            raise e

    def get_document_metadata(
        self, s3_bucket: str, s3_path: str, filename: str
    ) -> dict[str, Any] | None:
        """Return authorization metadata for an exact document, if it exists."""
        query = (
            "MATCH (n:Chunk) "
            "WHERE n.s3_bucket=$s3_bucket AND n.s3_path=$s3_path "
            "AND n.filename=$filename "
            "RETURN n.visibility_groups AS visibility_groups, "
            "n.uploaded_by AS uploaded_by LIMIT 1"
        )
        response = self.query_graph_db(
            query,
            params={
                "s3_bucket": s3_bucket,
                "s3_path": s3_path,
                "filename": filename,
            },
        )
        if len(response) < 2:
            return None
        return dict(zip(response[0], response[1]))

    def get_list_docs(
        self,
        s3_bucket: Literal["users", "shared", "system"],
        s3_path: str,
        required_metadata: Optional[List[str]],
    ) -> List[Dict[str, Any]]:
        """
        Retrieves documents metadata from the Neo4j database.
        :param folder: s3 folder path.
        :param required_metadata: List of metadata to extract for each document.
        :return: List of dictionaries with retrieved document metadata.
        """

        neo4j_query = (
            "MATCH (n:Chunk) WHERE n.s3_bucket=$s3_bucket AND n.s3_path=$s3_path "
            "RETURN DISTINCT n.filename AS filename"
        )
        if required_metadata:
            neo4j_query += ", " + ", ".join(
                [f"n.{metadata} AS {metadata}" for metadata in required_metadata]
            )

        params = {"s3_bucket": s3_bucket, "s3_path": s3_path}
        resp = self.RunQueryTool.query_graph_db(neo4j_query, params=params)
        keys = resp[0]
        values = resp[1:]
        list_of_dicts = [dict(zip(keys, item)) for item in values]
        return list_of_dicts

    def retrieve_documents(self, visibility_groups: List[str]) -> list[dict[Any, Any]]:
        """
        Retrieves documents matching the given 'visibility_groups' from the Neo4j database.
        :param visibility_groups: List of 'visibility_groups' to match.
        :return: List of dictionaries with retrieved document filenames and number of tokens
        :rtype: list[dict[Any, Any]]
        """
        neo4j_query = (
            "MATCH (n:Chunk) "
            "WHERE ANY(group IN n.visibility_groups WHERE group IN $groups) "
            "RETURN n.filename AS filename, "
            "n.s3_bucket AS s3_bucket, "
            "n.s3_path AS s3_path, "
            "n.upload_datetime AS upload_datetime, "
            "n.uploaded_by AS uploaded_by, "
            "sum(COALESCE(n.table_tokens, n.tokens)) AS totalTokens,"
            "n.og_uri AS og_uri"
        )
        resp = self.RunQueryTool.query_graph_db(
            neo4j_query, params={"groups": visibility_groups}
        )
        keys = resp[0]
        values = resp[1:]
        list_of_dicts = [dict(zip(keys, item)) for item in values]
        return list_of_dicts

    def get_private_docs(self, user_email: str) -> list[dict[Any, Any]]:
        """Return private docs."""
        neo4j_query = (
            "MATCH (n:Chunk) "
            "WHERE ANY(group IN n.visibility_groups WHERE group IN $groups) "
            "RETURN DISTINCT n.filename AS filename"
        )
        resp = self.RunQueryTool.query_graph_db(
            neo4j_query, params={"groups": [user_email]}
        )
        keys = resp[0]
        values = resp[1:]
        list_of_dicts = [dict(zip(keys, item)) for item in values]
        return list_of_dicts

    def check_duplicate_doc(self, s3_bucket: str, s3_path: str, filename: str) -> bool:
        """Check duplicate doc."""
        neo4j_query = (
            "MATCH (n:Chunk) "
            "WHERE n.s3_bucket = $s3_bucket AND n.s3_path = $s3_path AND n.filename = $filename "
            "RETURN COUNT(n) AS duplicate_count"
        )
        resp = self.RunQueryTool.query_graph_db(
            neo4j_query,
            params={"s3_bucket": s3_bucket, "s3_path": s3_path, "filename": filename},
        )
        if resp and len(resp) > 1:
            duplicate_count = resp[1][0]
            return duplicate_count > 0
        return False
