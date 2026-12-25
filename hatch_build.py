from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class ReportAssetHook(BuildHookInterface[Any]):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        asset = Path(self.root) / "src" / "driftwatch" / "assets" / "report.html"
        if version != "editable" and not asset.is_file():
            raise FileNotFoundError(
                f"{asset} is missing; run 'npm ci' and 'npm run build' in ui/ first"
            )
