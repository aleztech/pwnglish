"""Shapes of the structured answers we ask the model for."""
from typing import Literal

from pydantic import BaseModel, Field


class Correction(BaseModel):
    original: str
    # Asked before the verdict; corrections of acceptable phrases are discarded
    native_could_say_it: bool
    category: Literal["incorrect", "unnatural"]
    better: str
    explanation: str
    alternatives: list[str] = Field(max_length=3)
    # Short required field last: long free text at the end can cut arrays short
    from_spanish: bool


class Expression(BaseModel):
    expression: str
    meaning: str
    example: str
    kind: Literal["idiom", "phrasal verb", "collocation", "phrase"]


class Feedback(BaseModel):
    natural_bits: list[str] = Field(max_length=3)
    corrections: list[Correction] = Field(max_length=5)
    native_version: str | None
    expressions: list[Expression] = Field(max_length=3)
    repeat_phrase: str | None


class Hint(BaseModel):
    openings: list[str] = Field(min_length=2, max_length=3)
    phrase: str
    phrase_meaning: str


class Mistake(BaseModel):
    pattern: str
    you_said: str
    say_instead: str


class Landed(BaseModel):
    quote: str
    why: str


class Missed(BaseModel):
    question: str
    why: str
    better: str


class Outcome(BaseModel):
    landed: list[Landed] = Field(max_length=3)
    missed: list[Missed] = Field(max_length=3)
    verdict: str
    decision: Literal["won", "partly", "not yet"]


class Report(BaseModel):
    frequent_mistakes: list[Mistake] = Field(max_length=5)
    expressions: list[Expression] = Field(max_length=5)
    progress: str
    areas_to_improve: list[str] = Field(max_length=4)
    fluency_assessment: str
    estimated_level: Literal["B1", "B2", "B2+", "C1", "C1+", "C2"]
