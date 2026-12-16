"""Keeps private files out of ComfyUI's asset index.

Recent ComfyUI versions record the name, path, metadata and previews of every input and
output file in a database that outlives the unlocked profile. Versions without that index,
or with a different layout, are left alone.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

SCAN_STOP_SECONDS = 10


def stop_scan() -> None:
    """Scans read ComfyUI's folders as they go, so they must not run during a switch."""
    try:
        from app.assets.seeder import asset_seeder
    except ImportError:
        return
    asset_seeder.cancel()
    if not asset_seeder.wait(SCAN_STOP_SECONDS):
        log.warning("[User Profiles] ComfyUI's asset scan did not stop in time")


def forget(folders: list[Path]) -> int:
    """Delete the index entries of every file inside the folders."""
    try:
        from app.assets.database.models import Asset, AssetContent
        from app.assets.database.queries.records import delete_record
        from app.assets.helpers import sql_path_under_prefix
        from app.assets.services.asset_management import reclaim_preview
        from app.database.db import can_create_session, create_write_session
        from sqlalchemy import select
    except ImportError:
        return 0
    if not can_create_session():
        return 0

    removed = 0
    with create_write_session() as session:
        for folder in folders:
            inside = sql_path_under_prefix(AssetContent.path, os.path.abspath(folder))
            records = session.execute(
                select(Asset.id, Asset.preview_id)
                .join(AssetContent, Asset.content_id == AssetContent.id)
                .where(inside)
            ).all()
            for record_id, _ in records:
                delete_record(session, record_id)
            for preview_id in {preview_id for _, preview_id in records if preview_id}:
                reclaim_preview(session, preview_id)
            for content in session.scalars(select(AssetContent).where(inside)).all():
                session.delete(content)
            removed += len(records)
        session.commit()
    return removed
