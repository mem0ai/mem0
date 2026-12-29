import json
import os
import pickle
import tempfile
import threading
from unittest.mock import Mock, patch

import faiss
import numpy as np
import pytest

from mem0.vector_stores.faiss import (
    FAISS,
    OutputData,
    SafeUnpickler,
    _safe_pickle_load,
    _validate_docstore_structure,
)


@pytest.fixture
def mock_faiss_index():
    index = Mock(spec=faiss.IndexFlatL2)
    index.d = 128  # Dimension of the vectors
    index.ntotal = 0  # Number of vectors in the index
    return index


@pytest.fixture
def faiss_instance(mock_faiss_index):
    with tempfile.TemporaryDirectory() as temp_dir:
        # Mock the faiss index creation
        with patch("faiss.IndexFlatL2", return_value=mock_faiss_index):
            # Mock the faiss.write_index function
            with patch("faiss.write_index"):
                # Create a FAISS instance with a temporary directory
                faiss_store = FAISS(
                    collection_name="test_collection",
                    path=os.path.join(temp_dir, "test_faiss"),
                    distance_strategy="euclidean",
                )
                # Set up the mock index
                faiss_store.index = mock_faiss_index
                yield faiss_store


def test_create_col(faiss_instance, mock_faiss_index):
    # Test creating a collection with euclidean distance
    with patch("faiss.IndexFlatL2", return_value=mock_faiss_index) as mock_index_flat_l2:
        with patch("faiss.write_index"):
            faiss_instance.create_col(name="new_collection")
            mock_index_flat_l2.assert_called_once_with(faiss_instance.embedding_model_dims)

    # Test creating a collection with inner product distance
    with patch("faiss.IndexFlatIP", return_value=mock_faiss_index) as mock_index_flat_ip:
        with patch("faiss.write_index"):
            faiss_instance.create_col(name="new_collection", distance="inner_product")
            mock_index_flat_ip.assert_called_once_with(faiss_instance.embedding_model_dims)


def test_insert(faiss_instance, mock_faiss_index):
    # Prepare test data
    vectors = [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    payloads = [{"name": "vector1"}, {"name": "vector2"}]
    ids = ["id1", "id2"]

    # Mock the numpy array conversion
    with patch("numpy.array", return_value=np.array(vectors, dtype=np.float32)) as mock_np_array:
        # Mock index.add
        mock_faiss_index.add.return_value = None

        # Call insert
        faiss_instance.insert(vectors=vectors, payloads=payloads, ids=ids)

        # Verify numpy.array was called
        mock_np_array.assert_called_once_with(vectors, dtype=np.float32)

        # Verify index.add was called
        mock_faiss_index.add.assert_called_once()

        # Verify docstore and index_to_id were updated
        assert faiss_instance.docstore["id1"] == {"name": "vector1"}
        assert faiss_instance.docstore["id2"] == {"name": "vector2"}
        assert faiss_instance.index_to_id[0] == "id1"
        assert faiss_instance.index_to_id[1] == "id2"


def test_search(faiss_instance, mock_faiss_index):
    # Prepare test data
    query_vector = [0.1, 0.2, 0.3]

    # Setup the docstore and index_to_id mapping
    faiss_instance.docstore = {"id1": {"name": "vector1"}, "id2": {"name": "vector2"}}
    faiss_instance.index_to_id = {0: "id1", 1: "id2"}

    # First, create the mock for the search return values
    search_scores = np.array([[0.9, 0.8]])
    search_indices = np.array([[0, 1]])
    mock_faiss_index.search.return_value = (search_scores, search_indices)

    # Then patch numpy.array only for the query vector conversion
    with patch("numpy.array") as mock_np_array:
        mock_np_array.return_value = np.array(query_vector, dtype=np.float32)

        # Then patch _parse_output to return the expected results
        expected_results = [
            OutputData(id="id1", score=0.9, payload={"name": "vector1"}),
            OutputData(id="id2", score=0.8, payload={"name": "vector2"}),
        ]

        with patch.object(faiss_instance, "_parse_output", return_value=expected_results):
            # Call search
            results = faiss_instance.search(query="test query", vectors=query_vector, top_k=2)

            # Verify numpy.array was called (but we don't check exact call arguments since it's complex)
            assert mock_np_array.called

            # Verify index.search was called
            mock_faiss_index.search.assert_called_once()

            # Verify results
            assert len(results) == 2
            assert results[0].id == "id1"
            assert results[0].score == 0.9
            assert results[0].payload == {"name": "vector1"}
            assert results[1].id == "id2"
            assert results[1].score == 0.8
            assert results[1].payload == {"name": "vector2"}


def test_search_with_filters():
    # Exercise public behavior with a real Euclidean index, not a mocked parser.
    with tempfile.TemporaryDirectory() as temp_dir:
        store = FAISS(
            collection_name="behavior",
            path=os.path.join(temp_dir, "behavior"),
            embedding_model_dims=2,
            distance_strategy="euclidean",
        )
        payloads = [
            {"scope": "other"},
            {"scope": "target", "nested": {"v": 1}},
            {"scope": "target", "nested": {"v": 2}},
            {"scope": "target"},
        ]
        store.insert([[0.0, 0.0], [1.0, 0.0], [2.0, 0.0], [3.0, 0.0]], payloads, ["o", "a", "b", "c"])

        rows = store.search(query="", vectors=[0.0, 0.0], top_k=2, filters={"scope": "target"})

        assert [row.id for row in rows] == ["a", "b"]
        assert [row.score for row in rows] == pytest.approx([0.5, 0.2])
        assert [row.payload for row in rows] == payloads[1:3]


def test_search_with_filters_overfetch_not_truncated(faiss_instance, mock_faiss_index):
    query_vector = [0.1, 0.2, 0.3]

    # Four stored vectors: the two nearest fail the filter, the next two pass it.
    faiss_instance.docstore = {
        "id1": {"name": "v1", "category": "B"},
        "id2": {"name": "v2", "category": "B"},
        "id3": {"name": "v3", "category": "A"},
        "id4": {"name": "v4", "category": "A"},
    }
    faiss_instance.index_to_id = {0: "id1", 1: "id2", 2: "id3", 3: "id4"}

    # With filters, search scans the full index (ntotal) rather than top_k * 2.
    mock_faiss_index.ntotal = 4
    search_scores = np.array([[0.9, 0.8, 0.7, 0.6]])
    search_indices = np.array([[0, 1, 2, 3]])
    mock_faiss_index.search.return_value = (search_scores, search_indices)

    results = faiss_instance.search(query="test query", vectors=query_vector, top_k=2, filters={"category": "A"})

    # Two matching vectors exist, so we must get top_k of them in score order.
    assert len(results) == 2
    assert [r.id for r in results] == ["id3", "id4"]


def test_delete(faiss_instance, mock_faiss_index):
    # Setup the docstore and index_to_id mapping
    faiss_instance.docstore = {"id1": {"name": "vector1"}, "id2": {"name": "vector2"}}
    faiss_instance.index_to_id = {0: "id1", 1: "id2"}

    # Mock reconstruct to return vectors for remaining entries
    mock_faiss_index.reconstruct.side_effect = lambda idx: np.array(
        [0.1, 0.2, 0.3] if idx == 0 else [0.4, 0.5, 0.6], dtype=np.float32
    )

    # Call delete
    faiss_instance.delete(vector_id="id1")

    # Verify the vector was removed from docstore
    assert "id1" not in faiss_instance.docstore
    assert "id2" in faiss_instance.docstore

    # Verify the FAISS index was rebuilt
    mock_faiss_index.reset.assert_called_once()
    mock_faiss_index.add.assert_called_once()

    # Verify index_to_id was remapped contiguously
    assert faiss_instance.index_to_id == {0: "id2"}


def test_update(faiss_instance, mock_faiss_index):
    # Setup the docstore and index_to_id mapping
    faiss_instance.docstore = {"id1": {"name": "vector1"}, "id2": {"name": "vector2"}}
    faiss_instance.index_to_id = {0: "id1", 1: "id2"}

    # Test updating payload only
    assert faiss_instance.update(vector_id="id1", payload={"name": "updated_vector1"}) is True
    assert faiss_instance.docstore["id1"] == {"name": "updated_vector1"}

    # Test updating vector
    # This requires mocking the delete and insert methods
    with patch.object(faiss_instance, "delete") as mock_delete:
        with patch.object(faiss_instance, "insert") as mock_insert:
            new_vector = [0.7, 0.8, 0.9]
            assert faiss_instance.update(vector_id="id2", vector=new_vector) is True

            # Verify delete and insert were called
            # Match the actual call signature (positional arg instead of keyword)
            mock_delete.assert_called_once_with("id2")
            mock_insert.assert_called_once()


def test_update_missing_id_returns_false_without_writing(faiss_instance):
    faiss_instance.docstore = {"id1": {"name": "vector1"}}
    with patch.object(faiss_instance, "delete") as mock_delete, patch.object(faiss_instance, "insert") as mock_insert:
        assert faiss_instance.update(vector_id="gone", vector=[0.1, 0.2], payload={"name": "x"}) is False
    mock_delete.assert_not_called()
    mock_insert.assert_not_called()
    assert "gone" not in faiss_instance.docstore


def test_update_cannot_recreate_a_vector_deleted_during_the_update(tmp_path):
    """A delete on another thread that lands after update() read the record must win;
    without the lock, update's delete+insert put the deleted record back."""
    store = FAISS(collection_name="race", path=str(tmp_path / "race"), embedding_model_dims=2)
    store.insert([[1.0, 0.0]], [{"data": "old"}], ["m1"])
    deleter = threading.Thread(target=store.delete, args=("m1",))

    class DeleteAfterRead(dict):
        def __getitem__(self, key):
            value = super().__getitem__(key)
            if deleter.ident is None:
                deleter.start()
                deleter.join(timeout=0.2)
            return value

    store.docstore = DeleteAfterRead(store.docstore)
    assert store.update("m1", vector=[0.0, 1.0], payload={"data": "new"}) is True
    deleter.join()
    assert store.get("m1") is None and store.index.ntotal == 0


def test_get(faiss_instance):
    # Setup the docstore
    faiss_instance.docstore = {"id1": {"name": "vector1"}, "id2": {"name": "vector2"}}

    # Test getting an existing vector
    result = faiss_instance.get(vector_id="id1")
    assert result.id == "id1"
    assert result.payload == {"name": "vector1"}
    assert result.score is None

    # Test getting a non-existent vector
    result = faiss_instance.get(vector_id="id3")
    assert result is None


def test_list(faiss_instance):
    # Setup the docstore
    faiss_instance.docstore = {
        "id1": {"name": "vector1", "category": "A"},
        "id2": {"name": "vector2", "category": "B"},
        "id3": {"name": "vector3", "category": "A"},
    }

    # Test listing all vectors
    results = faiss_instance.list()
    # Fix the expected result - the list method returns a list of lists
    assert len(results[0]) == 3

    # Test listing with a limit
    results = faiss_instance.list(top_k=2)
    assert len(results[0]) == 2

    # Test listing with filters
    results = faiss_instance.list(filters={"category": "A"})
    assert len(results[0]) == 2
    for result in results[0]:
        assert result.payload["category"] == "A"


def test_list_uninitialized_index_returns_nested_list(faiss_instance):
    # Regression for the List[List[OutputData]] contract: callers (e.g.
    # Memory.delete_all) do `vector_store.list(filters=...)[0]`, so an
    # uninitialized index must return [[]] (one level deep) and NOT a bare
    # [], which would make result[0] raise IndexError on an empty store.
    faiss_instance.index = None

    results = faiss_instance.list()

    assert results == [[]]
    # The contract callers rely on: result[0] is the (empty) memory list.
    assert results[0] == []


def test_col_info(faiss_instance, mock_faiss_index):
    # Mock index attributes
    mock_faiss_index.ntotal = 5
    mock_faiss_index.d = 128

    # Get collection info
    info = faiss_instance.col_info()

    # Verify the returned info
    assert info["name"] == "test_collection"
    assert info["count"] == 5
    assert info["dimension"] == 128
    assert info["distance"] == "euclidean"


def test_delete_col(faiss_instance):
    # Mock the os.remove function
    with patch("os.remove") as mock_remove:
        with patch("os.path.exists", return_value=True):
            # Call delete_col
            faiss_instance.delete_col()

            # Verify os.remove was called for index, json docstore, and legacy pkl files
            assert mock_remove.call_count == 3

            # Verify the internal state was reset
            assert faiss_instance.index is None
            assert faiss_instance.docstore == {}
            assert faiss_instance.index_to_id == {}


def test_normalize_L2(faiss_instance, mock_faiss_index):
    # Setup a FAISS instance with normalize_L2=True
    faiss_instance.normalize_L2 = True

    # Prepare test data
    vectors = [[0.1, 0.2, 0.3]]

    # Mock numpy array conversion
    # Mock numpy array conversion
    with patch("numpy.array", return_value=np.array(vectors, dtype=np.float32)):
        # Mock faiss.normalize_L2
        with patch("faiss.normalize_L2") as mock_normalize:
            # Call insert
            faiss_instance.insert(vectors=vectors, ids=["id1"])

            # Verify faiss.normalize_L2 was called
            mock_normalize.assert_called_once()


# =============================================================================
# Security Tests for Pickle Deserialization Vulnerability Fix
# =============================================================================


class TestSafeUnpickler:
    """Tests for the SafeUnpickler class that prevents arbitrary code execution."""

    def test_safe_unpickler_allows_basic_types(self):
        """SafeUnpickler should allow basic Python types."""
        # Create a legitimate pickle with basic types
        data = (
            {"key1": "value1", "key2": {"nested": "dict"}},
            {0: "id1", 1: "id2"},
        )
        pickled = pickle.dumps(data)

        # Should load successfully
        import io

        result = SafeUnpickler(io.BytesIO(pickled)).load()
        assert result == data

    def test_safe_unpickler_blocks_os_system(self):
        """SafeUnpickler should block os.system execution attempts."""
        # Generate the malicious payload dynamically to ensure correct format
        import io

        class Evil:
            def __reduce__(self):
                return (os.system, ("echo pwned",))

        malicious_payload = pickle.dumps(Evil())

        with pytest.raises(pickle.UnpicklingError) as exc_info:
            SafeUnpickler(io.BytesIO(malicious_payload)).load()

        assert "Unsafe pickle" in str(exc_info.value)
        assert "posix.system" in str(exc_info.value)

    def test_safe_unpickler_blocks_subprocess(self):
        """SafeUnpickler should block subprocess execution attempts."""
        import subprocess

        # Create a malicious pickle that tries to use subprocess
        class MaliciousSubprocess:
            def __reduce__(self):
                return (subprocess.call, (["echo", "pwned"],))

        malicious_payload = pickle.dumps(MaliciousSubprocess())

        import io

        with pytest.raises(pickle.UnpicklingError) as exc_info:
            SafeUnpickler(io.BytesIO(malicious_payload)).load()

        assert "Unsafe pickle" in str(exc_info.value)

    def test_safe_unpickler_blocks_eval(self):
        """SafeUnpickler should block eval/exec attempts."""

        # Create a malicious pickle that tries to use eval
        class MaliciousEval:
            def __reduce__(self):
                return (eval, ("__import__('os').system('touch pwned')",))

        malicious_payload = pickle.dumps(MaliciousEval())

        import io

        with pytest.raises(pickle.UnpicklingError) as exc_info:
            SafeUnpickler(io.BytesIO(malicious_payload)).load()

        assert "Unsafe pickle" in str(exc_info.value)

    def test_safe_unpickler_blocks_arbitrary_modules(self):
        """SafeUnpickler should block imports from arbitrary modules."""

        # Create a pickle that tries to load a class from a non-builtins module
        class ArbitraryClass:
            def __reduce__(self):
                return (type, ("Evil", (), {}))

        malicious_payload = pickle.dumps(ArbitraryClass())

        import io

        # This should either work (type is a builtin) or fail safely
        # The key is it shouldn't execute arbitrary code
        try:
            result = SafeUnpickler(io.BytesIO(malicious_payload)).load()
            # If it loads, verify it's just a benign type object
            assert isinstance(result, type)
        except pickle.UnpicklingError:
            # This is also acceptable - blocking unknown patterns
            pass


class TestSafePickleLoad:
    """Tests for the _safe_pickle_load function."""

    def test_safe_pickle_load_with_valid_file(self):
        """_safe_pickle_load should load valid pickle files."""
        with tempfile.NamedTemporaryFile(mode="wb", suffix=".pkl", delete=False) as f:
            data = ({"id1": {"data": "test"}}, {0: "id1"})
            pickle.dump(data, f)
            temp_path = f.name

        try:
            result = _safe_pickle_load(temp_path)
            assert result == data
        finally:
            os.unlink(temp_path)

    def test_safe_pickle_load_blocks_malicious_file(self):
        """_safe_pickle_load should block malicious pickle files."""

        # Generate the malicious payload dynamically
        class Evil:
            def __reduce__(self):
                return (os.system, ("echo pwned",))

        malicious_payload = pickle.dumps(Evil())

        with tempfile.NamedTemporaryFile(mode="wb", suffix=".pkl", delete=False) as f:
            f.write(malicious_payload)
            temp_path = f.name

        try:
            with pytest.raises(pickle.UnpicklingError) as exc_info:
                _safe_pickle_load(temp_path)
            assert "Unsafe pickle" in str(exc_info.value)
        finally:
            os.unlink(temp_path)


class TestValidateDocstoreStructure:
    """Tests for the _validate_docstore_structure function."""

    def test_valid_structure(self):
        """Should accept valid docstore structure."""
        data = ({"id1": {"data": "test"}}, {0: "id1"})
        docstore, index_to_id = _validate_docstore_structure(data)
        assert docstore == {"id1": {"data": "test"}}
        assert index_to_id == {0: "id1"}

    def test_invalid_tuple_length(self):
        """Should reject tuples with wrong length."""
        with pytest.raises(ValueError, match="expected tuple"):
            _validate_docstore_structure(({}, {}, {}))

    def test_invalid_docstore_type(self):
        """Should reject non-dict docstore."""
        with pytest.raises(ValueError, match="docstore must be a dict"):
            _validate_docstore_structure(("not a dict", {}))

    def test_invalid_index_to_id_type(self):
        """Should reject non-dict index_to_id."""
        with pytest.raises(ValueError, match="index_to_id must be a dict"):
            _validate_docstore_structure(({}, "not a dict"))

    def test_invalid_docstore_key_type(self):
        """Should reject non-string docstore keys."""
        with pytest.raises(ValueError, match="Invalid docstore key type"):
            _validate_docstore_structure(({123: {"data": "test"}}, {0: "id1"}))

    def test_invalid_index_to_id_key_type(self):
        """Should reject non-int index_to_id keys."""
        with pytest.raises(ValueError, match="Invalid index_to_id key type"):
            _validate_docstore_structure(({"id1": {"data": "test"}}, {"0": "id1"}))


class TestFAISSSecurityIntegration:
    """Integration tests for FAISS security fixes."""

    def test_faiss_saves_as_json(self):
        """FAISS should save docstore as JSON, not pickle."""
        with tempfile.TemporaryDirectory() as temp_dir:
            mock_index = Mock()
            mock_index.d = 128
            mock_index.ntotal = 0

            with patch("mem0.vector_stores.faiss.faiss.IndexFlatL2", return_value=mock_index):
                with patch("mem0.vector_stores.faiss.faiss.write_index"):
                    faiss_store = FAISS(
                        collection_name="test_security",
                        path=os.path.join(temp_dir, "test_faiss"),
                        distance_strategy="euclidean",
                    )
                    faiss_store.index = mock_index

                    # Insert some data
                    faiss_store.docstore = {"id1": {"data": "test"}}
                    faiss_store.index_to_id = {0: "id1"}
                    faiss_store._save()

                    # Verify JSON file was created
                    json_path = os.path.join(temp_dir, "test_faiss", "test_security.json")
                    pkl_path = os.path.join(temp_dir, "test_faiss", "test_security.pkl")

                    assert os.path.exists(json_path), "JSON docstore file should be created"
                    assert not os.path.exists(pkl_path), "Pickle file should NOT be created"

                    # Verify JSON content
                    with open(json_path, "r") as f:
                        data = json.load(f)
                    assert data["docstore"] == {"id1": {"data": "test"}}
                    assert data["index_to_id"] == {"0": "id1"}

    def test_faiss_loads_json_preferentially(self):
        """FAISS should prefer JSON over pickle when both exist."""
        with tempfile.TemporaryDirectory() as temp_dir:
            faiss_path = os.path.join(temp_dir, "test_faiss")
            os.makedirs(faiss_path)

            # Create both JSON and pickle files with different data
            json_data = {"docstore": {"id1": {"source": "json"}}, "index_to_id": {"0": "id1"}}
            pkl_data = ({"id1": {"source": "pickle"}}, {0: "id1"})

            with open(os.path.join(faiss_path, "test_pref.json"), "w") as f:
                json.dump(json_data, f)

            with open(os.path.join(faiss_path, "test_pref.pkl"), "wb") as f:
                pickle.dump(pkl_data, f)

            mock_index = Mock()
            mock_index.d = 128
            mock_index.ntotal = 1

            with patch("mem0.vector_stores.faiss.faiss.read_index", return_value=mock_index):
                with patch("mem0.vector_stores.faiss.faiss.write_index"):
                    faiss_store = FAISS.__new__(FAISS)
                    faiss_store.collection_name = "test_pref"
                    faiss_store.path = faiss_path
                    faiss_store.index = None
                    faiss_store.docstore = {}
                    faiss_store.index_to_id = {}

                    faiss_store._load(
                        os.path.join(faiss_path, "test_pref.faiss"),
                        os.path.join(faiss_path, "test_pref.pkl"),
                    )

                    # Should have loaded from JSON, not pickle
                    assert faiss_store.docstore == {"id1": {"source": "json"}}

    def test_faiss_blocks_malicious_pickle_on_load(self):
        """FAISS should block loading of malicious pickle files."""
        with tempfile.TemporaryDirectory() as temp_dir:
            faiss_path = os.path.join(temp_dir, "test_faiss")
            os.makedirs(faiss_path)

            # Create a malicious pickle file (RCE payload)
            class Evil:
                def __reduce__(self):
                    return (os.system, (f"touch {temp_dir}/pwned",))

            malicious_payload = pickle.dumps(Evil())

            with open(os.path.join(faiss_path, "malicious.pkl"), "wb") as f:
                f.write(malicious_payload)

            mock_index = Mock()
            mock_index.ntotal = 1

            with patch("mem0.vector_stores.faiss.faiss.read_index", return_value=mock_index):
                faiss_store = FAISS.__new__(FAISS)
                faiss_store.collection_name = "malicious"
                faiss_store.path = faiss_path
                faiss_store.index = None
                faiss_store.docstore = {}
                faiss_store.index_to_id = {}

                # Should raise an error, not execute the malicious payload
                with pytest.raises(ValueError) as exc_info:
                    faiss_store._load(
                        os.path.join(faiss_path, "malicious.faiss"),
                        os.path.join(faiss_path, "malicious.pkl"),
                    )

                assert "malicious pickle" in str(exc_info.value).lower() or "unsafe" in str(exc_info.value).lower()

                # Verify the malicious command was NOT executed
                pwned_file = os.path.join(temp_dir, "pwned")
                assert not os.path.exists(pwned_file), "Malicious payload should NOT have been executed!"

    def test_faiss_migrates_legacy_pickle_to_json(self):
        """FAISS should auto-migrate valid pickle files to JSON format."""
        with tempfile.TemporaryDirectory() as temp_dir:
            faiss_path = os.path.join(temp_dir, "test_faiss")
            os.makedirs(faiss_path)

            # Create a legitimate legacy pickle file
            pkl_data = ({"id1": {"data": "legacy"}}, {0: "id1"})
            with open(os.path.join(faiss_path, "legacy.pkl"), "wb") as f:
                pickle.dump(pkl_data, f)

            mock_index = Mock()
            mock_index.d = 128
            mock_index.ntotal = 1

            with patch("mem0.vector_stores.faiss.faiss.read_index", return_value=mock_index):
                with patch("mem0.vector_stores.faiss.faiss.write_index"):
                    faiss_store = FAISS.__new__(FAISS)
                    faiss_store.collection_name = "legacy"
                    faiss_store.path = faiss_path
                    faiss_store.index = None
                    faiss_store.docstore = {}
                    faiss_store.index_to_id = {}

                    faiss_store._load(
                        os.path.join(faiss_path, "legacy.faiss"),
                        os.path.join(faiss_path, "legacy.pkl"),
                    )

                    # Data should be loaded correctly
                    assert faiss_store.docstore == {"id1": {"data": "legacy"}}
                    assert faiss_store.index_to_id == {0: "id1"}

                    # JSON file should now exist (auto-migrated)
                    json_path = os.path.join(faiss_path, "legacy.json")
                    assert os.path.exists(json_path), "JSON file should be created during migration"

    def test_delete_col_removes_json_and_pkl(self):
        """delete_col should remove both JSON and legacy pickle files."""
        with tempfile.TemporaryDirectory() as temp_dir:
            faiss_path = os.path.join(temp_dir, "test_faiss")
            os.makedirs(faiss_path)

            # Create both file types
            json_path = os.path.join(faiss_path, "test_del.json")
            pkl_path = os.path.join(faiss_path, "test_del.pkl")
            faiss_index_path = os.path.join(faiss_path, "test_del.faiss")

            with open(json_path, "w") as f:
                json.dump({"docstore": {}, "index_to_id": {}}, f)
            with open(pkl_path, "wb") as f:
                pickle.dump(({}, {}), f)
            with open(faiss_index_path, "w") as f:
                f.write("dummy")

            with patch("faiss.IndexFlatL2"):
                faiss_store = FAISS.__new__(FAISS)
                faiss_store.collection_name = "test_del"
                faiss_store.path = faiss_path
                faiss_store.index = Mock()
                faiss_store.docstore = {}
                faiss_store.index_to_id = {}

                faiss_store.delete_col()

                # Both files should be deleted
                assert not os.path.exists(json_path), "JSON file should be deleted"
                assert not os.path.exists(pkl_path), "PKL file should be deleted"
                assert not os.path.exists(faiss_index_path), "FAISS index should be deleted"


class TestCosineNormalization:
    """Cosine distance must rank by angle, not raw inner-product magnitude.

    Regression test for the bug where cosine used an IndexFlatIP index but never
    L2-normalized vectors, so results were ranked by inner product instead of
    cosine similarity.
    """

    def test_cosine_ranks_by_angle_not_magnitude(self):
        # Query is perfectly aligned with A (cosine 1.0) but A has a small
        # magnitude, so its inner product (0.1) is lower than B's (0.5).
        # Under correct cosine ranking, A must come first regardless.
        with tempfile.TemporaryDirectory() as temp_dir:
            store = FAISS(
                collection_name="cosine_col",
                path=os.path.join(temp_dir, "cosine"),
                distance_strategy="cosine",
                embedding_model_dims=2,
            )
            store.insert(
                vectors=[[0.1, 0.0], [0.5, 0.5]],
                payloads=[{"name": "A"}, {"name": "B"}],
                ids=["A", "B"],
            )

            results = store.search(query="", vectors=[1.0, 0.0], top_k=2)

            assert [r.id for r in results] == ["A", "B"]
            # Scores are true cosine similarities, not raw inner products.
            assert results[0].score == pytest.approx(1.0, abs=1e-5)
            assert results[1].score == pytest.approx(0.70710677, abs=1e-5)

    def test_cosine_normalizes_on_insert_and_search(self):
        # A non-unit query that points the same direction as a stored vector
        # should score ~1.0 once both sides are normalized.
        with tempfile.TemporaryDirectory() as temp_dir:
            store = FAISS(
                collection_name="cosine_col2",
                path=os.path.join(temp_dir, "cosine2"),
                distance_strategy="cosine",
                embedding_model_dims=3,
            )
            store.insert(vectors=[[3.0, 0.0, 0.0]], payloads=[{"name": "x"}], ids=["x"])

            results = store.search(query="", vectors=[7.0, 0.0, 0.0], top_k=1)

            assert results[0].id == "x"
            assert results[0].score == pytest.approx(1.0, abs=1e-5)


class TestFilteredSearchLazyMaterialization:
    """Regression tests for full-index filtered recall and lazy materialization."""

    def _make_store(self, temp_dir: str, name: str, strategy: str = "euclidean", dims: int = 2) -> FAISS:
        return FAISS(
            collection_name=name,
            path=os.path.join(temp_dir, name),
            distance_strategy=strategy,
            embedding_model_dims=dims,
        )

    def test_recall_beyond_previous_two_top_k_cutoff(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = self._make_store(temp_dir, "recall_beyond_cutoff")
            # 15 "bob" vectors rank before all 5 "alice" vectors (past old 2 * top_k = 10).
            store.insert(
                vectors=[[0.01 * (i + 1), 0.0] for i in range(15)],
                payloads=[{"user_id": "bob", "i": i} for i in range(15)],
                ids=[f"bob-{i}" for i in range(15)],
            )
            store.insert(
                vectors=[[10.0 + i, 0.0] for i in range(5)],
                payloads=[{"user_id": "alice", "i": i} for i in range(5)],
                ids=[f"alice-{i}" for i in range(5)],
            )

            results = store.search(query="", vectors=[0.0, 0.0], top_k=5, filters={"user_id": "alice"})

            assert [r.id for r in results] == [f"alice-{i}" for i in range(5)]
            assert all(r.payload["user_id"] == "alice" for r in results)

    def test_insufficient_matches_and_empty_results(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = self._make_store(temp_dir, "insufficient_and_empty")
            store.insert(
                vectors=[[1.0, 0.0], [2.0, 0.0], [3.0, 0.0]],
                payloads=[{"user_id": "bob"}, {"user_id": "alice"}, {"user_id": "alice"}],
                ids=["b0", "a0", "a1"],
            )

            partial = store.search(query="", vectors=[0.0, 0.0], top_k=5, filters={"user_id": "alice"})
            assert [r.id for r in partial] == ["a0", "a1"]

            none_match = store.search(query="", vectors=[0.0, 0.0], top_k=5, filters={"user_id": "charlie"})
            assert none_match == []

            zero_k = store.search(query="", vectors=[0.0, 0.0], top_k=0, filters={"user_id": "alice"})
            assert zero_k == []

            neg_k = store.search(query="", vectors=[0.0, 0.0], top_k=-1, filters={"user_id": "alice"})
            assert neg_k == []

    def test_empty_index_with_filters_returns_empty(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = self._make_store(temp_dir, "empty_index")
            assert store.search(query="", vectors=[0.0, 0.0], top_k=3, filters={"user_id": "alice"}) == []
            assert store.search(query="", vectors=[0.0, 0.0], top_k=0, filters={"user_id": "alice"}) == []
            assert store.search(query="", vectors=[0.0, 0.0], top_k=-1, filters={"user_id": "alice"}) == []

    @pytest.mark.parametrize(
        "strategy,vectors,query,expected_ids,expected_scores",
        [
            ("euclidean", [[0.1, 0.0], [1.0, 0.0], [2.0, 0.0]], [0.0, 0.0], ["t1", "t2"], [0.5, 0.2]),
            ("cosine", [[0.1, 0.0], [0.2, 0.0], [0.5, 0.5]], [1.0, 0.0], ["t1", "t2"], [1.0, 0.70710677]),
            ("inner_product", [[5.0, 0.0], [0.2, 0.0], [0.8, 0.0]], [1.0, 0.0], ["t2", "t1"], [0.8, 0.2]),
        ],
    )
    def test_supported_distance_strategies(self, strategy, vectors, query, expected_ids, expected_scores):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = self._make_store(temp_dir, f"strat_{strategy}", strategy=strategy)
            store.insert(
                vectors=vectors,
                payloads=[{"user_id": "other"}, {"user_id": "target"}, {"user_id": "target"}],
                ids=["o0", "t1", "t2"],
            )

            results = store.search(query="", vectors=query, top_k=2, filters={"user_id": "target"})

            assert [r.id for r in results] == expected_ids
            assert [r.score for r in results] == pytest.approx(expected_scores, abs=1e-5)

    def test_payload_shallow_copy_and_empty_payload_semantics(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = self._make_store(temp_dir, "payload_semantics")
            store.insert(
                vectors=[[1.0, 0.0], [2.0, 0.0]],
                payloads=[{"user_id": "target", "tag": "orig"}, {}],
                ids=["t0", "empty"],
            )

            results = store.search(query="", vectors=[0.0, 0.0], top_k=2, filters={"user_id": "target"})

            # Inherited _apply_filters returns True for empty payloads.
            assert [r.id for r in results] == ["t0", "empty"]
            # Top-level mutation on returned payload must not mutate docstore.
            results[0].payload["tag"] = "mutated"
            assert store.docstore["t0"]["tag"] == "orig"

    def test_unfiltered_search_keeps_top_k_fetch_and_ranking(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = self._make_store(temp_dir, "unfiltered_control")
            store.insert(
                vectors=[[1.0, 0.0], [2.0, 0.0], [3.0, 0.0]],
                payloads=[{"user_id": "a"}, {"user_id": "b"}, {"user_id": "c"}],
                ids=["id0", "id1", "id2"],
            )

            with patch.object(store.index, "search", wraps=store.index.search) as spy_search:
                results = store.search(query="", vectors=[0.0, 0.0], top_k=2)

            assert spy_search.call_args.args[1] == 2
            assert [r.id for r in results] == ["id0", "id1"]

    def test_filtered_search_only_materializes_accepted_results(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = self._make_store(temp_dir, "lazy_materialization")
            vectors = [[0.01 * (i + 1), 0.0] for i in range(10)] + [[5.0, 0.0], [6.0, 0.0], [7.0, 0.0]]
            payloads = [{"user_id": "other"} for _ in range(10)] + [
                {"user_id": "target", "n": 1},
                {"user_id": "target", "n": 2},
                {"user_id": "target", "n": 3},
            ]
            ids = [f"o-{i}" for i in range(10)] + ["t-1", "t-2", "t-3"]
            store.insert(vectors=vectors, payloads=payloads, ids=ids)

            constructed = []
            real_output_data = OutputData

            def counting_output_data(*args, **kwargs):
                obj = real_output_data(*args, **kwargs)
                constructed.append(obj.id)
                return obj

            with patch("mem0.vector_stores.faiss.OutputData", side_effect=counting_output_data):
                results = store.search(query="", vectors=[0.0, 0.0], top_k=2, filters={"user_id": "target"})

            assert [r.id for r in results] == ["t-1", "t-2"]
            # Stops at top_k=2 without constructing objects for the 10 rejected or trailing match.
            assert constructed == ["t-1", "t-2"]
