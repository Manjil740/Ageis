"""Offline recognition components for isolated evaluation before listener integration.

The running voice assistant does not import this module yet. Audio and decoding
results are supplied by the caller and are never written to disk by these helpers.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
from typing import Literal

import numpy as np
from numpy.typing import NDArray


SAMPLE_RATE = 16000
Audio = NDArray[np.float32]
QualityIssue = Literal["empty", "non_finite", "too_short", "clipping", "silence"]
CandidateStatus = Literal["accepted", "uncertain", "rejected"]


@lru_cache(maxsize=16)
def _low_pass_kernel(source_rate: int, target_rate: int, radius: int) -> NDArray[np.float64]:
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    cutoff = 0.46 * target_rate / source_rate
    kernel = 2 * cutoff * np.sinc(2 * cutoff * offsets) * np.hanning(len(offsets))
    kernel /= kernel.sum()
    kernel.setflags(write=False)
    return kernel


def _positions(count: int, source_rate: int, target_rate: int) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    old = np.arange(count, dtype=np.float64)
    new = np.arange(round(count * target_rate / source_rate), dtype=np.float64) * (source_rate / target_rate)
    old.setflags(write=False)
    new.setflags(write=False)
    return old, new


_frame_positions = lru_cache(maxsize=16)(_positions)


def resample_mono(samples: Audio, source_rate: int, target_rate: int = SAMPLE_RATE) -> Audio:
    """Reuse filter and interpolation geometry for common short audio frames."""
    if source_rate <= 0 or target_rate <= 0:
        raise ValueError("Audio sample rates must be positive")
    if samples.ndim != 1:
        raise ValueError("Expected mono audio")
    if source_rate == target_rate or not samples.size:
        return samples
    if source_rate > target_rate and samples.size > 2:
        radius = min(24, samples.size - 1)
        kernel = _low_pass_kernel(source_rate, target_rate, radius)
        samples = np.convolve(np.pad(samples, radius, mode="edge"), kernel, mode="valid").astype(np.float32)
    # Cache only frame-sized geometry. Full utterances can be large and vary in
    # length, so caching their positions would increase resident memory needlessly.
    target_count = round(samples.size * target_rate / source_rate)
    geometry = _frame_positions if max(samples.size, target_count) <= 4096 else _positions
    old, new = geometry(samples.size, source_rate, target_rate)
    return np.interp(new, old, samples).astype(np.float32)


@dataclass(frozen=True, slots=True)
class AudioQuality:
    duration_seconds: float
    peak: float
    rms_dbfs: float | None
    clipping_fraction: float
    dc_offset: float
    issue: QualityIssue | None = None


@dataclass(frozen=True, slots=True)
class PreparedAudio:
    samples: Audio
    quality: AudioQuality

    @property
    def usable(self) -> bool:
        return self.quality.issue is None


def prepare_audio(recording: Audio, source_rate: int, *, minimum_seconds: float = 0.18) -> PreparedAudio:
    """Measure native microphone capture and prepare usable speech at 16 kHz.

    Clipping is measured before resampling, which could otherwise mask saturation.
    Quiet but valid speech is retained. Speech-activity detection and personalized
    thresholds require representative microphone samples in the integration phase.
    """
    if source_rate <= 0 or not math.isfinite(minimum_seconds) or minimum_seconds < 0:
        raise ValueError("Invalid audio preparation settings")
    samples = np.asarray(recording, dtype=np.float32)
    if samples.ndim == 2 and samples.shape[1] == 1:
        samples = samples[:, 0]
    if samples.ndim != 1:
        raise ValueError("Expected mono audio")
    duration = samples.size / source_rate
    empty = np.empty(0, dtype=np.float32)
    if not samples.size:
        return PreparedAudio(empty, AudioQuality(duration, 0, None, 0, 0, "empty"))
    if not np.isfinite(samples).all():
        return PreparedAudio(empty, AudioQuality(duration, 0, None, 0, 0, "non_finite"))
    amplitude = np.abs(samples)
    peak = float(amplitude.max())
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    clipping = float(np.mean(amplitude >= .98))
    dc_offset = float(np.mean(samples, dtype=np.float64))
    issue: QualityIssue | None = None
    if clipping >= .08:
        issue = "clipping"
    elif duration < minimum_seconds:
        issue = "too_short"
    elif peak < 1e-5:
        issue = "silence"
    quality = AudioQuality(duration, peak, 20 * math.log10(rms) if rms else None, clipping, dc_offset, issue)
    return PreparedAudio(resample_mono(samples, source_rate) if issue is None else empty, quality)


@dataclass(frozen=True, slots=True)
class SegmentEvidence:
    avg_logprob: float
    compression_ratio: float
    no_speech_prob: float


@dataclass(frozen=True, slots=True)
class CandidateAssessment:
    status: CandidateStatus
    reason: str
    mean_logprob: float | None
    retry_recommended: bool


def assess_candidate(text: str, evidence: tuple[SegmentEvidence, ...], *, speech_seconds: float,
                     already_retried: bool = False) -> CandidateAssessment:
    """Assess decoder evidence without interpreting transcript content as a command.

    Log probabilities are diagnostics, not calibrated probabilities of correctness.
    The conservative retry conditions come from the existing local recognizer.
    """
    if not math.isfinite(speech_seconds) or speech_seconds < 0:
        raise ValueError("Invalid speech duration")
    if any(not all(math.isfinite(value) for value in (row.avg_logprob, row.compression_ratio, row.no_speech_prob))
           or row.compression_ratio < 0 or not 0 <= row.no_speech_prob <= 1 for row in evidence):
        return CandidateAssessment("rejected", "invalid_evidence", None, False)
    mean = sum(row.avg_logprob for row in evidence) / len(evidence) if evidence else None
    retry = not already_retried and .35 <= speech_seconds <= 8
    if not evidence or not text.strip():
        return CandidateAssessment("rejected", "no_transcript", mean, retry)
    if any(row.compression_ratio > 2.4 or row.avg_logprob < -1.5 or
           (row.no_speech_prob > .8 and row.avg_logprob < -.8) for row in evidence):
        return CandidateAssessment("rejected", "unreliable_evidence", mean, retry)
    words = [word.strip(".,!?;:").casefold() for word in text.split()]
    repeated = any(len(words) % size == 0 and words == words[:size] * (len(words) // size)
                   for size in range(2, len(words) // 2 + 1))
    if repeated:
        return CandidateAssessment("uncertain", "repeated_phrase", mean, retry)
    if mean is not None and mean < -.8:
        return CandidateAssessment("uncertain", "low_score", mean, retry)
    return CandidateAssessment("accepted", "usable_evidence", mean, False)
