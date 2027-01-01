import pytest
from pydantic import ValidationError

from mem0.configs.vector_stores.pgvector import PGVectorConfig

COMPLETE = {"user": "u", "password": "p", "host": "h", "port": 5432}


@pytest.mark.parametrize("missing", ["user", "password", "host", "port"])
def test_partial_connection_params_are_rejected(missing):
    values = {key: value for key, value in COMPLETE.items() if key != missing}
    with pytest.raises(ValidationError, match="must be provided"):
        PGVectorConfig(**values)


def test_complete_connection_params_are_accepted():
    config = PGVectorConfig(**COMPLETE)
    assert (config.user, config.host, config.port) == ("u", "h", 5432)


def test_connection_string_bypasses_individual_params():
    config = PGVectorConfig(connection_string="postgresql://u:p@h:5432/db")
    assert config.connection_string == "postgresql://u:p@h:5432/db"
