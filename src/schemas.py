"""Pydantic data contracts shared across all pipeline stages."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator


class BriefConfig(BaseModel):
    """Input configuration for a single documentary episode (brief.json)."""

    episode_id: str = Field(..., min_length=1, description="Unique episode identifier")
    title: str = Field(..., min_length=1, description="Episode title")
    topic: str = Field(..., min_length=5, description="Core documentary topic and angle")
    target_duration_minutes: float = Field(
        ..., gt=0.0, le=120.0, description="Target video duration in minutes"
    )
    language: str = Field(default="en", min_length=2, description="ISO language code")
    voice: str = Field(
        default="en-US-AndrewNeural",
        min_length=3,
        description="edge-tts neural voice identifier",
    )
    tone: str = Field(
        default="serious, investigative documentary",
        description="Narrative tone and style",
    )
    era_context: str = Field(
        ..., min_length=3, description="Historical or thematic era context for visual matching"
    )
    search_era_keywords: list[str] = Field(
        ..., min_length=1, description="Era-specific search keywords for asset fetching"
    )
    bgm_mood: str = Field(
        default="ambient documentary", description="Preferred background music mood"
    )
    include_subtitles: bool = Field(
        default=True, description="Whether to generate SRT subtitles"
    )
    notes: str = Field(default="", description="Optional editorial notes")

    # Fase S3 Studio & Multi-Canvas extensions (all optional with backward-compatible defaults)
    canvas_format: Literal["landscape", "portrait"] = Field(
        default="landscape", description="landscape (1920x1080) or portrait (1080x1920)"
    )
    upload_target: Literal["youtube_main", "youtube_shorts"] = Field(
        default="youtube_main", description="Target YouTube format"
    )
    style_preset_id: Optional[str] = Field(default=None)
    custom_system_prompt: Optional[str] = Field(default=None)
    hook_angle: Optional[str] = Field(default=None)
    forbidden_cliches: list[str] = Field(default_factory=list)
    bgm_track: Optional[str] = Field(default=None)
    font_preset: Optional[str] = Field(default=None)
    sources_enabled: list[str] = Field(
        default_factory=lambda: ["wikimedia", "prelinger", "pixabay", "pexels"]
    )
    burn_subtitles: bool = Field(default=False)
    include_end_credits: bool = Field(default=True)

    # Fase S6 Gemini TTS extensions (all optional with backward-compatible defaults)
    tts_provider: Literal["edge_tts", "gemini_tts"] = Field(default="edge_tts")
    tts_mode: Literal["single", "dialogue"] = Field(default="single")
    tts_style: Optional[str] = Field(default=None)
    speaker_voices: dict[str, str] = Field(
        default_factory=lambda: {"Speaker 1": "Charon", "Speaker 2": "Leda"}
    )
    enable_vocal_tags: bool = Field(default=False)
    tts_fallback_edge: bool = Field(default=True)

    # Fase S7 Halal & Modest Visual/Audio Guardrail extensions (backward-compatible)
    visual_guardrail_mode: Literal["off", "halal_modest", "objects_only", "custom"] = Field(
        default="off"
    )
    negative_visual_prompts: list[str] = Field(default_factory=list)
    guardrail_sensitivity: Literal["standard", "strict"] = Field(default="standard")
    audio_mode: Literal["bgm", "voice_only", "ambient_sfx"] = Field(default="bgm")
    ambient_track: Optional[str] = Field(default=None)

    # Fase S8 Cinematic Auto-Polish (Zero-CapCut) extensions (backward-compatible)
    show_archive_badge: bool = Field(default=True)
    show_chapter_lower_third: bool = Field(default=True)
    chapter_transition_style: Literal["lower_third", "clean_title_card", "none"] = Field(
        default="lower_third"
    )
    color_grade_preset: Literal["none", "engineering_slate", "documentary_warm", "archival_film"] = (
        Field(default="none")
    )
    enable_hook_pacing: bool = Field(default=False)
    enable_stat_callouts: bool = Field(default=False)
    enable_auto_sfx: bool = Field(default=False)
    enable_room_tone_fallback: bool = Field(default=True)

    # Patch S8.2 Aspect & Pillarbox Guard extensions (backward-compatible)
    prevent_pillarbox: bool = Field(default=True)
    max_aspect_distortion: float = Field(default=1.65, gt=1.0, le=5.0)

    # Fase S9 Autonomous Editorial Engine extensions (backward-compatible)
    enable_fact_grounding: bool = Field(default=False)
    enable_vision_qc: bool = Field(default=False)
    vision_qc_max_retries: int = Field(default=1, ge=0, le=5)

    # Patch S9.6 Companion YouTube Shorts extensions (backward-compatible)
    companion_of: Optional[str] = Field(default=None)
    portrait_framing: Literal["smart_crop_pan", "blur_fit"] = Field(default="smart_crop_pan")

    # Patch S10.1 / S10.2 Remotion Motion Diagram Engine extensions (backward-compatible)
    enable_motion_diagrams: bool = Field(default=False)
    motion_diagram_ratio: float = Field(default=0.25, ge=0.10, le=0.45)

    @model_validator(mode="before")
    @classmethod
    def _sync_asset_sources_alias(cls, data: Any) -> Any:
        if isinstance(data, dict) and "asset_sources" in data and "sources_enabled" not in data:
            data = dict(data)
            data["sources_enabled"] = data["asset_sources"]
        return data

    @property
    def asset_sources(self) -> list[str]:
        return self.sources_enabled


class ChapterOutline(BaseModel):
    """Single chapter entry inside outline.json."""

    chapter_number: int = Field(..., ge=1)
    title: str = Field(..., min_length=1)
    summary: str = Field(..., min_length=5)
    target_words: int = Field(..., ge=20)
    visual_keywords: list[str] = Field(..., min_length=3, max_length=6)


class OutlineData(BaseModel):
    """Structured documentary outline generated from brief.json (outline.json)."""

    episode_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    total_target_words: int = Field(..., ge=50)
    chapters: list[ChapterOutline] = Field(..., min_length=1)


class AssetMetadata(BaseModel):
    """Sidecar metadata stored alongside each asset in vault/media/ (<file>.meta.json)."""

    filename: str = Field(..., min_length=1)
    media_type: Literal["image", "video"]
    title: str = Field(..., min_length=1)
    source_name: str = Field(..., min_length=1)
    creator: str = Field(default="Unknown")
    license: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    width: Optional[int] = Field(default=None, ge=1)
    height: Optional[int] = Field(default=None, ge=1)
    duration_sec: Optional[float] = Field(default=None, ge=0.0)
    keywords: list[str] = Field(default_factory=list)
    source_episodes: list[str] = Field(default_factory=list)
    vision_flags: list[str] = Field(default_factory=list)
    vision_has_human: bool = Field(default=False)


class VisualBeat(BaseModel):
    """Single visual beat aligned to narration timestamps in visual_plan.json."""

    beat_index: int = Field(..., ge=1)
    start_sec: float = Field(..., ge=0.0)
    end_sec: float = Field(..., gt=0.0)
    duration_sec: float = Field(..., gt=0.0)
    narration_text: str = Field(..., min_length=1)
    chapter_number: int = Field(default=1, ge=1)
    chapter_title: str = Field(default="")
    is_chapter_start: bool = Field(default=False)
    asset_filename: str = Field(..., min_length=1)
    media_type: Literal["image", "video", "motion_diagram"]
    asset_type: Optional[Literal["image", "video", "motion_diagram"]] = Field(default=None)
    diagram_spec: Optional[dict[str, Any]] = Field(default=None)
    similarity_score: float
    clip_start_sec: Optional[float] = Field(default=None, ge=0.0)
    video_start_sec: Optional[float] = Field(default=None, ge=0.0)
    motion_effect: str = Field(default="ken_burns_in")
    source_badge_text: str = Field(default="")
    archive_label: str = Field(default="")
    camera_motion: Optional[str] = Field(default=None)
    stat_callout: Optional[dict[str, Any]] = Field(default=None)
    vision_qc_status: str = Field(default="")
    vision_qc_note: str = Field(default="")
    candidate_backups: list[str] = Field(default_factory=list)
    fallback_asset: Optional[str] = Field(default=None)

    @model_validator(mode="before")
    @classmethod
    def _sync_motion_diagram_type(cls, data: Any) -> Any:
        if isinstance(data, dict):
            asset_type = data.get("asset_type")
            media_type = data.get("media_type")
            if asset_type == "motion_diagram" or media_type == "motion_diagram":
                data = dict(data)
                data["media_type"] = "motion_diagram"
                if not data.get("asset_filename"):
                    data["asset_filename"] = "motion_diagram"
        return data

    @model_validator(mode="after")
    def _validate_timestamps(self) -> "VisualBeat":
        if self.end_sec <= self.start_sec:
            raise ValueError("end_sec must be greater than start_sec")
        return self


class VisualPlan(BaseModel):
    """Complete visual plan for an episode (visual_plan.json)."""

    episode_id: str = Field(..., min_length=1)
    total_duration_sec: float = Field(..., gt=0.0)
    beats: list[VisualBeat] = Field(..., min_length=1)


class UsageHistory(BaseModel):
    """Tracks asset usage across episodes to enforce 5-episode anti-repeat."""

    episodes: list[str] = Field(default_factory=list)
    asset_usage: dict[str, list[str]] = Field(default_factory=dict)

    def is_recently_used(
        self,
        asset_filename: str,
        current_episode_id: str,
        window: int = 5,
        ignore_episodes: Optional[set[str]] = None,
    ) -> bool:
        """Return True if asset was used in the last `window` episodes (excluding current/ignored)."""
        ignore = ignore_episodes or set()
        prior_episodes = [ep for ep in self.episodes if ep != current_episode_id and ep not in ignore]
        recent_window = set(prior_episodes[-window:])
        used_in = set(self.asset_usage.get(asset_filename, []))
        return bool(recent_window & used_in)

    def record_episode(self, episode_id: str, asset_filenames: list[str]) -> None:
        """Record assets used by an episode."""
        if episode_id not in self.episodes:
            self.episodes.append(episode_id)
        for fname in asset_filenames:
            eps = self.asset_usage.setdefault(fname, [])
            if episode_id not in eps:
                eps.append(episode_id)
