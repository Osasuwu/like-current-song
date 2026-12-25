from dataclasses import dataclass, field


@dataclass(frozen=True)
class TrackLink:
    """A track's page on its service, shown wherever its name is (#343).

    `text` is the service's own wording for the link, so a host shows it as
    it is and never has to know which service it came from.
    """

    url: str
    text: str


@dataclass(frozen=True)
class CurrentTrack:
    """What a MusicProvider returns when something is playing.

    `provider_track_id` is opaque to the host and only meaningful inside
    the producing provider — IDs do not cross providers.
    """

    provider: str
    provider_track_id: str
    title: str
    artists: tuple[str, ...]
    artist_ids: tuple[str, ...] = ()
    album: str | None = None
    # Set by a provider whose service asks for a link next to a track's name
    # (Spotify Developer Policy II.4); None shows the name alone.
    link: TrackLink | None = None
    # Length of the track in milliseconds when the provider reports it; None
    # when it does not (the `min_duration` pre-like rule leaves those alone).
    duration_ms: int | None = None


@dataclass
class LikeContext:
    """Mutable bag passed down the like pipeline.

    Storage and PostLikeActions land in #22 / #23 — the fields are reserved
    here so the pipeline shape doesn't churn when they arrive.
    """

    track: "CurrentTrack"
    like_count: int | None = None
    music_provider: object | None = None
    extras: dict[str, object] = field(default_factory=dict)
