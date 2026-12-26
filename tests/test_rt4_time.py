"""RT4-054. Gregorian UTC year boundaries and leap seconds."""
import pytest

from rt4_online.api.exports import decimal_year


@pytest.mark.parametrize("year,days", [(2000, 366), (2038, 365), (2100, 365)])
def test_century(year, days):
    assert decimal_year(f"{year}-03-01T00:00:00Z") == year + (days - 306) / days


def test_future_archive_incremental_flags_and_epoch_selection(tmp_path):
    from test_archive_live import KEY, config, dataset_url, document, open_request, refresh
    from test_viewer import amended, read_science
    from rt4_online import create_app

    root, index = tmp_path / "input", tmp_path / "index.zip"
    band = root / "109.871+2.114" / "m_band"
    band.mkdir(parents=True)

    def add(name, stamp, **cards):
        amended(band, name + ".fits", **{"DATE-OBS": stamp, "TIME": stamp, **cards})

    for second in reversed(range(6, 11)):
        add(str(second), f"2038-01-19T03:14:{second:02}")
    (band / "flagged_obs.dat").write_text("7.fits\n")
    assert refresh(root, index)["candidate_files"] == 5
    assert refresh(root, index)["reused"] == 5
    add("duplicate", "2038-01-19T03:14:08")
    add("late", "2106-02-07T06:28:16")
    add("bad", "2100-02-29T00:00:00")
    add("ambiguous", "38-01-19T03:14:08")
    add("contradiction", "2038-01-19T03:14:09", TIME="1901-12-13T20:45:53")
    stats = refresh(root, index)
    assert (stats["scanned"], stats["reused"], stats["candidate_files"]) == (5, 5, 7)
    assert len(document(index, "review")["files"]) == 3
    client = create_app(config=config(root, index)).test_client()
    assert "2106-02-07" in client.get("/archive").text
    assert open_request(client, KEY).status_code == 200
    url = dataset_url(client)
    rows = client.get(url).json["observations"]
    assert [r["filename"] for r in rows] == ["6.fits", "8.fits", "duplicate.fits", "9.fits", "10.fits", "late.fits"]
    flags = client.get(url + "/archive-flags").json["observations"]
    assert [r["filename"] for r in flags if r["archived"] and r["excluded"]] == ["7.fits"]
    assert len({r["id"] for r in rows}) == 6
    selected = [r for r in rows if 40587 + 2147483648 / 86400 <= r["mjd"] < 40587 + 2147483650 / 86400]
    assert len(selected) == 3
    for row in selected:
        assert read_science(client, row["spectrum_url"])["observation"]["id"] == row["id"]


def test_gls_and_cycles_are_shift_invariant(tmp_path):
    from datetime import datetime, timedelta
    import numpy as np
    from rt4_online import create_app
    from test_periodicity import decode, manifest, search_request, series, session_headers, snapshot

    def analyse(start):
        root = tmp_path / str(start.year)
        root.mkdir()
        dates = [(start + timedelta(days=i)).isoformat() for i in range(81)]
        client = create_app(series(root, dates), {"TESTING": True}).test_client()
        dataset = manifest(client)
        headers = session_headers(client)
        y = 5 + np.sin(np.arange(81) * np.pi / 4)
        source = snapshot(dataset, y.tolist(), [.1] * 81)
        url = dataset["periodicity_url"]
        snap = client.post(url, json=source, headers=headers).json
        url += "/" + snap["snapshot_id"]
        options = search_request(minimum_period_days=16 / 3, maximum_period_days=16, calibration=False)
        with client.post(url + "/search", json=options, headers=headers) as response:
            result = decode(response)["data"]
        period = result["period"][np.argmax(result["power"])]
        assert period == pytest.approx(8., abs=1e-12)
        options = dict(search_id=result["search_id"], period_days=period, phase_offset=0.,
                       phase_anchor_mjd=source["mjd"][0], normalize_each_cycle=True)
        with client.post(url + "/fold", json=options, headers=headers) as response:
            folded = decode(response)["data"]
        np.testing.assert_allclose(folded["phase"], np.arange(81) % 8 / 8, atol=1e-14)
        np.testing.assert_allclose(folded["normalized_value"][:80], (y[:80]-4)/2, atol=1e-14)
        return result["power"], folded["phase"], folded["normalized_value"], folded["cycle_index"]

    for old, new in zip(analyse(datetime(2000, 1, 1)), analyse(datetime(2037, 12, 10)), strict=True):
        np.testing.assert_array_equal(old, new)


def test_utc_year_boundaries():
    stamps = ["2016-12-31T23:59:59", "2016-12-31T23:59:60", "2017-01-01T00:00:00",
              "2024-12-31T23:59:59.499999", "2024-12-31T23:59:59.500001", "2025-01-01T00:00:00"]
    years = decimal_year(stamps)
    assert list(years) == sorted(years)
    assert years[0] == 2017 - 2 / (86401 * 366)
    assert years[1] == 2017 - 1 / (86401 * 366)
    assert years[2] == 2017 and years[-1] == 2025
