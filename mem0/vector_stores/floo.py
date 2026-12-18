import logging
from typing import Optional

from mem0.vector_stores.pgvector import PGVector

logger = logging.getLogger(__name__)


class Floo(PGVector):
    """Mem0 vector store backed by Floo managed Postgres.

    Floo (https://getfloo.com) is a platform agents plug into to build and
    run production web apps: hosting, managed Postgres, auth, scheduled
    jobs and storage, managed through its MCP server and API. Its Postgres
    databases are ordinary Postgres with the pgvector extension available,
    so this store reuses the PGVector implementation unchanged and only
    adds Floo connection defaults: TLS required by default and HNSW on.

    Get the connection string from your Floo app's Postgres settings (or
    via the Floo MCP server / API) and pass it as ``connection_string``,
    or pass the individual ``host`` / ``port`` / ``dbname`` / ``user`` /
    ``password`` fields instead.
    """

    def __init__(
        self,
        connection_string: Optional[str] = None,
        collection_name: str = "mem0",
        embedding_model_dims: int = 1536,
        dbname: str = "postgres",
        user: Optional[str] = None,
        password: Optional[str] = None,
        host: Optional[str] = None,
        port: int = 5432,
        diskann: bool = False,
        hnsw: bool = True,
        minconn: int = 1,
        maxconn: int = 5,
        sslmode: Optional[str] = "require",
        connection_pool=None,
    ):
        super().__init__(
            dbname=dbname,
            collection_name=collection_name,
            embedding_model_dims=embedding_model_dims,
            user=user,
            password=password,
            host=host,
            port=port,
            diskann=diskann,
            hnsw=hnsw,
            minconn=minconn,
            maxconn=maxconn,
            sslmode=sslmode,
            connection_string=connection_string,
            connection_pool=connection_pool,
        )
        logger.info(f"Floo vector store ready: collection={collection_name}")
