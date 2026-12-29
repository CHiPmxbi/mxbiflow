from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, Field

from ..audioplayer import AudioPlayer
from ..audioplayer.frequency_response_table import FrequencyResponseTable
from ..detector import (
    BeambreakContinuousDetector,
    Detector,
    DetectorEnum,
    DetectorModel,
    FusionContinuousDetector,
    MockDetector,
    RFIDContinuousDetector,
)
from ..eyetracker import Eyetracker, EyetrackerConfig
from ..eyetracker.registry import create_eyetracker, discover_plugins, eyetracker_model
from ..peripheral.beam_break_sensor import RPIIRBreakBeamSensor
from ..peripheral.camera import Camera
from ..peripheral.rfid import DorsetLID665v42
from ..rewarder import (
    MockRewarder,
    Rewarder,
    RewarderEnum,
    RewarderModel,
    RPIGpioRewarder,
)
from ..screen import Screen
from .mxbi import MXBI

# The eye tracker backends: the mock tracker and the installed plugins (mxbiflow.eyetrackers).
EYETRACKER_PLUGINS = discover_plugins()
if TYPE_CHECKING:
    EyetrackerModel = EyetrackerConfig
else:
    EyetrackerModel = eyetracker_model(EYETRACKER_PLUGINS)


class CameraConfig(BaseModel):
    source: str = Field(default="live", pattern=r"^[a-zA-Z0-9_-]+$")
    backend: Literal["usb", "rpiCamera"] = "usb"


class AudioModel(BaseModel):
    """Format shared by all sounds on the rig."""

    sample_rate_hz: int | None = Field(default=None, gt=0)
    channels: int = Field(default=2, gt=0)


class MXBIModel(BaseModel):
    """The rig hardware."""

    audio: AudioModel = Field(default_factory=AudioModel)
    camera: CameraConfig | None = None
    screen_size: tuple[int, int] = Field(default=(1024, 600), title="Screen size")
    rewarders: list[RewarderModel] = Field(default_factory=list, title="Rewarders")
    detectors: list[DetectorModel] = Field(default_factory=list, title="Detectors")
    eyetrackers: list[EyetrackerModel] = Field(
        default_factory=list, title="Eye trackers"
    )
    frequency_response_table: dict[int, Annotated[int, Field(ge=0, le=100)]] = Field(
        default_factory=dict,
        title="Frequency response table",
        description="Tone frequency (Hz) to master volume (%), for this rig's speaker",
    )


def build_mxbi(config: MXBIModel, logger=None) -> MXBI:
    return MXBI(
        camera=Camera(config.camera.source, backend=config.camera.backend)
        if config.camera
        else None,
        screen_size=Screen(*config.screen_size),
        rewarders=_build_rewarders(config.rewarders, logger),
        detectors=_build_detectors(config.detectors),
        eyetrackers=_build_eyetrackers(config.eyetrackers),
        # An empty table is no table: stages test for None before looking up a volume.
        aplayer=AudioPlayer(
            sample_rate_hz=config.audio.sample_rate_hz,
            channels=config.audio.channels,
            frequency_response_table=FrequencyResponseTable(
                config.frequency_response_table
            )
            if config.frequency_response_table
            else None,
        ),
    )


def _build_rewarders(
    configs: list[RewarderModel],
    logger=None,
) -> dict[int, Rewarder]:

    enabled = [c for c in configs if c.enabled]
    if not enabled:
        raise ValueError("No rewarders configured")

    rewarders = {c.id: _make_rewarder(c, logger) for c in enabled}
    return rewarders


def _make_rewarder(config: RewarderModel, logger=None) -> Rewarder:
    match config.type:
        case RewarderEnum.MOCK:
            return MockRewarder(logger)

        case RewarderEnum.RPI_GPIO:
            return RPIGpioRewarder(config.pin)

        case _:
            raise ValueError(f"Unknown rewarder type: {config.type}")


def _build_detectors(configs: list[DetectorModel]) -> dict[int, Detector]:
    enabled = [c for c in configs if c.enabled]
    if not enabled:
        raise ValueError("No detectors configured")

    detectors = {c.id: _make_detector(c) for c in enabled}
    return detectors


def _make_detector(config: DetectorModel) -> Detector:
    match config.type:
        case DetectorEnum.MOCK:
            return MockDetector()

        case DetectorEnum.RFID_CONTINUOUS:
            rfid_reader = DorsetLID665v42(config.port, config.baudrate)
            return RFIDContinuousDetector(rfid_reader)

        case DetectorEnum.BEAMBREAK_CONTINUOUS:
            sensor = RPIIRBreakBeamSensor(config.pin)
            return BeambreakContinuousDetector(sensor)

        case DetectorEnum.FUSION_CONTINUOUS:
            rfid_reader = DorsetLID665v42(config.port, config.baudrate)
            sensor = RPIIRBreakBeamSensor(config.pin)
            return FusionContinuousDetector(
                rfid_reader,
                sensor,
                poll_interval=config.poll_interval,
                rfid_timeout=config.rfid_timeout,
                beam_break_filter_enabled=config.beam_break_filter_enabled,
                beam_break_filter_duration=config.beam_break_filter_duration,
            )

        case _:
            raise ValueError(f"Unknown detector type: {config.type}")


def _build_eyetrackers(configs: list[EyetrackerConfig]) -> dict[int, Eyetracker]:
    return {c.id: _make_eyetracker(c) for c in configs if c.enabled}


def _make_eyetracker(config: EyetrackerConfig) -> Eyetracker:
    return create_eyetracker(config, EYETRACKER_PLUGINS)
