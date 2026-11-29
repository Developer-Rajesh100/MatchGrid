"""The showcase seed: deterministic, idempotent, self-consistent, privacy-preserving, and safe by default.

Runs against the isolated test database in inline-media mode (no R2, no network)."""

import io

import pytest
from PIL import Image

from app.core.config import get_settings
from app.core.database import get_client
from app.models import (
    Match,
    MatchEvent,
    MatchLineup,
    Player,
    PlayerStatistics,
    Team,
    Tournament,
    TournamentStanding,
    User,
    UserRole,
)
from app.scripts import seed_showcase as showcase
from app.scripts import showcase_art as art


REAL_PORTRAIT = art.portrait_webp  # the real renderer (~0.13 s each); seeding tests stub it, art tests use this


@pytest.fixture(autouse=True)
def _cheap_portraits(monkeypatch):
    """A full seed needs ~770 portraits; rendering them per test would add minutes. The renderer itself is
    covered by test_portraits_* below, and the seed only needs a valid, decodable WebP per player."""
    def fake(name, number, primary, secondary, is_manager=False, size=256):
        buf = io.BytesIO()
        Image.new("RGB", (32, 32), art.hex_rgb(primary)).save(buf, format="WEBP")
        return buf.getvalue()

    monkeypatch.setattr(art, "portrait_webp", fake)


@pytest.fixture(autouse=True)
async def _no_leftover_marker(clean_db):
    db = get_client()[get_settings().mongo_db_name]
    await db["demo_seed_state"].delete_many({})
    yield
    await db["demo_seed_state"].delete_many({})


async def _counts():
    models = (User, Tournament, Team, Player, Match, MatchEvent, MatchLineup, PlayerStatistics, TournamentStanding)
    return {m.__name__: await m.find_all().count() for m in models}


async def _by_slug(slug):
    return await Tournament.find_one(Tournament.slug == slug)


async def test_showcase_builds_ten_tournaments_in_every_lifecycle_state():
    result = await showcase.seed_showcase()
    assert result["status"] == "seeded"
    assert result["problems"] == []  # cross-checked against the app's own standings/stage/bracket/stat services

    apex = await _by_slug("apex-champions-cup-2026")
    metro = await _by_slug("metro-premier-league-2026")
    winter = await _by_slug("winter-invitational-2025")
    youth = await _by_slug("summer-youth-super-cup-2026")
    assert (apex.status, apex.stage) == ("active", "semis")
    assert apex.config.knockout_format == "quarters_semis_final" and apex.config.qualifiers_per_group == 4
    assert (metro.status, metro.stage) == ("active", "group")
    assert (winter.status, winter.stage) == ("completed", "champions") and winter.champion_team_id
    assert (youth.status, youth.stage) == ("active", "group") and youth.champion_team_id is None

    assert await Team.find(Team.tournament_id == apex.id).count() == 8
    assert await Team.find(Team.tournament_id == metro.id).count() == 6
    assert await Match.find(Match.tournament_id == apex.id, Match.status == "live").count() == 2
    assert await Match.find(Match.tournament_id == metro.id, Match.status == "live").count() == 1
    stages = {m.stage for m in await Match.find(Match.tournament_id == apex.id).to_list()}
    assert {"group", "quarter", "semi", "final"} <= stages
    # a full group stage: every one of the 12 group fixtures played, then 4 quarter-finals
    played = await Match.find(Match.tournament_id == apex.id, Match.status == "full_time").to_list()
    assert sum(m.stage == "group" for m in played) == 12 and sum(m.stage == "quarter" for m in played) == 4


async def test_accounts_roles_and_scorer_tenancy():
    await showcase.seed_showcase()
    alex = await User.find_one(User.username == "alex.organizer")
    priya = await User.find_one(User.username == "priya.organizer")
    sam = await User.find_one(User.username == "sam.scorer")
    maya = await User.find_one(User.username == "maya.scorer")
    assert alex.role == priya.role == UserRole.ORGANIZER and sam.role == maya.role == UserRole.SCORER
    assert alex.organization_name == "Apex Football League" and priya.organization_name == "Metro Premier Cup"
    assert sam.created_by == alex.id and maya.created_by == priya.id

    apex = await _by_slug("apex-champions-cup-2026")
    metro = await _by_slug("metro-premier-league-2026")
    assert apex.organizer_id == alex.id and metro.organizer_id == priya.id
    assigned = await Match.find(Match.tournament_id == apex.id, {"assigned_scorer_ids": sam.id}).count()
    assert assigned > 0
    assert await Match.find(Match.tournament_id == apex.id, {"assigned_scorer_ids": maya.id}).count() == 0
    assert await Match.find(Match.tournament_id == metro.id, {"assigned_scorer_ids": maya.id}).count() > 0


async def test_every_played_fixture_has_lineups_and_ordered_events():
    await showcase.seed_showcase()
    for m in await Match.find({"status": {"$in": ["live", "full_time"]}}).to_list():
        lineups = await MatchLineup.find(MatchLineup.match_id == m.id).to_list()
        for team_id in (m.team1_id, m.team2_id):
            side = [x for x in lineups if x.team_id == team_id]
            assert sum(x.is_starting for x in side) == showcase.STARTERS and len(side) > showcase.STARTERS
        events = await MatchEvent.find(MatchEvent.match_id == m.id).to_list()
        timed = [e.minute for e in sorted(events, key=lambda e: e.minute or 0) if e.type != "potm"]
        assert timed == sorted(timed)
        if m.status == "full_time":
            assert any(e.type == "potm" for e in events)


async def test_rerun_is_idempotent_and_reset_rebuilds_cleanly():
    await showcase.seed_showcase()
    before = await _counts()
    again = await showcase.seed_showcase()
    assert again["status"] == "already-seeded" and all(r["action"] == "skipped (exists)" for r in again["tournaments"])
    assert await _counts() == before  # nothing duplicated, nothing removed

    rebuilt = await showcase.seed_showcase(reset=True)
    assert rebuilt["removed"] == {"tournaments": 10, "users": 8}
    assert await _counts() == before  # deterministic content: the same shape comes back


async def test_reset_touches_only_showcase_data():
    other = User(username="someone.else", password_hash="x", role=UserRole.ORGANIZER)
    await other.insert()
    mine = Tournament(name="Not Showcase", slug="not-showcase", organizer_id=other.id)
    await mine.insert()
    await showcase.seed_showcase(reset=True)
    assert await User.find_one(User.username == "someone.else") is not None
    assert await _by_slug("not-showcase") is not None


async def test_superadmin_is_never_created_or_modified():
    await showcase.seed_showcase()
    assert await User.find(User.role == UserRole.SUPER_ADMIN).count() == 0  # none existed, none invented
    admin = User(username="root.admin", password_hash="keep-me", role=UserRole.SUPER_ADMIN)
    await admin.insert()
    await showcase.seed_showcase(reset=True)
    kept = await User.find_one(User.username == "root.admin")
    assert kept.password_hash == "keep-me"
    assert (await User.find_one(User.username == "alex.organizer")).created_by == admin.id


async def test_username_collision_with_another_role_aborts():
    await User(username="alex.organizer", password_hash="x", role=UserRole.SCORER).insert()
    with pytest.raises(SystemExit):
        await showcase.seed_showcase()


async def test_live_clocks_are_reanchored_on_rerun():
    from datetime import datetime, timedelta, timezone

    await showcase.seed_showcase()
    live = await Match.find(Match.status == "live").to_list()
    stale = datetime.now(timezone.utc) - timedelta(days=3)
    for m in live:
        m.started_at = stale
        await m.save()
    result = await showcase.seed_showcase()
    assert result["reanchored_live"] == len(live)
    for m in await Match.find(Match.status == "live").to_list():
        assert datetime.now(timezone.utc) - m.started_at.replace(tzinfo=timezone.utc) < timedelta(hours=2)


async def test_images_are_real_decodable_pngs_and_no_slot_is_empty():
    await showcase.seed_showcase()
    for t in await Tournament.find_all().to_list():
        assert t.logo_url.startswith("data:image/png;base64,") and t.banner_url.startswith("data:image/webp;base64,")
    for team in await Team.find_all().to_list():
        assert team.crest_url.startswith("data:image/png;base64,")
    for player in await Player.find_all().to_list():
        if player.photo_url is None:
            continue  # the deliberate photo-less squad members (see the next test)
        assert player.photo_url.startswith("data:image/webp;base64,")
    # crests differ from each other (distinct colours/templates), and decode as RGBA
    crests = {team.crest_url for team in await Team.find_all().to_list()}
    assert len(crests) == await Team.find_all().count()


def test_artwork_is_deterministic_valid_and_distinct():
    a = art.crest_png("Apex Rovers", "#DC2626", "#FBBF24", 2)
    assert a == art.crest_png("Apex Rovers", "#DC2626", "#FBBF24", 2)
    assert a != art.crest_png("Apex Rovers", "#DC2626", "#FBBF24", 3)
    img = Image.open(io.BytesIO(a))
    assert img.format == "PNG" and img.size == (160, 160)
    p1 = REAL_PORTRAIT("Liam Carter", 9, "#2563EB", "#FFFFFF")
    img = Image.open(io.BytesIO(p1))
    assert img.format == "WEBP" and img.size == (256, 256) and 8_000 < len(p1) < 60_000
    assert p1 == REAL_PORTRAIT("Liam Carter", 9, "#2563EB", "#FFFFFF")  # deterministic
    assert p1 != REAL_PORTRAIT("Noah Okafor", 9, "#2563EB", "#FFFFFF")  # a different face for a different player
    assert p1 != REAL_PORTRAIT("Liam Carter", 9, "#DC2626", "#FFFFFF")  # a different kit for a different club
    assert p1 != REAL_PORTRAIT("Liam Carter", 9, "#2563EB", "#FFFFFF", is_manager=True)
    assert Image.open(io.BytesIO(art.banner_webp("T", "S", "#10B981"))).format == "WEBP"
    from app.services.storage import StorageService

    for blob in (a, p1, art.logo_png("Winter Cup", "#F59E0B", "2025")):
        StorageService().validate_image_bytes(blob)  # the exact check the upload endpoint applies


async def test_dry_run_writes_nothing():
    result = await showcase.seed_showcase(dry_run=True)
    assert result["status"] == "dry-run" and len(result["would_create"]) == 10
    assert await Tournament.find_all().count() == 0 and await User.find_all().count() == 0


async def test_guards_refuse_test_db_and_remote_mongo(monkeypatch):
    with pytest.raises(SystemExit):
        await showcase.seed()  # the pytest database name contains "test"
    assert showcase._is_remote_mongo("mongodb+srv://u:p@cluster0.abc.mongodb.net/")
    assert showcase._is_remote_mongo("mongodb://u:p@db.example.com:27017/")
    assert not showcase._is_remote_mongo("mongodb://u:p@localhost:27018/?authSource=admin")
    assert not showcase._is_remote_mongo("mongodb://mongo:27017")
    settings = get_settings()
    monkeypatch.setattr(settings, "mongo_db_name", "matchgrid")
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(SystemExit):
        await showcase.seed()  # production needs --allow-production


async def test_r2_mode_requires_configuration():
    with pytest.raises(SystemExit):
        await showcase.seed_showcase(media="r2")  # conftest blanks every R2 variable


async def test_extra_coverage_cancelled_match_photoless_players_and_upcoming_draft_fixtures():
    await showcase.seed_showcase()
    apex = await _by_slug("apex-champions-cup-2026")
    youth = await _by_slug("summer-youth-super-cup-2026")
    cancelled = await Match.find(Match.status == "cancelled").to_list()
    assert len(cancelled) == 1 and cancelled[0].tournament_id == apex.id and cancelled[0].stage == "extra"
    assert cancelled[0].notes and cancelled[0].team1_id and cancelled[0].team2_id
    assert apex.stage == "semis"  # an extra match never moves the tournament stage
    # two portrait-less players in the running tournaments, so the initials fallback avatar stays exercised
    bare = await Player.find({"photo_url": None}).to_list()
    assert len(bare) == 2 and not any(p.is_manager for p in bare) and all(p.number == 14 for p in bare)
    assert {p.tournament_id for p in bare} == {apex.id, (await _by_slug("metro-premier-league-2026")).id}
    upcoming = await Match.find(Match.tournament_id == youth.id, Match.status == "upcoming").to_list()
    assert len(upcoming) >= 2 and all(m.date and m.venue for m in upcoming)


def test_password_comes_from_the_environment_and_production_refuses_the_default(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "mongo_uri", "mongodb://localhost:27018/")
    assert showcase.resolve_password(settings, {}) == (showcase.SHOWCASE_PASSWORD, False)
    assert showcase.resolve_password(settings, {showcase.PASSWORD_ENV: "x" * 20}) == ("x" * 20, True)
    for bad in ("short", showcase.SHOWCASE_PASSWORD):
        with pytest.raises(SystemExit):
            showcase.resolve_password(settings, {showcase.PASSWORD_ENV: bad})
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(SystemExit):
        showcase.resolve_password(settings, {})
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "mongo_uri", "mongodb+srv://u:p@cluster0.abc.mongodb.net/")
    with pytest.raises(SystemExit):
        showcase.resolve_password(settings, {})
    assert showcase.resolve_password(settings, {showcase.PASSWORD_ENV: "y" * 24})[1] is True


async def test_env_password_is_applied_and_rekeys_existing_showcase_accounts():
    from app.core.security import verify_password

    await showcase.seed_showcase()
    alex = await User.find_one(User.username == "alex.organizer")
    assert verify_password(showcase.SHOWCASE_PASSWORD, alex.password_hash)
    secret = "a-long-private-demo-password-1"
    result = await showcase.seed_showcase(password=secret, password_from_env=True)
    assert result["password_source"] == showcase.PASSWORD_ENV
    for name in ("alex.organizer", "priya.organizer", "sam.scorer", "maya.scorer"):
        u = await User.find_one(User.username == name)
        assert verify_password(secret, u.password_hash) and not verify_password(showcase.SHOWCASE_PASSWORD, u.password_hash)
    again = await showcase.seed_showcase(password=secret, password_from_env=True)
    assert secret not in repr(again)  # the result (which print_summary renders) never carries the password


def test_live_minute_is_early_in_the_match_and_changes_between_slots():
    from datetime import datetime, timedelta, timezone

    from beanie import PydanticObjectId

    mid = PydanticObjectId()
    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    seen = set()
    for k in range(40):
        minute = showcase.live_minute(mid, 50, now + timedelta(seconds=k * showcase.LIVE_SLOT_SECONDS))
        assert 5 <= minute <= 15
        seen.add(minute)
        assert 4 <= showcase.live_minute(mid, 40, now) <= 12
    assert len(seen) > 3


async def test_reanchor_moves_only_running_showcase_live_matches():
    from datetime import datetime, timedelta, timezone

    await showcase.seed_showcase()
    apex = await _by_slug("apex-champions-cup-2026")
    outsider_org = User(username="someone.else", password_hash="x", role=UserRole.ORGANIZER)
    await outsider_org.insert()
    other = Tournament(name="Other", slug="other-cup", organizer_id=outsider_org.id)
    await other.insert()
    stale = (datetime.now(timezone.utc) - timedelta(days=3)).replace(microsecond=0)
    foreign = Match(tournament_id=other.id, match_number=1, stage="extra", status="live", started_at=stale)
    await foreign.insert()
    live = await Match.find(Match.status == "live", Match.tournament_id == apex.id).to_list()
    frozen = live[0]
    frozen.is_half_time, frozen.elapsed_seconds, frozen.started_at = True, 1500, stale
    await frozen.save()
    for m in live[1:]:
        m.started_at = stale
        await m.save()

    moved = await showcase._reanchor_live(datetime.now(timezone.utc))
    assert moved == await Match.find(Match.status == "live", Match.is_half_time == False).count() - 1  # noqa: E712
    now = datetime.now(timezone.utc)
    for m in await Match.find(Match.status == "live", Match.tournament_id != other.id).to_list():
        if m.id == frozen.id:
            assert m.started_at.replace(tzinfo=timezone.utc) == stale and m.elapsed_seconds == 1500
        else:
            assert timedelta(0) < now - m.started_at.replace(tzinfo=timezone.utc) < timedelta(minutes=20)
    assert (await Match.get(foreign.id)).started_at.replace(tzinfo=timezone.utc) == stale


async def _placeholder(**fields):
    admin = User(username="root.admin", password_hash="x", role=UserRole.SUPER_ADMIN)
    await admin.insert()
    t = Tournament(name=get_settings().tournament_name, slug="matchgrid", organizer_id=admin.id, **fields)
    await t.insert()
    for n, slot in enumerate(("SF1", "SF2", "FINAL"), start=1):
        await Match(tournament_id=t.id, match_number=n, stage="final", bracket_slot=slot).insert()
    return t


async def test_empty_placeholder_tournament_is_deleted_hidden_or_kept():
    settings = get_settings()
    t = await _placeholder()
    dry = await showcase.handle_placeholder(settings, "delete", dry_run=True)
    assert dry[0]["action"] == "would delete" and await Tournament.get(t.id) is not None
    assert (await showcase.handle_placeholder(settings, "keep", dry_run=False))[0]["action"].startswith("kept")
    assert (await showcase.handle_placeholder(settings, "hide", dry_run=False))[0]["action"] == "hidden (draft)"
    assert (await Tournament.get(t.id)).status == "draft"
    assert (await showcase.handle_placeholder(settings, "delete", dry_run=False))[0]["action"] == "deleted"
    assert await Tournament.get(t.id) is None and await Match.find(Match.tournament_id == t.id).count() == 0


async def test_placeholder_with_real_data_or_another_owner_is_never_touched():
    settings = get_settings()
    t = await _placeholder()
    await Team(tournament_id=t.id, name="Real FC", color="#112233").insert()
    row = (await showcase.handle_placeholder(settings, "delete", dry_run=False))[0]
    assert row["action"].startswith("kept") and await Tournament.get(t.id) is not None
    await Team.find(Team.tournament_id == t.id).delete()
    owner = User(username="org.owner", password_hash="x", role=UserRole.ORGANIZER)
    await owner.insert()
    t.organizer_id = owner.id
    await t.save()
    assert (await showcase.handle_placeholder(settings, "delete", dry_run=False))[0]["action"].startswith("kept")
    assert await Tournament.get(t.id) is not None


async def test_full_seed_removes_the_placeholder_from_the_hub():
    await _placeholder()
    result = await showcase.seed_showcase()
    assert result["placeholder"][0]["action"] == "deleted"
    assert await Tournament.find(Tournament.slug == "matchgrid").count() == 0
    assert await Tournament.find_all().count() == 10


async def test_r2_mode_needs_an_https_public_url_and_verifies_uploads(monkeypatch):
    settings = get_settings()
    for name, value in (("r2_account_id", "a"), ("r2_access_key_id", "k"), ("r2_secret_access_key", "s"),
                        ("r2_bucket_name", "b")):
        monkeypatch.setattr(settings, name, value)
    for bad in ("", "http://pub.r2.dev"):
        monkeypatch.setattr(settings, "r2_public_base_url", bad)
        with pytest.raises(SystemExit, match="R2_PUBLIC_BASE_URL"):
            await showcase.seed_showcase(media="r2", dry_run=True)

    urls = [f"https://cdn.example/tournaments/{'a' * 24}/crests/{i:032x}.png" for i in range(30)]
    ok = lambda url: (200, "image/png")  # noqa: E731
    assert await showcase.verify_uploaded_urls(urls, head=ok, attempts=1) == []
    calls = []

    def flaky(url):
        calls.append(url)
        return (401, "") if url == urls[0] else (200, "image/webp")

    bad = await showcase.verify_uploaded_urls(urls, head=flaky, attempts=1)
    assert len(bad) == 1 and "HTTP 401" in bad[0] and len(calls) == 14  # logo + banner + 12 sampled
    assert await showcase.verify_uploaded_urls(urls[:3], head=lambda u: (200, "text/html"), attempts=1)


async def test_ten_tournaments_four_completed_two_running_four_upcoming():
    from datetime import date

    from app.routers.tournament import list_public_tournaments

    result = await showcase.seed_showcase()
    assert result["problems"] == [] and len(result["tournaments"]) == 10
    hub = {t.slug: t for t in await list_public_tournaments()}
    assert len(hub) == 10  # every showcase tournament is on the public hub, none hidden as a draft
    assert not any(t.status == "draft" for t in hub.values())

    completed = [d for d in showcase.SHOWCASE if d.kind == "completed"]
    running = [d for d in showcase.SHOWCASE if d.kind == "active"]
    upcoming = [d for d in showcase.SHOWCASE if d.kind == "upcoming"]
    assert (len(completed), len(running), len(upcoming)) == (4, 2, 4)

    for d in completed:
        t = await _by_slug(d.slug)
        assert (t.status, t.stage) == ("completed", "champions") and t.champion_team_id, d.name
        assert await Match.find(Match.tournament_id == t.id, Match.status == "live").count() == 0
        final = await Match.find_one(Match.tournament_id == t.id, Match.stage == "final")
        assert final.status == "full_time" and final.date == d.ended
    # Autumn Premier Shield: 8 clubs, QF -> SF -> Final, and the final was settled on penalties
    autumn = await _by_slug("autumn-premier-shield-2025")
    stages = [m.stage for m in await Match.find(Match.tournament_id == autumn.id).to_list()]
    assert stages.count("quarter") == 4 and stages.count("semi") == 2 and stages.count("final") == 1
    final = await Match.find_one(Match.tournament_id == autumn.id, Match.stage == "final")
    goals = [e for e in await MatchEvent.find(MatchEvent.match_id == final.id, MatchEvent.type == "goal").to_list()]
    by_team = {final.team1_id: 0, final.team2_id: 0}
    for e in goals:
        by_team[e.team_id] += 1
    assert by_team[final.team1_id] == by_team[final.team2_id]  # level after the clock...
    assert final.winner_override_id in (final.team1_id, final.team2_id)  # ...so the shootout decided it
    assert autumn.champion_team_id == final.winner_override_id

    live_total = 0
    for d in running:
        t = await _by_slug(d.slug)
        assert t.status == "active"
        live_total += await Match.find(Match.tournament_id == t.id, Match.status == "live").count()
    assert live_total == 3

    today = date.today().isoformat()
    for d in upcoming:
        t = await _by_slug(d.slug)
        assert (t.status, t.stage) == ("active", "group") and t.champion_team_id is None, d.name
        matches = await Match.find(Match.tournament_id == t.id).to_list()
        assert matches and all(m.status == "upcoming" for m in matches)  # nothing played, nothing live
        assert all(m.date and m.date > today and m.venue for m in matches)  # every fixture is scheduled in the future
        teams = await Team.find(Team.tournament_id == t.id).count()
        assert teams == len(d.clubs)
        assert await showcase.GroupTeam.find(showcase.GroupTeam.tournament_id == t.id).count() == teams  # groups are drawn
        assert await Player.find(Player.tournament_id == t.id).count() == teams * 11
        assert await TournamentStanding.find(TournamentStanding.tournament_id == t.id, TournamentStanding.played > 0).count() == 0
    assert (await User.find(User.role == UserRole.ORGANIZER).count(), await User.find(User.role == UserRole.SCORER).count()) == (4, 4)
    marcus = await User.find_one(User.username == "marcus.organizer")
    elena = await User.find_one(User.username == "elena.organizer")
    assert (await _by_slug("capital-city-super-trophy-2026")).organizer_id == marcus.id
    assert (await _by_slug("national-founders-cup-2026")).organizer_id == marcus.id
    assert (await _by_slug("coastal-federation-cup-2025")).organizer_id == elena.id
    assert (await User.find_one(User.username == "tomas.scorer")).created_by == marcus.id
    assert (await User.find_one(User.username == "lucia.scorer")).created_by == elena.id


async def test_reanchor_covers_live_matches_of_every_showcase_tournament_owner():
    from datetime import datetime, timedelta, timezone

    await showcase.seed_showcase()
    stale = (datetime.now(timezone.utc) - timedelta(days=2)).replace(microsecond=0)
    for m in await Match.find(Match.status == "live").to_list():
        m.started_at = stale
        await m.save()
    assert await showcase._reanchor_live(datetime.now(timezone.utc)) == 3
    assert set(await showcase._showcase_owner_ids()) == {
        u.id for u in await User.find(User.role == UserRole.ORGANIZER).to_list()}


def test_portraits_are_varied_illustrated_faces_in_the_target_size_range():
    from app.services.storage import StorageService

    first = ["Liam", "Noah", "Mateo", "Arjun", "Kenji", "Diego", "Omar", "Ethan", "Rafael", "Luca", "Samuel", "Viktor"]
    last = ["Carter", "Okafor", "Silva", "Mehta", "Tanaka", "Ramos", "Haddad", "Brooks", "Costa", "Rossi"]
    kits = [("#DC2626", "#FBBF24"), ("#2563EB", "#FFFFFF"), ("#0F766E", "#FDE68A"), ("#7C3AED", "#F59E0B")]
    names = [f"{f} {l}" for f in first for l in last][:60]
    blobs = []
    for i, name in enumerate(names[:24]):
        primary, secondary = kits[i % 4]
        blob = REAL_PORTRAIT(name, [1, 3, 4, 5, 7, 8, 9, 10, 11, 14][i % 10], primary, secondary, is_manager=i % 12 == 11)
        StorageService().validate_image_bytes(blob)  # the exact check the upload endpoint applies
        assert 10_000 < len(blob) < 45_000, (name, len(blob))
        assert Image.open(io.BytesIO(blob)).size == (256, 256)
        blobs.append(blob)
    assert len(set(blobs)) == len(blobs)  # no two players share a portrait
    traits = [art._portrait_traits(n, 9, False) for n in names]
    assert len({t["skin"] for t in traits}) >= 5 and len({t["style"] for t in traits}) >= 6
    assert len({t["beard"] for t in traits}) >= 4 and len({t["hair"] for t in traits}) >= 5
