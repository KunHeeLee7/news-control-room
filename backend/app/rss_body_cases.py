"""Frozen before inference. Federal Reserve Board, 2026-12-27 capture, ET release dates.

See docs/RSS-7.0-E-본문분석.md. Hash the parsed title, UTC timestamp, and body,
separated by newlines. The hash pins the reviewed text, not the changing HTML.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    digest: str
    kind: str
    action: str | None = None
    lower_bp: int | None = None
    upper_bp: int | None = None


CASES = {
    "20260709a": Case("a72bf99c8c162396732cf130fa7e661cfdb0ccee04c9b5c45a91227e1cbc5ff3", "task_force"),
    "20260714a": Case(
        "67d89f691ae36fd71681df80e2a230bd89eebfc1adcbc45cfcf1047039c29510", "discount_minutes"
    ),
    "20260729a": Case(
        "45755683a249ec2a9914ca0d8f8a352b64715ceaf2af7f8631710fd5067351d2", "decision", "hold", 350, 375
    ),
    "20260819a": Case(
        "b86b9a9739f4fefc1a1ef12df58b3205f36cb2892d73f7b4162aa370348f68bd", "fomc_minutes"
    ),
    "20260825a": Case(
        "1c7ea1c6ac953dd7f1f6f0c5f719fdce4e4b4fd56485f67de810e4b5d41e35b4", "discount_minutes"
    ),
    "20260916a": Case(
        "c366759fe49d520712d694daf65b239bce3ca27cdb42628af20a183efb6a2a8e", "decision", "raise", 375, 400
    ),
    "20260916b": Case("9edb78f63740ba65ffba9442026dd1dc45953d08701673855ded680769079edc", "projection"),
    "20261007a": Case(
        "bb7814e31c7d6bcbcb5224ea586c785f06c450f884aff45760f78073432644f3", "fomc_minutes"
    ),
    "20261013a": Case(
        "e530acf09f7aae9cd681ac18f45707a628114b69ab47980c0cacf6f42c49d478", "discount_minutes"
    ),
    "20261028a": Case(
        "f62f77044c0c9095442fc52de0427d9b451c919ae16806c682ee131be65c8e46", "decision", "hold", 375, 400
    ),
    "20261112a": Case("7459bf621e2e0c6a552984df84c80f8c007b16ebf4073705bfff7fe7a005fe51", "schedule"),
    "20261118a": Case(
        "c7f28047039405d2d44c656792969583dc545fe6dd95f85de5c54b296ab464b0", "fomc_minutes"
    ),
    "20261124a": Case(
        "a75187abbd3a9cbf720137f7aa4b402dd84c4f1ad772990e60ebc27855205483", "discount_minutes"
    ),
    "20261209a": Case(
        "63a72026f2daec2dd52d086b9ed707f50bf8d4b5dd8a1d01440f981a8019d9ee", "decision", "raise", 400, 425
    ),
    "20261209b": Case("469509367559030bfdbf277f2968e2477b8a766acf6edad18b0803d9355210a3", "projection"),
}
