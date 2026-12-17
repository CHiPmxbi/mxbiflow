import json
import os
import socket
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import httpx
import pygame
from pygame import Event, Surface
from pymotego import OperatorAuth
from PySide6.QtWidgets import QApplication
from subjects import make_subject

from mxbiflow import core, init_gameloop
from mxbiflow.cogsoma import (
    failures,
    load_config,
    report_failures,
    rig,
    start,
)
from mxbiflow.cogsoma.cogmatrix import service as cogmatrix_service
from mxbiflow.cogsoma.rig import SavedLocally
from mxbiflow.core.config_store import InvalidConfigError
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.context import get_mxbiflow
from mxbiflow.core.path import (
    get_data_dir_path,
    get_database_path,
    get_run_config_path,
    set_base_path,
)
from mxbiflow.infra.data_logger import DataLogger
from mxbiflow.infra.post_processing import SessionSummary
from mxbiflow.models.session import SessionConfig
from mxbiflow.scene import SceneManager
from mxbiflow.scene.idle.idle import IDLE
from mxbiflow.scene.scene import Scene
from mxbiflow.ui.experiment_panel import ExperimentPanel
from mxbiflow.ui.run_end_screen import RunEndScreen, show_summary

MIRA = make_subject(name="Mira", rfid_tag="t1", stage="train")
SESSION = SessionConfig(unknown_animal_as="Mira", subjects=(MIRA,))
HARDWARE: dict[str, Any] = {
    "screen_size": [320, 240],
    "rewarders": [{"type": "mock", "enabled": True}],
    "detectors": [{"type": "mock", "enabled": True}],
}
CONFIGURATION = {"session": SESSION.model_dump(mode="json"), "hardware": HARDWARE}


def signed_out_cogmote(request: httpx.Request) -> httpx.Response:
    """cogmoteGO with nobody signed in."""
    assert request.url.path == "/api/operator", request.url.path
    return httpx.Response(200, json={"state": "signed_out"})


class TemporaryHome(unittest.TestCase):
    def setUp(self) -> None:
        # cogmoteGO says nobody is signed in: the panels are offline.
        signed_out = patch.object(
            rig,
            "OperatorAuth",
            lambda: OperatorAuth(transport=httpx.MockTransport(signed_out_cogmote)),
        )
        signed_out.start()
        self.addCleanup(signed_out.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = patch.dict(os.environ, {"HOME": directory.name})
        home.start()
        self.addCleanup(home.stop)
        set_base_path(Path(directory.name) / "experiment")

    @staticmethod
    def write(path: Path, data: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")


class Idle(IDLE):
    """Sends the first animal to the device once; no assets, no MXBIFlow lookups."""

    def __init__(self) -> None:
        Scene.__init__(self)
        self._frames = 0

    def start(self) -> None:
        self._running = True

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None:
        pass

    def update(self, dt_s: float) -> None:
        self._frames += 1
        if self._frames > 1000:
            raise TimeoutError("the animal never reached its task")
        if self._frames == 1:
            pygame.event.post(Event(pygame.KEYDOWN, key=pygame.K_0, mod=0, unicode="0"))

    def draw(self, screen: Surface) -> None:
        pass


class Train(Scene):
    """One trial: writes a record, publishes it and ends the run."""

    level_table: ClassVar[dict[str, list[int]]] = {"default": [0]}

    def start(self) -> None:
        self._running = True
        self._trial_done = False

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None:
        pass

    def update(self, dt_s: float) -> None:
        if self._trial_done:
            return
        self._trial_done = True
        mxbiflow = get_mxbiflow()
        animal = mxbiflow.session.require_current_animal()
        DataLogger(
            mxbiflow.session, animal=animal.name, stage="train", name="result"
        ).save({"trial": 1})
        mxbiflow.session.add_trial()
        mxbiflow.publish_trial({"trial": 1}, correct=True)
        pygame.event.post(Event(pygame.QUIT))

    def draw(self, screen: Surface) -> None:
        pass


def run_main(manager: SceneManager) -> None:
    """The local part of an experiment's ``main``."""

    @report_failures
    def main() -> None:
        config = load_config(manager)
        assert isinstance(config, Configuration)
        game = init_gameloop(manager, config.session, config.hardware)
        game.play()
        show_summary(game)

    main()


class Promote(Train):
    """Moves the animal one level up, then quits or crashes."""

    level_table: ClassVar[dict[str, list[int]]] = {"default": [0, 1]}
    crashes: ClassVar[bool] = False

    def update(self, dt_s: float) -> None:
        if not self._trial_done:
            self._trial_done = True
            get_mxbiflow().session.level_up()
            if self.crashes:
                raise RuntimeError("boom")
            pygame.event.post(Event(pygame.QUIT))


class SavedConfigurationTests(TemporaryHome):
    """``play`` leaves the run's configuration for a next start by hand."""

    def play(self, on_end: Callable[[], None] = lambda: None) -> None:
        manager = SceneManager()
        manager.register({"idle": Idle, "train": Promote})
        manager.default_scene = "idle"
        configuration = Configuration.model_validate(CONFIGURATION)
        with patch.object(core.context, "_current_mxbiflow", None):
            game = init_gameloop(manager, configuration.session, configuration.hardware)
            self.addCleanup(pygame.display.quit)
            self.assertFalse(get_run_config_path().exists())
            game.on_end(on_end)
            game.play()

    def saved_level(self) -> int:
        saved = Configuration.read(get_run_config_path())
        self.assertEqual(saved.hardware.model_dump(), self.hardware())
        return saved.session.subjects[0].config.level

    @staticmethod
    def hardware() -> dict[str, Any]:
        return Configuration.model_validate(CONFIGURATION).hardware.model_dump()

    def test_a_run_leaves_its_configuration_with_the_progress(self) -> None:
        self.play()

        self.assertEqual(self.saved_level(), 1)

    def test_what_waits_for_the_end_sees_a_closed_window_and_the_progress(self) -> None:
        seen: list[tuple[bool, int]] = []

        self.play(
            on_end=lambda: seen.append((pygame.display.get_init(), self.saved_level()))
        )

        self.assertEqual(seen, [(False, 1)])

    def test_the_frame_rate_comes_from_the_configuration(self) -> None:
        session = {**CONFIGURATION["session"], "max_fps": 45}
        clock = Mock(wraps=pygame.time.Clock())
        with (
            patch.dict(CONFIGURATION, {"session": session}),
            patch("pygame.time.Clock", return_value=clock),
        ):
            self.play()

        self.assertEqual({tick.args for tick in clock.tick.mock_calls}, {(45,)})
        self.assertEqual(Configuration.read(get_run_config_path()).session.max_fps, 45)

    def test_a_crashed_run_leaves_where_it_started(self) -> None:
        with (
            patch.object(Promote, "crashes", True),
            self.assertRaisesRegex(RuntimeError, "boom"),
        ):
            self.play()

        self.assertEqual(self.saved_level(), 0)


class LocalRunTests(TemporaryHome):
    def test_a_session_completes_without_any_request(self) -> None:
        self.write(get_run_config_path(), CONFIGURATION)
        manager = SceneManager()
        manager.register({"idle": Idle, "train": Train})
        manager.default_scene = "idle"

        connections: list[object] = []

        def refuse(_socket: socket.socket, address: object) -> None:
            connections.append(address)
            raise OSError("local runs make no request")

        count_down = RunEndScreen.count_down
        summaries: list[SessionSummary] = []

        def show(screen: RunEndScreen, *, buttons: bool) -> None:
            summaries.append(screen.summary)
            count_down(screen, 0.0, buttons=buttons)

        with (
            patch.object(start, "run_rig_wizard", return_value=SavedLocally()),
            patch.object(RunEndScreen, "count_down", show),
            patch.object(cogmatrix_service, "PendingSession") as pending_session,
            patch.object(socket.socket, "connect", refuse),
            patch.object(socket.socket, "connect_ex", refuse),
            patch.object(core.context, "_current_mxbiflow", None),
        ):
            run_main(manager)

        self.assertEqual(connections, [])
        pending_session.assert_not_called()
        self.assertEqual(
            [
                json.loads(line)["trial"]
                for result in get_data_dir_path().rglob("result.jsonl")
                for line in result.read_text().splitlines()
            ],
            [1],
        )
        self.assertEqual(summaries[0].animals[0].trials, 1)
        # The file keeps the rest of the configuration and where the subject is now.
        self.assertEqual(
            Configuration.read(get_run_config_path()),
            Configuration.model_validate(CONFIGURATION),
        )

    def test_a_missing_configuration_exits_1_without_a_notification(self) -> None:
        with (
            patch.object(start, "run_rig_wizard", return_value=SavedLocally()),
            patch.object(failures, "notify") as notify,
            self.assertRaises(SystemExit) as raised,
        ):
            run_main(SceneManager())

        self.assertEqual(raised.exception.code, 1)
        notify.assert_not_called()

    def test_an_invalid_configuration_in_the_wizard_exits_1(self) -> None:
        self.write(get_run_config_path(), {"session": {}, "hardware": {"screen": 1}})
        with (
            patch("mxbiflow.ui.wizard.require_application"),
            patch.object(failures, "notify") as notify,
            self.assertRaises(SystemExit) as raised,
        ):
            run_main(SceneManager())

        self.assertEqual(raised.exception.code, 1)
        notify.assert_not_called()


class Panels(TemporaryHome):
    application: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        application = QApplication.instance()
        cls.application = (
            application if isinstance(application, QApplication) else QApplication([])
        )

    def tearDown(self) -> None:
        self.application.processEvents()


class SessionLoadingTests(Panels):
    def setUp(self) -> None:
        super().setUp()
        self.write(get_run_config_path(), CONFIGURATION)

    def open_panel(self) -> ExperimentPanel:
        manager = SceneManager()
        manager.register([Train])
        return ExperimentPanel(manager)

    def saved(self) -> SessionConfig:
        return Configuration.read(get_run_config_path()).session

    def assert_survives_continue(self, panel: ExperimentPanel) -> None:
        panel.button_continue.click()
        [animal] = self.saved().subjects
        self.assertEqual(animal.name, "Mira")
        self.assertEqual(animal.rfid_tag, "t1")
        self.assertEqual(self.saved().unknown_animal_as, "Mira")
        panel.close()

    def test_animals_come_from_the_database_with_their_tag(self) -> None:
        self.write(
            get_database_path(),
            {"experimenter": ["me"], "animals": {"t1": "Mira", "t2": "Kiwi"}},
        )
        panel = self.open_panel()

        combo = panel.group_scene.combo_unknown_animal_as
        self.assertEqual(
            [combo.itemText(i) for i in range(combo.count())], ["Mira", "Kiwi"]
        )
        self.assert_survives_continue(panel)

    def test_a_saved_animal_missing_from_the_database_is_refused(self) -> None:
        before = get_run_config_path().read_text(encoding="utf-8")
        panel = self.open_panel()

        panel.button_continue.click()

        self.assertEqual(panel.result(), 0)
        self.assertIn("Mira not in", panel.label_error.text())
        self.assertEqual(get_run_config_path().read_text(encoding="utf-8"), before)
        panel.close()

    def test_an_animal_under_several_tags_refuses_the_panel(self) -> None:
        self.write(
            get_database_path(),
            {"animals": {"t1": "Mira", "t2": "Kiwi", "t3": "Kiwi"}},
        )

        with self.assertRaisesRegex(
            InvalidConfigError, r"(?s)db.json is invalid.*Kiwi \(t2, t3\)"
        ):
            self.open_panel()

    def test_an_invalid_session_file_refuses_the_panel(self) -> None:
        get_run_config_path().write_text("{", encoding="utf-8")

        with self.assertRaisesRegex(InvalidConfigError, "run.json is invalid"):
            self.open_panel()

    def test_an_animal_card_without_an_animal_is_refused(self) -> None:
        get_run_config_path().unlink()
        panel = self.open_panel()
        panel.group_animals._on_add_animal()  # pyright: ignore[reportPrivateUsage]

        panel.button_continue.click()

        self.assertEqual(panel.result(), 0)
        self.assertFalse(get_run_config_path().exists())
        self.assertIn("needs an animal", panel.label_error.text())
        panel.close()


class WizardAnimalsTests(Panels):
    def setUp(self) -> None:
        super().setUp()
        self.write(
            get_database_path(),
            {"animals": {"t1": "Mira", "k1": "Kiwi"}},
        )

    def test_the_tag_comes_from_the_database(self) -> None:
        panel = ExperimentPanel(SceneManager())
        stale = make_subject(name="Mira", rfid_tag="old")
        panel.group_animals.load_config(
            SessionConfig(unknown_animal_as=stale.name, subjects=(stale,))
        )

        animal = panel.group_animals.result()[-1]
        assert animal is not None
        self.assertEqual(animal.name, "Mira")
        self.assertEqual(animal.rfid_tag, "t1")
        panel.close()

    def test_the_fallback_animal_is_offered_and_saved(self) -> None:
        panel = ExperimentPanel(SceneManager())
        combo = panel.group_scene.combo_unknown_animal_as

        self.assertEqual(
            [combo.itemText(i) for i in range(combo.count())], ["Mira", "Kiwi"]
        )
        kiwi = make_subject(rfid_tag="Kiwi-tag", name="Kiwi")
        config = SessionConfig(unknown_animal_as="Kiwi", subjects=(kiwi,))
        panel.group_scene.load_config(config)
        panel.group_animals.load_config(config)
        panel.button_continue.click()
        saved = Configuration.read(get_run_config_path()).session
        self.assertEqual(saved.unknown_animal_as, "Kiwi")
        panel.close()

    def test_a_fallback_animal_without_a_card_is_refused_with_the_reason(self) -> None:
        panel = ExperimentPanel(SceneManager())
        kiwi = make_subject(rfid_tag="Kiwi-tag", name="Kiwi")
        panel.group_animals.load_config(
            SessionConfig(unknown_animal_as="Kiwi", subjects=(kiwi,))
        )
        panel.group_scene.combo_unknown_animal_as.setCurrentText("Mira")

        panel.button_continue.click()

        self.assertIn("unknown_animal_as", panel.label_error.text())
        self.assertEqual(panel.result(), 0)
        self.assertFalse(get_run_config_path().exists())
        panel.close()


if __name__ == "__main__":
    unittest.main()
