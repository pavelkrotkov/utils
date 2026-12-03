"""Model contracts and lossless text segmentation, without importing inference libraries."""

import re

MODELS = {
    "qwen": "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16",
    "qwen-8bit": "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit",
    "qwen-native": "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-bf16",
    "ming": "mlx-community/Ming-3.0-tts-0.5B-bf16",
    "f5": "Juanfa/F5-Spanish-MLX-Compat",
    "reverb": "nativ-community/Reverb-TTS-bf16",
}


def f5_duration_frames(reference_samples: int, reference_text: str, text: str, speed: float) -> int:
    """Keep at least one generated frame beyond the reference waveform."""
    reference_frames = reference_samples // 256
    return reference_frames + max(
        1,
        int(
            reference_frames
            * len(text.encode("utf-8"))
            / len(reference_text.encode("utf-8"))
            / speed
        ),
    )


def split_text(text: str, limit: int = 350) -> list[str]:
    """Bound prompts at sentence/word boundaries, retaining unterminated tails.

    Only whitespace is normalized. The same segments go to every backend.
    """
    if limit < 40:
        raise ValueError("Chunk size must be at least 40 characters")
    text = " ".join(text.split())
    pieces = []
    while len(text) > limit:
        boundaries = [m.end() for m in re.finditer(r"[.!?…][»”\"]?(?=\s)", text[:limit])]
        end = boundaries[-1] if boundaries else text.rfind(" ", 0, limit + 1)
        if end <= 0:
            raise ValueError("A word exceeds the chunk size; increase --chunk-chars")
        pieces.append(text[:end])
        text = text[end:].lstrip()
    if text:
        pieces.append(text)
    return pieces
