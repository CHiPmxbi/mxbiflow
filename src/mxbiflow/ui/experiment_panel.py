from pydantic import ValidationError
from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.config_store import ConfigStore
from ..core.path import get_mxbi_panel_config_path
from ..models.panel import MXBIPanelConfig
from ..models.session_config import SessionConfig
from ..models.stage_config import DEFAULT_KEY, LEVELS_KEY, rows_of
from ..models.subject import Subject
from ..scene import SceneManager
from ..validation import unknown_stages
from .components.animal import AnimalOption, StageLevelTables
from .components.countdown import AutoAcceptCountdown
from .components.experiment_groups import (
    ExperimentAnimalsGroup,
    ExperimentConfigGroup,
    ExperimentSceneGroup,
)
from .components.fit_screen import ContentScrollArea, fit_to_screen
from .panel_source import LocalPanelSource, PanelError, PanelSource, Rig

ERROR_STYLE = "color: #F44336;"


def _configured_levels(config: SessionConfig) -> StageLevelTables:
    """The levels of the stages ``config`` configures, in place of their template's."""
    try:
        return {
            stage: {DEFAULT_KEY: [row["id"] for row in rows_of(values[LEVELS_KEY])]}
            for stage, values in config.stage_configs.items()
            if LEVELS_KEY in values
        }
    except ValueError as error:
        raise PanelError(f"the stage configurations are invalid: {error}") from error


class ExperimentPanel(QDialog):
    """The experiment panel, the wizard's second: the run settings and the animals.

    With a ``rig`` it uses the rig's source, without one ``config/configuration.json`` and
    ``db.json``.
    """

    def __init__(
        self,
        scene_manager: SceneManager,
        rig: Rig | None = None,
        *,
        source: PanelSource | None = None,
    ) -> None:
        super().__init__()
        self._defer_local_save = rig is not None
        self._source: PanelSource = (
            source
            if source is not None
            else rig.source
            if rig is not None
            else LocalPanelSource()
        )
        self._stage_level_tables = scene_manager.stage_level_tables
        self._animals: tuple[AnimalOption, ...] = ()
        self._config = SessionConfig()

        self.setWindowTitle("Experiment Panel")

        self._layout_main = QVBoxLayout(self)

        self.label_operator = QLabel(rig.status() if rig is not None else "", self)
        self.label_operator.setVisible(rig is not None)
        self._layout_main.addWidget(self.label_operator)

        # The groups scroll when the rig's screen is too small for them.
        content = QWidget(self)
        self._layout_groups = QVBoxLayout(content)
        self._layout_groups.setContentsMargins(0, 0, 0, 0)
        self._layout_main.addWidget(ContentScrollArea(content, self), 1)

        self.label_notice = QLabel("", self, wordWrap=True)
        self._layout_main.addWidget(self.label_notice)

        self.label_error = QLabel("", self, wordWrap=True)
        self.label_error.setStyleSheet(ERROR_STYLE)
        self._layout_main.addWidget(self.label_error)

        layout_buttons = QGridLayout()
        self._layout_main.addLayout(layout_buttons)

        self._countdown = AutoAcceptCountdown(self)
        self._button_cancel = QPushButton("Cancel", self)
        self._button_save = QPushButton("Save", self)
        self.button_continue = QPushButton("Continue", self)

        layout_buttons.addWidget(
            self._countdown, 0, 2, alignment=Qt.AlignmentFlag.AlignRight
        )
        layout_buttons.addWidget(self._button_cancel, 1, 0)
        layout_buttons.addWidget(self._button_save, 1, 1)
        layout_buttons.addWidget(self.button_continue, 1, 2)

        self._bind_signals()
        self.load_config()

    def _bind_signals(self) -> None:
        self._button_cancel.clicked.connect(self._on_cancel)
        self._button_save.clicked.connect(self._on_save)
        self.button_continue.clicked.connect(self._on_continue)
        self._countdown.timeout.connect(self._on_continue)

    def load_config(self) -> None:
        """Show the source's configuration; one it cannot load blocks saving."""
        while self._layout_groups.count():
            item = self._layout_groups.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.label_error.setText(self._source.read_only)
        try:
            config = self._config = self._source.session()
            unknown = unknown_stages(config, self._stage_level_tables)
            if unknown:
                raise PanelError(
                    f"unknown stages {', '.join(unknown)}; this experiment registers "
                    f"{', '.join(sorted(self._stage_level_tables))}"
                )
            levels = self._stage_level_tables | _configured_levels(config)
            self._animals = self._source.animals()
            experimenters = self._source.experimenters()
        except PanelError as error:
            self.label_operator.clear()
            self.label_notice.clear()
            self.label_error.setText(str(error))
            self._button_save.setEnabled(False)
            self.button_continue.setEnabled(False)
            return
        self.label_notice.setText(self._source.notice)
        self.label_notice.setVisible(bool(self._source.notice))

        self.group_config = ExperimentConfigGroup(self, experimenters)
        self.group_scene = ExperimentSceneGroup(
            self,
            stages=list(self._stage_level_tables.keys()),
            animals=[animal.name for animal in self._animals],
        )
        self.group_animals = ExperimentAnimalsGroup(
            self,
            animals=self._animals,
            stage_level_tables=levels,
        )
        for group in (self.group_config, self.group_scene, self.group_animals):
            self._layout_groups.addWidget(group)
        self.combo_experimenter = self.group_config.combo_experimenter
        self.combo_reward_type = self.group_config.combo_reward_type
        self.line_notes = self.group_config.line_notes

        self.group_config.load_config(config)
        self.group_scene.load_config(config)
        self.group_animals.load_config(config)
        editable = not self._source.read_only
        self._button_save.setEnabled(editable)
        self.button_continue.setEnabled(editable)

    def _collect_result(self, subjects: list[Subject]) -> SessionConfig:
        """The loaded configuration with what the panel edits."""
        session_config = self.group_config.result()
        scene_result = self.group_scene.result()
        data = self._config.model_dump()
        data.update(
            session_config.model_dump(exclude_unset=True),
            default_scene=scene_result.default_scene,
            unknown_animal_as=scene_result.unknown_animal_as if subjects else None,
            fault_fallback=scene_result.fault_fallback,
            subjects=subjects,
        )
        return SessionConfig.model_validate(data)

    def _on_save(self, *, continuing: bool = False) -> bool:
        """Save the configuration, or say why it cannot be saved."""
        if not self._button_save.isEnabled():
            return False
        origin = self._source.animals_origin
        cards = self.group_animals.result()
        subjects = [subject for subject in cards if subject is not None]
        if len(subjects) < len(cards):
            self.label_error.setText(
                f"every animal card needs an animal; they come from {origin}"
            )
            return False
        try:
            config = self._collect_result(subjects)
        except ValidationError as error:
            self.label_error.setText(
                "; ".join(detail["msg"] for detail in error.errors())
            )
            return False
        offered = {animal.name for animal in self._animals}
        missing = [s.name for s in config.subjects if s.name not in offered]
        if missing:
            self.label_error.setText(
                f"{', '.join(missing)} not in {origin}: add them there or remove "
                "their cards"
            )
            return False
        try:
            if (
                continuing
                and self._defer_local_save
                and isinstance(self._source, LocalPanelSource)
            ):
                self._source.pending = config
            else:
                self._source.save_session(config)
        except PanelError as error:
            # The operator reads why before anything is saved again.
            self._countdown.stop()
            if error.reloaded:
                self.load_config()
            self.label_error.setText(str(error))
            return False
        self.label_error.clear()
        return True

    def _on_cancel(self) -> None:
        self.reject()

    def _on_continue(self) -> None:
        if self._on_save(continuing=True):
            self.accept()

    def _start_auto_accept_countdown(self) -> None:
        panel_config = ConfigStore(get_mxbi_panel_config_path(), MXBIPanelConfig).value
        self._countdown.start(panel_config.auto_accept_timeout_seconds)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        fit_to_screen(self)
        # A panel that cannot continue does not count down to it.
        if self.button_continue.isEnabled():
            self._start_auto_accept_countdown()

    def done(self, result: int) -> None:
        self._countdown.stop()
        super().done(result)
