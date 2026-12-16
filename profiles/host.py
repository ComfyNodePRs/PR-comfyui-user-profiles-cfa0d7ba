"""Everything the profiles need from ComfyUI itself."""

from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path

import folder_paths

from . import asset_index

log = logging.getLogger(__name__)

EVENT = "user_profiles.changed"


class ComfyHost:
    def __init__(self, server):
        self.server = server
        self.base = Path(folder_paths.base_path)
        self.user = Path(folder_paths.get_user_directory())
        self.input = Path(folder_paths.get_input_directory())
        self.output = Path(folder_paths.get_output_directory())
        self.temp = Path(folder_paths.get_temp_directory())
        # Outside ComfyUI's temp folder, which it serves to anyone after the profile is locked.
        self.previews = self.user / "user_profiles" / "previews"

    def use_folders(self, profile_id: str, input_folder: str, output_folder: str) -> None:
        temp = self.previews / profile_id
        temp.mkdir(parents=True, exist_ok=True)
        folder_paths.set_input_directory(input_folder or str(self.input))
        folder_paths.set_output_directory(output_folder or str(self.output))
        folder_paths.set_temp_directory(str(temp))

    def restore_folders(self) -> None:
        folder_paths.set_input_directory(str(self.input))
        folder_paths.set_output_directory(str(self.output))
        folder_paths.set_temp_directory(str(self.temp))

    def clear_previews(self) -> None:
        shutil.rmtree(self.previews, ignore_errors=True)
        if self.previews.exists():
            log.warning("[User Profiles] Some previews could not be deleted from %s", self.previews)

    async def pause_indexing(self) -> None:
        await asyncio.to_thread(asset_index.stop_scan)

    def resume_indexing(self) -> None:
        manager = getattr(self.server, "asset_manager", None)
        if manager is not None:
            manager.ensure_scan_started()

    async def forget_assets(self, folders: list[Path]) -> bool:
        try:
            await asyncio.to_thread(asset_index.forget, [*folders, self.previews])
        except Exception as error:
            log.warning("[User Profiles] Could not clean ComfyUI's asset index yet: %s", error)
            return False
        return True

    def queue_busy(self) -> bool:
        return self.server.prompt_queue.get_tasks_remaining() > 0

    async def stop_queue(self, timeout: float = 30.0) -> bool:
        import nodes

        self.server.prompt_queue.wipe_queue()
        nodes.interrupt_processing()
        for _ in range(int(timeout / 0.1)):
            if not self.queue_busy():
                return True
            await asyncio.sleep(0.1)
        return False

    async def forget_runs(self, timeout: float = 5.0) -> None:
        """Drop history and cached nodes.

        Nodes such as SaveImage remember the output folder they were created with, so
        a cached one would keep writing into the previous profile.
        """
        queue = self.server.prompt_queue
        queue.wipe_history()
        queue.set_flag("unload_models", False)
        queue.set_flag("free_memory", True)
        for _ in range(int(timeout / 0.05)):
            if "free_memory" not in queue.get_flags(reset=False):
                return
            await asyncio.sleep(0.05)

    async def notify(self, data: dict) -> None:
        await self.server.send(EVENT, data)
        await self.server.send("status", {"status": self.server.get_queue_info()})
