"""Name movies and TV episodes the way Jellyfin expects, from what the file and folder names already say.

Nothing is looked up online. A file is renamed only when its name (or its folder's) clearly says what it is:
  - an episode marker such as S02E03, 2x03, or "Season 2" folder + "Episode 3", or
  - a movie title with a year, plus a sign that it's a movie and not a home video: the year in brackets,
    release tags such as 1080p or BluRay, or a folder called Movies or Films.
Phone and camera names (IMG_0412, VID_20240812_101500, GOPR0001...) are never treated as movies or shows.

Jellyfin layout:
  Movies/Title (Year)/Title (Year).ext
  Shows/Show Name/Season 02/Show Name - S02E03 - Episode Title.ext
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from . import media

# Tags that only appear in release names. Everything from the first one onward is dropped.
JUNK = {
    "2160p", "1080p", "1080i", "720p", "576p", "480p", "4k", "uhd", "hdr", "hdr10", "hdr10plus", "dv", "dovi",
    "sdr", "bluray", "blu-ray", "bdrip", "brrip", "bdremux", "remux", "web-dl", "webdl", "webrip", "web",
    "hdtv", "pdtv", "dvdrip", "dvdscr", "dvd", "hdrip", "x264", "x265", "h264", "h265", "h.264", "h.265",
    "hevc", "avc", "av1", "xvid", "divx", "aac", "aac2", "ac3", "eac3", "dd5", "ddp5", "dts", "dts-hd",
    "truehd", "atmos", "flac", "10bit", "8bit", "proper", "repack", "extended", "unrated", "uncut", "imax",
    "internal", "limited", "multi", "subbed", "dubbed", "nf", "amzn", "dsnp", "hmax", "atvp", "hulu", "yts",
    "rarbg", "ettv", "eztv",
}
STRONG_JUNK = JUNK - {"web", "dv", "multi", "limited", "internal", "nf", "proper"}

CAMERA = re.compile(r"^(img|vid|mvi|mov|dsc|dscn|dscf|gopr|gp|gx|gh|pxl|dji|cimg|mah|wp|signal|snapchat|"
                    r"screen ?recording|screenrecorder|rpreplay|trim|video)[ _-]?\d|^\d{8}[ _-]\d{6}|^p\d{7}$", re.I)

SMALL_WORDS = {"a", "an", "the", "and", "but", "or", "nor", "of", "in", "on", "at", "to", "for", "by", "vs", "with",
               "from", "as", "de", "la", "le", "et"}
COUNTRY = {"us", "uk", "au", "nz", "ca"}

EP_SXE = re.compile(r"(?i)(?<![a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,3})((?:[ ._-]?-?[ ._-]?e\d{1,3})*)(?![0-9])")
EP_X = re.compile(r"(?i)(?<![a-z0-9])(\d{1,2})x(\d{2,3})((?:-\d{1,2}x\d{2,3}|-\d{2,3})*)(?![0-9a-z])")
EP_WORDS = re.compile(r"(?i)\bseason[ ._-]?(\d{1,2})[ ._-]*(?:episode|ep)[ ._-]?(\d{1,3})\b")
EP_ONLY = re.compile(r"(?i)(?:^|[ ._-])(?:e|ep|episode)[ ._-]?(\d{1,3})(?![0-9])")
SEASON_DIR = re.compile(r"(?i)^(?:season|series|staffel|saison|temporada)[ ._-]?(\d{1,2})$|^s(\d{1,2})$")
YEAR = re.compile(r"(?<![0-9])(19[2-9]\d|20[0-4]\d)(?![0-9])")
DATE_LIKE = re.compile(r"(19|20)\d{2}[-_.](0[1-9]|1[0-2])[-_.](0[1-9]|[12]\d|3[01])|(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])")
MOVIE_DIRS = {"movies", "movie", "films", "film"}
SHOW_DIRS = {"shows", "tv", "tv shows", "tvshows", "series", "tv series"}
SIDECAR_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup"}


@dataclass
class Guess:
    kind: str                       # "movie" | "episode"
    title: str                      # movie title or show name
    year: int | None = None
    season: int | None = None
    episodes: list[int] = field(default_factory=list)
    episode_title: str = ""

    def label(self) -> str:
        if self.kind == "movie":
            return f"{self.title} ({self.year})" if self.year else self.title
        return f"{self.title} {episode_code(self)}"


def episode_code(g: Guess) -> str:
    eps = g.episodes or [0]
    code = f"S{g.season:02d}E{eps[0]:02d}"
    if len(eps) > 1:
        code += f"-E{eps[-1]:02d}"
    return code


# ---------------------------------------------------------------------------------------------------
# Cleaning up the words

def _words(s: str) -> list[str]:
    s = re.sub(r"\[((?:19|20)\d{2})\]", r" (\1) ", s)       # [2022] is a year
    s = re.sub(r"\[(\d{3,4}p)\]", r" \1 ", s)                 # [1080p] is a release tag
    s = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", s)            # [YTS.MX], {tags}
    s = re.sub(r"(?i)\bh\.26([45])", r"h26\1", s)
    s = re.sub(r"\.(?! )", " ", s)                          # dots as separators ("Mr. Robot" keeps its dot)
    s = s.replace("_", " ")
    return [w for w in re.split(r"\s+", s) if w]


def _cut_junk(words: list[str]) -> tuple[list[str], bool]:
    """Drop everything from the first release tag. Returns (words, whether a strong tag was seen)."""
    for i, w in enumerate(words):
        key = w.strip("()[]-,").lower()
        if key in JUNK or re.fullmatch(r"\d{3,4}p", key) or re.fullmatch(r"(dd|ddp|aac|dts)\d(\.\d)?", key):
            strong = any(x.strip("()[]-,").lower() in STRONG_JUNK or re.fullmatch(r"\d{3,4}p", x.strip("()[]-,").lower())
                         for x in words[i:])
            return words[:i], strong
    return words, False


def _tidy(words: list[str]) -> str:
    s = " ".join(words)
    s = re.sub(r"[\s\-–—:,.]+$", "", s)
    s = re.sub(r"^[\s\-–—:,.]+", "", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _title_case(s: str) -> str:
    """Title-case names written all in one case (scene style). Leave names that already have mixed case."""
    letters = [c for c in s if c.isalpha()]
    if letters and any(c.isupper() for c in letters) and any(c.islower() for c in letters):
        return s
    out = []
    parts = s.split(" ")
    for i, w in enumerate(parts):
        lw = w.lower()
        if i and lw in SMALL_WORDS and i != len(parts) - 1:
            out.append(lw)
        elif re.fullmatch(r"[ivx]+", lw) and i:          # roman numerals: Part II
            out.append(w.upper())
        else:
            out.append(w[:1].upper() + w[1:].lower())
    return " ".join(out)


def _show_name(raw: str) -> tuple[str, int | None]:
    words, _ = _cut_junk(_words(raw))
    s = _tidy(words)
    year = None
    m = re.search(r"\(?\b(19[2-9]\d|20[0-4]\d)\)?$", s)
    if m and m.start() > 0:
        year = int(m.group(1))
        s = _tidy(s[: m.start()].split())
    parts = s.split(" ")
    country = None
    if len(parts) > 1 and parts[-1].strip("()").lower() in COUNTRY:
        country = parts.pop().strip("()").upper()
    name = _title_case(" ".join(parts))
    if country:
        name += f" ({country})"
    return name, year


# ---------------------------------------------------------------------------------------------------
# Reading a path

def guess(path: str, root: str) -> Guess | None:
    stem = os.path.splitext(os.path.basename(path))[0]
    rel_dirs = [d for d in os.path.relpath(os.path.dirname(path), root).split(os.sep) if d not in ("", ".")]
    if CAMERA.search(stem.strip()) or re.search(r"(?i)\bsample\b", stem):
        return None
    return _episode(stem, rel_dirs) or _movie(stem, rel_dirs)


def _episode(stem: str, dirs: list[str]) -> Guess | None:
    season = None
    episodes: list[int] = []
    before = after = ""
    m = EP_SXE.search(stem)
    if m:
        season, episodes = int(m.group(1)), [int(m.group(2))]
        episodes += [int(x) for x in re.findall(r"(?i)e(\d{1,3})", m.group(3) or "")]
        before, after = stem[: m.start()], stem[m.end():]
    else:
        m = EP_X.search(stem)
        if m and not YEAR.fullmatch(m.group(1) + m.group(2)):
            season, episodes = int(m.group(1)), [int(m.group(2))]
            episodes += [int(x) for x in re.findall(r"(?:x|-)(\d{2,3})", m.group(3) or "")]
            before, after = stem[: m.start()], stem[m.end():]
        else:
            m = EP_WORDS.search(stem)
            if m:
                season, episodes = int(m.group(1)), [int(m.group(2))]
                before, after = stem[: m.start()], stem[m.end():]
    season_dir_idx = None
    for i in range(len(dirs) - 1, -1, -1):
        sm = SEASON_DIR.match(dirs[i].strip())
        if sm:
            season_dir_idx = i
            if season is None:
                season = int(sm.group(1) or sm.group(2))
            break
    if not episodes and season_dir_idx is not None:
        m = EP_ONLY.search(" " + stem)
        if m:
            episodes = [int(m.group(1))]
            before, after = (" " + stem)[: m.start()], (" " + stem)[m.end():]
        elif re.fullmatch(r"\d{1,3}", stem.strip()):
            episodes, before, after = [int(stem.strip())], "", ""
    if season is None or not episodes:
        return None
    episodes = sorted(set(episodes))

    show, year = _show_name(before)
    if not show:
        # Name comes from the folders: Show/Season 2/file, or Show/file
        cand = dirs[:season_dir_idx] if season_dir_idx is not None else dirs
        cand = [d for d in cand if d.strip().lower() not in SHOW_DIRS]
        if not cand:
            return None
        show, year = _show_name(cand[-1])
        if not show:
            return None
    ep_words, _ = _cut_junk(_words(after))
    ep_title = _tidy(ep_words)
    if ep_title and (re.fullmatch(r"[\W\d_]*", ep_title) or len(ep_title) > 80):
        ep_title = ""
    return Guess("episode", show, year, season, episodes, _title_case(ep_title) if ep_title else "")


def _movie(stem: str, dirs: list[str]) -> Guess | None:
    in_movie_dir = any(d.strip().lower() in MOVIE_DIRS for d in dirs)
    for source in (stem, dirs[-1] if dirs else ""):
        if not source or DATE_LIKE.search(source) or CAMERA.search(source.strip()):
            continue
        g = _movie_from(source, in_movie_dir)
        if g:
            return g
    return None


def _movie_from(name: str, in_movie_dir: bool) -> Guess | None:
    words = _words(name)
    kept, strong = _cut_junk(words)
    text = " ".join(kept)
    years = list(YEAR.finditer(text))
    for m in reversed(years):
        title = _tidy(text[: m.start()].replace("(", " ").split())
        if not title:
            continue
        bracketed = text[max(0, m.start() - 1): m.start()] in ("(", "[") or (
            m.end() < len(text) and text[m.end()] in ")]")
        rest = _tidy(text[m.end():].replace(")", " ").replace("]", " ").split())
        if rest and not strong:
            continue  # "Paris 2019 with Mom": a year in the middle of a sentence
        if not (bracketed or strong or in_movie_dir or len(kept) < len(words)):
            return None
        return Guess("movie", _title_case(title), int(m.group(1)))
    return None


# ---------------------------------------------------------------------------------------------------
# Where it goes

def _existing(root: str, names: set[str], default: str) -> str:
    try:
        for d in os.listdir(root):
            if d.lower() in names and os.path.isdir(os.path.join(root, d)):
                return d
    except OSError:
        pass
    return default


def target_path(g: Guess, src: str, root: str, arrange: bool = True) -> str:
    ext = os.path.splitext(src)[1].lower()
    if g.kind == "movie":
        base = media.clean_stem(g.label())
        if not arrange:
            return os.path.join(os.path.dirname(src), base + ext)
        top = root if os.path.basename(root).lower() in MOVIE_DIRS else os.path.join(root, _existing(root, MOVIE_DIRS, "Movies"))
        return os.path.join(top, base, base + ext)
    show = media.clean_stem(f"{g.title} ({g.year})" if g.year else g.title)
    name = f"{show} - {episode_code(g)}" + (f" - {g.episode_title}" if g.episode_title else "")
    name = media.clean_stem(name)
    if not arrange:
        return os.path.join(os.path.dirname(src), name + ext)
    top = root if os.path.basename(root).lower() in SHOW_DIRS else os.path.join(root, _existing(root, SHOW_DIRS, "Shows"))
    return os.path.join(top, show, f"Season {g.season:02d}", name + ext)


def sidecars(src: str) -> list[tuple[str, str]]:
    """Subtitle files that belong to src: same name, maybe with a language: Movie.srt, Movie.en.srt.
    Returns (path, suffix) where suffix is what follows the video's name, e.g. '.en.srt'."""
    folder, base = os.path.split(src)
    stem = os.path.splitext(base)[0]
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for n in names:
        p = os.path.join(folder, n)
        ext = os.path.splitext(n)[1].lower()
        if ext in SIDECAR_EXTS and n.lower().startswith(stem.lower()) and os.path.isfile(p):
            suffix = n[len(stem):]
            if suffix.startswith(".") and len(suffix) <= 24:
                out.append((p, suffix))
    return out


def plan(path: str, root: str, arrange: bool = True) -> tuple[str | None, str]:
    """(new absolute path or None, what it is in words)."""
    g = guess(path, root)
    if not g:
        return None, "Not named like a movie or show"
    new = target_path(g, path, root, arrange)
    if os.path.normcase(os.path.normpath(new)) == os.path.normcase(os.path.normpath(path)):
        return None, f"{g.label()} · already named well"
    return new, g.label()


def organize(db, root: str, targets: list[str], arrange: bool = True):
    """Rename (and with arrange, move) movies and episodes into a Jellyfin layout, subtitles alongside.
    Journaled as one batch, so Undo puts every file and folder back."""
    from .sanitize import rename_files
    items, subs = [], {}
    for p in targets:
        new, _ = plan(p, root, arrange)
        if new:
            items.append((p, new))
            found = sidecars(p)
            if found:
                subs[p] = found
    return rename_files(db, root, items, label="Name movies and shows", sidecars=subs)
