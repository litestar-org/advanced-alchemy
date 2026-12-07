"""Obstore-backed storage backend for file objects."""

import datetime as dt
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Optional, Union, cast

from advanced_alchemy.exceptions import MissingDependencyError
from advanced_alchemy.types.file_object._utils import get_mtime_equivalent, get_or_generate_etag
from advanced_alchemy.types.file_object.base import (
    AsyncDataLike,
    DataLike,
    PathLike,
    StorageBackend,
)
from advanced_alchemy.utils.serialization import encode_json

if TYPE_CHECKING:
    from collections.abc import Sequence

    from advanced_alchemy.types.file_object.file import FileObject

try:
    from obstore import sign as obstore_sign
    from obstore import sign_async as obstore_sign_async
    from obstore.store import (
        AzureStore,
        GCSStore,
        HTTPStore,
        LocalStore,
        MemoryStore,
        ObjectStore,
        S3Store,
        from_url,  # pyright: ignore[reportUnknownVariableType]
    )

except ImportError as e:
    raise MissingDependencyError(package="obstore") from e

_SignCapableStore = Union[AzureStore, GCSStore, S3Store]


def schema_from_type(obj: Any) -> str:  # noqa: PLR0911
    """Extract the schema from an object.

    Args:
        obj: Object to parse

    Returns:
        The schema extracted from the object
    """
    if isinstance(obj, S3Store):
        return "s3"
    if isinstance(obj, AzureStore):
        return "azure"
    if isinstance(obj, GCSStore):
        return "gcs"
    if isinstance(obj, LocalStore):
        return "file"
    if isinstance(obj, HTTPStore):
        return "http"
    if isinstance(obj, MemoryStore):
        return "memory"
    return "file"


def _serialize_metadata_for_attributes(metadata: "dict[str, Any]") -> "dict[str, str]":
    """Serialize metadata values to strings for obstore attributes.

    Obstore attributes must be strings. Non-string values (lists, dicts, etc.)
    are serialized using the project's ``encode_json`` to avoid TypeError when
    passed to obstore's ``put()``.

    Args:
        metadata: The metadata dict from a FileObject.

    Returns:
        A dict with all values as strings.
    """
    result: dict[str, str] = {}
    for key, value in metadata.items():
        if isinstance(value, str):
            result[key] = value
        else:
            result[key] = encode_json(value)
    return result


class ObstoreBackend(StorageBackend):
    """Obstore-backed storage backend implementing both sync and async operations."""

    driver = "obstore"

    def __init__(self, key: str, fs: "Union[ObjectStore, str]", **kwargs: "Any") -> None:
        """Initialize ObstoreBackend.

        Args:
            fs: The ObjectStore instance from the obstore package
            key: The key for the storage backend
            kwargs: Additional keyword arguments to pass to the ObjectStore constructor
        """
        self.fs: ObjectStore = from_url(fs, **kwargs) if isinstance(fs, str) else fs
        self.protocol: str = schema_from_type(self.fs)
        self.key = key
        self.options = kwargs

    def get_content(self, path: "PathLike", *, options: "Optional[dict[str, Any]]" = None) -> bytes:
        """Return the bytes stored at the specified location.

        Args:
            path: Path to retrieve
            options: Optional backend-specific options
        """
        options = options or {}
        supported_options = {
            k: v for k, v in options.items() if k in {"use_multipart", "chunk_size", "max_concurrency"}
        }
        obj = self.fs.get(self._to_path(path), **supported_options)
        return obj.bytes().to_bytes()

    async def get_content_async(self, path: "PathLike", *, options: "Optional[dict[str, Any]]" = None) -> bytes:
        """Return the bytes stored at the specified location asynchronously.

        Args:
            path: Path to retrieve
            options: Optional backend-specific options
        """
        options = options or {}
        supported_options = {
            k: v for k, v in options.items() if k in {"use_multipart", "chunk_size", "max_concurrency"}
        }
        obj = await self.fs.get_async(self._to_path(path), **supported_options)
        return (await obj.bytes_async()).to_bytes()

    def save_object(
        self,
        file_object: "FileObject",
        data: "DataLike",
        *,
        use_multipart: "Optional[bool]" = None,
        chunk_size: int = 5 * 1024 * 1024,
        max_concurrency: int = 12,
    ) -> "FileObject":
        """Save data to the specified path using info from FileObject.

        Args:
            file_object: FileObject instance with metadata (path, content_type, etc.).
            data: The data to save.
            use_multipart: Whether to use multipart upload.
            chunk_size: Size of each chunk in bytes.
            max_concurrency: Maximum number of concurrent uploads.

        Returns:
            A FileObject object representing the saved file, potentially updated.

        """
        from obstore.store import LocalStore

        # Prepare attributes with content_type and custom metadata
        attributes: dict[str, Any] = {}
        if file_object.content_type:
            attributes["Content-Type"] = file_object.content_type

        # Add any custom metadata from file_object.metadata
        # Obstore attributes must be strings, so serialize non-string values to JSON
        if file_object.metadata:
            attributes.update(_serialize_metadata_for_attributes(file_object.metadata))

        # LocalStore doesn't support attributes parameter - skip it for local filesystem
        put_params: dict[str, Any] = {
            "use_multipart": use_multipart,
            "chunk_size": chunk_size,
            "max_concurrency": max_concurrency,
        }
        if not isinstance(self.fs, LocalStore):
            put_params["attributes"] = attributes or None

        _ = self.fs.put(file_object.path, data, **put_params)
        info = self.fs.head(file_object.path)
        file_object.size = info.get("size", file_object.size)
        file_object.last_modified = get_mtime_equivalent(info) or dt.datetime.now(tz=dt.timezone.utc).timestamp()
        file_object.etag = get_or_generate_etag(file_object, info, file_object.last_modified)
        raw_meta = info.get("metadata")
        backend_meta: dict[str, Any] = cast("dict[str, Any]", raw_meta) if isinstance(raw_meta, dict) else {}
        if backend_meta and backend_meta != file_object.metadata:
            file_object.update_metadata(backend_meta)

        return file_object

    async def save_object_async(
        self,
        file_object: "FileObject",
        data: "AsyncDataLike",
        *,
        use_multipart: "Optional[bool]" = None,
        chunk_size: int = 5 * 1024 * 1024,
        max_concurrency: int = 12,
    ) -> "FileObject":
        """Save data to the specified path asynchronously using info from FileObject.

        Args:
            file_object: FileObject instance with metadata (path, content_type, etc.).
            data: The data to save.
            use_multipart: Whether to use multipart upload.
            chunk_size: Size of each chunk in bytes.
            max_concurrency: Maximum number of concurrent uploads.

        Returns:
            A FileObject object representing the saved file, potentially updated.

        """
        attributes: dict[str, Any] = {}
        if file_object.content_type:
            attributes["Content-Type"] = file_object.content_type

        if file_object.metadata:
            attributes.update(_serialize_metadata_for_attributes(file_object.metadata))

        put_params: dict[str, Any] = {
            "use_multipart": use_multipart,
            "chunk_size": chunk_size,
            "max_concurrency": max_concurrency,
        }
        if not isinstance(self.fs, LocalStore):
            put_params["attributes"] = attributes or None

        _ = await self.fs.put_async(file_object.path, data, **put_params)
        info = await self.fs.head_async(file_object.path)
        file_object.size = info.get("size", file_object.size)
        file_object.last_modified = get_mtime_equivalent(info) or dt.datetime.now(tz=dt.timezone.utc).timestamp()
        file_object.etag = get_or_generate_etag(file_object, info, file_object.last_modified)
        raw_meta = info.get("metadata")
        backend_meta: dict[str, Any] = cast("dict[str, Any]", raw_meta) if isinstance(raw_meta, dict) else {}
        if backend_meta and backend_meta != file_object.metadata:
            file_object.update_metadata(backend_meta)

        return file_object

    def delete_object(self, paths: "Union[PathLike, Sequence[PathLike]]") -> None:
        """Delete the specified paths.

        Args:
            paths: Path or paths to delete
        """
        if isinstance(paths, (str, Path, os.PathLike)):
            path_list = [self._to_path(paths)]
        else:
            path_list = [self._to_path(p) for p in paths]

        self.fs.delete(path_list)

    async def delete_object_async(self, paths: "Union[PathLike, Sequence[PathLike]]") -> None:
        """Delete the specified paths asynchronously.

        Args:
            paths: Path or paths to delete
        """
        if isinstance(paths, (str, Path, os.PathLike)):
            path_list = [self._to_path(paths)]
        else:
            path_list = [self._to_path(p) for p in paths]

        await self.fs.delete_async(path_list)

    def sign(
        self,
        paths: "Union[PathLike, Sequence[PathLike]]",
        *,
        expires_in: "Optional[int]" = None,
        for_upload: bool = False,
    ) -> "Union[str, list[str]]":
        """Create a signed URL for accessing or uploading the file.

        Args:
            paths: The path or list of paths of the file
            expires_in: The expiration time of the URL in seconds
            for_upload: If True, generates a URL suitable for uploads (e.g., presigned POST)

        Returns:
            A URL or list of URLs for accessing the file
        """
        http_method: Literal["GET", "PUT"] = "PUT" if for_upload else "GET"
        expires_delta = dt.timedelta(seconds=expires_in) if expires_in is not None else dt.timedelta(hours=1)
        if isinstance(paths, (str, Path, os.PathLike)):
            single_path = self._to_path(paths)
            store = self._ensure_sign_capable_store(f"path {single_path}")
            try:
                return obstore_sign(
                    store=store,
                    method=http_method,
                    paths=single_path,
                    expires_in=expires_delta,
                )
            except ValueError as e:
                msg = f"Error signing path {single_path}: {e}"
                raise NotImplementedError(msg) from e

        path_list = [self._to_path(p) for p in paths]
        store = self._ensure_sign_capable_store(f"paths {path_list}")
        try:
            return list(
                obstore_sign(
                    store=store,
                    method=http_method,
                    paths=path_list,
                    expires_in=expires_delta,
                )
            )
        except ValueError as e:
            msg = f"Error signing paths {path_list}: {e}"
            raise NotImplementedError(msg) from e

    async def sign_async(
        self,
        paths: "Union[PathLike, Sequence[PathLike]]",
        *,
        expires_in: "Optional[int]" = None,
        for_upload: bool = False,
    ) -> "Union[str, list[str]]":
        """Sign a URL for a given path asynchronously.

        Args:
            paths: Path to sign
            expires_in: Expiration time in seconds
            for_upload: Whether the URL is for uploading a file

        Returns:
            A URL or list of URLs for accessing the file
        """
        http_method: Literal["GET", "PUT"] = "PUT" if for_upload else "GET"
        expires_delta = dt.timedelta(seconds=expires_in) if expires_in is not None else dt.timedelta(hours=1)
        if isinstance(paths, (str, Path, os.PathLike)):
            single_path = self._to_path(paths)
            store = self._ensure_sign_capable_store(f"path {single_path}")
            try:
                return await obstore_sign_async(
                    store=store,
                    method=http_method,
                    paths=single_path,
                    expires_in=expires_delta,
                )
            except ValueError as e:
                msg = f"Error signing path {single_path}: {e}"
                raise NotImplementedError(msg) from e

        path_list = [self._to_path(p) for p in paths]
        store = self._ensure_sign_capable_store(f"paths {path_list}")
        try:
            return list(
                await obstore_sign_async(
                    store=store,
                    method=http_method,
                    paths=path_list,
                    expires_in=expires_delta,
                )
            )
        except ValueError as e:
            msg = f"Error signing paths {path_list}: {e}"
            raise NotImplementedError(msg) from e

    def _ensure_sign_capable_store(self, target: str) -> "_SignCapableStore":
        """Validate and narrow ``self.fs`` to a store backend supporting URL signing."""
        if isinstance(self.fs, (AzureStore, GCSStore, S3Store)):
            return self.fs
        msg = (
            f"Error signing {target}: signing is not supported for "
            f"{type(self.fs).__name__} (protocol={self.protocol!r})"
        )
        raise NotImplementedError(msg)
