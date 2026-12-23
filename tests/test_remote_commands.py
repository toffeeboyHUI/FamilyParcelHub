"""Synthetic signed collection files only. No uploads or platform requests."""
import copy
import hashlib
import hmac
import json
import os
import stat
from pathlib import Path

import pytest

from app import remote_commands as module
from app.remote_commands import RemoteCommands, refresh_configuration, verify_command

KEY = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopq"
KEY_ID = "2" * 16
STAMP = 1792670400


def configuration(root, *, key=KEY, key_id=KEY_ID):
    root.mkdir(parents=True, exist_ok=True)
    value = {"schema_version": 1, "kind": "fn_collection", "collection_url": "https://share.fnnas.net/s/SYNTHETIC_COLLECT",
             "collection_init_url": "https://share.fnnas.net/trimcon", "password": "SYNTHETIC_PRIVATE_PIN",
             "key_id": key_id, "key": key, "status_filename": "refresh-status.json"}
    (root / "mobile-refresh-key.json").write_text(json.dumps({"key_id": key_id, "key": key}), encoding="utf-8")
    (root / "mobile-refresh-client.json").write_text(json.dumps(value), encoding="utf-8")
    (root / "mobile-commands").mkdir(exist_ok=True)
    return value


def command(index=0, *, issued=STAMP, key=KEY, key_id=KEY_ID, **changes):
    value = {"v": 1, "op": "refresh", "request_id": f"{index:032x}", "device_id": "1" * 32,
             "issued_at": issued, "key_id": key_id}
    value.update(changes)
    canonical = f"v1\nrefresh\n{value['request_id']}\n{value['device_id']}\n{value['issued_at']}\n{value['key_id']}"
    value["signature"] = hmac.new(key.encode("ascii"), canonical.encode("ascii"), hashlib.sha256).hexdigest()
    return value


def write_command(root, value, *, folders=()):
    directory = root / "mobile-commands"
    for folder in folders:
        directory = directory / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("refresh-" + value["request_id"] + ".json")
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


class Harness:
    def __init__(self, root):
        self.root, self.clock, self.calls = root, float(STAMP), 0
        configuration(root)
        self.job = {"id": "", "state": "idle", "started_at": None, "updated_at": None, "completed_at": None,
                    "total": 0, "completed": 0, "succeeded": 0, "failed": 0, "skipped": 0, "message": "合成受控进度"}
        self.result = "started"
        self.processor = self.new_processor()

    def dispatch(self):
        self.calls += 1
        if self.result in ("started", "queued"):
            self.job.update(id=f"{self.calls:032x}", state="queued")
        elif self.result == "coalesced" and not self.job["id"]:
            self.job.update(id="a" * 32, state="running")
        return {"status": self.result, "accepted": self.result in ("started", "queued"),
                "refresh": dict(self.job), "retry_after_seconds": 60 if self.result == "cooldown" else 0}

    def new_processor(self):
        return RemoteCommands(self.root, dispatch=self.dispatch, progress=lambda: self.job, clock=lambda: self.clock)

    def settle(self):
        self.processor.poll()
        self.clock += 1
        self.processor.poll()

    def status(self):
        return json.loads((self.root / "mobile-view" / "refresh-status.json").read_text(encoding="utf-8"))


@pytest.fixture
def harness(tmp_path):
    value = Harness(tmp_path)
    yield value
    value.processor.close()


def test_android_python_shared_signature_vector_uses_ascii_key_and_no_final_newline():
    value = command()
    assert value["signature"] == "49a093e18800004012fab1ef04c619c0480ec0a24d39aff1958621a74effdbde"
    verified, timing = verify_command(json.dumps(value), "refresh-" + "0" * 32 + ".json", {"key": KEY, "key_id": KEY_ID}, STAMP)
    assert verified == value and timing == "valid"


@pytest.mark.parametrize("age,timing", [(-61, "future"), (-60, "valid"), (0, "valid"), (300, "valid"), (301, "expired")])
def test_signed_time_window_is_exact(age, timing):
    value = command(issued=STAMP - age)
    assert verify_command(json.dumps(value), "refresh-" + value["request_id"] + ".json", {"key": KEY, "key_id": KEY_ID}, STAMP)[1] == timing


@pytest.mark.parametrize("changes", [
    {"v": True}, {"v": 2}, {"op": "sync_accounts"}, {"request_id": "A" * 32}, {"device_id": "1"},
    {"issued_at": True}, {"issued_at": "1792670400"}, {"issued_at": -1}, {"key_id": "3" * 16},
    {"signature": "0" * 64}, {"signature": "A" * 64}, {"url": "https://synthetic.invalid"},
    {"account_id": "SYNTHETIC_ACCOUNT"}, {"provider": "fengchao"},
])
def test_unknown_actions_fields_types_keys_and_signatures_never_ack_or_dispatch(harness, changes):
    value = command()
    value.update(changes)
    # Keep a namespace filename even when the payload's identifier is invalid.
    path = harness.root / "mobile-commands" / ("refresh-" + "0" * 32 + ".json")
    path.write_text(json.dumps(value), encoding="utf-8")
    harness.settle()
    assert harness.calls == 0 and harness.status()["requests"] == [] and not path.exists()


@pytest.mark.parametrize("body", ["not-json", "[]", "{}", "x" * 2049])
def test_invalid_or_oversize_namespace_upload_is_consumed_without_ack(harness, body):
    path = harness.root / "mobile-commands" / ("refresh-" + "0" * 32 + ".json")
    path.write_text(body, encoding="utf-8")
    harness.settle()
    assert not path.exists() and harness.calls == 0 and harness.status()["requests"] == []


def test_duplicate_json_fields_are_not_treated_as_exact_command(harness):
    value = command()
    raw = json.dumps(value)[:-1] + ',"op":"refresh"}'
    path = harness.root / "mobile-commands" / ("refresh-" + "0" * 32 + ".json")
    path.write_text(raw, encoding="utf-8")
    harness.settle()
    assert harness.calls == 0 and not path.exists() and harness.status()["requests"] == []


@pytest.mark.parametrize("age", [-62, 301])
def test_correct_signature_but_wrong_clock_gets_explicit_rejection(harness, age):
    value = command(issued=STAMP - age)
    write_command(harness.root, value)
    harness.settle()
    ack = harness.status()["requests"][0]
    assert ack["request_id"] == value["request_id"] and ack["status"] == "rejected" and ack["refresh_id"] == ""
    assert harness.calls == 0


def test_nonce_is_persisted_before_dispatch_and_survives_process_recreation(harness):
    value = command()
    path = write_command(harness.root, value)
    harness.settle()
    assert harness.calls == 1 and not path.exists()
    first = harness.status()["requests"][0]
    harness.processor.close()
    harness.processor = harness.new_processor()
    write_command(harness.root, value)
    harness.settle()
    assert harness.calls == 1 and harness.status()["requests"] == [first]


def test_nonce_reservation_is_visible_during_dispatch_and_failed_handoff_is_not_retried(harness):
    value = command()

    def interrupted():
        db = harness.processor._database()
        assert db.execute("SELECT status FROM commands WHERE request_id=?", (value["request_id"],)).fetchone()[0] == "processing"
        harness.calls += 1
        raise RuntimeError("SYNTHETIC_PRIVATE_EXCEPTION_DO_NOT_EXPORT")

    harness.processor.dispatch = interrupted
    write_command(harness.root, value)
    harness.settle()
    ack = harness.status()["requests"][0]
    assert ack["status"] == "rejected" and "PRIVATE_EXCEPTION" not in json.dumps(harness.status())
    write_command(harness.root, value)
    harness.settle()
    assert harness.calls == 1


def test_crashed_processing_nonce_is_rejected_without_repeating_unknown_old_action(harness):
    db = harness.processor._database()
    db.execute("INSERT INTO commands(request_id,received_at,status,message) VALUES(?,?,'processing','')", ("a" * 32, STAMP))
    db.commit()
    harness.processor.close()
    harness.processor = harness.new_processor()
    harness.processor.poll()
    ack = harness.status()["requests"][0]
    assert ack["status"] == "rejected" and "未能确认" in ack["message"] and harness.calls == 0


def test_family_hourly_limit_counts_only_accepted_commands_and_recovers_after_window(harness):
    for index in range(13):
        write_command(harness.root, command(index, issued=int(harness.clock)))
        harness.settle()
        harness.clock += 60
    assert harness.calls == 12
    ack = harness.status()["requests"][0]
    assert ack["status"] == "cooldown" and ack["retry_after_seconds"] > 0 and ack["refresh_id"] == ""
    harness.processor.close()
    harness.processor = harness.new_processor()
    write_command(harness.root, command(14, issued=int(harness.clock)))
    harness.settle()
    assert harness.calls == 12  # Restart does not reset the hourly budget.
    harness.clock = STAMP + 3602
    write_command(harness.root, command(15, issued=int(harness.clock)))
    harness.settle()
    assert harness.calls == 13


def test_coalesced_requests_do_not_consume_the_accepted_hourly_budget(harness):
    harness.result = "coalesced"
    harness.job.update(id="a" * 32, state="running")
    for index in range(15):
        write_command(harness.root, command(index, issued=int(harness.clock)))
        harness.settle()
    assert harness.calls == 15 and all(ack["status"] == "coalesced" for ack in harness.status()["requests"])
    harness.result = "started"
    write_command(harness.root, command(16, issued=int(harness.clock)))
    harness.settle()
    assert harness.calls == 16 and harness.status()["requests"][0]["status"] == "started"


def test_key_removal_rotation_and_config_mismatch_disable_old_commands_without_platform_effects(harness):
    value = command()
    write_command(harness.root, value)
    (harness.root / "mobile-refresh-key.json").unlink()
    harness.settle()
    assert harness.calls == 0 and not harness.processor.enabled()
    configuration(harness.root, key="z" * 43, key_id="3" * 16)
    harness.settle()
    assert harness.calls == 0 and harness.status()["requests"] == []
    write_command(harness.root, command(1, issued=int(harness.clock), key="z" * 43, key_id="3" * 16))
    harness.settle()
    assert harness.calls == 1
    (harness.root / "mobile-refresh-client.json").unlink()
    assert not harness.processor.enabled()


@pytest.mark.parametrize("changes", [
    {"schema_version": True}, {"kind": "http_proxy"}, {"status_filename": "../hub.sqlite3"}, {"key": "z" * 43},
    {"collection_url": "http://share.fnnas.net/s/SYNTHETIC"}, {"collection_url": "https://192.168.1.1/s/SYNTHETIC"},
    {"collection_url": "https://share.fnnas.net/s/SYNTHETIC?key=bad"},
    {"collection_init_url": "https://other.fnnas.net/trimcon"}, {"collection_init_url": "https://share.fnnas.net/api/admin"},
    {"password": ""}, {"unknown": "SYNTHETIC_PRIVATE"},
])
def test_private_configuration_is_validated_without_echoing_unknown_or_insecure_fields(harness, changes):
    config = configuration(harness.root)
    config.update(changes)
    (harness.root / "mobile-refresh-client.json").write_text(json.dumps(config), encoding="utf-8")
    assert refresh_configuration(harness.root) is None and not harness.processor.enabled()


@pytest.mark.parametrize("folders,allowed", [((), True), (("a",), True), (("a", "b"), True), (("a", "b", "c"), False)])
def test_collection_wrapper_depth_never_exceeds_three_relative_path_components(harness, folders, allowed):
    path = write_command(harness.root, command(), folders=folders)
    harness.settle()
    assert harness.calls == int(allowed) and path.exists() is not allowed


def test_hardlinked_command_is_never_read_and_only_own_namespace_link_is_removed(harness, tmp_path):
    outside = tmp_path / "synthetic-outside.json"
    blob = json.dumps(command()).encode()
    outside.write_bytes(blob)
    path = harness.root / "mobile-commands" / ("refresh-" + "0" * 32 + ".json")
    os.link(outside, path)
    harness.settle()
    assert harness.calls == 0 and outside.read_bytes() == blob and not path.exists()


def test_synthetic_symlink_stat_is_rejected_without_windows_elevation(harness, monkeypatch):
    path = write_command(harness.root, command())
    concrete = type(Path())

    class LinkMarkedPath(concrete):
        def lstat(self):
            info = super().lstat()
            if self.name == path.name:
                class Info:
                    pass
                result = Info()
                for name in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink"):
                    setattr(result, name, getattr(info, name))
                result.st_mode = stat.S_IFLNK | 0o600
                return result
            return info

    monkeypatch.setattr(module, "Path", LinkMarkedPath)
    harness.settle()
    assert harness.calls == 0 and harness.status()["requests"] == []


def test_incomplete_upload_must_be_stable_again_after_replacement(harness):
    path = write_command(harness.root, command())
    path.write_text("{}", encoding="utf-8")
    harness.processor.poll()
    harness.clock += 1
    path.write_text(json.dumps(command()), encoding="utf-8")
    harness.processor.poll()
    assert harness.calls == 0
    harness.clock += 1
    harness.processor.poll()
    assert harness.calls == 1


def test_changed_file_is_not_unlinked_as_if_it_were_the_previous_upload(harness, monkeypatch):
    path = write_command(harness.root, command())
    original_read = module._read_regular

    def replace_after_read(selected, limit):
        result = original_read(selected, limit)
        if selected == path:
            selected.write_text("SYNTHETIC_NEW_UPLOAD_CONTENT", encoding="utf-8")
        return result

    monkeypatch.setattr(module, "_read_regular", replace_after_read)
    harness.settle()
    assert path.read_text(encoding="utf-8") == "SYNTHETIC_NEW_UPLOAD_CONTENT"


def test_scan_is_bounded_bad_signatures_do_not_starve_valid_commands_and_status_is_safe(harness):
    for index in range(35):
        value = command(index)
        value["signature"] = "0" * 64
        write_command(harness.root, value)
    write_command(harness.root, command(99))
    harness.processor.poll()
    harness.clock += 1
    assert harness.processor.poll() == 32
    for _ in range(3):
        harness.clock += 1
        harness.processor.poll()
    assert harness.calls == 1 and len(harness.status()["requests"]) == 1
    assert not list((harness.root / "mobile-commands").glob("refresh-*.json"))
    harness.job["credentials"] = "SYNTHETIC_NEVER_EXPORT"
    harness.processor.poll()
    raw = (harness.root / "mobile-view" / "refresh-status.json").read_bytes()
    assert len(raw) <= 16384 and KEY.encode() not in raw and b"SYNTHETIC_NEVER_EXPORT" not in raw
    assert b"password" not in raw and b"device_id" not in raw and b"signature" not in raw


def counted_scans(monkeypatch):
    """Deterministic noise-first entries; count each actual scanner next()."""
    original = module.os.scandir
    state = {"steps": 0, "handles": []}

    class Scanner:
        def __init__(self, folder):
            with original(folder) as entries:
                self.entries = iter(sorted(entries, key=lambda entry: entry.name))
            self.closed = False
            state["handles"].append(self)

        def __iter__(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.close()

        def __next__(self):
            result = next(self.entries)
            state["steps"] += 1
            return result

        def close(self):
            self.closed = True

    monkeypatch.setattr(module.os, "scandir", Scanner)
    return state


def test_noise_uploads_are_not_deleted_and_cannot_starve_signed_command(harness, monkeypatch):
    inbox = harness.root / "mobile-commands"
    noise = [inbox / f"aaa-{index:04d}.json" for index in range(640)]
    for path in noise:
        path.write_text("unrelated collection upload", encoding="utf-8")
    signed = write_command(harness.root, command())
    counter = counted_scans(monkeypatch)
    for _ in range(8):
        counter["steps"] = 0
        assert harness.processor.poll() <= 32
        assert counter["steps"] <= 256
        assert len(harness.processor._scan_stack) <= 3
        harness.clock += 1
        if harness.calls:
            break
    assert harness.calls == 1 and not signed.exists()
    assert harness.status()["requests"][0]["request_id"] == command()["request_id"]
    assert all(path.exists() for path in noise)
    harness.processor.close()
    assert all(handle.closed for handle in counter["handles"])


def test_resumed_scan_tolerates_removed_directory_then_finds_new_upload(harness, monkeypatch):
    inbox = harness.root / "mobile-commands"
    folder = inbox / "aaa-removed"
    folder.mkdir()
    for index in range(300):
        (folder / f"aaa-{index:04d}.json").write_text("unrelated", encoding="utf-8")
    counter = counted_scans(monkeypatch)
    harness.processor.poll()
    assert counter["steps"] == 256 and len(harness.processor._scan_stack) == 2
    # A rename models an upload wrapper disappearing while an iterator is open,
    # without requiring Windows to delete a directory with a live handle.
    folder.rename(harness.root / "synthetic-removed-wrapper")
    path = write_command(harness.root, command(), folders=("new-wrapper",))
    for _ in range(8):
        counter["steps"] = 0
        harness.clock += 1
        harness.processor.poll()
        assert counter["steps"] <= 256
        if harness.calls:
            break
    assert harness.calls == 1 and not path.exists()
    harness.processor.close()
    assert all(handle.closed for handle in counter["handles"])


def test_many_bad_protocol_names_use_bounded_pending_memory_without_lru_starvation(harness, monkeypatch):
    for index in range(600):
        value = command(index)
        value["signature"] = "0" * 64
        write_command(harness.root, value)
    valid = write_command(harness.root, command(9999))
    counter = counted_scans(monkeypatch)
    for _ in range(60):
        counter["steps"] = 0
        assert harness.processor.poll() <= 32
        assert counter["steps"] <= 256
        assert len(harness.processor._seen) <= 256
        assert len(harness.processor._scan_stack) <= 3
        harness.clock += 1
        if harness.calls:
            break
    assert harness.calls == 1 and not valid.exists()
    assert len(harness.status()["requests"]) == 1
    assert harness.status()["requests"][0]["request_id"] == command(9999)["request_id"]


def test_disabling_commands_closes_resumed_scans_and_keeps_unrelated_files(harness, monkeypatch):
    inbox = harness.root / "mobile-commands"
    for index in range(300):
        (inbox / f"aaa-{index:04d}.json").write_text("unrelated", encoding="utf-8")
    counter = counted_scans(monkeypatch)
    harness.processor.poll()
    assert harness.processor._scan_stack
    (harness.root / "mobile-refresh-key.json").unlink()
    assert harness.processor.poll() == 0 and not harness.processor._scan_stack
    assert all(handle.closed for handle in counter["handles"])
    assert len(list(inbox.iterdir())) == 300 and harness.calls == 0


def test_status_keeps_only_last_32_verified_acknowledgments(harness):
    harness.result = "coalesced"
    for index in range(38):
        write_command(harness.root, command(index, issued=int(harness.clock)))
        harness.settle()
    status = harness.status()
    assert len(status["requests"]) == 32 and status["requests"][0]["request_id"] == f"{37:032x}"
    assert len((harness.root / "mobile-view" / "refresh-status.json").read_bytes()) <= 16384


def test_status_replace_failure_keeps_previous_valid_json_and_retries_next_scan(harness, monkeypatch):
    harness.processor.poll()
    target = harness.root / "mobile-view" / "refresh-status.json"
    previous = target.read_bytes()
    write_command(harness.root, command())
    harness.processor.poll()
    harness.clock += 1
    with monkeypatch.context() as patch:
        patch.setattr(module.os, "replace", lambda *_args: (_ for _ in ()).throw(OSError("synthetic_replace_failure")))
        with pytest.raises(OSError):
            harness.processor.poll()
    assert target.read_bytes() == previous and harness.calls == 1
    harness.processor.poll()
    assert harness.status()["requests"][0]["status"] == "started"
    assert not list(target.parent.glob(".refresh-status-*.tmp"))


def test_missing_private_config_does_not_create_ledger_status_or_queue(tmp_path):
    calls = []
    processor = RemoteCommands(tmp_path, dispatch=lambda: calls.append(True), progress=lambda: {})
    assert not processor.enabled() and processor.poll() == 0
    assert list(tmp_path.iterdir()) == [] and calls == []
    processor.close()
    assert processor.poll() == 0


def test_ack_retains_its_exact_terminal_when_global_progress_has_moved_on(harness):
    value = command()
    write_command(harness.root, value)
    harness.settle()
    previous = dict(harness.job)
    previous.update(state="completed", total=1, completed=1, succeeded=1)
    harness.processor.observe_progress(previous)
    harness.job.update(id="f" * 32, state="running", total=15, completed=0)
    harness.processor.poll()
    status = harness.status()
    ack = status["requests"][0]
    assert status["refresh"]["id"] != ack["refresh_id"]
    assert ack["refresh"]["id"] == ack["refresh_id"] == previous["id"] and ack["refresh"]["state"] == "completed"
    harness.processor.close()
    harness.processor = harness.new_processor()
    harness.processor.poll()
    assert harness.status()["requests"][0]["refresh"]["state"] == "completed"


def test_job_observer_receives_terminal_copy_even_if_another_request_replaces_global_first(harness):
    from app.refresh_jobs import RefreshJobs
    clock = [float(STAMP)]
    captured = []
    jobs = RefreshJobs(clock=lambda: clock[0], monotonic=lambda: clock[0], observer=captured.append)
    first = jobs.request()["refresh"]["id"]
    jobs.start(first, 1)
    jobs.advance(first, "succeeded")

    def replace_before_observer():
        if jobs.snapshot()["state"] == "completed":
            clock[0] += 61
            jobs.request()

    jobs.changed = replace_before_observer
    jobs.finish(first)
    assert jobs.snapshot()["id"] != first
    terminal = next(item for item in captured if item["id"] == first and item["state"] == "completed")
    assert terminal["succeeded"] == terminal["completed"] == 1
