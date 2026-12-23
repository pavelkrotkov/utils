"""Rank classical recordings using credits and the review title in addition to the shared score."""

from urllib.parse import urlsplit

from tidal_pipeline.normalize import normalize


def _work_score(title, slug, words):
    """Favor shared work names without treating a complete cycle as one volume."""
    evidence = set(slug.split()) | set(normalize(title).split())
    subset = bool(evidence & {"early", "late", "vol", "op", "volume"})
    evidence -= {"the", "and", "of", "no", "in", "for", "etc", "vol", "nos", "a"}
    support = len(words & evidence) / max(1, min(5, len(evidence)))
    precision = len(words & set(slug.split())) / max(1, len(words))
    anchor = normalize(title).split()[:1]
    return (
        0.15 * bool(set(anchor) & words)
        + 0.29 * min(1, support)
        + 0.17 * precision
        - 0.32 * (subset and "complete" in words - evidence)
    )


def _artist_score(artists, credits):
    individual = [set(normalize(credit).split()) for credit in credits]
    actual = set().union(*individual)
    tokens = normalize(artists).split()
    names = set(tokens) - {
        "the",
        "orchestra",
        "symphony",
        "philharmonic",
        "of",
        "and",
        "quartet",
        "trio",
        "various",
        "artists",
    }
    overlap = len(names & actual) / max(1, min(len(names), 3))
    # A named soloist distinguishes recordings with the same orchestra and conductor.
    lead = set(tokens[:2]) & names
    soloist = len(lead) == 2 and any(lead <= person for person in individual)
    return 0.26 * min(1, overlap) + 0.32 * soloist


def _edition_score(hit, year):
    # The catalog date sometimes belongs to an older edition.
    recent = hit.release_date[:4] in {str(year), str(year - 1)} or str(year) in hit.copyright
    old = hit.release_date[:4].isdigit() and int(hit.release_date[:4]) < year - 1
    return 0.19 * recent - 0.28 * (old and not recent)


def rank_candidates(row, hits, year):
    from tidal_pipeline.albums import AlbumInput
    from tidal_pipeline.client import AlbumHit
    from tidal_pipeline.match import score_candidate

    title, credits, _, review = row
    artists, _, label = credits.rpartition("(")
    if not artists:
        artists, label = credits, ""
    album = AlbumInput(title=title, performers=[artists], label=label.rstrip(")"), year=str(year))
    slug = normalize(urlsplit(review).path.rstrip("/").split("/")[-1])

    def score(h):
        hit = AlbumHit.from_dict(h)
        base, _ = score_candidate(album, hit)
        if hit.album_type == "SINGLE":
            return base
        return (
            base
            + _artist_score(artists, hit.artists)
            + _work_score(title, slug, set(normalize(hit.title).split()))
            + _edition_score(hit, year)
        )

    return sorted(hits.values(), key=score, reverse=True)
