"""Read sidebar metadata from the appropriate editor databases for this store."""
from pathlib import Path

from compatibility import core, sidecars


EDITORS = {uri.removesuffix("://"): folder for uri, folder in core.IDE_SUPPORT_DIR_BY_SCHEME.items()}
EDITORS["vscode-insiders"] = "Code - Insiders"


def sidebar(store):
    if store.get("editor_state_db"):
        databases = [Path(store["editor_state_db"]).expanduser()]
    elif store.get("ide_state_db_paths"):
        databases = [Path(p).expanduser() for p in store["ide_state_db_paths"]]
    elif store["id"] == "default":
        scheme = store.get("editor_scheme", "vscode").removesuffix("://")
        folders = [EDITORS.get(scheme), *EDITORS.values(), *core.IDE_EXTRA_SUPPORT_DIRS]
        support = Path.home() / "Library/Application Support"
        databases = [support / folder / Path(*core.IDE_STATE_DB_RELPATH)
                     for folder in dict.fromkeys(folders) if folder]
    else:
        databases = []
    groups, archived = {}, set()
    for db in databases:
        data = sidecars._read_ide_globalstate(db)
        for sid, name in sidecars._parse_ide_groups(data).items():
            groups.setdefault(sid, name)
        hidden = data.get(core.IDE_ARCHIVED_KEY)
        if isinstance(hidden, list):
            archived.update(sid for sid in hidden[:core.IDE_ARCHIVED_MAX] if isinstance(sid, str))
    return groups, archived
