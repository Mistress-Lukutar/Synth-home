"""File: custom_widget_store.py
Brief: Filesystem store for installed custom widget packages: scanning and
    manifest validation, zip-slip-safe import, uninstall and file resolution.
Author: Mistress-Lukutar
Date: 2026-12-24
Version: v1.0.0
"""

from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import structlog
from pydantic import ValidationError

from app.models.widget_schemas import WidgetInfo, WidgetManifest

logger = structlog.get_logger(__name__)

MANIFEST_NAME = "widget.json"

# Import guardrails: uploaded zips are untrusted user data.
MAX_ZIP_BYTES = 4 * 1024 * 1024
MAX_MEMBER_BYTES = 1 * 1024 * 1024
MAX_MEMBERS = 64
# Only static assets the browser can consume directly (no HTML/py/binaries).
ALLOWED_SUFFIXES = frozenset(
    {
        ".js",
        ".mjs",
        ".css",
        ".json",
        ".png",
        ".jpg",
        ".jpeg",
        ".svg",
        ".gif",
        ".webp",
        ".woff",
        ".woff2",
    }
)
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class WidgetStoreError(Exception):
    """Base exception for all custom widget store errors."""


class ManifestError(WidgetStoreError):
    """Raised when a manifest is missing, malformed or inconsistent."""


@dataclass
class InstalledWidget:
    """A validated widget package on disk."""

    manifest: WidgetManifest
    path: Path

    @property
    def node_type(self) -> str:
        return self.manifest.node_type

    def entry_path(self) -> Path:
        return self.path / self.manifest.entry

    def entry_mtime(self) -> float:
        return self.entry_path().stat().st_mtime

    def info(self) -> WidgetInfo:
        """Project the installed widget onto its API representation."""
        node = self.manifest.node
        return WidgetInfo(
            id=self.manifest.id,
            name=self.manifest.name,
            version=self.manifest.version,
            author=self.manifest.author,
            description=self.manifest.description,
            entry=self.manifest.entry,
            entry_mtime=self.entry_mtime(),
            node_type=self.node_type,
            node_label=node.label or self.manifest.name,
            node_description=node.description or self.manifest.description,
            default_size=node.default_size,
            inputs=list(node.inputs),
            outputs=list(node.outputs),
            params=list(node.params),
        )


class CustomWidgetStore:
    """Scans and manages widget packages under a root directory.

    Each package lives in ``<root>/<id>/`` with a ``widget.json`` manifest and
    a JS(M) design entry. The store is stateless: every operation re-reads the
    filesystem so external edits are picked up on the next scan.
    """

    def __init__(self, root: Path | str) -> None:
        self._root = Path(root)

    @property
    def root(self) -> Path:
        return self._root

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------

    def scan(self) -> list[InstalledWidget]:
        """Load every valid package; invalid ones are logged and skipped."""
        self._root.mkdir(parents=True, exist_ok=True)
        widgets: list[InstalledWidget] = []
        for child in sorted(self._root.iterdir()):
            if not child.is_dir():
                continue
            try:
                widgets.append(self._load(child))
            except WidgetStoreError as exc:
                logger.warning("custom_widget_skipped", package=child.name, error=str(exc))
        return widgets

    def get(self, pkg_id: str) -> InstalledWidget | None:
        """Load a single package by id, or None when absent/invalid."""
        candidate = self._root / pkg_id
        if not candidate.is_dir():
            return None
        try:
            return self._load(candidate)
        except WidgetStoreError:
            return None

    def _load(self, pkg_dir: Path) -> InstalledWidget:
        manifest_file = pkg_dir / MANIFEST_NAME
        if not manifest_file.is_file():
            raise ManifestError(f"{MANIFEST_NAME} not found in {pkg_dir.name}")
        try:
            raw = manifest_file.read_text(encoding="utf-8")
        except OSError as exc:
            raise ManifestError(f"cannot read manifest: {exc}") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ManifestError(f"manifest is not valid JSON: {exc}") from exc
        try:
            manifest = WidgetManifest.model_validate(data)
        except ValidationError as exc:
            raise ManifestError(f"invalid manifest: {exc.errors()}") from exc
        if manifest.id != pkg_dir.name:
            raise ManifestError(f"manifest id '{manifest.id}' != directory '{pkg_dir.name}'")
        entry = (pkg_dir / manifest.entry).resolve()
        if not entry.is_file() or not entry.is_relative_to(pkg_dir.resolve()):
            raise ManifestError(f"entry '{manifest.entry}' does not exist inside the package")
        return InstalledWidget(manifest=manifest, path=pkg_dir)

    # ------------------------------------------------------------------
    # Install / uninstall
    # ------------------------------------------------------------------

    def install_zip(self, blob: bytes) -> InstalledWidget:
        """Install a widget package from an uploaded zip archive.

        The zip may carry ``widget.json`` at its root or inside a single
        top-level folder. Members are validated against zip-slip, symlinks,
        suffix and size limits before anything touches the store root.

        Args:
            blob: Raw zip bytes from the upload.

        Returns:
            The freshly installed widget.

        Raises:
            WidgetStoreError: On any validation or filesystem failure; the
                store root is left untouched.
        """
        if len(blob) > MAX_ZIP_BYTES:
            raise WidgetStoreError(f"zip exceeds {MAX_ZIP_BYTES} bytes")
        tmp_root = Path(tempfile.mkdtemp(prefix="zh_widget_import_"))
        try:
            pkg_src = self._extract_validated_zip(blob, tmp_root)
            manifest = self._parse_manifest(pkg_src)
            final = self._root / manifest.id
            if final.exists():
                shutil.rmtree(final)
            self._root.mkdir(parents=True, exist_ok=True)
            shutil.copytree(pkg_src, final)
            widget = self._load(final)
            logger.info(
                "custom_widget_installed",
                package=manifest.id,
                version=manifest.version,
                node_type=widget.node_type,
            )
            return widget
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    def _extract_validated_zip(self, blob: bytes, dest: Path) -> Path:
        """Extract a zip into *dest* after member validation; return pkg root."""
        try:
            archive = zipfile.ZipFile(io.BytesIO(blob))
        except (zipfile.BadZipFile, ValueError) as exc:
            raise WidgetStoreError(f"not a valid zip archive: {exc}") from exc
        with archive:
            members = archive.infolist()
            if len(members) > MAX_MEMBERS:
                raise WidgetStoreError(f"archive has more than {MAX_MEMBERS} entries")
            total = 0
            for info in members:
                name = info.filename
                mode = (info.external_attr >> 16) & 0xF000
                if mode == 0xA000:  # symlink — never follow links inside zips
                    raise WidgetStoreError(f"symlink member rejected: {name}")
                if name.endswith("/"):  # directory entry
                    continue
                self._check_member_name(name)
                if Path(name).suffix.lower() not in ALLOWED_SUFFIXES:
                    raise WidgetStoreError(f"file type not allowed: {name}")
                if info.file_size > MAX_MEMBER_BYTES:
                    raise WidgetStoreError(f"member too large: {name}")
                total += info.file_size
                if total > MAX_MEMBER_BYTES * 4:
                    raise WidgetStoreError("uncompressed archive exceeds size limit")
                target = dest / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)

            manifest_file = dest / MANIFEST_NAME
            if manifest_file.is_file():
                return dest
            subdirs = [p for p in dest.iterdir() if p.is_dir()]
            if len(subdirs) == 1 and (subdirs[0] / MANIFEST_NAME).is_file():
                return subdirs[0]
            raise ManifestError(f"{MANIFEST_NAME} not found at archive root or in one folder")

    @staticmethod
    def _check_member_name(name: str) -> None:
        """Reject absolute paths, drives, backslashes and traversal segments."""
        if "\\" in name or name.startswith("/") or _DRIVE_RE.match(name):
            raise WidgetStoreError(f"unsafe archive path: {name}")
        parts = name.split("/")
        if any(part in ("", ".", "..") for part in parts):
            raise WidgetStoreError(f"unsafe archive path: {name}")

    @staticmethod
    def _parse_manifest(pkg_dir: Path) -> WidgetManifest:
        manifest_file = pkg_dir / MANIFEST_NAME
        try:
            data = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ManifestError(f"manifest unreadable: {exc}") from exc
        try:
            return WidgetManifest.model_validate(data)
        except ValidationError as exc:
            raise ManifestError(f"invalid manifest: {exc.errors()}") from exc

    def uninstall(self, pkg_id: str) -> bool:
        """Delete a package directory; True when something was removed."""
        candidate = self._root / pkg_id
        if not candidate.is_dir() or not candidate.resolve().is_relative_to(self._root.resolve()):
            return False
        shutil.rmtree(candidate)
        logger.info("custom_widget_uninstalled", package=pkg_id)
        return True

    # ------------------------------------------------------------------
    # File serving
    # ------------------------------------------------------------------

    def resolve_file(self, pkg_id: str, rel_path: str) -> Path | None:
        """Resolve a package asset path, or None when outside the package."""
        widget = self.get(pkg_id)
        if widget is None:
            return None
        base = widget.path.resolve()
        target = (widget.path / rel_path).resolve()
        if not target.is_file() or not target.is_relative_to(base):
            return None
        return target
