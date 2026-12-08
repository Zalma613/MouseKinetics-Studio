"""A project is one experimental round: a folder with ``mousekinetics_project.json`` and ``allatok.csv``.

The folder is on the user's own disk and never inside the program's repository.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .animals import TEMPLATE_COLUMNS, read_animals, template_rows, write_animals

PROJECT_FILE = "mousekinetics_project.json"
ANIMALS_FILE = "allatok.csv"


@dataclass
class Project:
    name: str
    round_code: str = "K1"
    tests: list[str] = field(default_factory=lambda: ["letra", "hotpad"])
    timepoints: list[str] = field(default_factory=lambda: ["t0", "t1"])
    root: str = ""

    @property
    def folder(self) -> Path:
        return Path(self.root)

    def save(self) -> None:
        data = asdict(self)
        data.pop("root")
        (self.folder / PROJECT_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def animals(self) -> tuple[list[str], list[dict[str, str]]]:
        p = self.folder / ANIMALS_FILE
        if not p.is_file():
            return list(TEMPLATE_COLUMNS), []
        return read_animals(p)


def open_project(folder: Path) -> Project:
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"nincs ilyen mappa: {folder}")
    pf = folder / PROJECT_FILE
    if not pf.is_file():
        raise FileNotFoundError(f"a mappában nincs {PROJECT_FILE} (hozz létre új projektet)")
    data = json.loads(pf.read_text(encoding="utf-8"))
    return Project(root=str(folder), **{k: v for k, v in data.items() if k in ("name", "round_code", "tests", "timepoints")})


def create_project(folder: Path, name: str, round_code: str = "K1", tests: list[str] | None = None,
                   timepoints: list[str] | None = None, with_template: bool = True) -> Project:
    folder = Path(folder).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / PROJECT_FILE).exists():
        raise FileExistsError("ebben a mappában már van projekt – nyisd meg")
    proj = Project(name=name, round_code=round_code, tests=tests or ["letra", "hotpad"],
                   timepoints=timepoints or ["t0", "t1"], root=str(folder))
    proj.save()
    if with_template and not (folder / ANIMALS_FILE).exists():
        write_animals(folder / ANIMALS_FILE, TEMPLATE_COLUMNS, template_rows())
    return proj
