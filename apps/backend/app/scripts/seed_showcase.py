"""Showcase seed: ten hand-built tournaments, eight named demo accounts, and real generated artwork.

What it creates (all deterministic, keyed by slug / username, so it is safe to re-run):

  * Accounts: organizers `alex.organizer` (Apex Football League), `priya.organizer` (Metro Premier Cup),
    `marcus.organizer` (Capital Sports Federation), `elena.organizer` (Emerald Coast Council), and one scorer each
    (`sam`, `maya`, `tomas`, `lucia`, tenancy rule: a scorer belongs to one organizer). The existing superadmin is
    never created, changed or printed.
  * 4 completed (champion crowned): Winter Invitational 2025, Autumn Premier Shield 2025 (QF-SF-Final, final decided
    on penalties), Coastal Federation Cup 2025, Capital City Super Trophy 2026.
  * 2 running: Apex Champions Cup 2026 (knockout stage, 2 matches live) and Metro Premier League 2026 (group
    stage, 1 match live).
  * 4 upcoming: Summer Youth Super Cup, Continental Club Challenge, Emerald Coast Derby Series, National Founders Cup.
    Rosters, group draws and future-dated fixtures, nothing played. They are stored with status "active" because the
    platform's status enum is only draft | active | completed and drafts are hidden from the public hub.
  * Every played fixture has lineups (7 starters + bench) and chronological goal / assist / card / POTM events.
    Standings, player statistics, bracket and tournament stage come from the app's own services.
  * Crests, illustrated player portraits, logos and banners are rendered with Pillow (see showcase_art.py).

Media modes (`--media`):
  inline  (default) PNG/WebP embedded as data URIs. Nothing leaves the database; no R2 needed.
  r2      uploaded through StorageService to tournaments/<id>/<category>/<uuid>.<ext>, CDN URLs stored.

Re-running never duplicates anything. Existing showcase tournaments are skipped, and the "live right now"
clocks are re-anchored so the live matches keep ticking realistically. `--reset-showcase` removes only the
showcase accounts and tournaments (and their R2 folders) before rebuilding.

Production extras:
  * SHOWCASE_DEMO_PASSWORD   password for the eight demo accounts. REQUIRED (>= 16 chars) for production or any
                             remote MongoDB; the public default is only ever used against a local database.
                             It is never printed. Existing showcase accounts are re-keyed to it.
  * --reanchor-only          only moves the live matches' kick-off times (no seeding, no R2); meant for a scheduler
  * --placeholder {delete,hide,keep}   what to do with the empty migration-created default tournament
  * --media r2 aborts unless R2_PUBLIC_BASE_URL is https://, and HEAD-checks a sample of uploaded CDN URLs

Safety: refuses a database whose name contains "test", and refuses ENVIRONMENT=production or any non-local
MongoDB (Atlas) unless --allow-production is given. Pair that with --media r2 for the live site.

Usage (from apps/backend):
    ./.venv/bin/python -m app.scripts.seed_showcase
    ./.venv/bin/python -m app.scripts.seed_realistic_demo --showcase            # same thing
    ./.venv/bin/python -m app.scripts.seed_showcase --reset-showcase
    ./.venv/bin/python -m app.scripts.seed_showcase --dry-run
    # live (deliberate): MONGO_URI=<atlas> R2_*=<bucket> ... --allow-production --media r2 --reset-showcase
"""

import argparse
import asyncio
import base64
import hashlib
import os
import random
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from beanie import PydanticObjectId

from app.core.config import get_settings
from app.core.database import close_db, get_client, init_db
from app.core.security import hash_password, verify_password
from app.models import (
    Group,
    GroupTeam,
    Match,
    MatchEvent,
    MatchLineup,
    Player,
    PlayerStatistics,
    Team,
    Tournament,
    TournamentConfig,
    TournamentStanding,
    User,
    UserRole,
)
from app.scripts import showcase_art as art
from app.scripts.seed_realistic_demo import (
    DEMO_PASSWORD,
    FIRST,
    LAST,
    Build,
    Seeder,
    Spec,
    TeamCtx,
    _player_statistics,
    bulk_insert,
    slugify,
    verify,
)
from app.services.standings import recalculate_group_standings
from app.services.storage import get_storage_service
from app.services.tournament_stage import refresh_tournament_stage

STATE_ID = "showcase"
SEED = 20260527
SHOWCASE_PASSWORD = DEMO_PASSWORD
STARTERS = 7
SQUAD_NUMBERS = [1, 3, 4, 5, 7, 8, 9, 10, 11, 14]  # ten outfield players plus the manager

PASSWORD_ENV = "SHOWCASE_DEMO_PASSWORD"
MIN_PASSWORD_LENGTH = 16
PHOTOLESS_NUMBER = 14  # the #14 of one club in two tournaments has no portrait, so the fallback avatar is on show
LIVE_SLOT_SECONDS = 1800  # the re-anchored live minute changes every half hour

ORGANIZERS = {
    "alex": ("alex.organizer", "Apex Football League"),
    "priya": ("priya.organizer", "Metro Premier Cup"),
    "marcus": ("marcus.organizer", "Capital Sports Federation"),
    "elena": ("elena.organizer", "Emerald Coast Council"),
}
SCORERS = {"alex": "sam.scorer", "priya": "maya.scorer", "marcus": "tomas.scorer", "elena": "lucia.scorer"}  # each scorer belongs to one organizer (tenancy rule)


@dataclass
class ShowcaseDef:
    name: str
    season: str
    owner: str  # key into ORGANIZERS
    kind: str  # active | completed | upcoming (public, nothing played yet) | draft (private)
    stage: str  # expected stage after the seed
    desc: str
    subtitle: str
    color: str
    groups: int
    per: int
    qualifiers: int
    fmt: str
    half: int
    clubs: list  # (name, short, primary, secondary)
    live: str = "none"
    friendlies: int = 0
    extra_live: bool = False  # promote the upcoming friendly to a second live match
    cancelled_friendly: bool = False  # add a friendly that was called off
    ended: str = ""  # completed tournaments: the date of the final (YYYY-MM-DD)
    final_penalties: bool = False  # the final goes to a shootout
    photoless_team: int = -1  # index of the club whose #14 has no portrait (fallback avatar), -1 for none
    variant: int = 0
    index: int = 0

    @property
    def slug(self) -> str:
        return slugify(self.name)


SHOWCASE = [
    ShowcaseDef(
        name="Apex Champions Cup 2026", season="2026", owner="alex", kind="active", stage="semis",
        desc="8 clubs in 2 groups of 4. All four per group advance into a full Quarter-final, Semi-final and Final bracket.",
        subtitle="Apex Football League  -  Knockout stage", color="#10B981", groups=2, per=4, qualifiers=4,
        fmt="quarters_semis_final", half=25, live="live", friendlies=2, extra_live=True, cancelled_friendly=True,
        variant=0, photoless_team=1,
        clubs=[
            ("Northgate Rovers", "NGR", "#DC2626", "#FBBF24"), ("Harborside United", "HBU", "#2563EB", "#FFFFFF"),
            ("Ironbridge Athletic", "IBA", "#0F766E", "#FDE68A"), ("Summit Strikers", "SMS", "#7C3AED", "#F59E0B"),
            ("Delta Wanderers", "DLW", "#EA580C", "#0B0F14"), ("Royal Albion", "RAL", "#1D4ED8", "#E2E8F0"),
            ("Lakeside Town", "LKT", "#16A34A", "#FFFFFF"), ("Cobalt City", "CBC", "#0891B2", "#FB7185"),
        ],
    ),
    ShowcaseDef(
        name="Metro Premier League 2026", season="2026", owner="priya", kind="active", stage="group",
        desc="6 clubs in 2 groups of 3. The top two in each group reach the semi-finals.",
        subtitle="Metro Premier Cup  -  Group stage", color="#3B82F6", groups=2, per=3, qualifiers=2,
        fmt="semis_final", half=20, live="live", friendlies=1, variant=1, photoless_team=2,
        clubs=[
            ("Metro Dynamos", "MDY", "#0EA5E9", "#0B0F14"), ("Eastside Rapids", "ESR", "#E11D48", "#FFFFFF"),
            ("Parkview Olympic", "PVO", "#65A30D", "#FEF08A"), ("Crown Harriers", "CRH", "#9333EA", "#FFFFFF"),
            ("Quayside Celtic", "QSC", "#15803D", "#FBBF24"), ("Union Sporting", "UNS", "#F59E0B", "#1E3A8A"),
        ],
    ),
    ShowcaseDef(
        name="Winter Invitational 2025", season="2025", owner="alex", kind="completed", stage="champions",
        desc="6 clubs, 2 groups of 3, semi-finals and a final. Played in December 2025; the champion is crowned.",
        subtitle="Apex Football League  -  Season archive", color="#F59E0B", groups=2, per=3, qualifiers=2,
        fmt="semis_final", half=25, friendlies=1, variant=3, ended="2025-12-21",
        clubs=[
            ("Frostfield FC", "FFC", "#38BDF8", "#0B0F14"), ("Evergreen Athletic", "EVA", "#059669", "#FDE047"),
            ("Redwood Rangers", "RWR", "#B91C1C", "#FFFFFF"), ("Granite Bay United", "GBU", "#475569", "#F97316"),
            ("Aurora Sporting", "AUS", "#C026D3", "#FDE68A"), ("Blackthorn Albion", "BTA", "#1F2937", "#10B981"),
        ],
    ),
    ShowcaseDef(
        name="Summer Youth Super Cup 2026", season="2026", owner="priya", kind="upcoming", stage="group",
        desc="Under-16 invitational, 8 academies in 2 groups of 4. Groups are drawn and the fixtures are scheduled.",
        subtitle="Metro Premier Cup  -  Starts soon", color="#EC4899", groups=2, per=4, qualifiers=2,
        fmt="semis_final", half=20, variant=2, friendlies=1,
        clubs=[
            ("Sunrise Academy", "SRA", "#F97316", "#FFFFFF"), ("Maple Juniors", "MPJ", "#DC2626", "#FDE68A"),
            ("Harbour Youth", "HRY", "#0284C7", "#E2E8F0"), ("Oakridge Cadets", "OKC", "#166534", "#FBBF24"),
            ("Skyline Stars", "SLS", "#6D28D9", "#F0ABFC"), ("Brightwater FC", "BWF", "#0D9488", "#0B0F14"),
            ("Pinecrest Rising", "PCR", "#BE185D", "#FFFFFF"), ("Valley Rovers", "VLR", "#CA8A04", "#1E293B"),
        ],
    ),
]
SHOWCASE += [
    ShowcaseDef(
        name="Autumn Premier Shield 2025", season="2025", owner="alex", kind="completed", stage="champions",
        desc="8 clubs in 2 groups of 4, all advance into quarter-finals, semi-finals and a final decided on penalties.",
        subtitle="Apex Football League  -  Season archive", color="#EA580C", groups=2, per=4, qualifiers=4,
        fmt="quarters_semis_final", half=25, friendlies=1, variant=5, ended="2025-10-26", final_penalties=True,
        clubs=[
            ("Westbridge Wanderers", "WBW", "#1E3A8A", "#FACC15"), ("Kingsley Albion", "KGA", "#B91C1C", "#FFFFFF"),
            ("Marlow Athletic", "MLA", "#047857", "#FDE68A"), ("Stonebridge City", "SBC", "#0369A1", "#E0F2FE"),
            ("Hawthorn Rovers", "HWR", "#7E22CE", "#FDE047"), ("Ashford Town", "ASF", "#EA580C", "#1E293B"),
            ("Fairhaven Dynamo", "FHD", "#0F172A", "#38BDF8"), ("Redcliffe United", "RCU", "#DC2626", "#0B0F14"),
        ],
    ),
    ShowcaseDef(
        name="Coastal Federation Cup 2025", season="2025", owner="elena", kind="completed", stage="champions",
        desc="6 coastal clubs, 2 groups of 3, semi-finals and a final. The champion is crowned.",
        subtitle="Emerald Coast Council  -  Season archive", color="#0EA5E9", groups=2, per=3, qualifiers=2,
        fmt="semis_final", half=20, friendlies=1, variant=7, ended="2025-08-17",
        clubs=[
            ("Seabrook FC", "SBK", "#0EA5E9", "#FFFFFF"), ("Driftwood Athletic", "DWA", "#A16207", "#FEF3C7"),
            ("Tidewater United", "TWU", "#0D9488", "#CCFBF1"), ("Lighthouse Rovers", "LHR", "#E11D48", "#FFE4E6"),
            ("Marina Sporting", "MRS", "#2563EB", "#FBBF24"), ("Saltmarsh Town", "SMT", "#4D7C0F", "#ECFCCB"),
        ],
    ),
    ShowcaseDef(
        name="Capital City Super Trophy 2026", season="2026", owner="marcus", kind="completed", stage="champions",
        desc="8 city clubs in 2 groups of 4. The top two in each group reached the semi-finals; the champion is crowned.",
        subtitle="Capital Sports Federation  -  Season archive", color="#B45309", groups=2, per=4, qualifiers=2,
        fmt="semis_final", half=25, friendlies=1, variant=9, ended="2026-06-14",
        clubs=[
            ("Capital Lions", "CPL", "#B45309", "#FDE68A"), ("Parliament Hill", "PHL", "#1D4ED8", "#E2E8F0"),
            ("Riverside Royals", "RSR", "#BE123C", "#FFFFFF"), ("Metropolitan Union", "MTU", "#0F766E", "#FACC15"),
            ("Northern Line", "NLN", "#4338CA", "#FCA5A5"), ("Old Town Athletic", "OTA", "#166534", "#FEF9C3"),
            ("Docklands FC", "DKL", "#0369A1", "#FB923C"), ("Southbank Strikers", "SBS", "#7C2D12", "#FED7AA"),
        ],
    ),
    ShowcaseDef(
        name="Continental Club Challenge 2026", season="2026", owner="priya", kind="upcoming", stage="group",
        desc="8 clubs from across the region, 2 groups of 4. Groups are drawn and the fixtures are scheduled.",
        subtitle="Metro Premier Cup  -  Starts soon", color="#2563EB", groups=2, per=4, qualifiers=2,
        fmt="semis_final", half=25, friendlies=1, variant=4,
        clubs=[
            ("Nordic Stars", "NDS", "#1E40AF", "#BFDBFE"), ("Iberia Sporting", "IBS", "#DC2626", "#FDE047"),
            ("Alpine Rangers", "ALR", "#15803D", "#FFFFFF"), ("Baltic Wanderers", "BLW", "#0891B2", "#F8FAFC"),
            ("Danube United", "DNU", "#9D174D", "#FBCFE8"), ("Adriatic Athletic", "ADA", "#1D4ED8", "#FFFFFF"),
            ("Carpathian FC", "CRP", "#CA8A04", "#1C1917"), ("Aegean Town", "AGT", "#0E7490", "#FDBA74"),
        ],
    ),
    ShowcaseDef(
        name="Emerald Coast Derby Series 2026", season="2026", owner="elena", kind="upcoming", stage="group",
        desc="6 local rivals, 2 groups of 3, derby fixtures scheduled across the coast.",
        subtitle="Emerald Coast Council  -  Starts soon", color="#059669", groups=2, per=3, qualifiers=2,
        fmt="semis_final", half=20, friendlies=1, variant=6,
        clubs=[
            ("Emerald Bay FC", "EBF", "#059669", "#ECFDF5"), ("Palmetto United", "PMU", "#F59E0B", "#14532D"),
            ("Coral Harbour", "CHB", "#F43F5E", "#FFF1F2"), ("Sandbar Rovers", "SBR", "#D97706", "#FFFFFF"),
            ("Mangrove Athletic", "MGA", "#166534", "#BBF7D0"), ("Breakwater Sporting", "BWS", "#1E40AF", "#FDE68A"),
        ],
    ),
    ShowcaseDef(
        name="National Founders Cup 2026", season="2026", owner="marcus", kind="upcoming", stage="group",
        desc="6 founding clubs, 2 groups of 3. Groups are drawn and the fixtures are scheduled.",
        subtitle="Capital Sports Federation  -  Starts soon", color="#BE185D", groups=2, per=3, qualifiers=2,
        fmt="semis_final", half=20, friendlies=1, variant=8,
        clubs=[
            ("Founders Park", "FPK", "#7F1D1D", "#FDE68A"), ("Liberty Rovers", "LBR", "#1E3A8A", "#FCA5A5"),
            ("Heritage United", "HRT", "#4C1D95", "#E9D5FF"), ("Pioneer Athletic", "PNA", "#B45309", "#FFFFFF"),
            ("Union Square", "USQ", "#0F766E", "#FDE047"), ("Republic Town", "RPT", "#BE185D", "#F1F5F9"),
        ],
    ),
]
for _i, _d in enumerate(SHOWCASE):
    _d.index = _i


# ----------------------------------------------------------------------------------------------- images


@dataclass
class ImageJob:
    doc: object
    attr: str
    category: str  # crests | photos | logos | banners
    data: bytes
    mime: str


def _data_uri(data: bytes, mime: str) -> str:
    return f"data:{mime};base64," + base64.b64encode(data).decode()


async def resolve_images(jobs: list[ImageJob], tournament_id: PydanticObjectId, media: str) -> list[str]:
    """Stores each image and sets the URL on its document. Returns the URLs written."""
    if media == "r2":
        storage = get_storage_service()
        gate = asyncio.Semaphore(8)

        async def upload(job: ImageJob) -> str:
            async with gate:
                out = await storage.upload_image(job.data, str(tournament_id), job.category)
            setattr(job.doc, job.attr, out.url)
            return out.url

        return list(await asyncio.gather(*(upload(j) for j in jobs)))
    urls = []
    for job in jobs:
        url = _data_uri(job.data, job.mime)
        setattr(job.doc, job.attr, url)
        urls.append(url)
    return urls


def require_public_media_url(settings) -> None:
    base = (settings.r2_public_base_url or "").strip()
    if not base.startswith("https://"):
        raise SystemExit("--media r2 needs R2_PUBLIC_BASE_URL set to the bucket's public https:// URL "
                         "(otherwise the stored image URLs would be relative and broken).")


def _head(url: str) -> tuple[int, str]:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "matchgrid-showcase-seeder/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, ""


async def verify_uploaded_urls(urls: list[str], sample: int = 12, head=_head, attempts: int = 3) -> list[str]:
    """HEADs a deterministic sample of CDN URLs (always the first two: logo and banner). Returns the failures."""
    picked = urls[:2] + random.Random(SEED).sample(urls[2:], min(sample, max(0, len(urls) - 2)))
    failures = []
    for url in picked:
        reason = "unreachable"
        for attempt in range(attempts):
            try:
                status, ctype = await asyncio.to_thread(head, url)
            except Exception as exc:  # network error: retry, then report
                reason = f"{type(exc).__name__}"
            else:
                if status == 200 and ctype.lower().startswith("image/"):
                    reason = ""
                    break
                reason = f"HTTP {status} {ctype or 'no content-type'}"
            await asyncio.sleep(1 + attempt)
        if reason:
            failures.append(f"{url} -> {reason}")
    return failures


def resolve_password(settings, env: dict | None = None) -> tuple[str, bool]:
    """The demo accounts' password and whether it came from SHOWCASE_DEMO_PASSWORD."""
    value = (env if env is not None else os.environ).get(PASSWORD_ENV, "").strip()
    if value:
        if len(value) < MIN_PASSWORD_LENGTH:
            raise SystemExit(f"{PASSWORD_ENV} must be at least {MIN_PASSWORD_LENGTH} characters.")
        if value == SHOWCASE_PASSWORD:
            raise SystemExit(f"{PASSWORD_ENV} must not be the public default password.")
        return value, True
    if settings.environment == "production" or _is_remote_mongo(settings.mongo_uri):
        raise SystemExit(f"Set {PASSWORD_ENV} (>= {MIN_PASSWORD_LENGTH} chars, e.g. `python -c \"import secrets;"
                         f"print(secrets.token_urlsafe(24))\"`): the public default password is never used on a live database.")
    return SHOWCASE_PASSWORD, False


# ----------------------------------------------------------------------------------------------- builder


class ShowcaseSeeder(Seeder):
    """Reuses the realistic seeder's simulation engine (fixtures, results, knockout bracket, schedule) with
    hand-picked clubs, bigger squads and generated artwork."""

    def build_showcase(self, d: ShowcaseDef, organizer: User) -> tuple[Build, list[ImageJob]]:
        upcoming = d.kind == "upcoming"  # engine-wise a draft (nothing played, future fixtures) but published
        spec = Spec(index=d.index, kind="draft" if upcoming else d.kind, arch="showcase", stage=d.stage, live=d.live,
                    friendlies=d.friendlies, variant=d.variant, published=upcoming, final_penalties=d.final_penalties)
        config = TournamentConfig(
            num_groups=d.groups, teams_per_group=d.per, qualifiers_per_group=d.qualifiers, knockout_format=d.fmt,
            half_duration_minutes=d.half,
        )
        tournament = Tournament(
            id=PydanticObjectId(), organizer_id=organizer.id, name=d.name, slug=d.slug, season=d.season,
            status="active" if upcoming else d.kind, format_description=d.desc, stage="group", config=config,
        )
        b = Build(tournament=tournament, spec=spec, organizer=organizer)
        jobs = [
            ImageJob(tournament, "logo_url", "logos", art.logo_png(d.name, d.color, d.season), "image/png"),
            ImageJob(tournament, "banner_url", "banners", art.banner_webp(d.name, d.subtitle, d.color), "image/webp"),
        ]
        self._showcase_teams(b, d, jobs)
        self._build_groups(b, {"groups": d.groups, "per": d.per})
        self._build_group_fixtures(b)
        self._play(b)
        if d.cancelled_friendly:
            ids = list(b.teams)
            b.matches.append(self._new_match(
                b, stage="extra", label="Friendly", team1_id=ids[0], team2_id=ids[-1], status="cancelled",
                notes="Cancelled: waterlogged pitch"))
        if d.extra_live:
            pending = next((m for m in b.matches if m.stage == "extra" and m.status == "upcoming"), None)
            if pending is not None:
                self._simulate(b, pending, "live")
        self._schedule(b)
        if d.kind == "completed":
            self._shift_to_end(b, d.ended)
        self._assign_scorers(b)
        self._mark_starters(b)
        return b, jobs

    def _showcase_teams(self, b: Build, d: ShowcaseDef, jobs: list[ImageJob]) -> None:
        rng = self.rng
        used: set[str] = set()
        seq = 0
        for i, (tname, short, primary, secondary) in enumerate(d.clubs):
            team = Team(id=PydanticObjectId(), tournament_id=b.tournament.id, name=tname, short_name=short,
                        color=primary)
            jobs.append(ImageJob(team, "crest_url", "crests", art.crest_png(tname, primary, secondary, i + d.index),
                                 "image/png"))
            roster, outfield = [], []
            for is_manager, number in [(True, 0)] + [(False, n) for n in SQUAD_NUMBERS]:
                while True:
                    pname = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                    if pname not in used:
                        used.add(pname)
                        break
                seq += 1
                player = Player(
                    id=PydanticObjectId(), tournament_id=b.tournament.id, team_id=team.id,
                    dcl_id=f"DCL-{seq:03d}", player_code=f"PLY-{seq:03d}", name=pname, number=number,
                    is_manager=is_manager,
                )
                if not (i == d.photoless_team and number == PHOTOLESS_NUMBER):
                    jobs.append(ImageJob(player, "photo_url", "photos",
                                         art.portrait_webp(pname, number, primary, secondary, is_manager=is_manager),
                                         "image/webp"))
                roster.append(player)
                if not is_manager:
                    outfield.append(player)
            b.players.extend(roster)
            b.teams[team.id] = TeamCtx(team=team, players=outfield, rating=0.75 + rng.random() * 0.6)
        b.tournament.player_seq = seq

    def _shift_to_end(self, b: Build, ended: str) -> None:
        """A completed tournament's final was played on `ended`, whatever today's date is."""
        dated = [m for m in b.matches if m.date and m.stage != "extra"]  # the final is the last competition match
        if not dated:
            return
        last = max(datetime.fromisoformat(m.date) for m in dated)
        delta = datetime.fromisoformat(ended) - last
        for m in b.matches:
            if m.date:
                m.date = (datetime.fromisoformat(m.date) + delta).date().isoformat()
            if m.started_at:
                m.started_at += delta
            if m.ended_at:
                m.ended_at += delta

    def _mark_starters(self, b: Build) -> None:
        """First STARTERS of each team's squad sheet start; the rest are on the bench."""
        seen: dict = {}
        for lineup in b.lineups:
            key = (lineup.match_id, lineup.team_id)
            seen[key] = seen.get(key, 0) + 1
            lineup.is_starting = seen[key] <= STARTERS


# ----------------------------------------------------------------------------------------------- persistence


def _is_remote_mongo(uri: str) -> bool:
    if uri.startswith("mongodb+srv://"):
        return True
    host = re.sub(r"^mongodb://([^@/]*@)?", "", uri).split("/")[0].split(":")[0].split(",")[0]
    return host not in ("localhost", "127.0.0.1", "::1", "mongo", "mongodb", "")


async def purge_tournament(t: Tournament) -> None:
    """Removes one tournament's database rows (and its R2 folder if it has uploaded media)."""
    tid = t.id
    match_ids = [m.id for m in await Match.find(Match.tournament_id == tid).to_list()]
    if match_ids:
        await MatchEvent.find({"match_id": {"$in": match_ids}}).delete()
        await MatchLineup.find({"match_id": {"$in": match_ids}}).delete()
    for model in (Match, PlayerStatistics, TournamentStanding, GroupTeam, Player, Team, Group):
        await model.find({"tournament_id": tid}).delete()
    await Tournament.find({"_id": tid}).delete()
    storage = get_storage_service()
    if storage.extract_key_from_url(t.logo_url) or storage.extract_key_from_url(t.banner_url):
        await storage.delete_prefix(f"tournaments/{tid}/")


async def reset_showcase(db) -> dict:
    users = await User.find({"username": {"$in": [u for u, _ in ORGANIZERS.values()] + list(SCORERS.values())}}).to_list()
    org_ids = [u.id for u in users if u.role == UserRole.ORGANIZER]
    slugs = [d.slug for d in SHOWCASE]
    tournaments = await Tournament.find({"slug": {"$in": slugs}, "organizer_id": {"$in": org_ids}}).to_list()
    for t in tournaments:
        await purge_tournament(t)
    if users:
        await User.find({"_id": {"$in": [u.id for u in users]}}).delete()
    await db["demo_seed_state"].delete_one({"_id": STATE_ID})
    return {"tournaments": len(tournaments), "users": len(users)}


async def _ensure_user(username: str, role: UserRole, password_hash: str, password: str | None = None,
                       **fields) -> tuple[User, bool]:
    """`password` (when given) re-keys an existing showcase account whose stored password differs."""
    user = await User.find_one(User.username == username)
    if user is not None:
        if user.role != role:
            raise SystemExit(f"Username {username!r} already exists with role {user.role.value}; refusing to touch it.")
        if password is not None and not verify_password(password, user.password_hash):
            user.password_hash = password_hash
            await user.save()
        return user, False
    user = User(id=PydanticObjectId(), username=username, password_hash=password_hash, role=role,
                email=f"{username}@example.com", **fields)
    await user.insert()
    return user, True


def live_minute(match_id, duration: int, now: datetime) -> int:
    """A stable-looking minute for the current half-hour slot, kept early in the match (10%-30% of its length)
    so the clock has room to keep ticking until the next re-anchor without running past full time."""
    lo, hi = max(3, round(duration * 0.1)), max(4, round(duration * 0.3))
    slot = int(now.timestamp() // LIVE_SLOT_SECONDS)
    digest = int(hashlib.sha256(f"{match_id}:{slot}".encode()).hexdigest(), 16)
    return lo + digest % (hi - lo + 1)


async def _showcase_owner_ids() -> list:
    users = await User.find({"username": {"$in": [u for u, _ in ORGANIZERS.values()]}}).to_list()
    return [u.id for u in users if u.role == UserRole.ORGANIZER]


async def _reanchor_live(now: datetime) -> int:
    """Keeps the showcase's live matches live: moves each kick-off so the clock reads a fresh early minute.
    Touches only live, running (not half-time) matches of the showcase tournaments."""
    tournaments = await Tournament.find({"slug": {"$in": [d.slug for d in SHOWCASE]},
                                         "organizer_id": {"$in": await _showcase_owner_ids()}}).to_list()
    count = 0
    for m in await Match.find({"tournament_id": {"$in": [t.id for t in tournaments]}, "status": "live"}).to_list():
        if m.is_half_time:
            continue
        minutes = live_minute(m.id, m.duration_minutes or 50, now)
        m.started_at = now - timedelta(minutes=minutes, seconds=hashlib.sha256(str(m.id).encode()).digest()[0] % 50)
        m.date, m.time = m.started_at.date().isoformat(), m.started_at.strftime("%H:%M")
        m.updated_at = now
        await m.save()
        count += 1
    return count


async def handle_placeholder(settings, action: str, dry_run: bool) -> list[dict]:
    """The migration-created default tournament ("MatchGrid"): removed or hidden only when provably empty."""
    out = []
    showcase_slugs = {d.slug for d in SHOWCASE}
    superadmin_ids = {u.id for u in await User.find(User.role == UserRole.SUPER_ADMIN).to_list()}
    for t in await Tournament.find(Tournament.name == settings.tournament_name).to_list():
        if t.slug in showcase_slugs:
            continue
        row = dict(name=t.name, slug=t.slug, status=t.status, action="kept")
        match_ids = [m.id for m in await Match.find(Match.tournament_id == t.id).to_list()]
        played = await Match.find(Match.tournament_id == t.id, {"status": {"$in": ["live", "full_time"]}}).count()
        events = await MatchEvent.find({"match_id": {"$in": match_ids}}).count() if match_ids else 0
        empty = (await Team.find(Team.tournament_id == t.id).count() == 0
                 and await Player.find(Player.tournament_id == t.id).count() == 0 and played == 0 and events == 0)
        if t.organizer_id is not None and t.organizer_id not in superadmin_ids:
            row["action"] = "kept (owned by an organizer)"
        elif not empty:
            row["action"] = "kept (has teams/players/results)"
        elif action == "keep":
            row["action"] = "kept (--placeholder keep)"
        elif action == "delete":
            row["action"] = "would delete" if dry_run else "deleted"
            if not dry_run:
                await purge_tournament(t)
        elif t.status == "draft":
            row["action"] = "already hidden (draft)"
        else:
            row["action"] = "would hide (draft)" if dry_run else "hidden (draft)"
            if not dry_run:
                t.status = "draft"
                await t.save()
        out.append(row)
    return out


async def seed_showcase(media: str = "inline", reset: bool = False, dry_run: bool = False,
                        password: str | None = None, placeholder: str = "delete", password_from_env: bool = False) -> dict:
    """Core of the seed; expects an initialised database (see `seed` for the guarded CLI wrapper)."""
    settings = get_settings()
    db = get_client()[settings.mongo_db_name]
    result: dict = {"database": settings.mongo_db_name, "media": media, "dry_run": dry_run}
    now = datetime.now(timezone.utc)

    if media == "r2":
        if not settings.is_r2_configured:
            raise SystemExit("--media r2 needs R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY / R2_BUCKET_NAME set.")
        require_public_media_url(settings)

    if dry_run:
        if media == "r2":  # a read-only reachability/credentials check of the bucket
            try:
                await asyncio.to_thread(get_storage_service().s3_client.head_bucket, Bucket=settings.r2_bucket_name)
            except Exception as exc:
                raise SystemExit(f"R2 bucket {settings.r2_bucket_name!r} is not reachable with these credentials: "
                                 f"{type(exc).__name__}") from exc
            result["r2_bucket"] = f"{settings.r2_bucket_name} reachable; public base {settings.r2_public_base_url}"
        result["placeholder"] = await handle_placeholder(settings, placeholder, dry_run=True)
        existing = {t.slug for t in await Tournament.find({"slug": {"$in": [d.slug for d in SHOWCASE]}}).to_list()}
        result["status"] = "dry-run"
        result["would_create"] = [d.name for d in SHOWCASE if d.slug not in existing or reset]
        result["would_skip"] = [d.name for d in SHOWCASE if d.slug in existing and not reset]
        return result

    if reset:
        result["removed"] = await reset_showcase(db)

    superadmin = await User.find_one(User.role == UserRole.SUPER_ADMIN)
    password = password or SHOWCASE_PASSWORD
    result["password_source"] = PASSWORD_ENV if password_from_env else "built-in local default"
    password_hash = hash_password(password)
    owners: dict[str, User] = {}
    accounts = []
    for key, (username, org_name) in ORGANIZERS.items():
        user, created = await _ensure_user(username, UserRole.ORGANIZER, password_hash, password if password_from_env else None,
                                           organization_name=org_name, created_by=superadmin.id if superadmin else None)
        owners[key] = user
        accounts.append(dict(role="ORGANIZER", username=username, organization=org_name, created=created))
    scorers: dict = {}
    for key, username in SCORERS.items():
        user, created = await _ensure_user(username, UserRole.SCORER, password_hash,
                                           password if password_from_env else None, created_by=owners[key].id)
        scorers[owners[key].id] = [user]
        accounts.append(dict(role="SCORER", username=username, organization=ORGANIZERS[key][1], created=created))
    result["accounts"] = accounts
    result["superadmin"] = superadmin.username if superadmin else None

    rng = random.Random(SEED)
    seeder = ShowcaseSeeder(rng, now, superadmin, list(owners.values()), scorers)
    builds, tournaments_out = [], []

    for d in SHOWCASE:
        organizer = owners[d.owner]
        existing = await Tournament.find_one(Tournament.slug == d.slug)
        if existing is not None:
            if existing.organizer_id != organizer.id:
                raise SystemExit(f"Slug {d.slug!r} belongs to another organizer; refusing to touch it.")
            if await Team.find(Team.tournament_id == existing.id).count() >= len(d.clubs):
                tournaments_out.append(dict(name=d.name, status=existing.status, stage=existing.stage, action="skipped (exists)"))
                continue
            await purge_tournament(existing)  # a previous run died half way: rebuild it from scratch

        b, jobs = seeder.build_showcase(d, organizer)  # rng advances in a fixed order, so content is stable
        try:
            urls = await resolve_images(jobs, b.tournament.id, media)
            if media == "r2":
                bad = await verify_uploaded_urls(urls)
                if bad:
                    raise SystemExit("Uploaded images are not publicly reachable; rolled back this tournament:\n  "
                                     + "\n  ".join(bad))
                result["images_verified"] = result.get("images_verified", 0) + 1  # tournaments whose CDN URLs answered
            await b.tournament.insert()
            await bulk_insert(Group, b.groups)
            await bulk_insert(Team, [c.team for c in b.teams.values()])
            await bulk_insert(GroupTeam, b.group_teams)
            await bulk_insert(Player, b.players)
            await bulk_insert(Match, b.matches)
            await bulk_insert(MatchLineup, b.lineups)
            await bulk_insert(MatchEvent, b.events)
            await bulk_insert(PlayerStatistics, _player_statistics([b]))
            for g in b.groups:
                await recalculate_group_standings(g.id)
            await refresh_tournament_stage(b.tournament.id)
        except BaseException:
            tour = await Tournament.get(b.tournament.id)
            await purge_tournament(tour or b.tournament)
            if media == "r2":
                await get_storage_service().delete_prefix(f"tournaments/{b.tournament.id}/")
            raise
        builds.append(b)
        t = await Tournament.get(b.tournament.id)
        tournaments_out.append(dict(name=d.name, status=t.status, stage=t.stage, action="created"))

    await db["demo_seed_state"].replace_one(
        {"_id": STATE_ID}, {"_id": STATE_ID, "seeded_at": now, "seed": SEED, "media": media},
        upsert=True)
    result["reanchored_live"] = await _reanchor_live(now)
    result["placeholder"] = await handle_placeholder(settings, placeholder, dry_run=False)
    result["problems"] = await verify(builds, random.Random(SEED)) if builds else []

    for row in tournaments_out:
        t = await Tournament.find_one(Tournament.slug == slugify(row["name"]))
        tid = t.id
        row.update(
            teams=await Team.find(Team.tournament_id == tid).count(),
            players=await Player.find(Player.tournament_id == tid).count(),
            matches=await Match.find(Match.tournament_id == tid).count(),
            live=await Match.find(Match.tournament_id == tid, Match.status == "live").count(),
            events=await MatchEvent.find({"match_id": {"$in": [m.id for m in await Match.find(Match.tournament_id == tid).to_list()]}}).count(),
            champion=bool(t.champion_team_id),
        )
    result["tournaments"] = tournaments_out
    result["status"] = "seeded" if builds else "already-seeded"
    return result


async def seed(media: str = "inline", reset: bool = False, dry_run: bool = False, allow_test_db: bool = False,
               allow_production: bool = False, reanchor_only: bool = False, placeholder: str = "delete") -> dict:
    settings = get_settings()
    if "test" in settings.mongo_db_name.lower() and not allow_test_db:
        raise SystemExit(f"Refusing to seed the test database {settings.mongo_db_name!r} (use --allow-test-db).")
    if (settings.environment == "production" or _is_remote_mongo(settings.mongo_uri)) and not allow_production:
        raise SystemExit("Refusing to seed: ENVIRONMENT=production or a non-local MongoDB (use --allow-production).")
    password, from_env = ("", False) if reanchor_only else resolve_password(settings)
    await init_db()
    try:
        if reanchor_only:
            if await Tournament.find({"slug": {"$in": [d.slug for d in SHOWCASE]}}).count() == 0:
                raise SystemExit("No showcase tournaments found: nothing to re-anchor (seed first).")
            count = 0 if dry_run else await _reanchor_live(datetime.now(timezone.utc))
            return {"database": settings.mongo_db_name, "media": "-", "dry_run": dry_run, "reanchor_only": True,
                    "reanchored_live": count}
        return await seed_showcase(media, reset, dry_run, password, placeholder, from_env)
    finally:
        await close_db()


def print_summary(result: dict) -> None:
    print(f"Database: {result['database']}   media: {result['media']}")
    if result.get("reanchor_only"):
        print(f"Live clocks re-anchored: {result['reanchored_live']}{'  (dry run: nothing written)' if result.get('dry_run') else ''}")
        return
    if result.get("r2_bucket"):
        print(f"R2: {result['r2_bucket']}")
    for row in result.get("placeholder", []):
        print(f"Default placeholder tournament {row['name']!r} (slug {row['slug']}, {row['status']}): {row['action']}")
    if result.get("dry_run"):
        print(f"Dry run - would create: {result['would_create']}; would skip: {result['would_skip']}")
        return
    if "removed" in result:
        print(f"Removed previous showcase data: {result['removed']}")
    print("\nTournaments")
    print(f"  {'name':<30}{'status':<11}{'stage':<10}{'teams':>6}{'players':>9}{'matches':>9}{'live':>6}{'events':>8}  action")
    for r in result["tournaments"]:
        print(f"  {r['name']:<30}{r['status']:<11}{r['stage']:<10}{r['teams']:>6}{r['players']:>9}{r['matches']:>9}"
              f"{r['live']:>6}{r['events']:>8}  {r['action']}{'  champion crowned' if r['champion'] else ''}")
    if result.get("images_verified"):
        print(f"R2 images: HEAD-verified a sample for {result['images_verified']} tournament(s)")
    if result["password_source"] == PASSWORD_ENV:
        print(f"\nLogins (all eight accounts use the password in ${PASSWORD_ENV}; it is not printed)")
    else:
        print(f"\nLogins (local default password {SHOWCASE_PASSWORD!r})")
    print(f"  {'role':<13}{'username':<18}{'organisation':<26}{'portal'}")
    print(f"  {'SUPER_ADMIN':<13}{(result['superadmin'] or '(none configured)'):<18}{'(your configured account)':<26}/superadmin")
    for a in result["accounts"]:
        portal = "/organizer" if a["role"] == "ORGANIZER" else "/scorer"
        print(f"  {a['role']:<13}{a['username']:<18}{a['organization']:<26}{portal}{'' if a['created'] else '  (existed)'}")
    print(f"\nLive clocks re-anchored: {result['reanchored_live']}")
    if result["problems"]:
        print("VERIFICATION PROBLEMS:")
        for p in result["problems"]:
            print(f"  - {p}")
        raise SystemExit(1)
    print("Verification: OK" if result["status"] == "seeded" else "Nothing new to verify (already seeded).")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--media", choices=("inline", "r2"), default="inline",
                        help="inline: data URIs in MongoDB (default, touches no storage); r2: upload to Cloudflare R2")
    parser.add_argument("--reset-showcase", action="store_true", help="remove only the showcase accounts/tournaments, then rebuild")
    parser.add_argument("--dry-run", action="store_true", help="report what would be created; write nothing")
    parser.add_argument("--reanchor-only", action="store_true",
                        help="only re-anchor the live matches' clocks (no seeding, no R2); for a scheduler")
    parser.add_argument("--placeholder", choices=("delete", "hide", "keep"), default="delete",
                        help="the empty migration-created default tournament: delete (default), hide (draft) or keep")
    parser.add_argument("--allow-test-db", action="store_true")
    parser.add_argument("--allow-production", action="store_true",
                        help="required for ENVIRONMENT=production or any non-local MongoDB (Atlas)")


def run_cli(args: argparse.Namespace) -> None:
    print_summary(asyncio.run(seed(
        args.media, args.reset_showcase, args.dry_run, args.allow_test_db, args.allow_production,
        getattr(args, "reanchor_only", False), getattr(args, "placeholder", "delete"))))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_arguments(parser)
    run_cli(parser.parse_args())


if __name__ == "__main__":
    main()
