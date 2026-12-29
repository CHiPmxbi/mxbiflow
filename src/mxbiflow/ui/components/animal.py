from collections.abc import Sequence
from typing import Any, NamedTuple
from uuid import UUID

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QWidget,
)

from ...models.levels import Levels
from ...models.subject import Subject, SubjectConfig
from .card import CardFrame

# stage_name -> {animal_name -> [level_ids]}
StageLevelTables = dict[str, dict[str, list[int]]]


class AnimalOption(NamedTuple):
    """An animal the wizard offers; ``id`` is its optional stable identifier, if known."""

    name: str
    rfid_tag: str
    id: UUID | None = None


class AnimalCard(CardFrame):
    remove_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None,
        animals: Sequence[AnimalOption],
        stage_level_tables: StageLevelTables,
    ) -> None:
        super().__init__(parent=parent, object_name="card")
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)

        self._stage_level_tables = stage_level_tables
        self._stages: dict[str, dict[str, Any]] = {}

        self._animals = list(animals)

        layout = QFormLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        label_animal_name = QLabel("animal", self)
        self.combo_animal_name = QComboBox(self)
        self.combo_animal_name.addItems([animal.name for animal in self._animals])
        self.combo_animal_name.currentIndexChanged.connect(self._on_animal_changed)
        layout.addRow(label_animal_name, self.combo_animal_name)

        label_animal_id = QLabel("RFID tag", self)
        self.line_animal_id = QLineEdit(self)
        self.line_animal_id.setReadOnly(True)
        self.line_animal_id.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addRow(label_animal_id, self.line_animal_id)

        label_stage = QLabel("stage", self)
        self.combo_stage = QComboBox(self)
        self.combo_stage.addItems(list(stage_level_tables.keys()))
        self.combo_stage.setCurrentText("idle")
        self.combo_stage.currentTextChanged.connect(self._on_stage_changed)
        layout.addRow(label_stage, self.combo_stage)

        label_level = QLabel("level", self)
        self.combo_level = QComboBox(self)
        layout.addRow(label_level, self.combo_level)

        self._sync_animal_id()
        self._sync_levels()

    def _on_animal_changed(self, _index: int) -> None:
        # Own defaults belong to the animal they were loaded for.
        self._stages = {}
        self._sync_animal_id()
        self._sync_levels()

    def _on_stage_changed(self, _text: str) -> None:
        self._sync_levels()

    def _sync_levels(self) -> None:
        stage = self.combo_stage.currentText()
        animal_name = self.combo_animal_name.currentText()

        level_table = self._stage_level_tables.get(stage, {})
        levels = level_table.get(animal_name) or level_table.get("default", [])

        self.combo_level.clear()
        if levels:
            self.combo_level.addItems([str(lv) for lv in levels])
            self.combo_level.setCurrentIndex(0)
            self.combo_level.setEnabled(True)
        else:
            self.combo_level.setEnabled(False)

    def _sync_animal_id(self) -> None:
        self.line_animal_id.setText(self.rfid_tag())

    def rfid_tag(self) -> str:
        animal = self._animal()
        return animal.rfid_tag if animal is not None else ""

    def _animal(self) -> AnimalOption | None:
        index = self.combo_animal_name.currentIndex()
        return self._animals[index] if 0 <= index < len(self._animals) else None

    def animal_name(self) -> str:
        return self.combo_animal_name.currentText()

    def _on_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        action = menu.addAction("Remove")
        action.triggered.connect(lambda _checked=False: self.remove_requested.emit())
        menu.exec(self.mapToGlobal(pos))

    def load_config(self, subject: Subject) -> None:
        # A saved animal no longer offered stays visible, so saving can refuse it.
        if self.combo_animal_name.findText(subject.name) < 0:
            self._animals.append(
                AnimalOption(subject.name, subject.rfid_tag, subject.id)
            )
            self.combo_animal_name.addItem(subject.name)
        self.combo_animal_name.setCurrentText(subject.name)
        self.combo_stage.setCurrentText(subject.config.stage)
        progress = subject.config.progress
        if progress is not None:
            level = str(progress.level)
            # A level only the subject's own defaults have is not in the table.
            if self.combo_level.findText(level) < 0:
                self.combo_level.addItem(level)
                self.combo_level.setEnabled(True)
            self.combo_level.setCurrentText(level)
        # Not edited in the wizard; kept so saving does not drop them.
        self._stages = subject.config.stages

    @property
    def result(self) -> Subject | None:
        """The card's subject, ``None`` when no animal is chosen."""
        animal = self._animal()
        if animal is None:
            return None
        level = self.combo_level.currentText()  # empty in a stage without levels
        return Subject(
            id=animal.id,
            name=animal.name,
            rfid_tag=animal.rfid_tag,
            config=SubjectConfig(
                stage=self.combo_stage.currentText(),
                progress=Levels(level=int(level)) if level else None,
                stages=self._stages,
            ),
        )
