from pydantic import BaseModel, Field, model_validator


class MXBIDatabase(BaseModel):
    experimenter: list[str] = Field(default_factory=list, frozen=True)
    # RFID tag to animal name, the animals of a local run.
    animals: dict[str, str] = Field(default_factory=dict, frozen=True)

    @model_validator(mode="after")
    def _one_tag_per_animal(self) -> MXBIDatabase:
        # An MXBI animal carries exactly one RFID tag (#300).
        tags: dict[str, list[str]] = {}
        for tag, name in self.animals.items():
            tags.setdefault(name, []).append(tag)
        repeated = [
            f"{name} ({', '.join(t)})" for name, t in tags.items() if len(t) > 1
        ]
        if repeated:
            raise ValueError(
                "each animal must have exactly one RFID tag; "
                f"under several tags: {'; '.join(repeated)}"
            )
        return self
