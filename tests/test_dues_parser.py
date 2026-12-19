"""Tests for dues_parser. All data here is fake; no network calls are made."""

import csv
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dues_parser as dp  # noqa: E402
from dues_parser import NOTES_RE, Discord, Row, RowError, UserNotFoundError  # noqa: E402

HEADER = ["Select", "Date", "PurchaseRequest", "Notes", "Type", "Amount", "Running Balance", ""]


def dues_note(username="testuser1", name="DOE, Jane", eid="jd0001"):
    return f"Sport Club Dues - {username} - {name} ({eid})"


def make_csv(path: Path, rows: list[dict]) -> Path:
    """Write a RecSports-style CSV (newest first, unnamed id column last)."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, quoting=csv.QUOTE_ALL)
        w.writerow(HEADER)
        for r in sorted(rows, key=lambda r: r["id"], reverse=True):
            w.writerow([
                "", r.get("date", "11/08/26"), "", r.get("notes", dues_note()),
                r.get("type", "Credit (Income)"), r.get("amount", "$95.00"), "$0", str(r["id"]),
            ])
    return path


def read_csv(path: Path) -> list[list[str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f))


# --------------------------------------------------------------------------
# NOTES_RE
# --------------------------------------------------------------------------

class TestNotesRegex:
    def test_normal_note(self):
        m = NOTES_RE.match("Sport Club Dues - testuser1 - DOE, Jane (jd0001)")
        assert m["username"] == "testuser1"
        assert m["name"] == "DOE, Jane"
        assert m["eid"] == "jd0001"

    def test_username_containing_separator(self):
        m = NOTES_RE.match("Sport Club Dues - my - name - DOE, Jane (jd0001)")
        assert m["username"] == "my - name"
        assert m["name"] == "DOE, Jane"

    def test_trailing_whitespace_allowed(self):
        assert NOTES_RE.match("Sport Club Dues - testuser1 - DOE, Jane (jd0001)  \n")

    def test_missing_eid_does_not_match(self):
        assert not NOTES_RE.match("Sport Club Dues - testuser1 - DOE, Jane")

    def test_wrong_prefix_does_not_match(self):
        assert not NOTES_RE.match("Club Dues - testuser1 - DOE, Jane (jd0001)")

    def test_empty_username_does_not_match(self):
        assert not NOTES_RE.match("Sport Club Dues -  - DOE, Jane (jd0001)")

    def test_unrelated_note_does_not_match(self):
        assert not NOTES_RE.match("Disencumbering funds for purchase.Request: Mesh Tees")


# --------------------------------------------------------------------------
# parse_row
# --------------------------------------------------------------------------

def row(notes=None, amount="95.00", row_id=1, type_="Credit (Income)"):
    return Row(row_id, "11/08/26", notes if notes is not None else dues_note(), type_, Decimal(amount))


class TestParseRow:
    def test_valid_row(self):
        parsed = dp.parse_row(row(), Decimal("95"))
        assert (parsed.username, parsed.name, parsed.eid) == ("testuser1", "DOE, Jane", "jd0001")

    def test_strips_whitespace_from_fields(self):
        parsed = dp.parse_row(row(notes=dues_note(username="  spaced  ")), None)
        assert parsed.username == "spaced"

    def test_wrong_amount_raises(self):
        with pytest.raises(RowError, match="unexpected amount"):
            dp.parse_row(row(amount="80.00"), Decimal("95"))

    def test_no_expected_amount_skips_check(self):
        assert dp.parse_row(row(amount="1.23"), None)

    def test_unparseable_notes_raises(self):
        with pytest.raises(RowError, match="could not parse Notes"):
            dp.parse_row(row(notes="Sport Club Dues - garbage"), None)


# --------------------------------------------------------------------------
# read_rows
# --------------------------------------------------------------------------

class TestReadRows:
    def test_sorted_oldest_first(self, tmp_path):
        path = make_csv(tmp_path / "a.csv", [{"id": 3}, {"id": 1}, {"id": 2}])
        assert [r.row_id for r in dp.read_rows(path)] == [1, 2, 3]

    def test_fields_parsed(self, tmp_path):
        path = make_csv(tmp_path / "a.csv", [
            {"id": 7, "date": "10/25/26", "notes": dues_note(), "type": "Credit (Income)", "amount": "$95.00"}
        ])
        (r,) = dp.read_rows(path)
        assert (r.row_id, r.date, r.type, r.amount) == (7, "10/25/26", "Credit (Income)", Decimal("95.00"))
        assert r.notes == dues_note()

    @pytest.mark.parametrize("text, expected", [
        ("$1,000.50", Decimal("1000.50")),
        ("-$442.47", Decimal("-442.47")),
        ("$0.00", Decimal("0.00")),
    ])
    def test_amount_formats(self, tmp_path, text, expected):
        path = make_csv(tmp_path / "a.csv", [{"id": 1, "amount": text}])
        assert dp.read_rows(path)[0].amount == expected

    def test_rows_without_numeric_id_are_dropped(self, tmp_path):
        path = tmp_path / "a.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerow(["", "11/08/26", "", dues_note(), "Credit (Income)", "$95.00", "$0", "5"])
            w.writerow(["", "11/08/26", "", dues_note(), "Credit (Income)", "$95.00", "$0", "abc"])
            w.writerow(["", "11/08/26", "", dues_note(), "Credit (Income)", "$95.00", "$0", ""])
        assert [r.row_id for r in dp.read_rows(path)] == [5]


# --------------------------------------------------------------------------
# Discord client
# --------------------------------------------------------------------------

def member(username, user_id):
    return {"user": {"username": username, "id": user_id}}


@pytest.fixture
def discord():
    return Discord("token", "GUILD", "MEMBER_ROLE", "PROSPECT_ROLE")


class TestFindUserId:
    def test_single_match(self, discord, monkeypatch):
        monkeypatch.setattr(discord, "_request", lambda *a, **k: [member("testuser1", "111")])
        assert discord.find_user_id("testuser1") == "111"

    def test_match_is_case_insensitive(self, discord, monkeypatch):
        monkeypatch.setattr(discord, "_request", lambda *a, **k: [member("TestUser1", "111")])
        assert discord.find_user_id("testuser1") == "111"

    def test_search_results_that_only_contain_the_name_are_ignored(self, discord, monkeypatch):
        monkeypatch.setattr(discord, "_request",
                            lambda *a, **k: [member("testuser10", "222"), member("testuser1", "111")])
        assert discord.find_user_id("testuser1") == "111"

    def test_no_exact_match_raises(self, discord, monkeypatch):
        monkeypatch.setattr(discord, "_request", lambda *a, **k: [member("testuser10", "222")])
        with pytest.raises(RowError, match="not found"):
            discord.find_user_id("testuser1")

    def test_empty_results_raises(self, discord, monkeypatch):
        monkeypatch.setattr(discord, "_request", lambda *a, **k: [])
        with pytest.raises(RowError, match="not found"):
            discord.find_user_id("testuser1")

    def test_multiple_matches_raises(self, discord, monkeypatch):
        monkeypatch.setattr(discord, "_request",
                            lambda *a, **k: [member("TestUser1", "111"), member("testuser1", "222")])
        with pytest.raises(RowError, match="multiple"):
            discord.find_user_id("testuser1")

    def test_search_request_shape(self, discord, monkeypatch):
        seen = {}

        def fake(method, path, params=None):
            seen.update(method=method, path=path, params=params)
            return [member("testuser1", "111")]

        monkeypatch.setattr(discord, "_request", fake)
        discord.find_user_id("testuser1")
        assert seen["method"] == "GET"
        assert seen["path"] == "/guilds/GUILD/members/search"
        assert seen["params"]["query"] == "testuser1"


class TestPromote:
    def test_adds_member_role_and_removes_prospective_role(self, discord, monkeypatch):
        calls = []
        monkeypatch.setattr(discord, "find_user_id", lambda name: "111")
        monkeypatch.setattr(discord, "_request", lambda method, path, params=None: calls.append((method, path)))
        discord.promote("testuser1")
        assert calls == [
            ("PUT", "/guilds/GUILD/members/111/roles/MEMBER_ROLE"),
            ("DELETE", "/guilds/GUILD/members/111/roles/PROSPECT_ROLE"),
        ]

    def test_no_role_calls_when_user_not_found(self, discord, monkeypatch):
        calls = []

        def not_found(name):
            raise RowError("not found")

        monkeypatch.setattr(discord, "find_user_id", not_found)
        monkeypatch.setattr(discord, "_request", lambda *a, **k: calls.append(a))
        with pytest.raises(RowError):
            discord.promote("testuser1")
        assert calls == []


class TestRequest:
    @staticmethod
    def response(status, body=b""):
        r = requests.Response()
        r.status_code = status
        r._content = body
        return r

    def test_http_error_becomes_row_error(self, discord, monkeypatch):
        resp = self.response(403, b'{"message": "Missing Permissions"}')
        monkeypatch.setattr(discord.session, "request", lambda *a, **k: resp)
        with pytest.raises(RowError, match="403.*Missing Permissions"):
            discord._request("PUT", "/x")

    def test_network_error_becomes_row_error(self, discord, monkeypatch):
        def boom(*a, **k):
            raise requests.ConnectionError("down")

        monkeypatch.setattr(discord.session, "request", boom)
        with pytest.raises(RowError, match="request failed"):
            discord._request("GET", "/x")

    def test_empty_body_returns_none(self, discord, monkeypatch):
        monkeypatch.setattr(discord.session, "request", lambda *a, **k: self.response(204))
        assert discord._request("PUT", "/x") is None

    def test_json_body_is_parsed(self, discord, monkeypatch):
        monkeypatch.setattr(discord.session, "request", lambda *a, **k: self.response(200, b'[{"a": 1}]'))
        assert discord._request("GET", "/x") == [{"a": 1}]


class TestDiscordFromEnv:
    def test_missing_variables_exit(self, monkeypatch):
        monkeypatch.setattr(dp, "load_dotenv", lambda: None)
        for name in ["DISCORD_BOT_TOKEN", "DISCORD_GUILD_ID", "MEMBER_ROLE_ID", "PROSPECTIVE_ROLE_ID"]:
            monkeypatch.delenv(name, raising=False)
        with pytest.raises(SystemExit, match="DISCORD_BOT_TOKEN"):
            dp.discord_from_env()


# --------------------------------------------------------------------------
# State and output files
# --------------------------------------------------------------------------

class TestStateAndOutput:
    def test_load_last_id_defaults_to_zero(self, tmp_path):
        assert dp.load_last_id(tmp_path / "missing.json") == 0

    def test_load_last_id_reads_value(self, tmp_path):
        p = tmp_path / "state.json"
        p.write_text(json.dumps({"last_row_id": 42}))
        assert dp.load_last_id(p) == 42

    def test_append_with_no_rows_creates_no_file(self, tmp_path):
        p = tmp_path / "out.csv"
        dp.write_csv(p, [], append=True)
        assert not p.exists()

    def test_append_adds_to_existing(self, tmp_path):
        p = tmp_path / "out.csv"
        dp.write_csv(p, [["a", "1"]], append=True)
        dp.write_csv(p, [["b", "2"]], append=True)
        assert read_csv(p) == [["a", "1"], ["b", "2"]]

    def test_overwrite_replaces_contents(self, tmp_path):
        p = tmp_path / "out.csv"
        dp.write_csv(p, [["a", "1"]], append=False)
        dp.write_csv(p, [["b", "2"]], append=False)
        assert read_csv(p) == [["b", "2"]]

    def test_overwrite_with_no_rows_empties_file(self, tmp_path):
        p = tmp_path / "out.csv"
        dp.write_csv(p, [["a", "1"]], append=False)
        dp.write_csv(p, [], append=False)
        assert read_csv(p) == []


# --------------------------------------------------------------------------
# main()
# --------------------------------------------------------------------------

class FakeDiscord:
    def __init__(self, fail_for=()):
        self.fail_for = set(fail_for)
        self.promoted = []

    def promote(self, username):
        if username in self.fail_for:
            raise UserNotFoundError(f"Discord user '{username}' not found")
        self.promoted.append(username)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Returns run(rows, *args, fake=None) that runs main() against files in tmp_path."""
    paths = {
        "csv": tmp_path / "in.csv",
        "state": tmp_path / "state.json",
        "success": tmp_path / "success.csv",
        "failure": tmp_path / "failure.csv",
    }

    class Env:
        pass

    e = Env()
    e.paths = paths
    e.fake = FakeDiscord()
    e.client_requests = 0  # how many times main() asked for a Discord client

    def get_client():
        e.client_requests += 1
        return e.fake

    def run(rows, *extra, amount="95"):
        make_csv(paths["csv"], rows)
        argv = ["dues_parser.py", str(paths["csv"]), "--amount", amount,
                "--state", str(paths["state"]),
                "--success-file", str(paths["success"]),
                "--failure-file", str(paths["failure"]), *extra]
        monkeypatch.setattr(sys, "argv", argv)
        monkeypatch.setattr(dp, "discord_from_env", get_client)
        dp.main()

    e.run = run
    return e


class TestMain:
    def test_success_promotes_and_records(self, env):
        env.run([{"id": 1, "date": "10/25/26", "notes": dues_note("alice", "DOE, Jane", "jd0001")}])
        assert env.fake.promoted == ["alice"]
        assert read_csv(env.paths["success"]) == [["jd0001", "DOE, Jane", "10/25/26", "1"]]
        assert read_csv(env.paths["failure"]) == []
        assert dp.load_last_id(env.paths["state"]) == 1

    def test_rows_processed_oldest_first(self, env):
        env.run([
            {"id": 3, "notes": dues_note("carol", eid="c3")},
            {"id": 1, "notes": dues_note("alice", eid="a1")},
            {"id": 2, "notes": dues_note("bob", eid="b2")},
        ])
        assert env.fake.promoted == ["alice", "bob", "carol"]

    def test_rows_at_or_below_checkpoint_ignored(self, env):
        env.paths["state"].write_text(json.dumps({"last_row_id": 2}))
        env.run([
            {"id": 1, "notes": dues_note("old1", eid="o1")},
            {"id": 2, "notes": dues_note("old2", eid="o2")},
            {"id": 3, "notes": dues_note("new", eid="n3")},
        ])
        assert env.fake.promoted == ["new"]
        assert dp.load_last_id(env.paths["state"]) == 3

    def test_no_new_rows_leaves_state_and_outputs_untouched(self, env, capsys):
        env.paths["state"].write_text(json.dumps({"last_row_id": 5}))
        env.run([{"id": 5}])
        assert "No rows after id 5" in capsys.readouterr().out
        assert env.fake.promoted == []
        assert not env.paths["success"].exists()
        assert not env.paths["failure"].exists()
        assert dp.load_last_id(env.paths["state"]) == 5

    def test_non_dues_rows_skipped_silently_but_checkpoint_advances(self, env):
        env.run([
            {"id": 1, "type": "Debit (Expense)", "notes": "Brazilian Jiu Jitsu - Austin Screen Printing", "amount": "-$442.47"},
            {"id": 2, "type": "Encumbrance (Held)", "notes": "Encumbering fundsRequest: Mesh Tees"},
            {"id": 3, "type": "Credit (Income)", "notes": "Donation from alumni", "amount": "$50.00"},
        ])
        assert env.fake.promoted == []
        assert not env.paths["success"].exists()
        assert read_csv(env.paths["failure"]) == []
        assert dp.load_last_id(env.paths["state"]) == 3

    def test_wrong_amount_recorded_as_failure(self, env):
        env.run([{"id": 1, "date": "10/25/26", "amount": "$80.00",
                  "notes": dues_note("alice", "DOE, Jane", "jd0001")}])
        assert env.fake.promoted == []
        (fail,) = read_csv(env.paths["failure"])
        assert fail[:4] == ["jd0001", "DOE, Jane", "10/25/26", "1"]
        assert "unexpected amount" in fail[4]

    def test_unparseable_notes_failure_has_blank_eid_and_name(self, env):
        env.run([{"id": 1, "date": "10/25/26", "notes": "Sport Club Dues - garbage"}])
        (fail,) = read_csv(env.paths["failure"])
        assert fail[:4] == ["", "", "10/25/26", "1"]
        assert "could not parse Notes" in fail[4]

    def test_discord_failure_recorded_and_run_continues(self, env):
        env.fake = FakeDiscord(fail_for={"bad"})
        env.run([
            {"id": 1, "notes": dues_note("alice", eid="a1")},
            {"id": 2, "notes": dues_note("bad", "ROE, Rick", "rr0002")},
            {"id": 3, "notes": dues_note("carol", eid="c3")},
        ])
        assert env.fake.promoted == ["alice", "carol"]
        assert [r[0] for r in read_csv(env.paths["success"])] == ["a1", "c3"]
        (fail,) = read_csv(env.paths["failure"])
        assert fail[:4] == ["rr0002", "ROE, Rick", "11/08/26", "2"]
        assert "not found" in fail[4]
        assert dp.load_last_id(env.paths["state"]) == 3

    def test_success_file_appends_failure_file_overwrites(self, env):
        env.fake = FakeDiscord(fail_for={"bad1", "bad2"})
        env.run([
            {"id": 1, "notes": dues_note("alice", eid="a1")},
            {"id": 2, "notes": dues_note("bad1", eid="b1")},
        ])
        env.run([
            {"id": 1, "notes": dues_note("alice", eid="a1")},
            {"id": 2, "notes": dues_note("bad1", eid="b1")},
            {"id": 3, "notes": dues_note("dave", eid="d3")},
            {"id": 4, "notes": dues_note("bad2", eid="b2")},
        ])
        assert [r[0] for r in read_csv(env.paths["success"])] == ["a1", "d3"]
        assert [r[0] for r in read_csv(env.paths["failure"])] == ["b2"]

    def test_amount_skip_accepts_any_amount(self, env):
        env.run([{"id": 1, "amount": "$12.34"}], amount="skip")
        assert env.fake.promoted == ["testuser1"]

    def test_invalid_amount_argument_exits(self, env):
        with pytest.raises(SystemExit) as exc:
            env.run([{"id": 1}], amount="abc")
        assert exc.value.code == 2

    def test_dry_run_never_touches_discord_or_files(self, env, capsys):
        env.run([{"id": 1}], "--dry-run")
        assert env.client_requests == 0
        assert env.fake.promoted == []
        for p in env.paths["success"], env.paths["failure"], env.paths["state"]:
            assert not p.exists()
        out = capsys.readouterr().out
        assert "[dry-run] would promote 'testuser1'" in out

    def test_dry_run_reports_failures(self, env, capsys):
        env.run([{"id": 1, "amount": "$80.00"}], "--dry-run")
        assert "[dry-run] FAIL row 1" in capsys.readouterr().out
        assert not env.paths["failure"].exists()


# --------------------------------------------------------------------------
# LLM fallback (the Gemini call itself is always faked)
# --------------------------------------------------------------------------

class TestExtractUsername:
    @staticmethod
    def fake_llm(monkeypatch, answer):
        monkeypatch.setattr(dp, "_call_gemini", lambda text: answer)

    def test_valid_suggestion_returned(self, monkeypatch):
        self.fake_llm(monkeypatch, "testuser1")
        assert dp.extract_username("my discord is testuser1") == "testuser1"

    def test_leading_at_sign_stripped(self, monkeypatch):
        self.fake_llm(monkeypatch, "@testuser1")
        assert dp.extract_username("my discord is @testuser1") == "testuser1"

    def test_match_against_text_is_case_insensitive(self, monkeypatch):
        self.fake_llm(monkeypatch, "TestUser1")
        assert dp.extract_username("my discord is testuser1") == "TestUser1"

    def test_empty_answer_rejected(self, monkeypatch):
        self.fake_llm(monkeypatch, "")
        with pytest.raises(RowError, match="no valid username"):
            dp.extract_username("no handle here")

    def test_invented_username_rejected(self, monkeypatch):
        self.fake_llm(monkeypatch, "someoneelse")
        with pytest.raises(RowError, match="does not appear"):
            dp.extract_username("my discord is testuser1")

    def test_invalid_characters_rejected(self, monkeypatch):
        self.fake_llm(monkeypatch, "my discord")
        with pytest.raises(RowError, match="no valid username"):
            dp.extract_username("my discord is testuser1")

    def test_suggestion_identical_to_input_rejected(self, monkeypatch):
        self.fake_llm(monkeypatch, "testuser1")
        with pytest.raises(RowError, match="no different username"):
            dp.extract_username("testuser1")

    def test_sdk_errors_become_row_errors(self, monkeypatch):
        def boom(text):
            raise ConnectionError("down")

        monkeypatch.setattr(dp, "_call_gemini", boom)
        with pytest.raises(RowError, match="LLM request failed"):
            dp.extract_username("my discord is testuser1")


class TestPromoteWithFallback:
    @staticmethod
    def forbid_llm(monkeypatch):
        def fail(text):
            raise AssertionError("LLM must not be called")

        monkeypatch.setattr(dp, "extract_username", fail)

    def test_found_first_try_never_calls_llm(self, monkeypatch):
        self.forbid_llm(monkeypatch)
        fake = FakeDiscord()
        assert dp.promote_with_fallback(fake, "alice", True) == "alice"
        assert fake.promoted == ["alice"]

    def test_not_found_without_flag_raises(self, monkeypatch):
        self.forbid_llm(monkeypatch)
        with pytest.raises(UserNotFoundError):
            dp.promote_with_fallback(FakeDiscord(fail_for={"typo"}), "typo", False)

    def test_not_found_with_flag_uses_llm_suggestion(self, monkeypatch):
        monkeypatch.setattr(dp, "extract_username", lambda text: "testuser1")
        fake = FakeDiscord(fail_for={"my discord is testuser1"})
        used = dp.promote_with_fallback(fake, "my discord is testuser1", True)
        assert used == "testuser1"
        assert fake.promoted == ["testuser1"]

    def test_llm_failure_reported_with_original_error(self, monkeypatch):
        def no_answer(text):
            raise RowError("LLM returned no valid username ('')")

        monkeypatch.setattr(dp, "extract_username", no_answer)
        with pytest.raises(RowError) as exc:
            dp.promote_with_fallback(FakeDiscord(fail_for={"typo"}), "typo", True)
        assert "not found" in str(exc.value)
        assert "LLM fallback" in str(exc.value)

    def test_suggestion_not_found_either(self, monkeypatch):
        monkeypatch.setattr(dp, "extract_username", lambda text: "guess")
        fake = FakeDiscord(fail_for={"typo", "guess"})
        with pytest.raises(RowError, match="LLM suggested 'guess'"):
            dp.promote_with_fallback(fake, "typo", True)
        assert fake.promoted == []

    def test_other_discord_errors_do_not_trigger_llm(self, monkeypatch):
        self.forbid_llm(monkeypatch)

        class Ambiguous:
            def promote(self, username):
                raise RowError("multiple Discord users match")

        with pytest.raises(RowError, match="multiple"):
            dp.promote_with_fallback(Ambiguous(), "dupe", True)


class TestMainWithLlmFallback:
    def test_llm_username_recorded_in_success_file(self, env, monkeypatch):
        monkeypatch.setattr(dp, "check_llm_config", lambda: None)
        monkeypatch.setattr(dp, "extract_username", lambda text: "testuser1")
        env.fake = FakeDiscord(fail_for={"my discord is testuser1"})
        env.run([{"id": 1, "date": "10/25/26",
                  "notes": dues_note("my discord is testuser1", "DOE, Jane", "jd0001")}],
                "--llm-fallback")
        assert env.fake.promoted == ["testuser1"]
        assert read_csv(env.paths["success"]) == [
            ["jd0001", "DOE, Jane", "10/25/26", "1", "llm:testuser1"]
        ]
        assert read_csv(env.paths["failure"]) == []

    def test_without_flag_the_llm_is_not_used(self, env, monkeypatch):
        def fail(text):
            raise AssertionError("LLM must not be called")

        monkeypatch.setattr(dp, "extract_username", fail)
        env.fake = FakeDiscord(fail_for={"my discord is testuser1"})
        env.run([{"id": 1, "notes": dues_note("my discord is testuser1")}])
        (fail_row,) = read_csv(env.paths["failure"])
        assert "not found" in fail_row[4]

    def test_flag_checks_config_before_processing(self, env, monkeypatch):
        def missing():
            sys.exit("--llm-fallback needs environment variables: GEMINI_API_KEY")

        monkeypatch.setattr(dp, "check_llm_config", missing)
        with pytest.raises(SystemExit, match="GEMINI_API_KEY"):
            env.run([{"id": 1}], "--llm-fallback")
        assert env.fake.promoted == []
        assert not env.paths["state"].exists()

    def test_dry_run_skips_llm_config_check(self, env, monkeypatch):
        def fail():
            raise AssertionError("config must not be checked in a dry run")

        monkeypatch.setattr(dp, "check_llm_config", fail)
        env.run([{"id": 1}], "--dry-run", "--llm-fallback")
