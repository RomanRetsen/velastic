# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import json

import grpc
import pytest

import velociraptor as velo_module
from velociraptor import (
    validate_hunt_id,
    parse_responses,
    iter_rows,
    iter_vql,
    get_hunt_status,
    get_hunt_id,
    get_hunt_description,
    matches_hunt_prefix,
    is_hunt_finished,
    get_hunt_artifacts,
    get_hunt_results,
    get_all_hunts,
    HuntSpec,
    _collector_args,
    build_hunt_query,
    check_artifacts,
    describe_hunt_query,
    launch_hunt,
    list_artifacts,
    parse_hunt_parameters,
    ping,
    sample_rows,
    split_csv,
)


class FakeResponse:
    def __init__(self, response_json="", log=""):
        self.Response = response_json
        self.log = log


def test_validate_hunt_id_accepts_valid():
    validate_hunt_id("H.C1234ABCD")


def test_validate_hunt_id_rejects_invalid():
    with pytest.raises(ValueError):
        validate_hunt_id("H.abc'; DROP TABLE")


def test_parse_responses_collects_rows_from_response_field():
    responses = [
        FakeResponse(response_json='[{"a": 1}, {"a": 2}]'),
        FakeResponse(log="some log line"),
        FakeResponse(response_json='[{"a": 3}]'),
    ]
    assert parse_responses(responses) == [{"a": 1}, {"a": 2}, {"a": 3}]


def test_iter_rows_reads_one_batch_at_a_time():
    read = []

    def responses():
        for batch in ('[{"a": 1}]', '[{"a": 2}]'):
            read.append(batch)
            yield FakeResponse(response_json=batch)

    rows = iter_rows(responses())
    assert next(rows) == {"a": 1}
    assert len(read) == 1  # the second batch has not been fetched yet
    assert list(rows) == [{"a": 2}]


def test_iter_rows_reports_server_errors_only(capsys):
    responses = [
        FakeResponse(log="hunt_results: ERROR: no such artifact"),
        FakeResponse(log="hunt: PermissionDenied: Permission denied: [START_HUNT]"),
        FakeResponse(log="hunt: Unknown artifact reference Windows.Memory.Mem2Disk"),
        FakeResponse(log="Query Stats: 1 rows"),
    ]
    assert list(iter_rows(responses)) == []
    err = capsys.readouterr().err
    assert "LOG: velociraptor: hunt: Unknown artifact reference Windows.Memory.Mem2Disk" in err
    assert "LOG: velociraptor: hunt_results: ERROR: no such artifact" in err
    assert "LOG: velociraptor: hunt: PermissionDenied: Permission denied: [START_HUNT]" in err
    assert "Query Stats" not in err


def test_iter_vql_streams_with_limits_and_deadline(monkeypatch):
    captured = {}

    class FakeChannel:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            captured["closed"] = True

    class FakeStub:
        def __init__(self, channel):
            pass

        def Query(self, request, timeout):
            captured["request"], captured["deadline"] = request, timeout
            return iter([FakeResponse(response_json='[{"a": 1}, {"a": 2}]')])

    def fake_secure_channel(target, creds, options):
        captured["options"] = dict(options)
        return FakeChannel()

    monkeypatch.setattr(velo_module.grpc, "ssl_channel_credentials", lambda **kw: "creds")
    monkeypatch.setattr(velo_module.grpc, "secure_channel", fake_secure_channel)
    monkeypatch.setattr(velo_module.api_pb2_grpc, "APIStub", FakeStub)
    config = {"ca_certificate": "", "client_private_key": "", "client_cert": "",
              "api_connection_string": "velo:8001"}

    assert list(iter_vql(config, "SELECT 1", timeout=77)) == [{"a": 1}, {"a": 2}]

    assert captured["options"]["grpc.ssl_target_name_override"] == "VelociraptorServer"
    assert captured["options"]["grpc.max_receive_message_length"] > 4 * 1024 * 1024
    assert captured["request"].timeout == 77 and captured["deadline"] == 77
    assert captured["request"].max_row > 0
    assert captured["closed"]


def test_get_hunt_status_returns_first_row():
    def fake_run_vql(config, vql, env=None):
        assert env == {"HuntId": "H.111"} and "H.111" not in vql  # a variable, not pasted in
        return [{"HuntId": "H.111", "State": "STOPPED"}]

    status = get_hunt_status({}, "H.111", run_vql_fn=fake_run_vql)
    assert status == {"HuntId": "H.111", "State": "STOPPED"}


def test_get_hunt_status_returns_none_when_not_found():
    status = get_hunt_status({}, "H.111", run_vql_fn=lambda c, v, env=None: [])
    assert status is None


def test_get_hunt_id_reads_hunt_id_field():
    assert get_hunt_id({"HuntId": "H.111"}) == "H.111"
    assert get_hunt_id({"hunt_id": "H.222"}) == "H.222"


def test_get_hunt_description_reads_description_field():
    assert get_hunt_description({"hunt_description": "export_x"}) == "export_x"
    assert get_hunt_description({"HuntDescription": "export_y"}) == "export_y"
    assert get_hunt_description({}) == ""


def test_matches_hunt_prefix():
    assert matches_hunt_prefix({"hunt_description": "export_pslist"}, "export_")
    assert not matches_hunt_prefix({"hunt_description": "pslist export_"}, "export_")
    assert not matches_hunt_prefix({"hunt_description": "Export_pslist"}, "export_")
    assert not matches_hunt_prefix({}, "export_")


def test_is_hunt_finished_true_for_stopped():
    assert is_hunt_finished({"State": "STOPPED"})


def test_is_hunt_finished_false_for_running():
    assert not is_hunt_finished({"State": "RUNNING"})


def test_get_hunt_artifacts_returns_list():
    assert get_hunt_artifacts({"Artifacts": ["Windows.System.Pslist"]}) == ["Windows.System.Pslist"]


def test_get_hunt_artifacts_defaults_to_empty_list():
    assert get_hunt_artifacts({}) == []


def test_get_hunt_results_builds_vql_and_streams_rows():
    def fake_iter_vql(config, vql, timeout, on_batch=None, env=None):
        assert env == {"HuntId": "H.111", "ArtifactName": "Windows.System.Pslist"}
        assert "H.111" not in vql
        assert timeout == 30
        yield {"Pid": 4}

    rows = get_hunt_results({}, "H.111", "Windows.System.Pslist", timeout=30, iter_vql_fn=fake_iter_vql)
    assert list(rows) == [{"Pid": 4}]


def test_get_all_hunts_returns_rows():
    def fake_run_vql(config, vql):
        assert "hunts()" in vql
        return [{"HuntId": "H.111"}, {"HuntId": "H.222"}]

    hunts = get_all_hunts({}, run_vql_fn=fake_run_vql)
    assert len(hunts) == 2


def test_iter_rows_reports_each_non_empty_batch():
    responses = [
        FakeResponse(response_json="[]"),
        FakeResponse(response_json='[{"a": 1}, {"a": 2}]'),
        FakeResponse(log="Query Stats: 3 rows"),
        FakeResponse(response_json='[{"a": 3}]'),
    ]
    batches = []

    rows = list(iter_rows(responses, on_batch=batches.append))

    assert rows == [{"a": 1}, {"a": 2}, {"a": 3}]
    assert batches == [2, 1]


def test_collector_args_carry_query_variables():
    args = _collector_args("SELECT 1 FROM scope()", 10, {"HuntId": "H.1"})
    assert [(e.key, e.value) for e in args.env] == [("HuntId", "H.1")]
    assert args.Query[0].VQL == "SELECT 1 FROM scope()"


def test_build_hunt_query_passes_every_value_as_a_variable():
    vql, env = build_hunt_query(HuntSpec(description="export_it's", artifacts=["Windows.System.Pslist"]))
    assert vql == ("SELECT hunt(description=HuntDescription, artifacts=parse_json_array(data=HuntArtifacts), "
                   "expires=now() + atoi(string=HuntExpiresSec), pause=FALSE) AS Hunt FROM scope()")
    assert env == {"HuntDescription": "export_it's", "HuntArtifacts": '["Windows.System.Pslist"]',
                   "HuntExpiresSec": "3600"}


def test_build_hunt_query_with_targeting_and_parameters():
    spec = HuntSpec(description="export_x", artifacts=["A.B"], parameters={"A.B": {"Regex": "svc"}},
                    include_labels=["lab"], exclude_labels=["dc", "prod"], expires_seconds=7200)
    vql, env = build_hunt_query(spec)
    for arg in ("spec=parse_json(data=HuntSpec)",
                "include_labels=parse_json_array(data=HuntIncludeLabels)",
                "exclude_labels=parse_json_array(data=HuntExcludeLabels)"):
        assert arg in vql
    assert json.loads(env["HuntSpec"]) == {"A.B": {"Regex": "svc"}}
    assert json.loads(env["HuntExcludeLabels"]) == ["dc", "prod"]
    assert env["HuntExpiresSec"] == "7200"


def test_build_hunt_query_with_an_os():
    vql, env = build_hunt_query(HuntSpec("export_x", ["A.B"], os="windows"))
    assert "os=HuntOs" in vql and env["HuntOs"] == "windows"


def test_build_hunt_query_with_a_cpu_limit():
    vql, env = build_hunt_query(HuntSpec("export_x", ["A.B"], cpu_limit=75))
    assert "cpu_limit=atoi(string=HuntCpuLimit)" in vql and env["HuntCpuLimit"] == "75"


def test_check_artifacts_names_every_missing_one():
    def fake_run(config, vql, env=None):
        return [{"name": "A.B"}, {"name": "C.D"}]

    check_artifacts({}, ["A.B", "C.D"], fake_run)
    with pytest.raises(RuntimeError, match="not on the server: X.Y, Z$"):
        check_artifacts({}, ["X.Y", "A.B", "Z"], fake_run)


@pytest.mark.parametrize("spec, message", [
    (HuntSpec("export_x", []), "at least one artifact"),
    (HuntSpec("", ["A"]), "description"),
    (HuntSpec("export_x", ["A"], os="beos"), "os"),
    (HuntSpec("export_x", ["A"], expires_seconds=10), "at least 60"),
    # The server would drop the labels and hunt on every client with that OS.
    (HuntSpec("export_x", ["A"], os="linux", include_labels=["lab"]), "OS or by labels, not both"),
    (HuntSpec("export_x", ["A"], os="linux", exclude_labels=["dc"]), "OS or by labels, not both"),
])
def test_build_hunt_query_rejects_bad_specs(spec, message):
    with pytest.raises(ValueError, match=message):
        build_hunt_query(spec)


def test_describe_hunt_query_shows_vql_and_variables():
    text = describe_hunt_query(HuntSpec("export_x", ["A.B"]))
    assert "pause=FALSE" in text and "HuntDescription = export_x" in text


def test_launch_hunt_returns_new_hunt_id():
    seen = {}

    def fake_run(config, vql, env=None):
        seen.update(vql=vql, env=env)
        return [{"Hunt": {"HuntId": "H.NEW", "hunt_description": "export_x"}}]

    assert launch_hunt({}, HuntSpec("export_x", ["A.B"]), run_vql_fn=fake_run) == "H.NEW"
    assert seen["env"]["HuntDescription"] == "export_x"


def test_launch_hunt_without_id_raises():
    with pytest.raises(RuntimeError, match="no hunt id"):
        launch_hunt({}, HuntSpec("export_x", ["A.B"]), run_vql_fn=lambda c, v, env=None: [{"Hunt": None}])


def test_sample_rows_uses_variables_and_limit():
    seen = {}

    def fake_run(config, vql, env=None):
        seen.update(vql=vql, env=env)
        return [{"a": 1}]

    assert sample_rows({}, "H.1", "Windows.System.Pslist", limit=5, run_vql_fn=fake_run) == [{"a": 1}]
    assert seen["vql"].endswith("LIMIT 5")
    assert seen["env"] == {"HuntId": "H.1", "ArtifactName": "Windows.System.Pslist"}


def test_sample_rows_rejects_bad_hunt_id():
    with pytest.raises(ValueError):
        sample_rows({}, "x' OR 1", "A", run_vql_fn=lambda *a, **k: [])


def test_list_artifacts_returns_sorted_names():
    rows = [{"name": "Z.Z"}, {"name": "A.A"}, {"name": None}]
    assert list_artifacts({}, run_vql_fn=lambda c, v, env=None: rows) == ["A.A", "Z.Z"]


def test_parse_hunt_parameters():
    assert parse_hunt_parameters(["A=1", " B = x=y ", ""]) == {"A": "1", "B": "x=y"}
    with pytest.raises(ValueError, match="KEY=VALUE"):
        parse_hunt_parameters(["oops"])


def test_split_csv():
    assert split_csv(" a, b ,,c ") == ["a", "b", "c"]
    assert split_csv(None) == []


def test_ping_runs_a_trivial_query():
    assert ping({}, run_vql_fn=lambda c, v, env=None, timeout=None: [{"ok": 1}]) is None
    with pytest.raises(RuntimeError):
        ping({}, run_vql_fn=lambda c, v, env=None, timeout=None: [])


def test_ping_reports_a_grpc_error_in_one_line():
    import grpc

    class Deadline(grpc.RpcError):
        def code(self):
            return grpc.StatusCode.DEADLINE_EXCEEDED

        def details(self):
            return "Deadline Exceeded"

    def fail(c, v, env=None, timeout=None):
        raise Deadline()

    with pytest.raises(RuntimeError, match=r"^DEADLINE_EXCEEDED: Deadline Exceeded$"):
        ping({}, run_vql_fn=fail)


def test_ping_refused_on_localhost_suggests_the_ssh_tunnel():
    import grpc

    class Refused(grpc.RpcError):
        def code(self):
            return grpc.StatusCode.UNAVAILABLE

        def details(self):
            return "failed to connect to all addresses"

    def fail(c, v, env=None, timeout=None):
        raise Refused()

    with pytest.raises(RuntimeError, match=r"UNAVAILABLE: .*SSH tunnel"):
        ping({"api_connection_string": "127.0.0.1:8001"}, run_vql_fn=fail)
    with pytest.raises(RuntimeError) as info:
        ping({"api_connection_string": "velo.example:8001"}, run_vql_fn=fail)
    assert "SSH" not in str(info.value)


def test_ping_passes_its_timeout_to_the_query():
    seen = {}
    ping({}, run_vql_fn=lambda c, v, env=None, timeout=None: seen.update(t=timeout) or [{"ok": 1}], timeout=7)
    assert seen["t"] == 7


def test_launch_hunt_accepts_a_bare_id_or_hunt_id_key():
    hunt_id = launch_hunt({}, HuntSpec("export_x", ["A.B"]), run_vql_fn=lambda c, v, env=None: [{"Hunt": "H.OLD"}])
    assert hunt_id == "H.OLD"
    assert launch_hunt({}, HuntSpec("export_x", ["A.B"]),
                       run_vql_fn=lambda c, v, env=None: [{"Hunt": {"hunt_id": "H.LOW"}}]) == "H.LOW"


def test_load_api_config_rejects_a_client_config(tmp_path, monkeypatch):
    import velociraptor
    import pyvelociraptor
    monkeypatch.setattr(pyvelociraptor, "LoadConfigFile", lambda path: {"Client": {}})
    with pytest.raises(SystemExit, match="not a Velociraptor API client config"):
        velociraptor.load_api_config("client.config.yaml")


def test_load_api_config_error_does_not_quote_the_file(monkeypatch):
    import velociraptor
    import pyvelociraptor

    def bad(path):
        raise TypeError("Unable to parse config file: -----BEGIN PRIVATE KEY----- ...")

    monkeypatch.setattr(pyvelociraptor, "LoadConfigFile", bad)
    with pytest.raises(SystemExit) as info:
        velociraptor.load_api_config("api_client.yaml")
    assert "PRIVATE KEY" not in str(info.value) and "TypeError" in str(info.value)


def test_hunt_queries_reject_bad_hunt_ids():
    with pytest.raises(ValueError):
        get_hunt_status({}, "H.1' OR 1", run_vql_fn=lambda *a, **k: [])
    with pytest.raises(ValueError):
        get_hunt_results({}, "x", "A", iter_vql_fn=lambda *a, **k: iter([]))


def test_hunt_row_counts_sum_each_artifacts_rows_from_the_flow_stats():
    from velociraptor import hunt_row_counts
    seen = {}

    def fake(config, vql, env=None):
        seen.update(vql=vql, env=env)
        return [
            {"Stats": [{"names_with_response": ["A.One"], "result_rows": 5159},
                       {"names_with_response": [], "result_rows": 0}]},
            {"Stats": [{"names_with_response": ["A.One"], "result_rows": 5263},
                       {"names_with_response": ["B.Multi/Source1", "B.Multi/Source2"], "result_rows": 7}]},
            {"Stats": [{"names_with_response": ["C.X", "D.Y"], "result_rows": 3}]},  # can't be split
            {"Stats": None},
        ]

    assert hunt_row_counts({}, "H.ABC", run_vql_fn=fake) == {"A.One": 10422, "B.Multi": 7}
    assert seen["env"] == {"HuntId": "H.ABC"} and "hunt_flows(hunt_id=HuntId)" in seen["vql"]


def test_hunt_row_counts_also_count_each_source_of_a_multi_source_artifact():
    from velociraptor import hunt_row_counts

    def fake(config, vql, env=None):
        return [
            {"Stats": [{"names_with_response": ["W.SRUM/App Usage"], "result_rows": 42241},
                       {"names_with_response": ["W.SRUM/Net Conn"], "result_rows": 583}]},
            {"Stats": [{"names_with_response": ["W.SRUM/App Usage"], "result_rows": 29673},
                       {"names_with_response": ["W.SRUM/Net Conn", "W.SRUM/Other"], "result_rows": 9}]},
        ]

    assert hunt_row_counts({}, "H.ABC", run_vql_fn=fake) == {
        "W.SRUM": 42241 + 583 + 29673 + 9,
        "W.SRUM/App Usage": 42241 + 29673,
        # Net Conn shares a statistic with Other, so its count can't be split.
    }


def test_list_mappable_names_lists_each_named_source_as_artifact_slash_source():
    from velociraptor import list_mappable_names
    seen = {}

    def fake(config, vql, env=None):
        seen["vql"] = vql
        return [{"name": "Z.Single", "Sources": [""]},
                {"name": "W.SRUM", "Sources": ["Upload", "Network Usage"]},
                {"name": "A.NoSources", "Sources": None},
                {"name": None, "Sources": ["x"]}]

    assert list_mappable_names({}, run_vql_fn=fake) == [
        "A.NoSources", "W.SRUM/Network Usage", "W.SRUM/Upload", "Z.Single"]
    assert "sources.name" in seen["vql"] and "type = 'client'" in seen["vql"]


def test_hunt_row_stats_name_the_counts_that_cannot_be_split():
    from velociraptor import hunt_row_stats

    def fake(config, vql, env=None):
        return [{"Stats": [{"names_with_response": ["A.One"], "result_rows": 0},
                           {"names_with_response": ["C.X", "D.Y"], "result_rows": 3}]}]

    assert hunt_row_stats({}, "H.ABC", run_vql_fn=fake) == ({"A.One": 0}, {"C.X", "D.Y"})


def test_artifact_parameters():
    from velociraptor import artifact_parameters
    calls = []

    def run(config, vql, env=None):
        calls.append(env)
        return [{"name": "A.B", "parameters": [{"name": "StartDate", "default": "", "description": "From\nhere"}]},
                {"name": "C.D", "parameters": None}]

    assert artifact_parameters({}, ["A.B", "C.D"], run) == {"A.B": [("StartDate", "", "From here")], "C.D": []}
    assert calls == [{"ArtifactNames": '["A.B", "C.D"]'}]


def test_artifact_descriptions():
    from velociraptor import artifact_descriptions
    rows = [{"name": "A", "description": "Lists\nthings"}, {"name": "B", "description": None}]
    assert artifact_descriptions({}, lambda config, vql: rows) == {"A": "Lists\nthings", "B": ""}


def test_host_details_reads_ip_and_os():
    from velociraptor import host_details
    rows = [
        {"client_id": "C.1", "System": "windows", "Release": "Windows 10", "LastIp": "10.0.0.5:51234"},
        {"client_id": "C.2", "System": "darwin", "Release": None, "LastIp": "[fe80::1%eth0]:443"},
        {"client_id": "C.3", "System": "linux", "Release": "ubuntu 24.04", "LastIp": "127.0.0.1:4000"},
        {"client_id": "C.4", "System": None, "Release": "", "LastIp": "not an ip"},
        {"client_id": "C.5", "LastIp": "2001:db8::1"},
    ]
    assert host_details({}, run_vql_fn=lambda config, vql: rows) == {
        "C.1": {"host.ip": "10.0.0.5", "host.os.type": "windows", "host.os.name": "Windows 10"},
        "C.2": {"host.ip": "fe80::1", "host.os.type": "macos"},
        "C.3": {"host.os.type": "linux", "host.os.name": "ubuntu 24.04"},
        "C.4": {},
        "C.5": {"host.ip": "2001:db8::1"},
    }


# ---- auto-stop -----------------------------------------------------------------

def hunt(**condition):
    return {"hunt_id": "H.1", "state": "RUNNING", "condition": condition}


def client(client_id, os_name="windows", labels=(), age=-0.5):
    return {"client_id": client_id, "System": os_name, "Labels": list(labels), "Age": age}


def progress(status, flows, clients):
    def fake_run(config, vql, env=None):
        if "hunt_flows" in vql:
            assert env == {"HuntId": "H.1"}
            return [{"ClientId": client_id, "State": state} for client_id, state in flows.items()]
        return clients
    return velo_module.hunt_progress({}, status, run_vql_fn=fake_run)


def test_hunt_progress_counts_finished_pending_and_offline_clients():
    flows = {"C.1": "FINISHED", "C.2": "ERROR", "C.3": "RUNNING"}
    clients = [client("C.1"), client("C.2"), client("C.3"), client("C.4"), client("C.5", age=301)]
    # C.3 is still collecting, C.4 hasn't picked the hunt up, C.5 is offline.
    assert progress(hunt(), flows, clients) == (2, 2, 1)


def test_hunt_progress_without_an_answer_is_all_zero():
    assert progress(hunt(), {"C.1": "RUNNING"}, [client("C.1")]) == (0, 0, 0)


@pytest.mark.parametrize("condition, pending", [
    ({}, 4),
    ({"os": {"os": "ALL"}, "labels": {"label": []}, "excluded_labels": {"label": []}}, 4),
    ({"os": {"os": "LINUX"}}, 1),
    ({"os": {"os": "OSX"}}, 1),
    ({"labels": {"label": ["Lab", "dc"]}}, 2),  # any of them, in any case
    ({"labels": {"label": ["lab"]}, "excluded_labels": {"label": ["old"]}}, 0),
    ({"excluded_labels": {"label": ["dc"]}}, 3),
])
def test_hunt_progress_only_waits_for_clients_the_hunt_targets(condition, pending):
    clients = [client("C.0"), client("C.1", "linux"), client("C.2", "darwin"),
               client("C.3", labels=["lab", "old"]), client("C.4", labels=["DC"])]
    assert progress(hunt(**condition), {"C.0": "FINISHED"}, clients) == (1, pending, 0)


@pytest.mark.parametrize("condition", [{"os": {"os": "PLAN9"}}, {"user": {"name": "x"}}])
def test_hunt_progress_refuses_a_condition_it_does_not_know(condition):
    with pytest.raises(ValueError, match="unknown hunt condition"):
        progress(hunt(**condition), {"C.1": "FINISHED"}, [client("C.1")])


def test_hunt_progress_does_not_trust_an_empty_client_list():
    with pytest.raises(RuntimeError, match="no clients"):
        progress(hunt(), {"C.1": "FINISHED"}, [])


@pytest.mark.parametrize("status, running, started", [
    ({"state": "RUNNING", "start_time": 1798036641450959}, True, 1798036641.450959),
    ({"state": "PAUSED"}, False, 0),
])
def test_hunt_state_and_start_time(status, running, started):
    assert velo_module.is_hunt_running(status) is running
    assert velo_module.hunt_started(status) == started


def stop(state):
    queries = []

    def fake_run(config, vql, env=None):
        queries.append((vql, env))
        return [{"hunt_id": "H.1", "state": state}] if "hunts()" in vql else [{"Hunt": "H.1"}]
    return queries, lambda: velo_module.stop_hunt({}, "H.1", run_vql_fn=fake_run)


def test_stop_hunt_returns_the_new_status():
    queries, run = stop("STOPPED")
    assert run()["state"] == "STOPPED"
    assert queries[0] == ("SELECT hunt_update(hunt_id=HuntId, stop=TRUE) AS Hunt FROM scope()", {"HuntId": "H.1"})


def test_stop_hunt_raises_when_the_hunt_still_runs():
    with pytest.raises(RuntimeError, match="did not stop the hunt"):
        stop("RUNNING")[1]()


# ---- network map ---------------------------------------------------------------

def test_client_list_cleans_up_each_client():
    rows = [{"client_id": "C.1", "Hostname": "WS-01", "Fqdn": "ws-01.lab", "System": "windows",
             "Release": "Windows 11", "LastIp": "10.0.5.21:50123", "Age": 12},
            {"client_id": "C.2", "Hostname": "", "Fqdn": None, "System": None, "LastIp": "127.0.0.1:1", "Age": None}]
    assert velo_module.client_list({}, run_vql_fn=lambda config, vql: rows) == [
        {"client_id": "C.1", "name": "WS-01", "os": "windows", "release": "Windows 11", "last_ip": "10.0.5.21",
         "age": 12},
        {"client_id": "C.2", "name": "C.2", "os": "", "release": "", "last_ip": "", "age": None}]


GENERIC, WINDOWS = velo_module.INTERFACE_ARTIFACTS


class RpcFailure(grpc.RpcError):
    def __init__(self, code):
        self._code = code

    def code(self):
        return self._code

    def details(self):
        return "boom"


def interfaces(hunts, results, client_ids):
    """newest_rows() of the interfaces against a fake server: hunts is {hunt ID: (start, artifacts)},
    results {(hunt ID, artifact): [(client ID, IP)] or an error}."""
    read = []

    def fake_run(config, vql):
        return [{"hunt_id": h, "start_time": start * 1_000_000, "artifacts": artifacts}
                for h, (start, artifacts) in hunts.items()]

    def fake_iter(config, vql, timeout, on_batch, env):
        key = env["HuntId"], env["ArtifactName"]
        read.append(key)
        found = results.get(key, [])
        if isinstance(found, Exception):
            raise found
        for client_id, ip in found:
            yield {"ClientId": client_id, "IP": ip, "Name": "eth0", "MTU": 1500}
    found, failed = velo_module.newest_rows({}, client_ids, velo_module.INTERFACE_ARTIFACTS,
                                            velo_module.INTERFACE_COLUMNS, run_vql_fn=fake_run, iter_vql_fn=fake_iter)
    return {c: ([row["IP"] for row in rows], start) for c, (rows, start) in found.items()}, failed, read


def test_newest_rows_come_from_each_clients_newest_hunt_only():
    hunts = {"H.1": (100, [GENERIC]), "H.3": (300, [GENERIC]), "H.2": (200, [WINDOWS]),
             "H.4": (400, ["Windows.System.Pslist"]), "H.5": (0, [GENERIC])}  # H.5 never started
    results = {("H.3", GENERIC): [("C.1", "10.0.0.1"), ("C.1", "10.0.1.1"), ("C.gone", "10.0.0.9")],
               ("H.2", WINDOWS): [("C.1", "10.9.9.9"), ("C.2", "10.0.0.2")]}
    found, failed, read = interfaces(hunts, results, ["C.1", "C.2"])
    assert found == {"C.1": (["10.0.0.1", "10.0.1.1"], 300), "C.2": (["10.0.0.2"], 200)}
    assert failed == 0
    assert read == [("H.3", GENERIC), ("H.2", WINDOWS)]  # H.1 isn't needed any more


def test_newest_rows_does_not_double_a_hunt_with_both_artifacts():
    both = [("C.1", "10.0.0.1")]
    found, _failed, _read = interfaces({"H.1": (1, [WINDOWS, GENERIC])},
                                       {("H.1", GENERIC): both, ("H.1", WINDOWS): both}, ["C.1", "C.2"])
    assert found == {"C.1": (["10.0.0.1"], 1)}


def test_newest_rows_stops_at_the_hunt_limit():
    hunts = {f"H.{i}": (i, [GENERIC]) for i in range(1, 61)}
    _found, _failed, read = interfaces(hunts, {}, ["C.1"])
    assert [hunt_id for hunt_id, _artifact in read] == [f"H.{i}" for i in range(60, 10, -1)]


def test_newest_rows_skips_a_hunt_it_cannot_read(capsys):
    results = {("H.2", GENERIC): RpcFailure(grpc.StatusCode.INTERNAL), ("H.1", GENERIC): [("C.1", "10.0.0.1")]}
    found, failed, _read = interfaces({"H.1": (1, [GENERIC]), "H.2": (2, [GENERIC])}, results, ["C.1"])
    assert found == {"C.1": (["10.0.0.1"], 1)} and failed == 1
    assert "could not read H.2: INTERNAL: boom" in capsys.readouterr().err


def test_newest_rows_gives_up_when_the_server_is_gone():
    with pytest.raises(RuntimeError, match="UNAVAILABLE: boom"):
        interfaces({"H.1": (1, [GENERIC])}, {("H.1", GENERIC): RpcFailure(grpc.StatusCode.UNAVAILABLE)}, ["C.1"])


def scan(hunts, reuse=True):
    """start_scan() against a server that has `hunts`; (hunt ID, launched?)."""
    launched = []

    def fake_run(config, vql, env=None):
        if "FROM hunts()" in vql:
            assert env == {"Description": velo_module.SCAN_DESCRIPTION}
            return hunts
        launched.append(env)
        return [{"Hunt": {"HuntId": "H.NEW"}}]
    hunt_id = velo_module.start_scan({}, reuse, run_vql_fn=fake_run)
    if launched:
        assert json.loads(launched[0]["HuntArtifacts"]) == [GENERIC, "Windows.Network.ArpCache", "Linux.Proc.Arp"]
        assert launched[0]["HuntExpiresSec"] == "600" and "HuntOs" not in launched[0]
    return hunt_id, bool(launched)


def test_start_scan_joins_a_search_that_is_still_running():
    old = {"hunt_id": "H.OLD", "state": "RUNNING", "Age": 300}
    recent = {"hunt_id": "H.RECENT", "state": "RUNNING", "Age": 20}
    assert scan([old, recent]) == ("H.RECENT", False)
    assert scan([old, recent], reuse=False) == ("H.NEW", True)


@pytest.mark.parametrize("hunts", [[], [{"hunt_id": "H.1", "state": "STOPPED", "Age": 20}],
                                   [{"hunt_id": "H.1", "state": "RUNNING", "Age": 600}]])
def test_start_scan_launches_one_otherwise(hunts):
    assert scan(hunts) == ("H.NEW", True)


def test_the_search_is_not_exported_by_watch_mode():
    import config
    assert not velo_module.SCAN_DESCRIPTION.startswith(config.defaults()["hunt_prefix"])


def test_scan_progress(monkeypatch):
    monkeypatch.setattr(velo_module, "hunt_progress", lambda config, status, run_vql_fn: (3, 1, 4))
    assert velo_module.scan_progress({}, "H.1", run_vql_fn=lambda *a, **k: [hunt()]) == (3, 1)
    with pytest.raises(RuntimeError, match="no longer on the server"):
        velo_module.scan_progress({}, "H.1", run_vql_fn=lambda *a, **k: [])


# ---- accounts ------------------------------------------------------------------

def accounts_server(hunts=(), flows=None, clients=()):
    """A server for start_accounts(); its `launched` lists the env of each hunt()."""
    launched = []

    def fake_run(config, vql, env=None):
        if "FROM hunts()" in vql:
            assert env == {"Description": velo_module.ACCOUNTS_DESCRIPTION}
            return [{"hunt_id": h, "state": state, "Age": age} for h, state, age in hunts]
        if "hunt_flows" in vql:
            return [{"ClientId": c, "State": s} for c, s in (flows or {}).get(env["HuntId"], {}).items()]
        if "AS Start" in vql:
            assert env == {"Seconds": "604800"}
            return [{"Start": "2026-12-22T10:00:00Z"}]
        if "FROM clients()" in vql:
            return [{"client_id": c, "Hostname": c.lower(), "System": os, "Age": age,
                     "LastIp": "10.0.0.5:50000" if os == "linux" else ""} for c, os, age in clients]
        launched.append(env)
        return [{"Hunt": {"HuntId": "H.NEW"}}]
    fake_run.launched = launched
    return fake_run


ONLINE = [("C.1", "windows", 1), ("C.2", "windows", 1), ("C.LINUX", "linux", 1), ("C.OFF", "windows", 9999)]


def test_accounts_progress():
    server = accounts_server(flows={"H.1": {"C.1": "FINISHED", "C.2": "RUNNING", "C.3": "ERROR", "C.LATE": "RUNNING"}},
                             clients=ONLINE + [("C.4", "windows", 1), ("C.NEVER", "windows", None),
                                               ("C.LATE", "windows", 9999)])
    result = velo_module.accounts_progress({}, "H.1", run_vql_fn=server)
    assert result.answered == {"C.1", "C.3"} and result.failed == {"C.3"}
    assert result.waiting == {"C.2", "C.4", "C.LATE"}  # the last one has just started
    assert result.unasked == {"C.4"}
    assert result.offline == {"C.OFF", "C.NEVER"}
    assert result.names["C.1"] == "c.1" and "C.LINUX" not in result.names
    assert result.addresses == {"10.0.0.5": "c.linux"}  # a logon may come from any client


def test_start_accounts_asks_windows_for_logons_of_7_days():
    server = accounts_server(clients=ONLINE)
    assert velo_module.start_accounts({}, run_vql_fn=server) == ("H.NEW", 0.0)
    env = server.launched[0]
    assert env["HuntOs"] == "windows" and env["HuntExpiresSec"] == "600"
    assert json.loads(env["HuntArtifacts"]) == ["Windows.EventLogs.Evtx"]
    assert json.loads(env["HuntSpec"]) == {"Windows.EventLogs.Evtx": {
        "EvtxGlob": "%SystemRoot%\\System32\\winevt\\Logs\\Security.evtx", "IDRegex": "^4624$",
        "StartDate": "2026-12-22T10:00:00Z"}}


def test_account_rows_counts_on_the_server():
    asked = []

    def fake_run(config, vql, env, timeout):
        asked.append((env, timeout))
        assert "GROUP BY" in vql and r"=~ '\\$$'" in vql and r"'%v\\%v'" in vql  # VQL needs both backslashes
        return [{"Kind": "logon"}]
    assert velo_module.account_rows({}, "H.1", run_vql_fn=fake_run) == [{"Kind": "logon"}]
    assert asked == [({"HuntId": "H.1", "ArtifactName": "Windows.EventLogs.Evtx"}, 600)]
    with pytest.raises(ValueError):
        velo_module.account_rows({}, "H.1' OR", run_vql_fn=fake_run)


DONE = {"C.1": "FINISHED", "C.2": "ERROR"}


@pytest.mark.parametrize("hunts, flows, expected", [
    ([("H.1", "RUNNING", 30)], {}, "H.1"),                             # still collecting
    ([("H.1", "STOPPED", 1800)], DONE, "H.1"),                         # recent and complete
    ([("H.1", "STOPPED", 900)], {**DONE, "C.2": "RUNNING"}, "H.1"),    # a slow computer is still reading
    ([("H.1", "STOPPED", 900)], {"C.1": "FINISHED"}, "H.NEW"),         # cancelled before it reached C.2
    ([("H.1", "STOPPED", 900)], {}, "H.NEW"),
    ([("H.1", "STOPPED", 3600)], DONE, "H.NEW"),                       # too old
    ([("H.OLD", "STOPPED", 1800), ("H.1", "STOPPED", 60)], DONE, "H.1"),
])
def test_start_accounts_uses_a_recent_result(hunts, flows, expected):
    server = accounts_server(hunts, {"H.1": flows, "H.OLD": DONE}, ONLINE)
    assert velo_module.start_accounts({}, run_vql_fn=server)[0] == expected
    assert velo_module.start_accounts({}, reuse=False, run_vql_fn=server)[0] == "H.NEW"


def test_start_accounts_without_a_computer():
    server = accounts_server(clients=ONLINE[2:])
    with pytest.raises(RuntimeError, match="no Windows computer is online"):
        velo_module.start_accounts({}, run_vql_fn=server)
    assert server.launched == []


def test_the_accounts_hunt_is_not_exported_by_watch_mode():
    import config
    assert not velo_module.ACCOUNTS_DESCRIPTION.startswith(config.defaults()["hunt_prefix"])
