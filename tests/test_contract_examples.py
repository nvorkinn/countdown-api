"""Each canonical example (countdown_api.fixtures) is what the contract says: its keys, its TTLs, and its values.

Every consumer tests its own writers and readers against these files; these tests are what makes them the
contract's, so a change to one that the schemas don't allow fails here, before either side sees it.
"""

import hashlib
import json
import math
from datetime import datetime, timedelta
from typing import Any

import pytest
from contract_helpers import ROOT, check, check_model, check_schema, check_schema_property, contract
from pydantic import TypeAdapter, ValidationError

from countdown_api import fixtures, keys, models, scripts

CONFIG = fixtures.load("config_store.json")
PAIRING = fixtures.load("pairing_key.json")
READ_ONLY = {name for name, field in contract()["$defs"]["ConfigBase"]["properties"].items() if field.get("readOnly")}


def test_config_store_is_a_config_under_its_key() -> None:
    assert CONFIG["key"] == keys.config(CONFIG["device_id"])
    config = check("ConfigResponse", CONFIG["value"])
    assert isinstance(config, models.EpaperConfig)
    assert config.device_id == CONFIG["device_id"]
    # The stored config never carries a code: that's the pairing key's.
    assert config.pairing_code is None
    check_schema("DeviceId", CONFIG["device_id"])


def test_pairing_key_is_a_config_with_its_code_and_the_codes_ttl() -> None:
    assert PAIRING["key"] == keys.pairing(PAIRING["device_id"])
    assert PAIRING["ttl_s"] == keys.PAIRING_TTL_S == 600
    pairing = check("ConfigResponse", PAIRING["value"])
    assert pairing.pairing_code == "ABC234"


def test_a_pairing_code_is_six_of_the_unambiguous_letters_and_digits() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    for code in ("ABC23", "ABC2345", "ABC23O", "abc234"):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("ConfigResponse", {**PAIRING["value"], "pairing_code": code})
        with pytest.raises(ValidationError):
            check_model("ConfigResponse", {**PAIRING["value"], "pairing_code": code})


def test_render_screens_is_the_hash_of_slugs() -> None:
    example = fixtures.load("render_screens.json")
    assert example["key"] == keys.RENDER_SCREENS
    assert check("RenderScreens", example["screens"]) == example["screens"]
    assert CONFIG["device_id"] in example["screens"]


def test_render_queue_is_the_enqueue_scripts_keys_and_ttl() -> None:
    example = fixtures.load("render_queue.json")
    device_id = example["device_id"]
    assert example["jobs_key"] == keys.RENDER_JOBS
    assert example["queued_key"] == keys.render_queued(device_id)
    assert example["queued_ttl_ms"] == keys.RENDER_QUEUED_TTL_MS == 60_000
    assert example["enqueue_sha1"] == scripts.ENQUEUE.sha1
    check("RenderJobs", [device_id])


def test_enqueue_is_the_lua_file_byte_for_byte_and_its_sha1() -> None:
    source = (ROOT / contract()["scripts"]["enqueue"]["file"]).read_bytes()
    assert scripts.ENQUEUE.source.encode() == source
    assert hashlib.sha1(source, usedforsecurity=False).hexdigest() == scripts.ENQUEUE.sha1
    # KEYS[1] is the queued flag, KEYS[2] the jobs; ARGV[1] the device id, ARGV[2] the flag's TTL.
    assert scripts.ENQUEUE.keys == ("render_queued", "render_jobs")
    assert len(scripts.ENQUEUE.args) == 2


def test_frame_record_is_the_hash_and_its_ttl() -> None:
    example = fixtures.load("frame_record.json")
    assert example["key"] == keys.frame(example["device_id"])
    assert example["type"] == contract()["keys"]["frame"]["redis"] == "hash"
    assert example["ttl_s"] == keys.FRAME_TTL_S == 86_400
    fields = dict(example["fields"])
    frame = fixtures.read_bytes(fields["frame"]["file"])
    assert len(frame) == fields["frame"]["length"] == 800 * 480 // 8
    for field in ("etag", "rendered_at"):
        check_schema_property("FrameRecord", field, fields[field])
    fields["frame"] = frame
    record = models.FrameRecord.model_validate(fields)
    assert record.etag == hashlib.blake2b(frame, digest_size=8).hexdigest()
    assert example["served_etag"] == f'"{record.etag}"'
    assert datetime.fromisoformat(record.rendered_at).utcoffset().total_seconds() == 0


def test_energy_is_glowmarkts_readings_in_a_wrapper() -> None:
    example = fixtures.load("glow_energy.json")
    stored = check("StoredEnergy", example["stored"])
    assert stored.device_id == example["device_id"]
    assert stored.hourly == example["readings"]["PT1H"]
    assert stored.daily == example["readings"]["P1D"]
    assert stored.monthly == example["readings"]["P1M"]
    check_schema("DeviceId", example["device_id"])


def test_music_player_and_top_are_the_services_answers_in_a_wrapper() -> None:
    player = check("StoredPlayer", fixtures.load("music_player.json"))
    assert player.spotify is not None
    assert player.apple_music is not None
    # The progress is of the track the queue says is playing, and was fetched after the queue.
    assert player.spotify_playback is not None
    assert player.spotify_playback.track_id == player.spotify.get("currently_playing", {}).get("id")
    assert player.spotify_playback.fetched_at >= player.fetched_at
    top = check("StoredTop", fixtures.load("music_top.json"))
    assert set(top.spotify or {}) == {"long_term", "short_term"}


def test_album_art_keys_are_the_sha1_of_each_url() -> None:
    covers = fixtures.load("music_art.json")
    for cover in covers.values():
        assert cover["key"] == keys.album_art(cover["url"])
    # The value is the image file's own bytes (a JPEG), as a client that doesn't decode values reads it.
    art = fixtures.read_bytes("music_art.jpg")
    assert art.startswith(b"\xff\xd8\xff")
    assert TypeAdapter(models.AlbumArt).validate_python(art) == art


def test_developer_is_the_panels_data_in_a_wrapper() -> None:
    developer = check("StoredDeveloper", fixtures.load("developer.json"))
    assert developer.github is not None
    assert developer.plans


def test_parcels_are_the_owners_deliveries_and_a_link_status() -> None:
    example = fixtures.load("parcels.json")
    assert example["key"] == keys.parcels(example["device_id"])
    assert example["status_key"] == keys.parcels_status(example["device_id"])
    assert (example["ttl_s"], example["status_ttl_s"]) == (keys.PARCELS_TTL_S, keys.PARCELS_STATUS_TTL_S)
    stored = check("ParcelList", example["value"])
    # Ordered by expected date, soonest first, those with none last.
    dates = [parcel.expected_date for parcel in stored.parcels if parcel.expected_date is not None]
    assert dates == sorted(dates)
    undated = [parcel.expected_date is None for parcel in stored.parcels]
    assert undated == sorted(undated)
    # The example shows the statuses a panel and its notices tell apart, only ever in the normalised set.
    shown = {parcel.status for parcel in stored.parcels}
    assert {"in_transit", "out_for_delivery", "delivered", "exception"} <= shown
    assert shown <= set(contract()["$defs"]["ParcelStatus"]["enum"])
    for status in example["statuses"]:
        check("ParcelsLinkStatus", status)
    assert example["status"] in example["statuses"]
    check_schema("DeviceId", example["device_id"])


def test_podcasts_are_the_owners_nrk_favourites_then_the_pinned_shows() -> None:
    example = fixtures.load("podcasts.json")
    assert example["key"] == keys.podcasts(example["device_id"])
    assert example["ttl_s"] == keys.PODCASTS_TTL_S == 21_600
    stored = check("StoredPodcasts", example["value"])
    # Favourites first, then the pinned shows, each with its newest episode first.
    pinned = [show.pinned for show in stored.shows]
    assert pinned == sorted(pinned)
    assert True in pinned
    assert False in pinned
    for show in stored.shows:
        published = [episode.published_at for episode in show.episodes]
        assert published == sorted(published, reverse=True)
    # Not started, part listened to and finished, the three a tab tells apart.
    progresses = [episode.progress for show in stored.shows for episode in show.episodes]
    assert None in progresses
    assert {(p.finished, p.position_s > 0) for p in progresses if p is not None} == {(False, True), (True, False)}
    empty = check("StoredPodcasts", example["empty"])
    assert (empty.fetched_at, empty.shows) == (None, [])
    check_schema("DeviceId", example["device_id"])


def test_an_episodes_playback_is_its_audio_its_progress_and_nrks_report_cadence() -> None:
    example = fixtures.load("podcasts.json")
    show = next(show for show in example["value"]["shows"] if show["id"] == example["podcast_id"])
    episode = next(episode for episode in show["episodes"] if episode["id"] == example["episode_id"])
    playback = check("PodcastPlayback", example["playback"])
    assert playback.format == "mp3"
    assert playback.duration_s == episode["duration_s"]
    assert playback.progress.position_s == episode["progress"]["position_s"]
    assert (playback.report.first_after_s, playback.report.every_s) == (5, 30)
    report = check("PodcastProgressReport", example["progress_report"])
    assert report.position_s > playback.progress.position_s
    check_schema("NrkPodcastId", example["podcast_id"])
    jsonschema = pytest.importorskip("jsonschema")
    for bad in ({"position_s": -1}, {"position_s": 1.5}, {}):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("PodcastProgressReport", bad)
    for bad in ("Dagsnytt_Atten", "dagsnytt atten", "", "a" * 81):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("NrkPodcastId", bad)


def test_weather_keys_are_weather_keys() -> None:
    example = fixtures.load("weather_keys.json")
    for case in example["keys"]:
        check("WeatherKey", case["key"])
    # The configs' own keys are among them, or the screens' subscriptions wouldn't be what their configs read.
    configs = {CONFIG["value"]["weather"]["key"], PAIRING["value"]["weather"]["key"]}
    assert configs <= set(fixtures.load("subscriptions.json")["sets"][keys.subscription(keys.WEATHER)])


def test_subscriptions_are_a_set_per_source_and_an_empty_nudge() -> None:
    example = fixtures.load("subscriptions.json")
    assert set(example["sets"]) == {keys.subscription(source) for source in keys.SOURCES}
    for members in example["sets"].values():
        check("Subscription", members)
    assert example["channel"] == keys.SUB_CHANGED
    check("SubChanged", example["message"])
    assert example["devices"] == ["config_store.json", "pairing_key.json", "touchscreen.json"]
    # What each device's config says it wants is in its source's set.
    sets = example["sets"]
    for value in (CONFIG["value"], PAIRING["value"]):
        assert value["weather"]["key"] in sets[keys.subscription(keys.WEATHER)]
        assert value["notice_board"]["postcode"] in sets[keys.subscription(keys.POSTCODE)]
        if address := value["notice_board"].get("address"):
            member = "|".join(
                (address["street"], address["house_number"], value["notice_board"]["postcode"], address["city"])
            )
            assert member in sets[keys.subscription(keys.ADDRESS)]
        for stop in value["arrivals"]["stops"]:
            assert stop["id"] in sets[keys.subscription(stop["source"])]
        for source, section in ((keys.SPOTIFY, "spotify"), (keys.DEVELOPER, "developer"), (keys.PARCEL, "parcels")):
            assert (value["device_id"] in sets[keys.subscription(source)]) == value[section]["enabled"]
    # The touchscreen wants what the e-paper screens already do, and its place's backgrounds, which only it has.
    touchscreen = fixtures.load("touchscreen.json")["config"]
    assert touchscreen["weather"]["key"] in sets[keys.subscription(keys.WEATHER)]
    assert touchscreen["notice_board"]["postcode"] in sets[keys.subscription(keys.POSTCODE)]
    for stop in touchscreen["arrivals"]["stops"]:
        assert stop["id"] in sets[keys.subscription(stop["source"])]
    assert sets[keys.subscription(keys.BACKGROUND)] == [touchscreen["weather"]["key"]]
    assert set(sets[keys.subscription(keys.BACKGROUND)]) <= set(sets[keys.subscription(keys.WEATHER)])
    # Its podcasts are on and its owner has NRK linked, so the NRK provider reads its shows.
    assert touchscreen["podcasts"]["enabled"]
    assert fixtures.load("touchscreen.json")["account"]["nrk"]["linked"]
    assert sets[keys.subscription(keys.NRK)] == [fixtures.load("touchscreen.json")["device_id"]]


def test_an_epaper_screens_poll_carries_its_report() -> None:
    poll = fixtures.load("frame_poll.json")
    # The ETag of the frame on its panel, as the broker served it: in quotes.
    assert poll["if_none_match"] == fixtures.load("frame_record.json")["served_etag"]
    report = check("FrameReport", poll["report"])
    assert "{device_id}" in report.metrics
    assert [line.level for line in report.logs] == ["info", "warn"]
    # A poll with nothing to report is a poll all the same.
    assert check("FrameReport", {}).logs is None


def test_a_kiosks_health_report_is_what_it_says() -> None:
    report = check("KioskHealthReport", fixtures.load("kiosk_health.json")["report"])
    # Rolled back from the version that failed to the one it runs.
    failure = report.update_failure
    assert failure.result == "rolled_back"
    assert failure.version != report.version
    assert [line.level for line in failure.logs] == ["info", "error", "warn"]
    assert [line.at for line in failure.logs] == sorted(line.at for line in failure.logs)
    # A kiosk with no failure to tell is just a ping.
    assert check("KioskHealthReport", {"version": "2026.12.1", "update_failure": None}).update_failure is None


TOUCHSCREEN = fixtures.load("touchscreen.json")


def test_touchscreen_registers_on_the_screens_route_and_reads_and_saves_its_config() -> None:
    device_id = TOUCHSCREEN["device_id"]
    check_schema("DeviceId", device_id)
    registration = check("DeviceRegistration", TOUCHSCREEN["registration"])
    assert registration.type == "touchscreen"
    # An e-paper screen registers on the same route, with its frame format as well as its size, and no type.
    assert check("DeviceRegistration", TOUCHSCREEN["epaper_registration"]).type is None
    # A friend's touchscreen registers with the name it was given, which it starts with.
    assert check("DeviceRegistration", TOUCHSCREEN["friend_registration"]).name == "Lucas Loops"
    assert check("DeviceRegistered", TOUCHSCREEN["registered"]).device_id == device_id
    # Its config, with its size as it registered (paired by token, it never has a pairing code).
    config = check("ConfigResponse", TOUCHSCREEN["config"])
    assert isinstance(config, models.TouchscreenConfig)
    assert config.device_id == device_id
    assert (config.width, config.height) == (registration.width, registration.height)
    # A save is the whole config as it came, with only what isn't read-only changed.
    saved = check("ConfigResponse", TOUCHSCREEN["save"])
    assert {name: getattr(saved, name) for name in READ_ONLY} == {name: getattr(config, name) for name in READ_ONLY}
    assert (saved.style, saved.display) != (config.style, config.display)


def test_a_section_save_is_one_section_whole_and_answers_the_config_with_its_new_version() -> None:
    save = TOUCHSCREEN["section_save"]
    config = check("ConfigResponse", TOUCHSCREEN["config"])
    assert save["section"] in contract()["$defs"]["ConfigSection"]["enum"]
    check_schema("ConfigVersion", save["if_match"])
    check_schema("ConfigVersion", save["etag"])
    assert save["etag"] != save["if_match"]
    answered = check("ConfigResponse", save["config"])
    # The section is what was sent, whole, and nothing else changed.
    assert getattr(answered, save["section"]).model_dump(mode="json") == save["body"]
    assert answered.model_copy(update={save["section"]: getattr(config, save["section"])}) == config


SEARCH = fixtures.load("search.json")


def test_both_searches_answer_the_same_result_shape_with_what_picking_saves() -> None:
    stops = [check("StopSearchResult", result) for result in SEARCH["stops"]]
    places = [check("PlaceSearchResult", result) for result in SEARCH["places"]]
    core = set(contract()["$defs"]["SearchResult"]["required"])
    for result in (*SEARCH["stops"], *SEARCH["places"]):
        assert core | {"value"} <= set(result)
    # A stop's value is the stop as arrivals has it; a place's, the whole weather section, with a key of the place.
    for stop in stops:
        assert (stop.value.source, stop.value.id) == (stop.source, stop.id)
    for place in places:
        assert check("Weather", place.value.model_dump(mode="json")).location == place.name
        assert place.value.key is not None
        assert place.value.key.endswith(f"-{place.country_code.lower()}-{place.id}")
    # A platform is indented under its station, the result before it.
    assert [stop.indent for stop in stops] == [False, True, False]


def test_the_current_location_is_at_most_one_place_as_the_search_answers_it() -> None:
    here = [check("PlaceSearchResult", result) for result in SEARCH["here"]]
    assert len(here) <= 1
    assert SEARCH["here"] == SEARCH["places"][:1]
    assert all(place.value.key is not None for place in here)


LOCATE = fixtures.load("locate.json")


def test_a_phones_own_position_gets_the_postcodes_nearest_it_nearest_first() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    check("NearPostcodesRequest", LOCATE["near_postcodes_request"])
    near = [check("NearbyPostcode", postcode) for postcode in LOCATE["near_postcodes"]]
    assert 0 < len(near) <= 10
    distances = [postcode.distance for postcode in near]
    assert distances == sorted(distances)
    for postcode in near:
        assert postcode.postcode == postcode.postcode.upper().strip()
        assert " " in postcode.postcode
        assert postcode.country == "GB"
    # A position alone will do; one without both coordinates, or with anything else, won't.
    check_schema("NearPostcodesRequest", {"latitude": 51.5, "longitude": -0.1})
    for wrong in (
        {"latitude": 51.5},
        {"latitude": 91, "longitude": 0},
        {"latitude": 51.5, "longitude": -0.1, "wifi": []},
    ):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("NearPostcodesRequest", wrong)


def test_a_typed_postcode_is_looked_up_in_its_canonical_form() -> None:
    postcode = check("Postcode", LOCATE["postcode"])
    typed = LOCATE["postcode_query"]
    assert postcode.postcode.replace(" ", "") == typed.replace(" ", "").upper()
    assert postcode.postcode in {nearby["postcode"] for nearby in LOCATE["near_postcodes"]}


def test_the_stops_near_a_postcode_are_the_searchs_stops_nearest_first() -> None:
    near = LOCATE["near_query"]
    assert (near["latitude"], near["longitude"]) == (LOCATE["postcode"]["latitude"], LOCATE["postcode"]["longitude"])
    stops = [check("NearbyStopResult", result) for result in LOCATE["stops_near"]]
    assert 0 < len(stops) <= 20
    assert [stop.distance for stop in stops] == sorted(stop.distance for stop in stops)
    for stop, result in zip(stops, LOCATE["stops_near"], strict=True):
        # Without its distance, each is a stop as searchStops answers it.
        check("StopSearchResult", {key: value for key, value in result.items() if key != "distance"})
        assert (stop.value.source, stop.value.id) == (stop.source, stop.id) == ("tfl", stop.id)
    assert {"940GZZLUEAC", "940GZZLUKNG"} <= {stop.id for stop in stops}
    assert {stop.mode for stop in stops} == {"bus", "tube"}
    # In the server's words, not TfL's: a station without "Underground Station", a subtitle of at most six routes.
    for stop in stops:
        assert not stop.name.endswith(" Station")
        shown = ", ".join(stop.lines[:6]) + (f" (+{len(stop.lines) - 6} more)" if len(stop.lines) > 6 else "")
        assert stop.subtitle == (f"Underground • {shown}" if stop.mode == "tube" else f"Stop {stop.letter} • {shown}")
    assert any(len(stop.lines) > 6 for stop in stops)


def test_a_touchscreen_gets_its_owners_spotify_as_a_short_lived_token() -> None:
    token = check("SpotifyAccessToken", TOUCHSCREEN["spotify_token"])

    assert token.token_type == "Bearer"  # noqa: S105 -- the scheme's name, not a password
    assert token.expires_in > 0
    # What its Web Playback SDK needs: without streaming the SDK can't play.
    assert {"streaming", "user-modify-playback-state", "user-read-playback-state"} <= set(token.scope.split())
    assert "refresh_token" not in TOUCHSCREEN["spotify_token"]


def test_a_touchscreen_has_one_soloist_key_and_its_page_only_learns_whether_it_has_one() -> None:
    assert check("SoloistKeyStatus", TOUCHSCREEN["soloist_key_status"]).saved
    key = check("SoloistApiKey", TOUCHSCREEN["soloist_key"])
    assert key.api_key
    # The key alone, and the status never has it.
    assert set(TOUCHSCREEN["soloist_key"]) == {"api_key"}
    assert key.api_key not in str(TOUCHSCREEN["soloist_key_status"])


def test_a_touchscreen_joins_the_admins_tailnet_with_a_short_lived_key() -> None:
    key = check("TailscaleKey", TOUCHSCREEN["tailscale_key"])

    assert key.key
    assert key.expires_in == 600
    # The key and how long it lasts, and nothing of the credential the server makes keys with.
    assert set(TOUCHSCREEN["tailscale_key"]) == {"key", "expires_in"}


def test_a_touchscreens_people_sign_in_to_spotify_on_their_phones() -> None:
    asked = check("SpotifySignInRequest", TOUCHSCREEN["spotify_sign_in_request"])
    sign_in = check("SpotifySignIn", TOUCHSCREEN["spotify_sign_in"])
    assert sign_in.expires_in == 600
    assert str(sign_in.redirect_uri).endswith("/spotify/sign-in/callback")
    # The touchscreen's verifier stays on it: it sends only the challenge.
    assert "code_verifier" not in TOUCHSCREEN["spotify_sign_in_request"]
    assert asked.code_challenge
    # The code to scan opens the page with the sign-in's id, and nothing of the device's secret.
    assert TOUCHSCREEN["spotify_sign_in_page"] == {"id": sign_in.id}
    assert TOUCHSCREEN["registration"]["secret"] not in str(TOUCHSCREEN["spotify_sign_in_page"])

    # Spotify sends the phone back with the id as its state, and the touchscreen is then answered Spotify's code.
    back = TOUCHSCREEN["spotify_sign_in_callback"]
    assert back["state"] == sign_in.id
    assert check("SpotifySignInResult", TOUCHSCREEN["spotify_sign_in_waiting"]).status == "waiting"
    done = check("SpotifySignInResult", TOUCHSCREEN["spotify_sign_in_done"])
    assert done.status == "done"
    assert done.code == back["code"]


def test_a_touchscreens_setup_is_one_step_that_it_and_the_phone_both_show() -> None:
    # It reports as soon as it has registered: its first person's sign-in, as a challenge and never the verifier.
    start = check("SetupReport", TOUCHSCREEN["setup_start"])
    assert start.spotify == check("SpotifySignInRequest", TOUCHSCREEN["spotify_sign_in_request"])
    assert "code_verifier" not in str(TOUCHSCREEN["setup_start"])
    assert check("SetupStatus", TOUCHSCREEN["setup_account"]).step == "account"

    # Once it has an owner, the server has made the sign-in for the phone, and tells the touchscreen which.
    spotify = check("SetupStatus", TOUCHSCREEN["setup_spotify"])
    assert spotify.step == "spotify"
    assert spotify.spotify_sign_in == check("SpotifySignIn", TOUCHSCREEN["spotify_sign_in"])

    # What only the touchscreen knows moves the step on: its Spotify sign-in taken, its Soloist signed in, then its
    # phone paired and the end.
    assert check("SetupReport", TOUCHSCREEN["setup_spotify_report"]).spotify_signed_in
    soloist = check("SetupReport", TOUCHSCREEN["setup_soloist_report"])
    assert soloist.soloist_signed_in
    location = check("SetupStatus", TOUCHSCREEN["setup_location"])
    assert location.step == "location"
    assert location.soloist_device == soloist.soloist_device
    assert location.spotify_sign_in is None
    finish = check("SetupReport", TOUCHSCREEN["setup_finish"])
    assert finish.phone_paired
    assert finish.finished
    assert check("SetupStatus", TOUCHSCREEN["setup_done"]).step == "done"


WIZARD = fixtures.load("setup_wizard.json")


def test_the_phone_wizards_bundle_is_ready_at_an_address_or_says_why_not() -> None:
    check_schema("DeviceId", WIZARD["device_id"])
    ready = check("SetupWizardStatus", WIZARD["wizard_ready"])
    assert ready.state == "ready"
    # A path on the settings site, for this touchscreen: never another site's address.
    assert ready.url is not None
    assert ready.url.startswith("/wizard/")
    assert ready.url.endswith(f"?device={WIZARD['device_id']}")
    for state in ("fetching", "failed", "none"):
        status = check("SetupWizardStatus", WIZARD[f"wizard_{state}"])
        assert status.state == state
        assert status.url is None
    # A POST that says nothing still sends a body.
    check("EmptyRequest", WIZARD["empty"])
    jsonschema = pytest.importorskip("jsonschema")
    for wrong in ({}, {"state": "missing"}, {"state": "ready", "url": ""}):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("SetupWizardStatus", wrong)
    with pytest.raises(jsonschema.ValidationError):
        check_schema("EmptyRequest", {"retry": True})


def test_the_phone_wizards_spotify_and_soloist_steps() -> None:
    target = check("SetupSpotifyTarget", WIZARD["spotify_target"])
    # The sign-in a touchscreen's setup shows (touchscreen.json), as the settings site's own page for it.
    assert target.url == f"/spotify/sign-in?id={TOUCHSCREEN['spotify_sign_in']['id']}"
    assert check("SetupSpotifyTarget", WIZARD["spotify_waiting"]).url is None
    assert check("SetupSoloistKeyRequest", WIZARD["soloist_key"]).api_key
    jsonschema = pytest.importorskip("jsonschema")
    # Nowhere to go yet is said, as null, and never left out.
    with pytest.raises(jsonschema.ValidationError):
        check_schema("SetupSpotifyTarget", {})
    with pytest.raises(jsonschema.ValidationError):
        check_schema("SetupSoloistKeyRequest", {})


def test_the_phone_wizards_location_step_offers_postcodes_then_stops_then_saves() -> None:
    assert check("SetupLocated", WIZARD["located"]).us is False
    # The postcodes near the phone are asked for and answered as nearPostcodes' are (locate.json).
    check("NearPostcodesRequest", LOCATE["near_postcodes_request"])
    assert check("SetupPostcodeRequest", WIZARD["postcode_request"]).postcode == LOCATE["postcode_query"]

    # The postcode as lookupPostcode answers it, and the stops near it as stopsNear does, stations apart from the rest.
    london = WIZARD["london_stops"]
    assert london["postcode"] == LOCATE["postcode"]
    assert london["postcode"]["postcode"] == LOCATE["near_postcodes"][0]["postcode"]
    assert london["stations"] + london["bus_stops"] == sorted(
        LOCATE["stops_near"], key=lambda stop: stop["mode"] != "tube"
    )
    for city in ("london", "new_york", "los_angeles"):
        stops = check("SetupPostcodeAnswer", WIZARD[f"{city}_stops"])
        assert stops.saved is None
        assert stops.stations
        assert all(station.mode in {"tube", "subway", "metro"} for station in stops.stations)
        assert all(stop.mode not in {"tube", "subway", "metro"} for stop in stops.bus_stops)
        for offered in (stops.stations, stops.bus_stops):
            assert [stop.distance for stop in offered] == sorted(stop.distance for stop in offered)
    # Whose they are says how the wizard draws them: New York's subway has no bus stops, LA Metro's are credited.
    assert {stop["source"] for stop in WIZARD["new_york_stops"]["stations"]} == {"mta"}
    assert WIZARD["new_york_stops"]["bus_stops"] == []
    los_angeles = WIZARD["los_angeles_stops"]
    assert {stop["source"] for stop in los_angeles["stations"] + los_angeles["bus_stops"]} == {"lametro"}

    # With no stop near, the postcode is saved there and then, and the answer says what was set.
    at_once = check("SetupPostcodeAnswer", WIZARD["saved_at_once"])
    assert at_once.stations == []
    assert at_once.bus_stops == []
    assert at_once.saved is not None
    assert at_once.saved.postcode == at_once.postcode.postcode
    assert at_once.saved.stop_count == 0

    # The save sends back what was found, with the stops ticked: each the `value` of a result that was offered.
    request = check("SetupSaveRequest", WIZARD["save_request"])
    assert request.postcode == london["postcode"]["postcode"]
    assert (request.latitude, request.longitude) == (london["postcode"]["latitude"], london["postcode"]["longitude"])
    # It was offered near the phone, so the phone's own position goes with it, for the bike share; a typed one has none.
    assert request.postcode in [near["postcode"] for near in LOCATE["near_postcodes"]]
    assert request.phone_position is not None
    phone = LOCATE["near_postcodes_request"]
    found = request.phone_position
    assert (found.latitude, found.longitude) == (phone["latitude"], phone["longitude"])
    assert "phone_position" not in WIZARD["postcode_request"]
    picked = {"postcode": "SE17 2PU", "phone_position": WIZARD["save_request"]["phone_position"]}
    check_schema("SetupPostcodeRequest", picked)
    check_schema("SetupPostcodeRequest", {"postcode": "SE17 2PU", "phone_position": None})
    offered = [stop["value"] for stop in london["stations"] + london["bus_stops"]]
    assert WIZARD["save_request"]["stops"]
    assert all(stop in offered for stop in WIZARD["save_request"]["stops"])
    saved = check("SetupSaved", WIZARD["saved"])
    assert saved.postcode == request.postcode
    assert saved.stop_count == len(WIZARD["save_request"]["stops"])
    # A save may send no position, or none that is one, and no stops: the postcode alone is saved.
    check_schema("SetupSaveRequest", {"postcode": "SE17 2PU"})
    check_schema("SetupSaveRequest", {"postcode": "SE17 2PU", "latitude": None, "longitude": None, "stops": []})

    jsonschema = pytest.importorskip("jsonschema")
    for wrong in (
        {"postcode": london["postcode"], "stations": [], "bus_stops": []},
        {**london, "stations": [{"id": "940GZZLUKNG", "name": "Kennington"}]},
        {**london, "saved": {"postcode": "SE17 2PU", "stop_count": 0}},
        {**london, "us": False},
    ):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("SetupPostcodeAnswer", wrong)
    with pytest.raises(jsonschema.ValidationError):
        check_schema("SetupSaveRequest", {"postcode": "SE17 2PU", "stops": ["940GZZLUKNG"]})
    # The phone's position is a whole one, both degrees: the server takes one that isn't as none.
    for request in ("SetupSaveRequest", "SetupPostcodeRequest"):
        for wrong in ({"latitude": 51.48471}, {"latitude": 91, "longitude": 0}, [51.48471, -0.09192]):
            with pytest.raises(jsonschema.ValidationError):
                check_schema(request, {"postcode": "SE17 2PU", "phone_position": wrong})


def test_the_phone_wizards_refusals_are_codes_it_words_itself() -> None:
    codes = contract()["$defs"]["SetupError"]["properties"]["error"]["enum"]
    # Every code has its example, with the status it comes with.
    assert sorted(WIZARD["errors"]) == sorted(codes)
    for code, refusal in WIZARD["errors"].items():
        assert check("SetupError", refusal["body"]).error == code
        assert refusal["status"] in {409, 422}
    assert {code for code, refusal in WIZARD["errors"].items() if refusal["status"] == 409} == {"not_at_step"}
    jsonschema = pytest.importorskip("jsonschema")
    for wrong in ({}, {"error": "busy"}, {"error": "unknown", "us": "yes"}):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("SetupError", wrong)


def test_a_setups_steps_come_in_their_order_and_a_report_may_say_nothing() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    assert contract()["$defs"]["SetupStep"]["enum"] == [
        "account",
        "spotify",
        "soloist_key",
        "soloist_sign_in",
        "location",
        "presence",
        "done",
    ]
    # An empty report only says the touchscreen takes part.
    check_schema("SetupReport", {})
    for wrong in ({"step": "done"}, {"finished": "yes"}, {"soloist_device": ""}):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("SetupReport", wrong)
    for wrong in ({}, {"step": "wifi"}, {"step": "done", "person": "wizzler"}):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("SetupStatus", wrong)


def test_a_device_is_told_which_services_its_owners_account_has_linked_and_nothing_more() -> None:
    account = check("DeviceAccount", TOUCHSCREEN["account"])
    # The example's owner has pasted no Parcel key, so its parcels are off whatever its own switch says.
    assert not account.parcel.linked
    assert not check("ConfigResponse", TOUCHSCREEN["config"]).parcels.enabled
    assert account.spotify.linked
    assert account.nrk.linked
    # Only whether each is linked.
    assert all(set(link) == {"linked"} for link in TOUCHSCREEN["account"].values())


def test_a_touchscreen_registers_through_the_login_with_its_secrets_hash() -> None:
    query = check("TouchscreenRegistration", TOUCHSCREEN["register"])
    registration = check("DeviceRegistration", TOUCHSCREEN["registration"])
    # The hash of the secret it registers with on the devices' API, so the two are the same device; never the secret.
    assert query.secret_hash == hashlib.sha256(registration.secret.encode()).hexdigest()
    assert registration.secret not in str(TOUCHSCREEN["register"])
    assert (query.width, query.height) == (registration.width, registration.height)
    # Sent back to its return URL, its query kept, with the device id or the error added.
    device_id = TOUCHSCREEN["device_id"]
    assert TOUCHSCREEN["registered_return"] == f"{query.return_to}&device_id={device_id}"
    assert TOUCHSCREEN["taken_return"] == f"{query.return_to}&error=taken"


def test_a_secret_hash_is_lower_case_hex_sha256() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    check_schema("SecretHash", TOUCHSCREEN["register"]["secret_hash"])
    for bad in ("E" * 64, "e" * 63, "e" * 65, "g" * 64):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("SecretHash", bad)


def test_a_config_takes_only_its_types_style() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    epaper, touchscreen = CONFIG["value"], TOUCHSCREEN["config"]
    wrong = (
        {**epaper, "style": touchscreen["style"]},
        {**touchscreen, "style": epaper["style"]},
        {**touchscreen, "type": "epaper"},
        {key: value for key, value in epaper.items() if key != "format"},
        {key: value for key, value in touchscreen.items() if key != "display"},
        {**epaper, "type": "kiosk"},
        {**touchscreen, "display": {"sleep_minutes": 10}},
        {**touchscreen, "display": {**touchscreen["display"], "brightness": 5}},
        {**touchscreen, "display": {**touchscreen["display"], "brightness": 101}},
        {**touchscreen, "display": {**touchscreen["display"], "quiet_hours": {"on": True, "start": 1320}}},
        {**touchscreen, "display": {**touchscreen["display"], "quiet_hours": {"on": True, "start": 1320, "end": 1440}}},
        {**touchscreen, "language": "de"},
        {**touchscreen, "lyrics": {"size": "huge", "align": "left"}},
        {**touchscreen, "lyrics": {"size": "medium", "align": "justify"}},
        {**touchscreen, "holidays": {"days_ahead": 31}},
        {**touchscreen, "lights": {"entities": []}},
        {**touchscreen, "lights": {"home_assistant_url": "http://homeassistant.local:8123"}},
        {**touchscreen, "lights": {**touchscreen["lights"], "entities": [{"name": "Kitchen"}]}},
        {**touchscreen, "lights": {**touchscreen["lights"], "entities": [{"entity_id": "sensor.kitchen"}]}},
        {**touchscreen, "lights": {**touchscreen["lights"], "entities": [{"entity_id": "light.Kitchen"}]}},
        {**touchscreen, "lights": {**touchscreen["lights"], "entities": [{"entity_id": "light.kitchen", "name": ""}]}},
        {**touchscreen, "lights": {**touchscreen["lights"], "entities": [{"entity_id": "light.kitchen"}] * 33}},
        {**touchscreen, "style": {**touchscreen["style"], "skin": "dusk"}},
        {key: value for key, value in epaper.items() if key != "language"},
        {key: value for key, value in epaper.items() if key != "pairing_code"},
    )
    for config in wrong:
        with pytest.raises(jsonschema.ValidationError):
            check_schema("ConfigResponse", config)
        with pytest.raises(ValidationError):
            check_model("ConfigResponse", config)


def test_a_touchscreen_config_from_before_lyrics_is_still_one() -> None:
    older = {key: value for key, value in TOUCHSCREEN["config"].items() if key != "lyrics"}
    check_schema("ConfigResponse", older)
    assert check("TouchscreenConfig", older).lyrics is None


def test_a_touchscreen_config_from_before_holidays_mentions_them_a_week_ahead() -> None:
    older = {key: value for key, value in TOUCHSCREEN["config"].items() if key != "holidays"}
    check_schema("ConfigResponse", older)
    assert check("TouchscreenConfig", older).holidays is None
    assert check("TouchscreenHolidays", {}).days_ahead == 7


def test_a_touchscreen_config_from_before_lights_has_no_light_controls() -> None:
    older = {key: value for key, value in TOUCHSCREEN["config"].items() if key != "lights"}
    check_schema("ConfigResponse", older)
    assert check("TouchscreenConfig", older).lights is None
    assert check("TouchscreenConfig", {**older, "lights": None}).lights is None


def test_a_touchscreens_lights_are_home_assistant_entities_in_its_owners_order() -> None:
    lights = check("TouchscreenConfig", TOUCHSCREEN["config"]).lights
    assert str(lights.home_assistant_url).rstrip("/") == "http://homeassistant.local:8123"
    # A light, a group of lights and a lamp on a switched socket; a name only where the owner gave one.
    assert [light.entity_id for light in lights.entities] == [
        "light.kitchen_ceiling",
        "group.living_room_lamps",
        "switch.reading_lamp",
    ]
    assert [light.name for light in lights.entities] == [None, "Living room", "Reading lamp"]
    # None chosen is still a section, and as many as 32 are.
    empty = {**TOUCHSCREEN["config"]["lights"], "entities": []}
    assert check("TouchscreenLights", empty).entities == []
    full = {**empty, "entities": [{"entity_id": f"light.lamp_{number}"} for number in range(32)]}
    assert len(check("TouchscreenLights", full).entities) == 32
    assert "lights" in contract()["$defs"]["ConfigSection"]["enum"]


def test_a_touchscreen_style_without_dynamic_has_it_on() -> None:
    assert check("TouchscreenStyle", {"skin": "auto", "colour": "forest"}).dynamic is True


def test_a_touchscreen_config_from_before_brightness_and_quiet_hours_is_at_full_brightness_with_none() -> None:
    older = TOUCHSCREEN["config"] | {"display": {"sleep_minutes": 15}}
    check_schema("ConfigResponse", older)
    display = check("TouchscreenConfig", older).display
    assert display.brightness == 100
    assert display.quiet_hours is None


def test_a_touchscreens_quiet_hours_may_run_past_midnight() -> None:
    quiet = check("TouchscreenConfig", TOUCHSCREEN["config"]).display.quiet_hours
    assert (quiet.on, quiet.start, quiet.end) == (True, 22 * 60, 7 * 60)


def test_a_touchscreen_config_from_before_brightness_control_cannot_set_it() -> None:
    older = {key: value for key, value in TOUCHSCREEN["config"].items() if key != "brightness_control"}
    check_schema("ConfigResponse", older)
    assert check("TouchscreenConfig", older).brightness_control is False


def test_a_touchscreen_config_from_before_its_language_is_english() -> None:
    older = {key: value for key, value in TOUCHSCREEN["config"].items() if key != "language"}
    check_schema("ConfigResponse", older)
    assert check("TouchscreenConfig", older).language == "en"


def test_a_touchscreens_config_has_only_what_it_shows_itself() -> None:
    # The flat fields, whether its brightness can be set, its language, the panels it shows, its look, its screen's
    # sleep, its parcel notices, its lights, its podcasts, its bike share, its time zone and its update channel: no
    # pairing code, interval, music or other integrations, which only an e-paper screen has.
    assert set(models.TouchscreenConfig.model_fields) == {
        "device_id",
        "type",
        "width",
        "height",
        "brightness_control",
        "clock_format",
        "language",
        "timezone",
        "arrivals",
        "weather",
        "notice_board",
        "style",
        "display",
        "lyrics",
        "holidays",
        "parcels",
        "lights",
        "podcasts",
        "bikes",
        "update_channel",
    }
    assert set(TOUCHSCREEN["config"]) == set(models.TouchscreenConfig.model_fields)
    epaper_only = set(models.EpaperConfig.model_fields) - set(models.TouchscreenConfig.model_fields)
    assert epaper_only == {
        "pairing_code",
        "interval",
        "format",
        "spotify",
        "apple_music",
        "glowmarkt",
        "developer",
    }


def test_registrations_take_only_whats_allowed() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    epaper = TOUCHSCREEN["epaper_registration"]
    for wrong in (
        {"secret": "too-short", "type": "touchscreen"},
        {key: value for key, value in epaper.items() if key != "format"},
        {key: value for key, value in TOUCHSCREEN["registration"].items() if key != "height"},
        {**TOUCHSCREEN["registration"], "format": "png"},
    ):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("DeviceRegistration", wrong)


def test_a_config_with_no_weather_place_has_no_weather_key() -> None:
    config = check("ConfigResponse", {**CONFIG["value"], "weather": {"location": "", "key": None}})
    assert config.weather.key is None


# --- countdown's providers' data, and the routes that serve it to a touchscreen ---------------------------------------

PANELS = fixtures.load("device_panels.json")


def test_departures_are_each_stops_under_its_key() -> None:
    example = fixtures.load("departures.json")
    assert example["ttl_s"] == keys.DEPARTURES_TTL_S
    for stop in example["stops"]:
        departures = check("StopDepartures", stop["value"])
        assert stop["key"] == keys.departures(departures.stop_id)
        times = [departure.expected_at for departure in departures.departures]
        assert times == sorted(times)  # soonest first
    sources = {stop["value"]["stop_id"].startswith("NSR:") for stop in example["stops"]}
    assert sources == {True, False}  # TfL's and Entur's, in one shape


def test_weather_is_a_places_forecast_under_its_weather_key() -> None:
    example = fixtures.load("weather.json")
    assert example["key"] == keys.weather(example["weather_key"])
    assert example["ttl_s"] == keys.WEATHER_TTL_S
    stored = check("StoredForecast", example["value"])
    check_schema("WeatherKey", example["weather_key"])
    assert stored.location == example["weather_key"]
    # What a touchscreen needs from it: now (day or night), the next hours, and sunrise and sunset.
    assert isinstance(stored.forecast.current["is_day"], bool)
    assert stored.forecast.hourly["time"]
    assert stored.forecast.daily["sunrise"]


def test_backgrounds_are_a_places_day_under_its_weather_key() -> None:
    example = fixtures.load("background.json")
    assert example["key"] == keys.background(example["weather_key"])
    assert example["ttl_s"] == keys.BACKGROUND_TTL_S
    stored = check("StoredBackground", example["value"])
    assert stored.location == example["weather_key"]
    starts = [image.starts_at for image in stored.images]
    assert starts == sorted(starts)  # in the order they start showing
    assert [image.phase for image in stored.images] == ["dawn", "day", "dusk", "night"]


def test_a_background_image_is_its_webp_under_its_sha256() -> None:
    example = fixtures.load("background.json")
    image = fixtures.read_bytes(example["image"]["file"])
    assert image[:4] == b"RIFF"
    assert image[8:12] == b"WEBP"
    digest = hashlib.sha256(image).hexdigest()
    check_schema("BackgroundDigest", digest)
    assert example["image"]["key"] == keys.background_image(digest)
    assert example["image"]["ttl_s"] == keys.BACKGROUND_IMAGE_TTL_S
    assert example["image"]["url"] == f"/api/backgrounds/{digest}"
    assert digest in {image["digest"] for image in example["value"]["images"]}
    assert TypeAdapter(models.BackgroundImage).validate_python(image) == image


def test_a_background_place_is_a_touchscreens_place_beside_its_subscription() -> None:
    example = fixtures.load("background_place.json")
    touchscreen = fixtures.load(example["device"])["config"]
    assert example["weather_key"] == touchscreen["weather"]["key"]
    check_schema("WeatherKey", example["weather_key"])
    assert example["set"] == keys.subscription(keys.BACKGROUND)
    assert example["weather_key"] in fixtures.load("subscriptions.json")["sets"][example["set"]]
    assert example["key"] == keys.background_place(example["weather_key"])
    assert "ttl_s" not in example  # kept until its place leaves the set
    place = check("BackgroundPlace", example["value"])
    assert place.country == touchscreen["notice_board"]["country"]
    assert place.postcodes == [touchscreen["notice_board"]["postcode"]]
    # A typed location that isn't placed yet has no country.
    assert check("BackgroundPlace", {"name": "london", "country": None, "postcodes": []}).country is None
    with pytest.raises(ValidationError):
        check_model("BackgroundPlace", {"name": "London"})


def test_a_line_statuses_short_forms_are_of_its_reasons_and_within_the_limits() -> None:
    stored = fixtures.load("tfl_notices.json")["lines"]["value"]
    lines = check("StoredLineStatus", stored)
    reasons = {" ".join(status["reason"].split()) for line in stored["lines"] for status in line["lineStatuses"]}
    assert {short.text for short in lines.shorts} < reasons  # of its reasons, and one has none yet
    for short in stored["shorts"]:
        check("NoticeShort", short)
        for field, limit in (("title", 32), ("summary", 64)):
            with pytest.raises(ValidationError):
                check_model("NoticeShort", short | {field: "x" * (limit + 1)})
    # A value stored before there were any reads as one with none (the models read a missing list as None).
    without = {key: value for key, value in stored.items() if key != "shorts"}
    assert not check("StoredLineStatus", without).shorts
    assert not check("StoredStationDisruptions", fixtures.load("tfl_notices.json")["stations"]["value"]).shorts
    assert not check("StoredRoadDisruptions", fixtures.load("tfl_notices.json")["roads"]["value"]).shorts


def test_tfl_notices_are_tfls_answers_under_their_keys() -> None:
    example = fixtures.load("tfl_notices.json")
    stop_id, postcode = example["stop_id"], example["postcode"]
    for kind, builder, schema in (
        ("lines", keys.tfl_line_status, "StoredLineStatus"),
        ("stations", keys.tfl_stations, "StoredStationDisruptions"),
    ):
        assert example[kind]["key"] == builder(stop_id)
        assert check(schema, example[kind]["value"]).stop_id == stop_id
    assert example["roads"]["key"] == keys.tfl_roads(postcode)
    assert check("StoredRoadDisruptions", example["roads"]["value"]).postcode == postcode
    lines = check("StoredLineStatus", example["lines"]["value"]).lines
    assert lines[0]["lineStatuses"][0]["statusSeverityDescription"]  # TfL's own names
    ttls = (example["lines"]["ttl_s"], example["stations"]["ttl_s"], example["roads"]["ttl_s"])
    assert ttls == (keys.TFL_LINE_STATUS_TTL_S, keys.TFL_STATIONS_TTL_S, keys.TFL_ROADS_TTL_S)


def test_the_tfl_network_is_every_tube_line_and_the_elizabeth_line() -> None:
    example = fixtures.load("tfl_network.json")
    assert example["key"] == keys.TFL_NETWORK
    assert example["ttl_s"] == keys.TFL_NETWORK_TTL_S
    lines = check("StoredNetworkStatus", example["value"]).lines
    assert {line["modeName"] for line in lines} == {"tube", "elizabeth-line"}
    assert len(lines) == 12  # the 11 Tube lines and the Elizabeth line
    assert lines[0]["lineStatuses"][0]["statusSeverityDescription"]  # TfL's own names


def test_entur_situations_are_enturs_answer_for_the_stop() -> None:
    example = fixtures.load("entur_situations.json")
    stored = check("StoredEnturSituations", example["value"])
    assert example["key"] == keys.entur_situations(stored.stop_id)
    assert example["ttl_s"] == keys.ENTUR_SITUATIONS_TTL_S
    stop = stored.data["stopPlace"]
    lines = [line for quay in stop["quays"] for line in quay["lines"]]
    situations = [situation for line in lines for situation in line["situations"]]
    assert {"summary", "validityPeriod", "severity", "reportType"} <= set(situations[0])  # Entur's own names
    assert [call["serviceJourney"]["line"]["publicCode"] for call in stop["estimatedCalls"]]


def test_met_office_warnings_are_the_regions_feed_under_the_postcodes_place() -> None:
    example = fixtures.load("met_office.json")
    assert example["key"] == keys.met_office(example["postcode"])
    assert example["ttl_s"] == keys.MET_OFFICE_TTL_S
    stored = check("StoredMetOfficeWarnings", example["value"])
    assert stored.postcode == example["postcode"]
    assert stored.items[0].title.startswith(("Yellow", "Amber", "Red"))


def test_bank_holidays_are_every_part_of_the_uks() -> None:
    example = fixtures.load("bank_holidays.json")
    assert example["key"] == keys.BANK_HOLIDAYS
    assert example["ttl_s"] == keys.BANK_HOLIDAYS_TTL_S
    stored = check("StoredBankHolidays", example["value"])
    assert set(stored.divisions) == {"england-and-wales", "scotland", "northern-ireland"}


def test_locations_are_where_each_postcode_is_or_that_it_isnt_one() -> None:
    example = fixtures.load("location.json")
    assert example["ttl_s"] == keys.LOCATION_TTL_S
    found = {}
    for entry in example["locations"]:
        assert entry["key"] == keys.location(entry["postcode"])
        stored = check("StoredLocation", entry["value"])
        assert stored.postcode == entry["postcode"]
        assert stored.found == (stored.location is not None)
        found[stored.postcode] = stored
    assert found["SE17 3LL"].location.region == "London"
    assert found["EH1 1YZ"].location.region is None  # outside England
    assert found["0150"].location.country == "Norway"
    assert not found["ZZ1 1ZZ"].found
    assert not found["0001"].found


def test_floods_are_the_eas_warnings_near_the_postcodes_place_under_its_names() -> None:
    example = fixtures.load("floods.json")
    assert example["ttl_s"] == keys.FLOODS_TTL_S
    for entry in example["places"]:
        assert entry["key"] == keys.floods(entry["postcode"])
        stored = check("StoredFloods", entry["value"])
        assert stored.postcode == entry["postcode"]
        # Written back under the EA's own names, as a writer dumps it.
        assert json.loads(stored.model_dump_json()) == entry["value"]
    levels = [warning["severityLevel"] for warning in example["places"][0]["value"]["floods"]["items"]]
    assert sorted(levels) == [1, 2, 3, 4]
    assert example["places"][-1]["value"]["floods"]["items"] == []  # all clear is still written


def test_bins_are_each_addresss_collection_days_or_that_binable_has_none() -> None:
    example = fixtures.load("bins.json")
    assert example["ttl_s"] == keys.BINS_TTL_S
    found = {}
    for entry in example["addresses"]:
        assert entry["key"] == keys.bins(entry["address"])
        assert entry["address"].count("|") == 3
        stored = check("StoredBinCollections", entry["value"])
        assert stored.found == bool(stored.collections)
        for collection in stored.collections:
            assert collection.dates == sorted(collection.dates)
        found[entry["address"]] = stored
    assert set(fixtures.load("subscriptions.json")["sets"][keys.subscription(keys.ADDRESS)]) <= set(found)
    oslo = found["Thorvald Meyers gate|10|0555|Oslo"]
    assert [collection.fraction for collection in oslo.collections] == ["paper", "residualWaste"]


def test_metalerts_are_mets_answers_for_all_of_norway_in_both_languages() -> None:
    example = fixtures.load("metalerts.json")
    assert example["key"] == keys.METALERTS
    assert example["ttl_s"] == keys.METALERTS_TTL_S
    stored = check("StoredMetAlerts", example["value"])
    for answer in (stored.no, stored.en):
        assert answer["type"] == "FeatureCollection"
        assert {feature["geometry"]["type"] for feature in answer["features"]} <= {"Polygon", "MultiPolygon"}
    assert [feature["properties"]["id"] for feature in stored.no["features"]] == [
        feature["properties"]["id"] for feature in stored.en["features"]
    ]


def test_the_panels_examples_are_a_paired_touchscreens() -> None:
    config = check("ConfigResponse", PANELS["config"])
    assert isinstance(config, models.TouchscreenConfig)
    assert config.device_id == PANELS["device_id"]


def test_get_weather_answers_the_configs_place_and_its_stored_forecast() -> None:
    weather = check("DeviceWeather", PANELS["weather"])
    place = PANELS["config"]["weather"]
    assert (weather.location, weather.key) == (place["location"], place["key"])
    assert PANELS["weather"]["forecast"] == fixtures.load("weather.json")["value"]
    assert PANELS["weather"]["background"] == fixtures.load("background.json")["value"]


def test_get_weather_without_a_background_is_still_a_device_weather() -> None:
    weather = {key: value for key, value in PANELS["weather"].items() if key != "background"}
    assert check("DeviceWeather", weather).background is None


def test_get_arrivals_answers_each_configured_stop_in_order_with_what_is_stored() -> None:
    arrivals = check("DeviceArrivals", PANELS["arrivals"])
    assert [(stop.source, stop.id) for stop in arrivals.stops] == [
        (stop["source"], stop["id"]) for stop in PANELS["config"]["arrivals"]["stops"]
    ]
    stored = {stop["value"]["stop_id"]: stop["value"] for stop in fixtures.load("departures.json")["stops"]}
    for stop in PANELS["arrivals"]["stops"]:
        assert stop["departures"] == stored.get(stop["id"])


def test_get_notices_answers_the_stored_sources_for_the_devices_stops_and_postcode() -> None:
    notices = check("DeviceNotices", PANELS["notices"])
    tfl = fixtures.load("tfl_notices.json")
    assert notices.postcode == PANELS["config"]["notice_board"]["postcode"]
    tfl_stops = [stop["id"] for stop in PANELS["config"]["arrivals"]["stops"] if stop["source"] == "tfl"]
    assert [stop.stop_id for stop in notices.tfl_stops] == tfl_stops
    assert PANELS["notices"]["tfl_stops"][0]["lines"] == tfl["lines"]["value"]
    assert PANELS["notices"]["tfl_stops"][1] == {"stop_id": tfl_stops[1], "lines": None, "stations": None}
    assert PANELS["notices"]["tfl_roads"] == tfl["roads"]["value"]
    assert PANELS["notices"]["met_office"] == fixtures.load("met_office.json")["value"]
    assert PANELS["notices"]["bank_holidays"] == fixtures.load("bank_holidays.json")["value"]
    assert PANELS["notices"]["tfl_network"] == fixtures.load("tfl_network.json")["value"]
    entur_stops = [stop["id"] for stop in PANELS["config"]["arrivals"]["stops"] if stop["source"] == "entur"]
    assert [stop.stop_id for stop in notices.entur_stops or []] == entur_stops
    assert PANELS["notices"]["entur_stops"] == [{"stop_id": entur_stops[0], "situations": None}]  # none stored
    # Its parcels are switched on, so it has what the parcel provider stored for it.
    assert PANELS["config"]["parcels"] == {"enabled": True, "days_ahead": None, "kept_hours": 4}
    assert PANELS["notices"]["parcels"] == fixtures.load("parcels.json")["value"]
    # A UK postcode: the EA's warnings near it, and none of MET Norway's.
    floods = {entry["postcode"]: entry["value"] for entry in fixtures.load("floods.json")["places"]}
    assert PANELS["notices"]["floods"] == floods[notices.postcode]
    assert notices.metalerts is None


NORWAY = fixtures.load("device_notices_norway.json")


def test_get_notices_for_a_norwegian_postcode_has_mets_warnings_covering_its_place() -> None:
    notices = check("DeviceNotices", NORWAY["notices"])
    assert (notices.postcode, notices.country) == (NORWAY["postcode"], "NO")
    assert NORWAY["location"] == keys.location(notices.postcode)
    assert (notices.tfl_roads, notices.met_office, notices.bank_holidays, notices.floods) == (None, None, None, None)
    stored = fixtures.load("metalerts.json")["value"]
    assert NORWAY["notices"]["metalerts"]["fetched_at"] == stored["fetched_at"]
    for language in ("no", "en"):
        narrowed = NORWAY["notices"]["metalerts"][language]
        # Each answer's other members as they came, and its Features a subset of it, in its order.
        assert {key: value for key, value in narrowed.items() if key != "features"} == {
            key: value for key, value in stored[language].items() if key != "features"
        }
        assert narrowed["features"] == [
            feature for feature in stored[language]["features"] if feature in narrowed["features"]
        ]
        assert 0 < len(narrowed["features"]) < len(stored[language]["features"])
    ids = {
        language: [f["properties"]["id"] for f in notices.metalerts.model_dump()[language]["features"]]
        for language in ("no", "en")
    }
    assert ids["no"] == ids["en"]
    # Its household's bin collection days, as the bins provider stored them for its address.
    board = fixtures.load("touchscreen.json")["config"]["notice_board"]
    address = board["address"]
    member = f"{address['street']}|{address['house_number']}|{board['postcode']}|{address['city']}"
    stored_bins = {entry["key"]: entry["value"] for entry in fixtures.load("bins.json")["addresses"]}
    assert NORWAY["notices"]["bins"] == stored_bins[keys.bins(member)]


def test_a_touchscreen_config_from_before_podcasts_has_the_tab_on_with_nothing_pinned() -> None:
    older = {key: value for key, value in TOUCHSCREEN["config"].items() if key != "podcasts"}
    check_schema("ConfigResponse", older)
    assert check("TouchscreenConfig", older).podcasts is None
    podcasts = check("TouchscreenPodcasts", {})
    assert podcasts.enabled
    assert not podcasts.pinned
    assert check("TouchscreenConfig", TOUCHSCREEN["config"]).podcasts.pinned == ["abels_taarn"]
    assert "podcasts" in contract()["$defs"]["ConfigSection"]["enum"]
    jsonschema = pytest.importorskip("jsonschema")
    for pinned in (["abels_taarn", "abels_taarn"], ["Abels Taarn"], [f"show_{number}" for number in range(21)]):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("TouchscreenPodcasts", {"pinned": pinned})


def test_a_touchscreens_parcels_are_off_and_its_notices_have_none_when_left_out() -> None:
    # As a config or an answer from before they were added reads.
    config = {key: value for key, value in TOUCHSCREEN["config"].items() if key != "parcels"}
    assert check("ConfigResponse", config).parcels is None
    notices = {key: value for key, value in PANELS["notices"].items() if key != "parcels"}
    assert check("DeviceNotices", notices).parcels is None


def test_notices_from_a_server_before_floods_and_metalerts_still_validate() -> None:
    older = {key: value for key, value in PANELS["notices"].items() if key not in {"floods", "metalerts"}}
    notices = check("DeviceNotices", older)
    assert (notices.floods, notices.metalerts) == (None, None)


def test_mta_departures_are_a_stations_both_directions_under_its_key() -> None:
    example = fixtures.load("departures_mta.json")
    assert example["ttl_s"] == keys.DEPARTURES_TTL_S
    for stop in example["stops"]:
        departures = check("StopDepartures", stop["value"])
        assert stop["key"] == keys.departures(departures.stop_id)
        # MTA: and the station's GTFS parent stop id, never one direction's platform.
        assert departures.stop_id.startswith("MTA:")
        assert departures.stop_id[-1] not in "NS"
        assert departures.mode == "subway"
        times = [departure.expected_at for departure in departures.departures]
        assert times == sorted(times)  # soonest first
        for departure in departures.departures:
            assert (departure.mode, departure.scheduled) == ("subway", False)
            assert departure.vehicle_id is not None
    times_square = check("StopDepartures", example["stops"][0]["value"])
    # Both directions in one list, each with its label at the station.
    assert {departure.platform for departure in times_square.departures} == {
        "Uptown & The Bronx",
        "Downtown & Brooklyn",
    }
    assert example["stops"][-1]["value"]["departures"] == []  # nothing due is still written
    assert check("DepartureStop", {"source": keys.MTA, "id": times_square.stop_id}).source == "mta"


def test_la_metro_rail_departures_are_a_stations_both_directions_under_its_key() -> None:
    example = fixtures.load("departures_lametro_rail.json")
    assert example["ttl_s"] == keys.DEPARTURES_TTL_S
    for stop in example["stops"]:
        departures = check("StopDepartures", stop["value"])
        assert stop["key"] == keys.departures(departures.stop_id)
        # The feed and the station's GTFS parent station, as rail and bus stop ids overlap.
        assert departures.stop_id.startswith("LAMETRO:rail:")
        assert departures.mode == "metro"
        times = [departure.expected_at for departure in departures.departures]
        assert times == sorted(times)  # soonest first
        for departure in departures.departures:
            assert (departure.mode, departure.scheduled, departure.platform) == ("metro", False, None)
            assert departure.line in {"A", "B", "C", "D", "E", "K"}
            assert departure.vehicle_id is not None
    metro_center = check("StopDepartures", example["stops"][0]["value"])
    # Both directions in one list, the destination telling the way.
    assert {(departure.line, departure.destination) for departure in metro_center.departures} == {
        ("A", "Downtown Long Beach Station"),
        ("A", "APU / Citrus College Station"),
        ("E", "Downtown Santa Monica Station"),
        ("E", "Atlantic Station"),
    }
    assert check("DepartureStop", {"source": keys.LAMETRO, "id": metro_center.stop_id}).source == "lametro"


def test_la_metro_bus_departures_are_one_side_of_the_streets_under_its_key() -> None:
    example = fixtures.load("departures_lametro_bus.json")
    assert example["ttl_s"] == keys.DEPARTURES_TTL_S
    for stop in example["stops"]:
        departures = check("StopDepartures", stop["value"])
        assert stop["key"] == keys.departures(departures.stop_id)
        assert departures.stop_id.startswith("LAMETRO:bus:")
        assert departures.mode == "bus"
        times = [departure.expected_at for departure in departures.departures]
        assert times == sorted(times)  # soonest first
        for departure in departures.departures:
            assert (departure.mode, departure.scheduled, departure.platform) == ("bus", False, None)
            assert departure.vehicle_id is not None
    first = check("StopDepartures", example["stops"][0]["value"])
    assert {departure.line for departure in first.departures} == {"2", "10/48"}
    assert example["stops"][-1]["value"]["departures"] == []  # nothing due is still written
    assert check("DepartureStop", {"source": keys.LAMETRO, "id": first.stop_id}).source == "lametro"


def test_us_locations_are_where_each_zip_code_is_or_that_it_isnt_one() -> None:
    example = fixtures.load("location_us.json")
    assert example["ttl_s"] == keys.LOCATION_TTL_S
    found = {}
    for entry in example["locations"]:
        assert entry["key"] == keys.location(entry["postcode"])
        stored = check("StoredLocation", entry["value"])
        assert stored.postcode == entry["postcode"]
        assert len(stored.postcode) == 5
        assert stored.postcode.isdigit()
        assert stored.found == (stored.location is not None)
        found[stored.postcode] = stored
    assert found["10036"].location.country == "United States"
    assert found["10036"].location.region is None  # outside England
    assert not found["00000"].found


def test_nws_alerts_are_the_alerts_at_the_zip_codes_place_under_nws_names() -> None:
    example = fixtures.load("nws.json")
    assert example["ttl_s"] == keys.NWS_TTL_S
    located = {entry["postcode"] for entry in fixtures.load("location_us.json")["locations"]}
    for entry in example["places"]:
        assert entry["key"] == keys.nws(entry["postcode"])
        assert entry["postcode"] in located
        stored = check("StoredNwsAlerts", entry["value"])
        assert stored.postcode == entry["postcode"]
        # Written back under NWS's own names, as a writer dumps it.
        assert json.loads(stored.model_dump_json()) == entry["value"]
    alerts = example["places"][0]["value"]["alerts"]
    assert {"event", "headline", "severity", "urgency", "onset", "ends", "expires", "areaDesc"} <= set(alerts[0])
    assert example["places"][-1]["value"]["alerts"] == []  # all clear is still written


def test_mta_alerts_are_the_whole_subways_alerts_under_one_key() -> None:
    example = fixtures.load("mta_alerts.json")
    assert example["key"] == keys.MTA_ALERTS
    assert example["ttl_s"] == keys.MTA_ALERTS_TTL_S
    stored = check("StoredMtaAlerts", example["value"])
    assert len({alert.id for alert in stored.alerts}) == len(stored.alerts)
    for alert in stored.alerts:
        assert alert.route_ids or alert.stop_ids
        assert len(set(alert.route_ids)) == len(alert.route_ids)
        assert len(set(alert.stop_ids)) == len(alert.stop_ids)
        for period in alert.active_periods:
            assert period.start is None or period.end is None or period.start < period.end
    assert json.loads(stored.model_dump_json()) == example["value"]


NEW_YORK = fixtures.load("device_notices_new_york.json")


def test_get_notices_for_a_us_zip_code_has_nws_alerts_and_the_mta_alerts_about_its_stations() -> None:
    notices = check("DeviceNotices", NEW_YORK["notices"])
    assert (notices.postcode, notices.country) == (NEW_YORK["postcode"], "US")
    assert NEW_YORK["location"] == keys.location(notices.postcode)
    assert (notices.tfl_roads, notices.met_office, notices.bank_holidays, notices.floods) == (None, None, None, None)
    assert (notices.metalerts, notices.bins, notices.tfl_network) == (None, None, None)
    nws = {entry["postcode"]: entry["value"] for entry in fixtures.load("nws.json")["places"]}
    assert NEW_YORK["notices"]["nws"] == nws[notices.postcode]
    # The alerts naming one of its stations (a platform's id is its station's and N or S), or a line stopping there.
    stations = {stop.removeprefix("MTA:") for stop in NEW_YORK["mta_stops"]}
    departures = {stop["value"]["stop_id"]: stop["value"] for stop in fixtures.load("departures_mta.json")["stops"]}
    lines = {departure["line"] for stop in NEW_YORK["mta_stops"] for departure in departures[stop]["departures"]}
    stored = fixtures.load("mta_alerts.json")["value"]
    about = [
        alert
        for alert in stored["alerts"]
        if {stop_id.rstrip("NS") for stop_id in alert["stop_ids"]} & stations or set(alert["route_ids"]) & lines
    ]
    assert NEW_YORK["notices"]["mta_alerts"] == {**stored, "alerts": about}
    assert 0 < len(about) < len(stored["alerts"])


def test_get_notices_mta_network_is_the_alerts_in_force_naming_a_line() -> None:
    notices = check("DeviceNotices", NEW_YORK["notices"])
    stored = fixtures.load("mta_alerts.json")["value"]
    fetched_at = datetime.fromisoformat(stored["fetched_at"])

    def in_force(alert: dict[str, Any]) -> bool:
        periods = alert["active_periods"]
        return not periods or any(
            (period["start"] is None or datetime.fromisoformat(period["start"]) <= fetched_at)
            and (period["end"] is None or fetched_at <= datetime.fromisoformat(period["end"]))
            for period in periods
        )

    lines = [alert for alert in stored["alerts"] if alert["route_ids"] and in_force(alert)]
    assert NEW_YORK["notices"]["mta_network"] == {**stored, "alerts": lines}
    assert notices.mta_network is not None
    assert 0 < len(lines) < len(stored["alerts"])


def test_notices_from_a_server_before_nws_and_mta_alerts_still_validate() -> None:
    newer = {"nws", "mta_alerts", "mta_network"}
    older = {key: value for key, value in NEW_YORK["notices"].items() if key not in newer}
    notices = check("DeviceNotices", older)
    assert (notices.nws, notices.mta_alerts, notices.mta_network) == (None, None, None)


def test_a_touchscreen_config_from_before_its_time_zone_leaves_the_devices_own() -> None:
    older = {key: value for key, value in TOUCHSCREEN["config"].items() if key != "timezone"}
    check_schema("ConfigResponse", older)
    assert check("TouchscreenConfig", older).timezone is None
    assert check("TouchscreenConfig", TOUCHSCREEN["config"]).timezone == "Europe/Oslo"
    # The server's, as an e-paper screen's is: not a section of its own.
    assert "timezone" not in contract()["$defs"]["ConfigSection"]["enum"]


def test_a_touchscreen_sends_clips_to_the_other_touchscreens_and_finds_theirs_in_its_inbox() -> None:
    example = fixtures.load("clips.json")
    me = example["device_id"]
    recipients = check("ClipRecipients", example["recipients"])
    names = [tablet.name for tablet in recipients.tablets]
    assert names == sorted(names, key=str.casefold)
    assert me not in {tablet.device_id for tablet in recipients.tablets}

    # The form's fields beside its file, each a ClipUpload's; every recipient one from the list, and all of them sent.
    upload = contract()["$defs"]["ClipUpload"]
    for field, value in example["send"].items():
        check_schema_property("ClipUpload", field, value)
    assert set(example["send"]) | {"file"} == set(upload["required"])
    assert set(example["send"]["recipients"]) <= {tablet.device_id for tablet in recipients.tablets}
    assert check("ClipSent", example["sent"]).sent_to == example["send"]["recipients"]

    inbox = check("ClipInbox", example["inbox"])
    now = datetime.fromisoformat(example["now"])
    sent = [clip.sent_at for clip in inbox.clips]
    assert sent == sorted(sent, reverse=True)
    for clip in inbox.clips:
        assert clip.expires_at - clip.sent_at == timedelta(days=7)
        assert clip.sent_at <= now < clip.expires_at
        assert clip.from_.device_id != me
    assert {clip.kind for clip in inbox.clips} == {"audio", "video"}
    assert {clip.heard for clip in inbox.clips} == {True, False}
    # The model reads the sender as `from`, and writes it back so.
    assert "from" in json.loads(inbox.clips[0].model_dump_json())
    assert check("ClipInbox", example["empty_inbox"]).clips == []

    first = inbox.clips[0]
    assert example["clip_path"] == {"id": first.id}
    assert example["media_content_type"] == f"{first.kind}/webm"
    media = contract()["paths"]["/api/devices/clips/{id}/media"]["get"]["responses"]["200"]["content"]
    assert example["media_content_type"] in media


def test_a_clip_is_at_most_a_minute_and_a_second_long_and_goes_to_someone() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    check_schema("ClipDurationMs", 61_000)
    for bad in (0, 61_001, 1.5):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("ClipDurationMs", bad)
    for bad in ([], ["1b2c3d4e5f60", "1b2c3d4e5f60"], ["Kitchen"]):
        with pytest.raises(jsonschema.ValidationError):
            check_schema_property("ClipUpload", "recipients", bad)
    for bad in ("", "a/b", "a" * 65):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("ClipId", bad)
    with pytest.raises(jsonschema.ValidationError):
        check_schema("ClipKind", "image")


def test_every_touchscreen_starts_on_the_stable_update_channel() -> None:
    assert check("TouchscreenConfig", TOUCHSCREEN["config"]).update_channel == "stable"
    assert check("UpdateChannel", "beta") == "beta"
    # Required in what the server answers, and only stable or beta.
    jsonschema = pytest.importorskip("jsonschema")
    wrong = (
        {key: value for key, value in TOUCHSCREEN["config"].items() if key != "update_channel"},
        {**TOUCHSCREEN["config"], "update_channel": "nightly"},
    )
    for config in wrong:
        with pytest.raises(jsonschema.ValidationError):
            check_schema("ConfigResponse", config)
        with pytest.raises(ValidationError):
            check_model("ConfigResponse", config)
    # A save can't change it: it's the server's, set by an admin.
    assert contract()["$defs"]["TouchscreenConfig"]["properties"]["update_channel"]["readOnly"]


ADMIN = fixtures.load("admin_devices.json")


def test_an_admin_lists_every_touchscreen_paired_or_not() -> None:
    listed = check("AdminDevices", ADMIN["devices"]).touchscreens
    assert [touchscreen.device_id for touchscreen in listed] == sorted(touchscreen.device_id for touchscreen in listed)
    paired, unpaired = listed
    assert paired.device_id == TOUCHSCREEN["device_id"]
    assert paired.paired
    assert paired.last_seen is not None
    # One that registered itself and no one has paired: no name, never seen since, and on stable like every other.
    assert not unpaired.paired
    assert (unpaired.name, unpaired.last_seen) == (None, None)
    assert {touchscreen.update_channel for touchscreen in listed} == {"stable"}


def test_an_admin_moves_a_touchscreen_to_another_update_channel() -> None:
    change = check("UpdateChannelChange", ADMIN["change"])
    changed = check("AdminTouchscreen", ADMIN["changed"])
    assert changed.device_id == ADMIN["device_id"]
    assert changed.update_channel == change.update_channel == "beta"
    before = next(t for t in ADMIN["devices"]["touchscreens"] if t["device_id"] == ADMIN["device_id"])
    assert {**before, "update_channel": "beta"} == ADMIN["changed"]
    jsonschema = pytest.importorskip("jsonschema")
    for body in ({}, {"update_channel": "nightly"}, {"update_channel": "beta", "device_id": ADMIN["device_id"]}):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("UpdateChannelChange", body)
        with pytest.raises(ValidationError):
            check_model("UpdateChannelChange", body)


BIKES = fixtures.load("bikes.json")
DEVICE_BIKES = fixtures.load("device_bikes.json")


def _member(latitude: float, longitude: float) -> str:
    """Return a position as v1:sub:bikes has it: each degree rounded to 4 places, joined by a comma."""
    return f"{latitude:.4f},{longitude:.4f}"


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Return the great-circle distance between two positions, in metres."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def test_bikes_are_whats_near_a_position_under_its_key() -> None:
    assert BIKES["ttl_s"] == keys.BIKES_TTL_S == 180
    for entry in BIKES["positions"]:
        stored = check("StoredBikes", entry["value"])
        centre = (stored.position.latitude, stored.position.longitude)
        assert entry["key"] == keys.bikes(_member(*centre))
        # Written as its key has it, so every distance is from the key's own position.
        assert centre == (round(centre[0], 4), round(centre[1], 4))
        # Nearest first, within the 1,000 metres, as the crow flies (to the metre).
        for items in (stored.stations, stored.vehicles):
            assert [item.distance for item in items] == sorted(item.distance for item in items)
            for item in items:
                assert abs(_metres(centre, (item.latitude, item.longitude)) - item.distance) <= 1
        # Every station and vehicle names a system listed, and every system listed has something here.
        named = {item.system_id for item in (*stored.stations, *stored.vehicles)}
        assert named == {system.id for system in stored.systems}
        # A station's id is unique within its system.
        assert len({(s.system_id, s.id) for s in stored.stations}) == len(stored.stations)
        # Written back as a writer dumps it, every kind counted.
        assert json.loads(stored.model_dump_json()) == entry["value"]
    # Nothing near is still written, with nothing in it.
    empty = BIKES["positions"][-1]["value"]
    assert (empty["systems"], empty["stations"], empty["vehicles"]) == ([], [], [])


def test_bikes_cover_docked_and_dockless_schemes_whatever_the_city() -> None:
    nyc, oslo, _ = (check("StoredBikes", entry["value"]) for entry in BIKES["positions"])
    # Citi Bike's stations count classic and electric bikes apart; one has none to rent, one no room to return to.
    assert any(station.available.ebike for station in nyc.stations)
    assert any(not any(station.available.model_dump().values()) for station in nyc.stations)
    assert any(not station.returning and station.docks_available == 0 for station in nyc.stations)
    # Oslo's scooters are dockless, from more than one operator; a station switched off rents and takes nothing.
    assert {vehicle.kind for vehicle in oslo.vehicles} >= {"scooter"}
    assert len({vehicle.system_id for vehicle in oslo.vehicles}) > 1
    assert any(not station.renting and not station.returning for station in oslo.stations)
    # A system whose terms ask for credit says so.
    assert any(system.attribution for system in nyc.systems)


def test_a_vehicle_is_one_of_the_kinds_and_a_station_counts_every_kind() -> None:
    station = BIKES["positions"][0]["value"]["stations"][0]
    assert set(station["available"]) == set(contract()["$defs"]["VehicleKind"]["enum"])
    vehicle = BIKES["positions"][0]["value"]["vehicles"][0]
    jsonschema = pytest.importorskip("jsonschema")
    # Every kind is always there, a kind with none as 0: a count left out is refused.
    with pytest.raises(jsonschema.ValidationError):
        check_schema("VehicleCounts", {"bike": 2})
    with pytest.raises(ValidationError):
        check_model("VehicleCounts", {"bike": 2})
    for bad in ({**vehicle, "kind": "car"}, {**vehicle, "distance": 1001}):
        with pytest.raises(jsonschema.ValidationError):
            check_schema("BikeVehicle", bad)
        with pytest.raises(ValidationError):
            check_model("BikeVehicle", bad)


def test_get_bikes_is_the_stored_value_at_the_rounded_position() -> None:
    stored = {entry["key"]: entry["value"] for entry in BIKES["positions"]}
    answered = 0
    for device in DEVICE_BIKES["devices"]:
        check("DeviceId", device["device_id"])
        config = check("TouchscreenBikes", device["bikes_config"])
        answer = check("DeviceBikes", device["answer"])
        if config.enabled and config.position is not None:
            key = keys.bikes(_member(config.position.latitude, config.position.longitude))
            assert device["answer"]["bikes"] == stored[key]
            answered += 1
        else:
            assert answer.bikes is None
    assert 0 < answered < len(DEVICE_BIKES["devices"])


def test_bike_share_is_off_until_set() -> None:
    assert check_model("TouchscreenBikes", {}).enabled
    assert check_model("TouchscreenBikes", {}).position is None
    # A touchscreen from before bike share reads as off.
    before = {name: value for name, value in TOUCHSCREEN["config"].items() if name != "bikes"}
    assert check_model("TouchscreenConfig", before).bikes is None
