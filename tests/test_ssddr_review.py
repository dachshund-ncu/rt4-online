from time import monotonic, sleep

import numpy as np
from ncu_salsa_rt4 import reduction

from rt4_simple_fits_viewer.ssddr import review_routes
from rt4_simple_fits_viewer.ssddr.review import finish_trace
from rt4_simple_fits_viewer.ssddr.workspace import Fit, Workspace, transition


def test_expired_review_is_removed_without_another_request(tmp_path):
    reviews = review_routes.Reviews(tmp_path, ttl=0.15)
    directory = tmp_path / "staged"
    directory.mkdir()
    (directory / "prepared.pickle").write_bytes(b"mock snapshot")
    with reviews.upload("owner") as admitted:
        assert admitted
        state = reviews.publish(directory, "owner", "observation.tar.bz2", "on-off", True)
    end = monotonic() + 3
    while list(tmp_path.iterdir()) and monotonic() < end:
        sleep(0.01)
    assert list(tmp_path.iterdir()) == []
    with reviews.current("owner", state["id"]) as entry:
        assert entry is None


def test_acceptance_order_and_polarization_specific_invalidation():
    state = Workspace.create(dict(bbcs=[dict(slot=3, rest_mhz=6668), dict(slot=4, rest_mhz=6668)], channels=100,
                                  pairs=[dict(id="a"), dict(id="b")], compatible=[[3, 4]]), (3, 4))
    for pair in ("b", "a"):
        transition(state, dict(action="fit_scan", pol="LHC", pair=pair, bounds=[[6, 12]], degree=1, edge=.01))
        transition(state, dict(action="accept", pol="LHC", pair=pair))
    assert state.polarizations["LHC"].order == [1, 0]
    transition(state, dict(action="summary", pol="LHC"))
    transition(state, dict(action="calibrate", pol="LHC", factor=1.15))
    transition(state, dict(action="fit_final", pol="LHC", bounds=[[0, 1]], degree=1, edge=.01))
    transition(state, dict(action="confirm", pol="LHC"))
    transition(state, dict(action="fit_scan", pol="RHC", pair="a", bounds=[[6, 12]], degree=1, edge=.01))
    transition(state, dict(action="accept", pol="RHC", pair="a"))
    transition(state, dict(action="edit_scan", pol="LHC", pair="b", bounds=[[14, 16]]))
    left = state.polarizations["LHC"]
    assert left.order == [0] and not left.confirmed and not left.summary
    assert left.final == () and left.factor == 1.15
    assert state.polarizations["RHC"].order == [0] and state.rhc_unlocked
    transition(state, dict(action="bbc", pol="LHC", slot=4))
    assert state.polarizations["LHC"].factor is None


def test_final_interpolation_after_baseline_uses_the_current_residual():
    x = np.arange(100, dtype=float)
    stack = x + np.cos(x / 8)
    fit = Fit(1, ((5, 30), (80, 95)), .01)
    corrected, baseline, continuum, removed = finish_trace(x, stack, (fit, ((40, 43),)))
    expected = reduction.fit_baseline(x, stack, reduction.channel_mask(100, ((5, 31), (80, 96)), inclusive=False),
                                      1, edge_fraction=.01)
    mask = reduction.channel_mask(100, ((40, 43),))
    np.testing.assert_array_equal(corrected, reduction.interpolate_channels(expected.residual, mask))
    np.testing.assert_array_equal(baseline, expected.baseline)
    np.testing.assert_array_equal(continuum, np.where(expected.mask, stack, np.nan))
    np.testing.assert_array_equal(removed, mask)


def test_idle_cleanup_keeps_workspace_during_active_upload(tmp_path):
    reviews = review_routes.Reviews(tmp_path, ttl=0.15)
    try:
        staged = tmp_path / "staged"
        staged.mkdir()
        with reviews.upload("owner") as admitted:
            assert admitted
            state = reviews.publish(staged, "owner", "original.tar.bz2", "on-off", True)
        path = tmp_path / f"review-{state['id']}"
        with reviews.upload("owner") as admitted:
            assert admitted
            sleep(0.35)
            assert path.is_dir()
        end = monotonic() + 3
        while path.exists() and monotonic() < end:
            sleep(0.01)
        assert not path.exists()
    finally:
        reviews.close()


def test_snapshot_identity_and_cache_invalidation(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pickle
    import pytest
    from rt4_simple_fits_viewer.ssddr import rest, review
    from rt4_simple_fits_viewer.ssddr.workspace import ReviewError

    prepared = SimpleNamespace(identity=SimpleNamespace(observation_id="a"),
                               registry=SimpleNamespace(registry_version="2", digest="original"),
                               rest_policy=SimpleNamespace(value="native"))
    identity = rest.binding(prepared)
    workspace = SimpleNamespace(metadata={})
    with pytest.raises(ReviewError, match="Reset"):
        rest.saved_policy(workspace.metadata)
    for field in ("policy", "digest", "version", "observation"):
        workspace.metadata["rest"] = {**identity, field: "different"}
        with pytest.raises(ReviewError, match="Reset"):
            rest.verify_binding(prepared, workspace)
    workspace.metadata["rest"] = identity
    (tmp_path / "prepared.pickle").write_bytes(pickle.dumps(prepared))
    (tmp_path / "request.pickle").write_bytes(pickle.dumps((workspace, "scan", "LHC", 0, None)))
    monkeypatch.setattr(review, "worker_output", lambda *args: {})
    for old in ({"LHC": "unbound"}, (dict(identity, digest="different"), {"LHC": "old"})):
        (tmp_path / "cache.pickle").write_bytes(pickle.dumps(old))
        review.process_view(tmp_path, "test")
        new = tmp_path / "new-cache.pickle"
        key, cache = pickle.loads(new.read_bytes())
        assert key == identity and isinstance(cache["LHC"], review.PolarizationCache)
        new.unlink()


def test_tuning_feedback_filters_possible_switch_phases():
    from types import SimpleNamespace
    from ncu_salsa_rt4 import load_transition_registry
    from ncu_salsa_rt4.programmatic import TuningDifference
    from rt4_simple_fits_viewer.ssddr.rest import bbc_details

    registry = load_transition_registry()
    record = SimpleNamespace(identification=registry.identify(6668519000), declared_mhz=6668.519,
                             identify=lambda: registry.identify(6668518000), correction_hz=-1000,
                             laboratory_frequency_hz=6668519200, decision=SimpleNamespace(value="normalized"))
    changes = [TuningDifference(1, 1, ("declared_lo_mhz",), True, "ch3oh_6668", "ch3oh_6668", True)]
    prepared = SimpleNamespace(scans=[SimpleNamespace(rest_frequencies=[record])],
                               tuning_diagnostics=lambda slot: changes)
    fields = bbc_details(prepared, 1)
    assert fields["correction_hz"] == -1000 and not fields["warnings"]
    changes.append(TuningDifference(2, 1, ("rest_mhz", "transition"), False, "ch3oh_6668", None, False))
    prepared.scans.append(SimpleNamespace(rest_frequencies=[SimpleNamespace(
        identification=registry.identify(5000000000), decision=SimpleNamespace(value="unidentified"))]))
    warnings = bbc_details(prepared, 1)["warnings"]
    assert "Unknown transition" in warnings and "Incompatible scan grids" in warnings
    assert "Transition differs across scans" in warnings
