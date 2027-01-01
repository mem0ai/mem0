import pytest

from mem0.utils.gcp_auth import GCPAuthenticator


class TestCredentialsPath:
    def test_missing_credentials_path_raises_file_not_found_error(self, tmp_path):
        missing_path = tmp_path / "does-not-exist.json"

        with pytest.raises(FileNotFoundError, match="does not exist"):
            GCPAuthenticator.get_credentials(credentials_path=str(missing_path))

    def test_credentials_path_pointing_to_directory_raises_value_error(self, tmp_path):
        directory = tmp_path / "credentials"
        directory.mkdir()

        with pytest.raises(ValueError, match="not a regular file"):
            GCPAuthenticator.get_credentials(credentials_path=str(directory))
