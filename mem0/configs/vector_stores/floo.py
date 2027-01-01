from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FlooConfig(BaseModel):
    """Config for Floo managed Postgres used as a Mem0 vector store.

    Floo (https://getfloo.com) runs production web apps with managed
    Postgres. Pass the Postgres connection string Floo issues for your
    app (``connection_string``), or the individual connection fields.
    """

    connection_string: Optional[str] = Field(
        None, description="Floo Postgres connection string (overrides individual connection parameters)"
    )
    collection_name: str = Field("mem0", description="Default name for the collection")
    embedding_model_dims: Optional[int] = Field(1536, description="Dimensions of the embedding model")
    dbname: str = Field("postgres", description="Default name for the database")
    user: Optional[str] = Field(None, description="Database user")
    password: Optional[str] = Field(None, description="Database password")
    host: Optional[str] = Field(None, description="Database host")
    port: Optional[int] = Field(5432, description="Database port")
    diskann: Optional[bool] = Field(False, description="Use diskann for approximate nearest neighbors search")
    hnsw: Optional[bool] = Field(True, description="Use hnsw for faster search")
    minconn: Optional[int] = Field(1, description="Minimum number of connections in the pool")
    maxconn: Optional[int] = Field(5, description="Maximum number of connections in the pool")
    sslmode: Optional[str] = Field(
        "require", description="SSL mode for the Postgres connection; Floo managed Postgres requires TLS by default"
    )
    connection_pool: Optional[Any] = Field(
        None, description="psycopg connection pool object (overrides connection string and individual parameters)"
    )

    @model_validator(mode="before")
    @classmethod
    def check_auth_and_connection(cls, values):
        if not isinstance(values, dict):
            return values
        if values.get("connection_pool") is not None or values.get("connection_string") is not None:
            return values
        user, password = values.get("user"), values.get("password")
        host, port = values.get("host"), values.get("port")
        if not user or not password:
            raise ValueError(
                "A Floo 'connection_string' must be provided, or both 'user' and 'password' "
                "when not using connection_string."
            )
        if not host or not port:
            raise ValueError("Both 'host' and 'port' must be provided when not using connection_string.")
        return values

    @model_validator(mode="before")
    @classmethod
    def validate_extra_fields(cls, values: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(values, dict):
            return values
        allowed_fields = set(cls.model_fields.keys())
        extra_fields = set(values.keys()) - allowed_fields
        if extra_fields:
            raise ValueError(
                f"Extra fields not allowed: {', '.join(extra_fields)}. "
                f"Please input only the following fields: {', '.join(allowed_fields)}"
            )
        return values

    model_config = ConfigDict(arbitrary_types_allowed=True)
